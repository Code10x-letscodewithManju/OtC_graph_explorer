***
# 🔷 Order-to-Cash Graph Explorer

An interactive, graph-based exploration and conversational query system built on SAP Order-to-Cash (O2C) enterprise data. 

Users can visually explore relationships between complex business entities and ask natural language questions that are answered directly from the underlying database — **no hallucination, no static Q&A.**

---

## 📌 What This System Does
In enterprise environments, data is highly fragmented. This project takes raw SAP business data spread across 19 tables (orders, deliveries, invoices, payments, customers, products) and unifies it into a queryable, interactive graph. 

A conversational AI interface sits alongside the visual graph, accepting plain English questions and translating them into structured SQL queries executed against real data.

**The full Order-to-Cash flow modeled:**
`Customer` → `Sales Order` → `Delivery` → `Billing Document` → `Payment` → `Journal Entry`

---

## 🏗️ Architecture Overview

```text
 19 JSONL Folders (Raw SAP Export)
         │
         ▼
    ingest.py
    (Reads JSONL → Flattens nested JSON → Loads into SQLite)
    (Creates indexes on all critical join keys)
         │
         ├──────────────────────────────────────┐
         ▼                                      ▼
  database.py                          graph_builder.py
  (SQL Helper Layer)                   (NetworkX DiGraph)
  - get_full_schema()                  - 5 node types, 4 edge types
  - run_query()                        - Built from SQLite at startup
  - get_broken_flows()                 - Cached via @st.cache_resource
         │                                      │
         └──────────────┬───────────────────────┘
                        ▼
                     llm.py
               (gpt-oss-120b)
       [ NL → SQL → Execute → Narrate ]
    (Features: Two-layer guardrails, SQL self-correction)
                        │
                        ▼
                     app.py
           (Streamlit Single-Page UI)
         ┌─────────────────────────────────┐
         │  Graph Explorer  │  Chat Panel  │
         │  (pyvis / vis.js)│  (NL query)  │
         └─────────────────────────────────┘
```

---

## 💻 Tech Stack & Engineering Decisions

| Layer | Technology | Version | Why This Choice? |
|---|---|---|---|
| **UI Framework** | Streamlit | `1.42.0` | Python-native, built-in chat widgets, zero JS required, rapid cloud deployment. |
| **Graph Viz** | pyvis + vis.js | `0.3.2` | Renders interactive HTML inside Streamlit. Takes NetworkX graphs directly. Built-in physics, drag, zoom, and hover. |
| **Graph Model** | NetworkX | `3.4.2` | Python-native directed graph support, fast in-memory algorithms, pairs seamlessly with pyvis. |
| **Database** | SQLite | `stdlib` | Zero server setup, full SQL JOIN support, single file footprint. Handles this dataset size (~22k rows) with sub-millisecond query times. |
| **LLM Engine** | gpt-oss-120b | `API` | 1M token context window (easily fits the entire database schema). Exceptional SQL generation accuracy. |
| **API Client** | groq | `0.13.0` |.|

### 🧠 Architectural Tradeoff: Why SQLite over Neo4j or PostgreSQL?
* **Why not PostgreSQL?** It requires a running server and paid cloud hosting, providing no meaningful advantage over SQLite for a dataset of this size (~22,000 rows). SQLite handles all necessary joins, aggregations, and window functions instantly.
* **Why not Neo4j?** While Neo4j is the obvious choice for a graph problem, it introduces unnecessary deployment complexity (AuraDB setup, Cypher drivers) for this specific use case. More importantly, **LLMs generate dramatically more accurate SQL than they do Cypher.** Because Gemini's 1M context window allows us to inject the entire 19-table schema into a single prompt, SQL routing guarantees much higher accuracy for the Text-to-Query pipeline. We achieve the graph visualization requirements strictly through `NetworkX` without the infrastructure bloat.

---

## 🕸️ Graph Data Model

### Node Types
| Node Type | Source Table | Color | Key Field |
|---|---|---|---|
| **Customer** | `business_partners` | Coral (`#D85A30`) | `businessPartner` |
| **SalesOrder** | `sales_order_headers` | Purple (`#7F77DD`) | `salesOrder` |
| **Delivery** | `outbound_delivery_headers` | Teal (`#1D9E75`) | `deliveryDocument` |
| **BillingDoc** | `billing_document_headers` | Amber (`#EF9F27`) | `billingDocument` |
| **Payment** | `payments_accounts_receivable` | Green (`#639922`) | `accountingDocument` |

### Edge Types (Relationships)
| Edge Label | Direction | SQL Join Logic |
|---|---|---|
| **PLACED** | Customer → SalesOrder | `soldToParty = businessPartner` |
| **SHIPS_VIA** | SalesOrder → Delivery | `delivery_items.referenceSDDocument = salesOrder` |
| **BILLED_AS** | Delivery → BillingDoc | `billing_items.referenceSdDocument = deliveryDocument` |
| **PAID_BY** | BillingDoc → Payment | `accountingDocument = accountingDocument` |

### ⚠️ The Non-Obvious SAP Join (Critical)
In standard SAP data, the `outbound_delivery_headers` table has no `salesOrder` field. The link is only discoverable through the items table:
* `outbound_delivery_items.referenceSDDocument = sales_order_headers.salesOrder`

Similarly, the correct billing join chain is:
* `billing_document_items.referenceSdDocument = outbound_delivery_headers.deliveryDocument`

*Note: Both of these non-obvious joins are explicitly documented in the LLM System Prompt to ensure the model generates flawless SQL on the first attempt.*

---

## 🤖 LLM Prompting Strategy: The Two-Pass Pipeline

The core architectural decision of the intelligence layer is that **the LLM never generates answers directly.** It only generates queries, and then narrates verified results. This eliminates hallucination.

**Pass 1: SQL Generation & Self-Correction**
1. The System Prompt is injected with the full 19-table schema, column names, row counts, and explicit join rules.
2. The user asks a question. The LLM outputs purely `<SQL>...</SQL>`.
3. *Self-Healing:* If the SQL fails against SQLite, the exception error is fed back to the LLM automatically to correct its own syntax before proceeding.

**Pass 2: Data Synthesis**
1. The verified SQL is executed against `data.db`.
2. The raw rows are passed back to the LLM. 
3. The LLM acts as a "Business Analyst," converting the raw data into a clean, 2-4 sentence narrative response without inventing external facts.

---

## 🛡️ Guardrails (Two-Layer Security)

**Layer 1: The Keyword Router (Zero API Cost)**
Before hitting the LLM, the input is checked against an allowed `DOMAIN_KEYWORDS` list. If the user asks for a joke or general knowledge, it is instantly rejected locally.
```python
DOMAIN_KEYWORDS = ["order", "delivery", "billing", "invoice", "payment", "customer", "product", "sales", "shipment"]
```

**Layer 2: Semantic System Instructions**
If an edge-case prompt bypasses Layer 1, the LLM system prompt is explicitly instructed: *"If the question is NOT about O2C data, respond with exactly: 'This system is designed to answer questions about the order-to-cash dataset only.'"*

### Guardrail Test Results
| User Prompt | System Response | Mechanism |
|---|---|---|
| *"Write me a poem about sales"* | 🛑 Rejected | Layer 2: LLM Guardrail |
| *"What is the capital of France?"* | 🛑 Rejected | Layer 1: Instant reject |
| *"What is 2 + 2?"* | 🛑 Rejected | Layer 1: Instant reject |
| *"Which orders were delivered this month?"* | ✅ Answered | Passed to SQL Engine |

---

## 🔍 Example Queries Supported

* **"Which products are associated with the highest number of billing documents?"**
  * *Backend:* Groups `billing_document_items` by material, counts distinct billing docs, orders by count DESC.
* **"Trace the full flow of billing document 90504248."**
  * *Backend:* Joins SO → delivery_items → billing_items → billing_headers → payments, returning the complete graph chain.
* **"Identify sales orders with broken or incomplete flows."**
  * *Backend:* Uses a `LEFT JOIN` chain and `CASE` statement classifying: Delivered not billed / Not delivered / Billed not paid.
* **"Are there any cancelled billing documents?"**
  * *Backend:* Queries `WHERE billingDocumentIsCancelled = 'True'`, navigating SAP's boolean representations to find anomalies.

---

## ⚙️ Setup & Local Installation

**Prerequisites:** Python 3.10+ and a free Gemini API key from [ai.google.dev](https://ai.google.dev).

```bash
# 1. Clone the repository
git clone https://github.com/your-username/otc-graph-explorer.git
cd otc-graph-explorer

# 2. Create and activate virtual environment
python -m venv venv
source venv/bin/activate  # On Windows use: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env


# 6. Launch the App
streamlit run app.py
```

---

## 🚀 Streamlit Cloud Deployment

1. Push this repository to GitHub. *(Ensure the `data/` folder is included. ).*
2. Go to [share.streamlit.io](https://share.streamlit.io).
3. Click **New app** → Select your GitHub repo → Set main file to `app.py`.
4. Under **Advanced settings** → **Secrets**, add your API key:
   `MODEL_NAME = "openai/gpt-oss-120b"`
5. Click **Deploy**.


---

## 🤖 AI Tools Used & Transcripts

This project was built utilizing an AI-assisted development workflow, showcasing prompt quality, debugging workflows, and rapid iteration patterns. 

* **Claude 3.5 Sonnet / groq:** Utilized for architecture design, graph modeling decisions, system prompt engineering, and guardrail strategy planning. 
* **Cursor (IDE):** Utilized for rapid codebase generation, interactive debugging, and iterative refinement of the Streamlit UI and Python scripts.




