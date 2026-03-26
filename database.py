"""
database.py
-----------
SQLite query helpers used by both the graph builder and LLM layer.
"""

import sqlite3
from typing import Any
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def run_query(sql: str, params: tuple = ()) -> list[dict]:
    """Execute a SQL query and return list of dicts."""
    try:
        conn = get_conn()
        cur = conn.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        return rows
    except Exception as e:
        return [{"error": str(e)}]


def get_table_names() -> list[str]:
    conn = get_conn()
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    conn.close()
    return [r[0] for r in rows]


def get_table_columns(table: str) -> list[str]:
    conn = get_conn()
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    conn.close()
    return [r[1] for r in rows]


def get_full_schema() -> str:
    """Return full schema as a string for injection into LLM system prompt."""
    tables = get_table_names()
    lines = ["SQLite database schema (all tables and columns):\n"]
    for table in tables:
        cols = get_table_columns(table)
        lines.append(f"TABLE: {table}")
        lines.append(f"  COLUMNS: {', '.join(cols)}")
        # Show sample row count
        try:
            conn = get_conn()
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            conn.close()
            lines.append(f"  ROWS: {count}")
        except:
            pass
        lines.append("")
    return "\n".join(lines)


def get_order_full_trace(sales_order: str) -> list[dict]:
    """Trace full O2C flow for a given sales order."""
    sql = """
    SELECT
        soh.salesOrder,
        soh.soldToParty,
        soh.totalNetAmount,
        soh.overallDeliveryStatus,
        odi.deliveryDocument,
        bdh.billingDocument,
        bdh.accountingDocument,
        par.amountInTransactionCurrency AS paymentAmount,
        par.clearingDate
    FROM sales_order_headers soh
    LEFT JOIN outbound_delivery_items odi
        ON odi.referenceSDDocument = soh.salesOrder
    LEFT JOIN billing_document_items bdi
        ON bdi.referenceSdDocument = soh.salesOrder
    LEFT JOIN billing_document_headers bdh
        ON bdh.billingDocument = bdi.billingDocument
    LEFT JOIN payments_accounts_receivable par
        ON par.accountingDocument = bdh.accountingDocument
    WHERE soh.salesOrder = ?
    GROUP BY soh.salesOrder, odi.deliveryDocument, bdh.billingDocument
    """
    return run_query(sql, (sales_order,))


def get_broken_flows() -> list[dict]:
    """Find sales orders that are incomplete — delivered but not billed, etc."""
    sql = """
    SELECT
        soh.salesOrder,
        soh.soldToParty,
        soh.totalNetAmount,
        soh.overallDeliveryStatus,
        soh.overallOrdReltdBillgStatus,
        CASE
            WHEN bdh.billingDocument IS NULL AND odi.deliveryDocument IS NOT NULL
                THEN 'Delivered but not billed'
            WHEN odi.deliveryDocument IS NULL
                THEN 'Not yet delivered'
            WHEN par.accountingDocument IS NULL
                THEN 'Billed but not paid'
            ELSE 'Complete'
        END AS flowStatus
    FROM sales_order_headers soh
    LEFT JOIN outbound_delivery_items odi
        ON odi.referenceSDDocument = soh.salesOrder
    LEFT JOIN billing_document_items bdi
        ON bdi.deliveryDocument = odi.deliveryDocument
    LEFT JOIN billing_document_headers bdh
        ON bdh.billingDocument = bdi.billingDocument
    LEFT JOIN payments_accounts_receivable par
        ON par.accountingDocument = bdh.accountingDocument
    WHERE flowStatus != 'Complete'
    GROUP BY soh.salesOrder
    LIMIT 50
    """
    return run_query(sql)


def db_exists() -> bool:
    return Path(DB_PATH).exists()
