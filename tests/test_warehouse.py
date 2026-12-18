"""End-to-end: generate a small dataset, ingest it, build the warehouse in SQLite, check it."""
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd):
    subprocess.run([sys.executable, *args], cwd=cwd, check=True, capture_output=True)


def test_pipeline_end_to_end(tmp_path):
    run(str(ROOT / "generate_data.py"), "--candidates", "1500", "--out", "data/raw", cwd=tmp_path)
    run(str(ROOT / "ingestion" / "ingest.py"), cwd=tmp_path)
    run(str(ROOT / "etl" / "build_warehouse.py"), "--db", "sqlite", cwd=tmp_path)

    db = sqlite3.connect(tmp_path / "warehouse.db")
    q = lambda sql: db.execute(sql).fetchone()[0]

    assert q("SELECT COUNT(*) FROM dim_department") == 8                       # messy names standardised
    assert q("SELECT COUNT(*) FROM pii_candidate_contact WHERE email IS NOT NULL") == \
           q("SELECT COUNT(DISTINCT email) FROM pii_candidate_contact")         # no duplicate people
    assert q("SELECT COUNT(*) FROM dim_employee") > 0
    assert q("SELECT COUNT(*) FROM dim_employee e LEFT JOIN dim_department d "
             "ON d.department_id = e.department_id WHERE d.department_id IS NULL") == 0
    assert q("SELECT COUNT(*) FROM dq_issue_log WHERE check_name = 'duplicate_candidate'") > 0
    cols = [r[1] for r in db.execute("PRAGMA table_info(dim_employee)")]
    assert not {"first_name", "last_name", "email"} & set(cols)                # no PII in analytics tables
