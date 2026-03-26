"""
startup.py
----------
Run this before app.py on Streamlit Cloud if data.db doesn't exist.
Streamlit Cloud does not persist files between deployments, so we
re-ingest from the raw JSONL files on every cold start.

Add to .streamlit/config.toml or call from app.py if db_exists() is False.
"""

import subprocess
import sys
from pathlib import Path

if not Path("data.db").exists():
    print("data.db not found — running ingest.py...")
    result = subprocess.run([sys.executable, "ingest.py"], capture_output=True, text=True)
    print(result.stdout)
    if result.returncode != 0:
        print("Ingest failed:", result.stderr)
    else:
        print("Ingest complete.")
else:
    print("data.db already exists — skipping ingest.")
