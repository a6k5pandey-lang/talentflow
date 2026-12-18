"""
TalentFlow - Step 4: create the metric views in the warehouse.

Runs metrics/metric_views.sql against the database. The file uses GO between
statements, as SSMS does, so it works both here and when pasted into SSMS.

Usage
-----
  python etl/build_metrics.py --db sqlite                                   # test copy (warehouse.db)
  python etl/build_metrics.py --db sqlserver --server "MANTHAN-LAPTOP\\SQLEXPRESS"
"""

import argparse
import re
import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_warehouse import make_engine  # noqa: E402  (reuses the same connection code)

VIEWS_SQL = Path(__file__).resolve().parents[1] / "metrics" / "metric_views.sql"


def split_batches(sql):
    """Split on lines that contain only GO, and drop comment-only batches."""
    batches = re.split(r"^\s*GO\s*$", sql, flags=re.MULTILINE | re.IGNORECASE)
    cleaned = []
    for b in batches:
        code = "\n".join(l for l in b.splitlines() if not l.strip().startswith("--")).strip()
        if code:
            cleaned.append(b.strip())
    return cleaned


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", choices=["sqlite", "sqlserver"], default="sqlite")
    p.add_argument("--sqlite-path", default="warehouse.db")
    p.add_argument("--server", default="localhost\\SQLEXPRESS")
    p.add_argument("--database", default="TalentFlow")
    p.add_argument("--user")
    p.add_argument("--driver")
    args = p.parse_args()

    engine = make_engine(args)
    batches = split_batches(VIEWS_SQL.read_text())
    with engine.begin() as conn:
        for b in batches:
            conn.execute(text(b))
    print(f"Ran {len(batches)} statements.")

    views = ["vw_employee_outcomes", "vw_metric_attrition_90d", "vw_metric_retention_12m",
             "vw_metric_time_to_hire", "vw_metric_offer_acceptance", "vw_metric_quality_of_hire",
             "vw_metric_interview_vs_performance", "vw_metric_team_engagement"]
    with engine.connect() as conn:
        for v in views:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {v}")).scalar()
            if not n:
                sys.exit(f"{v} was created but returns no rows. Rebuild the warehouse first: python etl/build_warehouse.py ...")
            print(f"  {v:<38} {n:>6,} rows")

        print("\nHeadline check: agency vs referral")
        rows = conn.execute(text("""
            SELECT source_name,
                   SUM(eligible_hires) AS hires,
                   ROUND(100.0 * SUM(left_within_90d) / SUM(eligible_hires), 1) AS attrition_90d_pct
            FROM vw_metric_attrition_90d
            WHERE source_name IN ('Agency', 'Referral')
            GROUP BY source_name""")).fetchall()
        for r in rows:
            print(f"  {r[0]:<10} {r[1]:>5} hires   {r[2]}% left within 90 days")
    print("\nDone. In SSMS, expand TalentFlow > Views to see them.")


if __name__ == "__main__":
    main()
