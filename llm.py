# """
# llm.py
# ------
# Gemini Flash 2.0 integration.
# Pipeline: NL question → guardrail check → SQL generation → execute → narrate answer.
# """

# import os
# import re
# import sqlite3
# from pathlib import Path
# import google.generativeai as genai
# from dotenv import load_dotenv
# from database import get_full_schema, run_query, DB_PATH

# # ── Configure Gemini ───────────────────────────────────────────────────────────
# # Load .env next to this module so API key works regardless of cwd.
# BASE_DIR = Path(__file__).resolve().parent
# load_dotenv(BASE_DIR / ".env")

# GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# print(f"\n---> DEBUG: Key starts with: {GEMINI_API_KEY[:10]}... Length is: {len(GEMINI_API_KEY)}\n")

# if GEMINI_API_KEY:
#     genai.configure(api_key=GEMINI_API_KEY)

# MODEL_NAME = "gemini-2.5-flash"

# GUARDRAIL_RESPONSE = (
#     "This system is designed to answer questions about the "
#     "order-to-cash dataset only (sales orders, deliveries, billing, "
#     "payments, customers, and products). Please ask a question related to this data."
# )

# # Domain keywords — if none of these appear, query is off-topic
# DOMAIN_KEYWORDS = [
#     "order", "delivery", "billing", "invoice", "payment", "customer",
#     "product", "material", "plant", "sales", "shipment", "dispatch",
#     "revenue", "amount", "quantity", "journal", "accounting", "document",
#     "vendor", "supplier", "goods", "item", "schedule", "cancell", "flow",
#     "status", "date", "due", "cleared", "outstanding", "receivable",
#     "billed", "shipped", "delivered", "sold", "purchase",
# ]

# SYSTEM_PROMPT_TEMPLATE = """
# You are a precise data analyst for an SAP Order-to-Cash (O2C) system.
# You have read-only access to a SQLite database containing 19 tables of real business data.

# {schema}

# CRITICAL JOIN KEYS (memorise these — they are non-obvious):
# 1. Sales Order → Delivery:
#    outbound_delivery_items.referenceSDDocument = sales_order_headers.salesOrder
# 2. Delivery → Billing:
#    billing_document_items.deliveryDocument = outbound_delivery_headers.deliveryDocument
# 3. Billing → Payment:
#    billing_document_headers.accountingDocument = payments_accounts_receivable.accountingDocument
# 4. Customer identity:
#    sales_order_headers.soldToParty = business_partners.businessPartner
#    billing_document_headers.soldToParty = business_partners.businessPartner
# 5. Product identity:
#    outbound_delivery_items.material (or similar) = products.product

# RULES YOU MUST FOLLOW:
# 1. GUARDRAIL: If the question is NOT about sales orders, deliveries, billing documents,
#    payments, customers, products, plants, or any data in this O2C database, respond with
#    exactly this message and nothing else:
#    "This system is designed to answer questions about the order-to-cash dataset only."

# 2. If the question IS about the dataset:
#    a. Think step by step about which tables and joins are needed.
#    b. Write ONE valid SQLite SQL query. Use double-quotes for table/column names.
#    c. Wrap the SQL in <SQL> tags like this: <SQL>your query here</SQL>
#    d. Do NOT explain the SQL — just write it inside the tags.

# 3. After you see the query results, narrate the answer in 2-4 clear sentences.
#    - Ground every claim in the actual data returned.
#    - If results are empty, say so clearly and suggest why.
#    - Never invent or estimate numbers.
#    - Format currency values with their currency code.

# 4. SQLite-specific rules:
#    - Use strftime() for date operations, not DATE_FORMAT()
#    - No FULL OUTER JOIN — use LEFT JOIN + UNION ALL instead
#    - All values are stored as TEXT — cast with CAST(col AS REAL) for math
#    - Use LIMIT 20 by default unless asked for all records
#    - Use DISTINCT to avoid duplicates in joins

# CONVERSATION HISTORY:
# {history}

# USER QUESTION: {question}

# Generate the SQL query now:
# """


# def is_on_topic(question: str) -> bool:
#     """Fast keyword check before calling the LLM."""
#     q_lower = question.lower()
#     return any(kw in q_lower for kw in DOMAIN_KEYWORDS)


# def extract_sql(text: str) -> str | None:
#     """Parse SQL from <SQL>...</SQL> tags."""
#     match = re.search(r"<SQL>(.*?)</SQL>", text, re.DOTALL | re.IGNORECASE)
#     if match:
#         return match.group(1).strip()
#     # Fallback: look for SELECT statement
#     match = re.search(r"(SELECT\s+.+?)(?:;|$)", text, re.DOTALL | re.IGNORECASE)
#     if match:
#         return match.group(1).strip()
#     return None


# def execute_sql(sql: str) -> tuple[list[dict], str | None]:
#     """Execute SQL on SQLite. Returns (rows, error)."""
#     try:
#         conn = sqlite3.connect(DB_PATH)
#         conn.row_factory = sqlite3.Row
#         cur = conn.execute(sql)
#         rows = [dict(r) for r in cur.fetchall()]
#         conn.close()
#         return rows, None
#     except Exception as e:
#         return [], str(e)


# def format_results_for_llm(rows: list[dict], max_rows: int = 20) -> str:
#     """Format query results as a readable string for the LLM."""
#     if not rows:
#         return "Query returned 0 rows."
#     display = rows[:max_rows]
#     lines = []
#     if display:
#         headers = list(display[0].keys())
#         lines.append(" | ".join(headers))
#         lines.append("-" * min(80, len(lines[0])))
#         for row in display:
#             lines.append(" | ".join(str(v or "") for v in row.values()))
#     if len(rows) > max_rows:
#         lines.append(f"... and {len(rows) - max_rows} more rows")
#     return "\n".join(lines)


# def ask(question: str, history: list[dict] = None) -> dict:
#     """
#     Main entry point. Takes a question, returns a dict with:
#     - answer: the natural language response
#     - sql: the generated SQL (or None)
#     - rows: raw query results (or None)
#     - error: error message if something failed
#     - guardrailed: True if the question was rejected
#     """
#     if not GEMINI_API_KEY:
#         return {
#             "answer": "API_KEY is not set. Add it to your .env file.",
#             "sql": None, "rows": None, "error": "No API key", "guardrailed": False
#         }

#     # Fast keyword guardrail
#     if not is_on_topic(question):
#         return {
#             "answer": GUARDRAIL_RESPONSE,
#             "sql": None, "rows": None, "error": None, "guardrailed": True
#         }

#     # Build history string
#     history_str = ""
#     if history:
#         for msg in history[-6:]:  # last 3 exchanges
#             role = "User" if msg["role"] == "user" else "Assistant"
#             history_str += f"{role}: {msg['content']}\n"

#     # Get schema
#     schema = get_full_schema()

#     # Build prompt
#     prompt = SYSTEM_PROMPT_TEMPLATE.format(
#         schema=schema,
#         history=history_str or "No previous conversation.",
#         question=question,
#     )

#     try:
#         model = genai.GenerativeModel(MODEL_NAME)

#         # Step 1: Generate SQL
#         sql_response = model.generate_content(prompt)
#         sql_text = sql_response.text

#         # Guardrail: LLM returned the guardrail message
#         if "order-to-cash dataset only" in sql_text.lower():
#             return {
#                 "answer": GUARDRAIL_RESPONSE,
#                 "sql": None, "rows": None, "error": None, "guardrailed": True
#             }

#         sql = extract_sql(sql_text)
#         if not sql:
#             return {
#                 "answer": "I could not generate a valid SQL query for this question. Please try rephrasing.",
#                 "sql": None, "rows": None, "error": "No SQL extracted", "guardrailed": False
#             }

#         # Step 2: Execute SQL
#         rows, sql_error = execute_sql(sql)
#         if sql_error:
#             # Send error back to LLM for self-correction
#             correction_prompt = f"""
# The following SQL query failed with this error:
# SQL: {sql}
# Error: {sql_error}

# Please fix the SQL and return only the corrected query in <SQL> tags.
# Remember: all column names are stored as TEXT, use double-quotes for identifiers.
# """
#             correction = model.generate_content(correction_prompt)
#             sql = extract_sql(correction.text) or sql
#             rows, sql_error = execute_sql(sql)
#             if sql_error:
#                 return {
#                     "answer": f"Query failed: {sql_error}",
#                     "sql": sql, "rows": None, "error": sql_error, "guardrailed": False
#                 }

#         # Step 3: Narrate results
#         results_str = format_results_for_llm(rows)
#         narration_prompt = f"""
# The user asked: "{question}"

# The SQL query returned these results:
# {results_str}

# Write a clear, accurate 2-4 sentence answer to the user's question based solely on this data.
# - Be specific with numbers, amounts, and document IDs from the results.
# - If the result is empty, explain what that likely means in business terms.
# - Do not mention SQL, tables, or technical terms. Speak like a business analyst.
# - Do not invent data not present in the results.
# """
#         narration = model.generate_content(narration_prompt)
#         answer = narration.text.strip()

#         return {
#             "answer": answer,
#             "sql": sql,
#             "rows": rows,
#             "error": None,
#             "guardrailed": False
#         }

#     except Exception as e:
#         return {
#             "answer": f"An error occurred: {str(e)}",
#             "sql": None, "rows": None, "error": str(e), "guardrailed": False
#         }














"""
llm.py
------
Groq API integration.
Pipeline: NL question → guardrail check → SQL generation → execute → narrate answer.
"""

import os
import re
import sqlite3
from pathlib import Path
from groq import Groq
from dotenv import load_dotenv
from database import get_full_schema, run_query, DB_PATH

# ── Configure Groq ───────────────────────────────────────────────────────────
# Load .env next to this module so API key works regardless of cwd.
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
print(f"\n---> DEBUG: Key starts with: {GROQ_API_KEY[:10]}... Length is: {len(GROQ_API_KEY)}\n")

client = None
if GROQ_API_KEY:
    client = Groq(api_key=GROQ_API_KEY)

# DeepSeek-R1 (distilled from Llama 70B) for maximum Text-to-SQL reasoning
MODEL_NAME = "openai/gpt-oss-120b"

GUARDRAIL_RESPONSE = (
    "This system is designed to answer questions about the "
    "order-to-cash dataset only (sales orders, deliveries, billing, "
    "payments, customers, and products). Please ask a question related to this data."
)

# Domain keywords — if none of these appear, query is off-topic
DOMAIN_KEYWORDS = [
    "order", "delivery", "billing", "invoice", "payment", "customer",
    "product", "material", "plant", "sales", "shipment", "dispatch",
    "revenue", "amount", "quantity", "journal", "accounting", "document",
    "vendor", "supplier", "goods", "item", "schedule", "cancell", "flow",
    "status", "date", "due", "cleared", "outstanding", "receivable",
    "billed", "shipped", "delivered", "sold", "purchase",
]

SYSTEM_PROMPT_TEMPLATE = """
You are a precise data analyst for an SAP Order-to-Cash (O2C) system.
You have read-only access to a SQLite database containing 19 tables of real business data.

{schema}

CRITICAL JOIN KEYS (memorise these — they are non-obvious):
1. Sales Order → Delivery:
   outbound_delivery_items.referenceSDDocument = sales_order_headers.salesOrder
2. Delivery → Billing:
   billing_document_items.deliveryDocument = outbound_delivery_headers.deliveryDocument
3. Billing → Payment:
   billing_document_headers.accountingDocument = payments_accounts_receivable.accountingDocument
4. Customer identity:
   sales_order_headers.soldToParty = business_partners.businessPartner
   billing_document_headers.soldToParty = business_partners.businessPartner
5. Product identity:
   outbound_delivery_items.material (or similar) = products.product

RULES YOU MUST FOLLOW:
1. GUARDRAIL: If the question is NOT about sales orders, deliveries, billing documents,
   payments, customers, products, plants, or any data in this O2C database, respond with
   exactly this message and nothing else:
   "This system is designed to answer questions about the order-to-cash dataset only."

2. If the question IS about the dataset:
   a. Think step by step about which tables and joins are needed.
   b. Write ONE valid SQLite SQL query. Use double-quotes for table/column names.
   c. Wrap the SQL in <SQL> tags like this: <SQL>your query here</SQL>
   d. Do NOT explain the SQL — just write it inside the tags.

3. After you see the query results, narrate the answer in 2-4 clear sentences.
   - Ground every claim in the actual data returned.
   - If results are empty, say so clearly and suggest why.
   - Never invent or estimate numbers.
   - Format currency values with their currency code.

4. SQLite-specific rules:
   - Use strftime() for date operations, not DATE_FORMAT()
   - No FULL OUTER JOIN — use LEFT JOIN + UNION ALL instead
   - All values are stored as TEXT — cast with CAST(col AS REAL) for math
   - Use LIMIT 20 by default unless asked for all records
   - Use DISTINCT to avoid duplicates in joins

CONVERSATION HISTORY:
{history}

USER QUESTION: {question}

Generate the SQL query now:
"""


def is_on_topic(question: str) -> bool:
    """Fast keyword check before calling the LLM."""
    q_lower = question.lower()
    return any(kw in q_lower for kw in DOMAIN_KEYWORDS)


def extract_sql(text: str) -> str | None:
    """Parse SQL from <SQL>...</SQL> tags."""
    match = re.search(r"<SQL>(.*?)</SQL>", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    # Fallback: look for SELECT statement
    match = re.search(r"(SELECT\s+.+?)(?:;|$)", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None


def execute_sql(sql: str) -> tuple[list[dict], str | None]:
    """Execute SQL on SQLite. Returns (rows, error)."""
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.execute(sql)
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows, None
    except Exception as e:
        return [], str(e)


def format_results_for_llm(rows: list[dict], max_rows: int = 20) -> str:
    """Format query results as a readable string for the LLM."""
    if not rows:
        return "Query returned 0 rows."
    display = rows[:max_rows]
    lines = []
    if display:
        headers = list(display[0].keys())
        lines.append(" | ".join(headers))
        lines.append("-" * min(80, len(lines[0])))
        for row in display:
            lines.append(" | ".join(str(v or "") for v in row.values()))
    if len(rows) > max_rows:
        lines.append(f"... and {len(rows) - max_rows} more rows")
    return "\n".join(lines)


def ask(question: str, history: list[dict] = None) -> dict:
    """
    Main entry point. Takes a question, returns a dict with:
    - answer: the natural language response
    - sql: the generated SQL (or None)
    - rows: raw query results (or None)
    - error: error message if something failed
    - guardrailed: True if the question was rejected
    """
    if not client:
        return {
            "answer": "GROQ_API_KEY is not set. Add it to your .env file.",
            "sql": None, "rows": None, "error": "No API key", "guardrailed": False
        }

    # Fast keyword guardrail
    if not is_on_topic(question):
        return {
            "answer": GUARDRAIL_RESPONSE,
            "sql": None, "rows": None, "error": None, "guardrailed": True
        }

    # Build history string
    history_str = ""
    if history:
        for msg in history[-6:]:  # last 3 exchanges
            role = "User" if msg["role"] == "user" else "Assistant"
            history_str += f"{role}: {msg['content']}\n"

    # Get schema
    schema = get_full_schema()

    # Build prompt
    prompt = SYSTEM_PROMPT_TEMPLATE.format(
        schema=schema,
        history=history_str or "No previous conversation.",
        question=question,
    )

    try:
        # Step 1: Generate SQL via Groq
        chat_completion = client.chat.completions.create(
            messages=[{"role": "user", "content": prompt}],
            model=MODEL_NAME,
        )
        sql_text = chat_completion.choices[0].message.content

        # Guardrail: LLM returned the guardrail message
        if "order-to-cash dataset only" in sql_text.lower():
            return {
                "answer": GUARDRAIL_RESPONSE,
                "sql": None, "rows": None, "error": None, "guardrailed": True
            }

        sql = extract_sql(sql_text)
        if not sql:
            return {
                "answer": "I could not generate a valid SQL query for this question. Please try rephrasing.",
                "sql": None, "rows": None, "error": "No SQL extracted", "guardrailed": False
            }

        # Step 2: Execute SQL
        rows, sql_error = execute_sql(sql)
        if sql_error:
            # Send error back to LLM for self-correction via Groq
            correction_prompt = f"""
The following SQL query failed with this error:
SQL: {sql}
Error: {sql_error}

Please fix the SQL and return only the corrected query in <SQL> tags.
Remember: all column names are stored as TEXT, use double-quotes for identifiers.
"""
            correction_completion = client.chat.completions.create(
                messages=[{"role": "user", "content": correction_prompt}],
                model=MODEL_NAME,
            )
            sql = extract_sql(correction_completion.choices[0].message.content) or sql
            rows, sql_error = execute_sql(sql)
            if sql_error:
                return {
                    "answer": f"Query failed: {sql_error}",
                    "sql": sql, "rows": None, "error": sql_error, "guardrailed": False
                }

        # Step 3: Narrate results via Groq
        results_str = format_results_for_llm(rows)
        narration_prompt = f"""
The user asked: "{question}"

The SQL query returned these results:
{results_str}

Write a clear, accurate 2-4 sentence answer to the user's question based solely on this data.
- Be specific with numbers, amounts, and document IDs from the results.
- If the result is empty, explain what that likely means in business terms.
- Do not mention SQL, tables, or technical terms. Speak like a business analyst.
- Do not invent data not present in the results.
"""
        narration_completion = client.chat.completions.create(
            messages=[{"role": "user", "content": narration_prompt}],
            model=MODEL_NAME,
        )
        answer = narration_completion.choices[0].message.content.strip()

        # Clean up any DeepSeek <think> tags from the final answer so they don't show in UI
        answer = re.sub(r'<think>.*?</think>', '', answer, flags=re.DOTALL).strip()

        return {
            "answer": answer,
            "sql": sql,
            "rows": rows,
            "error": None,
            "guardrailed": False
        }

    except Exception as e:
        return {
            "answer": f"An error occurred: {str(e)}",
            "sql": None, "rows": None, "error": str(e), "guardrailed": False
        }