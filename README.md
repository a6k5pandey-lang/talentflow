# TalentFlow — Week 1, Step 1: synthetic data

All data is fake. `generate_data.py` creates a recruiting export shaped like Greenhouse (JSON) and an HR export shaped like Workday (CSV).

## Run it

```bash
pip install pandas numpy faker
python generate_data.py                  # ~20k candidates -> ~5k employees, ~3 seconds
python generate_data.py --clean          # same, without data-quality problems
python generate_data.py --candidates 5000 --seed 7
```

## What you get

```
data/raw/
  greenhouse/   candidates.json  applications.json  jobs.json  scorecards.json  offers.json
  workday/      workers.csv  performance_reviews.csv  engagement_surveys.csv  exit_surveys.csv
  exit_survey_true_themes.csv    # answer key for testing the LLM theme feature later
```

**The join key:** `workers.greenhouse_candidate_id` → `candidates.id`. Legacy managers have no candidate ID because they were hired before Greenhouse.

## Built-in patterns (what your analysis should find)

| Pattern | Where it shows |
|---|---|
| Referrals perform better and stay longer | `performance_reviews`, `workers.termination_date` |
| Agency hires leave much more often in the first 90 days | `workers` |
| Higher interview scores → higher performance ratings | `scorecards` → `performance_reviews` |
| Research and Engineering take longest to hire | `applications.applied_at` → `hired_at` |
| Some managers' teams are less engaged and leave more | `engagement_surveys`, `workers.manager_id` |

## Built-in data-quality problems (what your checks should catch)

- ~1% duplicate candidates: same email, new ID, untrimmed whitespace in names
- ~0.5% candidates with no email
- ~1% inconsistent department names in Workday (`Eng`, `engineering`, `Ops`, `research `)
- ~0.3% hire dates that fall before the application date

## Next step

Write a Lambda that reads these files and lands them in S3 under `raw/<source>/<table>/ingest_date=YYYY-MM-DD/`.

---

# Step 2: ingestion into the data lake

```powershell
python ingestion/ingest.py          # loads data/raw/ into a local lake/ folder
python -m pytest tests -v           # 8 tests, including a fake-S3 Lambda test
```

Each export is checked (parses, not empty, expected columns present), copied unchanged to
`lake/raw/source=<system>/table=<table>/ingest_date=<date>/`, and gets a `_manifest.json` with its
row count and SHA-256 checksum. Files that fail go to `lake/quarantine/` with the reason.

To run the same code on AWS, follow `docs/step2_aws_deploy.md`.

---

# Step 3: warehouse in SQL Server

```powershell
python generate_data.py                      # regenerate (the generator was updated in step 3)
python ingestion/ingest.py                   # refresh the lake
python etl/build_warehouse.py --db sqlite    # quick test, creates warehouse.db
python etl/build_warehouse.py --db sqlserver --server "localhost\SQLEXPRESS"
```

Use the **server name shown in SSMS's Connect window** for `--server`. With no `--user`, it signs in with
your Windows account; add `--user sa` to use a SQL login (it asks for the password and doesn't store it).
It creates a `TalentFlow` database if there isn't one.

Tables: `dim_department`, `dim_source`, `dim_job`, `dim_employee`, `fct_application`,
`fct_performance_review`, `fct_engagement_response`, `fct_exit_survey`, plus `pii_candidate_contact`
(names and emails, kept apart from analytics) and `dq_issue_log` (every fix the cleaning made).

Starter queries for SSMS: `etl/example_queries.sql`.

---

# Step 4: metrics layer

```powershell
python etl/build_warehouse.py --db sqlserver --server "MANTHAN-LAPTOP\SQLEXPRESS"   # rebuild: step 4 adds columns
python etl/build_metrics.py  --db sqlserver --server "MANTHAN-LAPTOP\SQLEXPRESS"    # creates the views
```

Eight SQL views in `metrics/metric_views.sql` define each HR metric once. Definitions and formulas are in
`docs/metric_glossary.md`. Dashboards read only from these views.
