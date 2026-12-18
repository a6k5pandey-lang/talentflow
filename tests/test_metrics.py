"""End-to-end: generate, ingest, build the warehouse and metric views (SQLite), then check the maths."""
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd):
    subprocess.run([sys.executable, *args], cwd=cwd, check=True, capture_output=True)


def test_metric_views(tmp_path):
    run(str(ROOT / "generate_data.py"), "--candidates", "3000", "--out", "data/raw", cwd=tmp_path)
    run(str(ROOT / "ingestion" / "ingest.py"), cwd=tmp_path)
    run(str(ROOT / "etl" / "build_warehouse.py"), "--db", "sqlite", cwd=tmp_path)
    run(str(ROOT / "etl" / "build_metrics.py"), "--db", "sqlite", cwd=tmp_path)

    db = sqlite3.connect(tmp_path / "warehouse.db")
    q = lambda sql: db.execute(sql).fetchone()[0]

    # Numerators and denominators add up to the base view, so re-grouping is safe.
    assert q("SELECT SUM(eligible_hires) FROM vw_metric_attrition_90d") == \
           q("SELECT COUNT(*) FROM vw_employee_outcomes WHERE is_mature_90d = 1")
    assert q("SELECT SUM(eligible_hires) FROM vw_metric_retention_12m") == \
           q("SELECT COUNT(*) FROM vw_employee_outcomes WHERE is_mature_12m = 1")

    # Rates are percentages and stay within 0-100.
    for view, col in [("vw_metric_attrition_90d", "attrition_90d_pct"),
                      ("vw_metric_retention_12m", "retention_12m_pct"),
                      ("vw_metric_offer_acceptance", "offer_acceptance_pct")]:
        assert q(f"SELECT MIN({col}) FROM {view}") >= 0 and q(f"SELECT MAX({col}) FROM {view}") <= 100

    # Quality of hire is on a 0-100 scale.
    assert 0 <= q("SELECT MIN(quality_of_hire) FROM vw_employee_outcomes") <= 100
    assert q("SELECT MAX(quality_of_hire) FROM vw_employee_outcomes") <= 100

    # The planted pattern shows up: agency hires leave early more often than referrals.
    rate = lambda src: q(f"SELECT 100.0 * SUM(left_within_90d) / SUM(eligible_hires) "
                         f"FROM vw_metric_attrition_90d WHERE source_name = '{src}'")
    assert rate("Agency") > rate("Referral")

    # Interview scores predict performance: top band rates higher than bottom band.
    ratings = [r[0] for r in db.execute("SELECT avg_rating FROM vw_metric_interview_vs_performance ORDER BY interview_band")]
    assert ratings[-1] > ratings[0]
