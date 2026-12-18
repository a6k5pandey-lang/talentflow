"""
TalentFlow - Step 3: clean the lake and load a warehouse.

Reads the latest files from lake/raw/, cleans them, fixes the planted data
problems (and logs every fix), and loads a star-schema warehouse:

  Dimensions  dim_department, dim_source, dim_job, dim_employee
  Facts       fct_application, fct_performance_review, fct_engagement_response, fct_exit_survey
  Restricted  pii_candidate_contact   (names/emails/phones - analysts don't need these)
  Audit       dq_issue_log            (every problem found and what was done about it)

Analytics tables carry IDs only, no names or emails: that's the GDPR
"data minimisation" principle, and access to pii_ tables can be locked down.

Usage
-----
  # Quick test, no server needed (creates warehouse.db):
  python etl/build_warehouse.py --db sqlite

  # SQL Server on your laptop, Windows login (no password needed):
  python etl/build_warehouse.py --db sqlserver --server "localhost\\SQLEXPRESS"

  # SQL Server with a SQL login (you'll be asked for the password, it isn't stored):
  python etl/build_warehouse.py --db sqlserver --server localhost --user sa
"""

import argparse
import getpass
import json
import sys
from pathlib import Path
from urllib.parse import quote_plus

import pandas as pd
from sqlalchemy import (Boolean, Column, Date, Float, ForeignKey, Integer, MetaData, String, Table,
                        create_engine, text)

AS_OF = pd.Timestamp("2026-12-01")
CANONICAL_DEPARTMENTS = ["Engineering", "Research", "Data", "Trading", "Operations", "Finance", "HR", "Legal"]
DEPARTMENT_FIXES = {"eng": "Engineering", "ops": "Operations"}

# ------------------------------------------------------------------ schema ---
# IDs come from the source systems, so autoincrement=False: otherwise SQL Server makes
# integer keys IDENTITY columns and refuses the IDs we supply.
md = MetaData()

dim_department = Table("dim_department", md,
    Column("department_id", Integer, primary_key=True, autoincrement=False),
    Column("department_name", String(50), nullable=False, unique=True))

dim_source = Table("dim_source", md,
    Column("source_id", Integer, primary_key=True, autoincrement=False),
    Column("source_name", String(50), nullable=False, unique=True))

dim_job = Table("dim_job", md,
    Column("job_id", Integer, primary_key=True, autoincrement=False),
    Column("job_title", String(100)),
    Column("department_id", Integer, ForeignKey("dim_department.department_id")),
    Column("office", String(50)),
    Column("opened_date", Date),
    Column("job_status", String(20)))

dim_employee = Table("dim_employee", md,
    Column("employee_id", String(10), primary_key=True),
    Column("candidate_id", Integer),                    # link back to recruiting (null for legacy staff)
    Column("hire_application_id", Integer),
    Column("department_id", Integer, ForeignKey("dim_department.department_id")),
    Column("job_title", String(100)),
    Column("manager_id", String(10)),
    Column("location", String(50)),
    Column("hire_source_id", Integer, ForeignKey("dim_source.source_id")),
    Column("hire_date", Date),
    Column("termination_date", Date),
    Column("termination_type", String(20)),
    Column("is_active", Boolean),
    Column("tenure_days", Integer),
    Column("is_manager", Boolean),
    Column("hire_year", Integer),
    Column("is_mature_90d", Boolean),                   # hired >= 90 days before AS_OF: had the chance to leave within 90 days
    Column("is_mature_12m", Boolean),                   # hired >= 365 days before AS_OF: had the chance to reach 12 months
    Column("dq_hire_before_application", Boolean))      # flagged, not deleted: someone should fix the source

fct_application = Table("fct_application", md,
    Column("application_id", Integer, primary_key=True, autoincrement=False),
    Column("candidate_id", Integer, nullable=False),
    Column("job_id", Integer, ForeignKey("dim_job.job_id")),
    Column("department_id", Integer, ForeignKey("dim_department.department_id")),
    Column("source_id", Integer, ForeignKey("dim_source.source_id")),
    Column("applied_date", Date),
    Column("applied_year", Integer),
    Column("hired_year", Integer),
    Column("application_status", String(20)),
    Column("furthest_stage", String(50)),
    Column("rejected_date", Date),
    Column("hired_date", Date),
    Column("days_to_hire", Integer),
    Column("interviews_completed", Integer),
    Column("avg_interview_score", Float),
    Column("offer_made", Boolean),
    Column("offer_accepted", Boolean))

fct_performance_review = Table("fct_performance_review", md,
    Column("employee_id", String(10), primary_key=True),
    Column("review_cycle", String(10), primary_key=True),
    Column("review_date", Date),
    Column("rating", Integer),
    Column("reviewer_id", String(10)))

fct_engagement_response = Table("fct_engagement_response", md,
    Column("response_id", String(10), primary_key=True),
    Column("employee_id", String(10)),
    Column("survey_date", Date),
    Column("engagement_score", Integer),
    Column("would_recommend", Boolean))

fct_exit_survey = Table("fct_exit_survey", md,
    Column("employee_id", String(10), primary_key=True),
    Column("exit_date", Date),
    Column("comment", String(500)))

pii_candidate_contact = Table("pii_candidate_contact", md,
    Column("candidate_id", Integer, primary_key=True, autoincrement=False),
    Column("first_name", String(100)),
    Column("last_name", String(100)),
    Column("email", String(200)),
    Column("phone", String(50)))

dq_issue_log = Table("dq_issue_log", md,
    Column("issue_id", Integer, primary_key=True, autoincrement=False),
    Column("check_name", String(100)),
    Column("table_name", String(50)),
    Column("record_id", String(50)),
    Column("detail", String(300)),
    Column("action_taken", String(100)))

LOAD_ORDER = [dim_department, dim_source, dim_job, dim_employee, fct_application,
              fct_performance_review, fct_engagement_response, fct_exit_survey,
              pii_candidate_contact, dq_issue_log]


# ------------------------------------------------------------------ extract ---
def latest(lake, source, table):
    """Path of the newest ingested file for a table, plus its manifest row count."""
    parts = sorted((Path(lake) / "raw" / f"source={source}" / f"table={table}").glob("ingest_date=*"))
    if not parts:
        sys.exit(f"No ingested data for {source}.{table}. Run step 2 first: python ingestion/ingest.py")
    folder = parts[-1]
    data_file = next(p for p in folder.iterdir() if not p.name.startswith("_"))
    expected = json.loads((folder / "_manifest.json").read_text())["rows"]
    return data_file, expected


def extract(lake):
    raw = {}
    for source, tables in {"greenhouse": ["candidates", "applications", "jobs", "scorecards", "offers"],
                           "workday": ["workers", "performance_reviews", "engagement_surveys", "exit_surveys"]}.items():
        for t in tables:
            path, expected = latest(lake, source, t)
            df = pd.read_json(path) if path.suffix == ".json" else pd.read_csv(path)
            if len(df) != expected:                     # reconcile against the manifest
                sys.exit(f"{t}: read {len(df)} rows but manifest says {expected}")
            raw[t] = df
    return raw


# ---------------------------------------------------------------- transform ---
def transform(raw):
    issues = []

    def log(check, table, ids, detail, action):
        for i in ids:
            issues.append({"check_name": check, "table_name": table, "record_id": str(i),
                           "detail": detail, "action_taken": action})

    # --- candidates: flatten, trim, dedupe on email -------------------------
    c = raw["candidates"].copy()
    c["source"] = c["source"].str["public_name"]
    c["email"] = c["email_addresses"].apply(lambda e: e[0]["value"].strip().lower() if e else None)
    c["first_name"] = c["first_name"].str.strip()
    c["last_name"] = c["last_name"].str.strip()

    log("missing_email", "candidates", c.loc[c["email"].isna(), "id"],
        "candidate has no email address", "kept; email left blank")

    c = c.sort_values("id")
    dupes = c[c["email"].notna() & c.duplicated("email", keep="first")]
    keep_id = c.drop_duplicates("email", keep="first").set_index("email")["id"]
    for _, d in dupes.iterrows():
        log("duplicate_candidate", "candidates", [d["id"]],
            f"same email as candidate {keep_id[d['email']]}", "removed; kept the earliest record")
    c = c.drop(dupes.index)

    # --- dimensions -----------------------------------------------------------
    departments = pd.DataFrame({"department_id": range(1, len(CANONICAL_DEPARTMENTS) + 1),
                                "department_name": CANONICAL_DEPARTMENTS})
    dept_id = dict(zip(departments["department_name"], departments["department_id"]))

    sources = sorted(c["source"].dropna().unique())
    source_df = pd.DataFrame({"source_id": range(1, len(sources) + 1), "source_name": sources})
    source_id = dict(zip(source_df["source_name"], source_df["source_id"]))

    j = raw["jobs"]
    jobs = pd.DataFrame({"job_id": j["id"], "job_title": j["name"],
                         "department_id": j["department"].map(dept_id), "office": j["office"],
                         "opened_date": pd.to_datetime(j["opened_at"]).dt.date, "job_status": j["status"]})

    # --- applications + interview + offer outcomes ---------------------------
    a = raw["applications"].copy()
    sc = raw["scorecards"].groupby("application_id")["score"].agg(["count", "mean"])
    of = raw["offers"].set_index("application_id")["status"]
    a["applied"] = pd.to_datetime(a["applied_at"])
    a["hired"] = pd.to_datetime(a["hired_at"])
    a["source_name"] = a["source"].str["public_name"]
    apps = pd.DataFrame({
        "application_id": a["id"], "candidate_id": a["candidate_id"], "job_id": a["job_id"],
        "department_id": a["job_id"].map(j.set_index("id")["department"]).map(dept_id),
        "source_id": a["source_name"].map(source_id),
        "applied_date": a["applied"].dt.date, "application_status": a["status"],
        "applied_year": a["applied"].dt.year.astype("Int64"), "hired_year": a["hired"].dt.year.astype("Int64"),
        "furthest_stage": a["current_stage"].str["name"],
        "rejected_date": pd.to_datetime(a["rejected_at"]).dt.date, "hired_date": a["hired"].dt.date,
        "days_to_hire": (a["hired"] - a["applied"]).dt.days,
        "interviews_completed": a["id"].map(sc["count"]).fillna(0).astype(int),
        "avg_interview_score": a["id"].map(sc["mean"]).round(2),
        "offer_made": a["id"].isin(of.index),
        "offer_accepted": a["id"].map(of).eq("accepted"),
    })

    # --- employees: standardise departments, link to hire, flag bad dates ----
    w = raw["workers"].copy()
    original = w["department"].copy()
    cleaned = w["department"].str.strip()
    cleaned = cleaned.map(lambda d: DEPARTMENT_FIXES.get(d.lower(), d.title() if d.lower() != "hr" else "HR"))
    changed = original != cleaned
    for _, r in w[changed].iterrows():
        log("department_name", "workers", [r["employee_id"]],
            f"'{r['department']}' is not a standard department", f"changed to '{cleaned[_]}'")
    w["department"] = cleaned
    unknown = set(w["department"]) - set(CANONICAL_DEPARTMENTS)
    if unknown:
        sys.exit(f"Unmapped departments: {unknown}. Add them to DEPARTMENT_FIXES.")

    w["hire"] = pd.to_datetime(w["hire_date"])
    w["term"] = pd.to_datetime(w["termination_date"])
    hire_app = (a[a["status"] == "hired"].sort_values("hired")
                .drop_duplicates("candidate_id", keep="last").set_index("candidate_id"))  # rehires: latest hire
    w["hire_application_id"] = w["greenhouse_candidate_id"].map(hire_app["id"])
    w["applied"] = w["greenhouse_candidate_id"].map(hire_app["applied"])
    bad_dates = w["applied"].notna() & (w["hire"] < w["applied"])
    log("hire_before_application", "workers", w.loc[bad_dates, "employee_id"],
        "hire date is earlier than the application date", "kept and flagged; fix in Workday")

    managers = set(w["manager_id"].dropna())
    employees = pd.DataFrame({
        "employee_id": w["employee_id"],
        "candidate_id": w["greenhouse_candidate_id"].astype("Int64"),
        "hire_application_id": w["hire_application_id"].astype("Int64"),
        "department_id": w["department"].map(dept_id),
        "job_title": w["job_title"], "manager_id": w["manager_id"], "location": w["location"],
        "hire_source_id": w["hire_source"].map(source_id).astype("Int64"),
        "hire_date": w["hire"].dt.date, "termination_date": w["term"].dt.date,
        "termination_type": w["termination_type"],
        "is_active": w["term"].isna(),
        "tenure_days": (w["term"].fillna(AS_OF) - w["hire"]).dt.days,
        "is_manager": w["employee_id"].isin(managers),
        "hire_year": w["hire"].dt.year.astype("Int64"),
        "is_mature_90d": w["hire"] <= AS_OF - pd.Timedelta(days=90),
        "is_mature_12m": w["hire"] <= AS_OF - pd.Timedelta(days=365),
        "dq_hire_before_application": bad_dates,
    })

    # --- other facts -----------------------------------------------------------
    r = raw["performance_reviews"]
    reviews = r.assign(review_date=pd.to_datetime(r["review_date"]).dt.date)[
        ["employee_id", "review_cycle", "review_date", "rating", "reviewer_id"]]
    s = raw["engagement_surveys"]
    surveys = s.assign(survey_date=pd.to_datetime(s["survey_date"]).dt.date)[
        ["response_id", "employee_id", "survey_date", "engagement_score", "would_recommend"]]
    e = raw["exit_surveys"]
    exits = e.assign(exit_date=pd.to_datetime(e["exit_date"]).dt.date)[["employee_id", "exit_date", "comment"]]

    pii = pd.DataFrame({"candidate_id": c["id"], "first_name": c["first_name"], "last_name": c["last_name"],
                        "email": c["email"], "phone": c["phone"]})

    # --- referential checks: every fact must point at something real ---------
    assert apps["source_id"].notna().all(), "application with unknown source"
    assert apps["department_id"].notna().all(), "application with unknown job/department"
    assert reviews["employee_id"].isin(employees["employee_id"]).all(), "review for unknown employee"
    assert employees["candidate_id"].dropna().isin(c["id"]).all(), "employee linked to unknown candidate"

    dq = pd.DataFrame(issues)
    dq.insert(0, "issue_id", range(1, len(dq) + 1))

    return {"dim_department": departments, "dim_source": source_df, "dim_job": jobs,
            "dim_employee": employees, "fct_application": apps, "fct_performance_review": reviews,
            "fct_engagement_response": surveys, "fct_exit_survey": exits,
            "pii_candidate_contact": pii, "dq_issue_log": dq}


# --------------------------------------------------------------------- load ---
def pick_odbc_driver():
    """Use the newest Microsoft ODBC driver installed on this machine."""
    import pyodbc
    found = [d for d in pyodbc.drivers() if "ODBC Driver" in d and "SQL Server" in d]
    if not found:
        sys.exit("No SQL Server ODBC driver found. Install 'ODBC Driver 18 for SQL Server' from Microsoft.\n"
                 f"Drivers on this machine: {pyodbc.drivers()}")
    return sorted(found)[-1]


def make_engine(args):
    if args.db == "sqlite":
        return create_engine(f"sqlite:///{args.sqlite_path}")

    driver = args.driver or pick_odbc_driver()
    if args.user:
        pw = getpass.getpass(f"Password for SQL Server login '{args.user}': ")
        auth = f"UID={args.user};PWD={pw}"
    else:
        auth = "Trusted_Connection=yes"                 # your Windows login
    def url(database):
        odbc = (f"DRIVER={{{driver}}};SERVER={args.server};DATABASE={database};{auth};"
                f"TrustServerCertificate=yes")
        return f"mssql+pyodbc:///?odbc_connect={quote_plus(odbc)}"

    # Create the database if it doesn't exist yet.
    master = create_engine(url("master"), isolation_level="AUTOCOMMIT")
    with master.connect() as conn:
        conn.execute(text(f"IF DB_ID('{args.database}') IS NULL CREATE DATABASE [{args.database}]"))
    master.dispose()
    return create_engine(url(args.database), fast_executemany=True)


def load(engine, tables):
    """Rebuild every table and insert the rows in one transaction, then count what actually landed."""
    md.drop_all(engine)                                 # full rebuild each run: simple and repeatable
    md.create_all(engine)
    with engine.begin() as conn:                        # commits at the end, or rolls back on any error
        for t in LOAD_ORDER:
            df = tables[t.name]
            records = df.astype(object).where(df.notna(), None).to_dict("records")
            for i in range(0, len(records), 1000):
                conn.execute(t.insert(), records[i:i + 1000])
            print(f"  inserted {t.name:<25} {len(records):>7,} rows")

    print("Checking the database...")
    with engine.connect() as conn:
        for t in LOAD_ORDER:
            n = conn.execute(text(f"SELECT COUNT(*) FROM {t.name}")).scalar()
            expected = len(tables[t.name])
            if n != expected:
                sys.exit(f"  {t.name}: database has {n} rows but {expected} were inserted")
        print(f"  all {len(LOAD_ORDER)} tables match")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lake", default="lake")
    p.add_argument("--db", choices=["sqlite", "sqlserver"], default="sqlite")
    p.add_argument("--sqlite-path", default="warehouse.db")
    p.add_argument("--server", default="localhost\\SQLEXPRESS", help="as shown in SSMS's Connect window")
    p.add_argument("--database", default="TalentFlow")
    p.add_argument("--user", help="SQL login; leave out to use Windows authentication")
    p.add_argument("--driver", help="ODBC driver name; picked automatically if left out")
    args = p.parse_args()

    print("Extracting from the lake...")
    raw = extract(args.lake)
    print("Cleaning and modelling...")
    tables = transform(raw)
    dq = tables["dq_issue_log"]
    print("  data-quality fixes:", {k: int(v) for k, v in dq["check_name"].value_counts().items()} if len(dq) else "none")
    print(f"Loading into {args.db}...")
    load(make_engine(args), tables)
    print("\nDone. Try the queries in etl/example_queries.sql")


if __name__ == "__main__":
    main()
