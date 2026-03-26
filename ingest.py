"""
ingest.py
---------
Loads all 19 JSONL folders from data/ into SQLite (data.db).
Each folder becomes one table. Handles nested JSON, nulls, and type casting.
Run once before starting the app: python ingest.py
"""

import json
import sqlite3
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = BASE_DIR / "data.db"

# Key indexes to create for fast joins
INDEXES = {
    "sales_order_headers":                    ["salesOrder", "soldToParty"],
    "sales_order_items":                      ["salesOrder", "salesOrderItem"],
    "sales_order_schedule_lines":             ["salesOrder", "salesOrderItem"],
    "outbound_delivery_headers":              ["deliveryDocument"],
    "outbound_delivery_items":                ["deliveryDocument", "referenceSDDocument"],
    "billing_document_headers":               ["billingDocument", "accountingDocument", "soldToParty"],
    "billing_document_items":                 ["billingDocument", "deliveryDocument"],
    "billing_document_cancellations":         ["billingDocument"],
    "payments_accounts_receivable":           ["accountingDocument", "customer"],
    "journal_entry_items_accounts_receivable":["accountingDocument"],
    "business_partners":                      ["businessPartner"],
    "business_partner_addresses":             ["businessPartner"],
    "customer_company_assignments":           ["customer", "companyCode"],
    "customer_sales_area_assignments":        ["customer"],
    "products":                               ["product"],
    "product_descriptions":                   ["product"],
    "product_plants":                         ["product", "plant"],
    "product_storage_locations":              ["product", "storageLocation"],
    "plants":                                 ["plant"],
}


def flatten(obj, prefix=""):
    """Flatten one level of nested dicts/objects into dot-notation columns."""
    out = {}
    for k, v in obj.items():
        col = f"{prefix}{k}" if not prefix else f"{prefix}_{k}"
        if isinstance(v, dict):
            for k2, v2 in v.items():
                out[f"{col}_{k2}"] = str(v2) if v2 is not None else None
        else:
            out[col] = str(v) if v is not None else None
    return out


def safe_col(name):
    """Make column names SQLite-safe."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", name)


def load_folder(conn, folder_path: Path, table_name: str):
    """Load all JSONL files in a folder into one SQLite table."""
    rows = []
    for jsonl_file in folder_path.glob("*.jsonl"):
        with open(jsonl_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    rows.append(flatten(obj))
                except json.JSONDecodeError:
                    continue

    if not rows:
        print(f"  [SKIP] {table_name} — no data found")
        return 0

    # Collect all columns across all rows
    all_cols = set()
    for row in rows:
        all_cols.update(row.keys())
    all_cols = sorted([safe_col(c) for c in all_cols])

    # Create table
    col_defs = ", ".join(f'"{c}" TEXT' for c in all_cols)
    conn.execute(f'DROP TABLE IF EXISTS "{table_name}"')
    conn.execute(f'CREATE TABLE "{table_name}" ({col_defs})')

    # Insert rows
    placeholders = ", ".join("?" for _ in all_cols)
    col_list = ", ".join(f'"{c}"' for c in all_cols)
    insert_sql = f'INSERT INTO "{table_name}" ({col_list}) VALUES ({placeholders})'

    for row in rows:
        safe_row = {safe_col(k): v for k, v in row.items()}
        values = [safe_row.get(c) for c in all_cols]
        conn.execute(insert_sql, values)

    return len(rows)


def create_indexes(conn, table_name, columns):
    """Create indexes on key join columns."""
    existing = [c[1] for c in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()]
    for col in columns:
        safe = safe_col(col)
        if safe in existing:
            idx_name = f"idx_{table_name}_{safe}"
            conn.execute(f'CREATE INDEX IF NOT EXISTS "{idx_name}" ON "{table_name}" ("{safe}")')


def main():
    if not DATA_DIR.exists():
        print(f"ERROR: '{DATA_DIR}' directory not found.")
        print(f"Place your 19 JSONL folders inside '{DATA_DIR}'.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    total_tables = 0
    total_rows = 0

    folders = sorted([f for f in DATA_DIR.iterdir() if f.is_dir()])
    print(f"\nFound {len(folders)} folders. Loading into {DB_PATH}...\n")

    for folder in folders:
        table_name = folder.name
        print(f"  Loading: {table_name} ...", end=" ", flush=True)
        count = load_folder(conn, folder, table_name)
        print(f"{count} rows")

        index_cols = INDEXES.get(table_name, [])
        if index_cols:
            create_indexes(conn, table_name, index_cols)

        if count > 0:
            total_tables += 1
            total_rows += count

    conn.commit()
    conn.close()

    print(f"\nDone. {total_tables} tables, {total_rows} total rows -> {DB_PATH}")
    print("\nVerifying critical joins...")
    _verify_joins()


def _verify_joins():
    """Quick sanity check on the 3 critical joins."""
    conn = sqlite3.connect(DB_PATH)
    checks = [
        ("SO -> Delivery via items",
         """SELECT COUNT(*) FROM outbound_delivery_items odi
            JOIN sales_order_headers soh
              ON odi.referenceSDDocument = soh.salesOrder"""),
        ("Delivery -> Billing via billing items",
         """SELECT COUNT(*) FROM billing_document_items bdi
            JOIN sales_order_headers soh
              ON bdi.referenceSdDocument = soh.salesOrder"""),
        ("Billing -> Payment via accountingDocument",
         """SELECT COUNT(*) FROM billing_document_headers bdh
            JOIN payments_accounts_receivable par
              ON bdh.accountingDocument = par.accountingDocument"""),
    ]
    for label, sql in checks:
        try:
            count = conn.execute(sql).fetchone()[0]
            status = "OK" if count > 0 else "WARNING: 0 matches"
            print(f"  {label}: {count} matches - {status}")
        except Exception as e:
            print(f"  {label}: ERROR - {e}")
    conn.close()


if __name__ == "__main__":
    main()
