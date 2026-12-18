"""
TalentFlow - synthetic HR data generator.

Creates fake recruiting data shaped like a Greenhouse API export (JSON) and fake
HR data shaped like a Workday report export (CSV). Everything is synthetic.

Patterns are deliberately built in, so the analysis has something real to find:
  * Each candidate has a hidden "quality" score. Interview scores, hiring odds,
    performance ratings and engagement all depend on it (with noise).
  * Referrals are stronger on average and stay longer.
  * Agency hires are slightly weaker and much more likely to leave in the first 90 days.
  * Time-to-hire is longest in Research and Engineering.
  * Low performers and low-engagement teams leave more often.

Small, realistic data-quality problems are also built in (flag with --clean to
turn them off), so the data-quality checks you write later have something to catch:
  * duplicate candidates (same email, new ID), missing emails, untrimmed whitespace
  * inconsistent department names in Workday ("Eng", "engineering")
  * a few hire dates that fall before the application date

Usage:
    python generate_data.py                       # default: ~20k candidates, ~5k hires
    python generate_data.py --candidates 5000     # smaller run
    python generate_data.py --seed 7 --out data/raw
"""

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

AS_OF = date(2026, 12, 1)          # "today" in the fake world
START = date(2021, 1, 1)           # first requisition date

DEPARTMENTS = {
    # name: (share of jobs, base days to hire, titles)
    "Engineering": (0.30, 48, ["Software Engineer", "Senior Software Engineer", "Platform Engineer", "SRE"]),
    "Research":    (0.18, 62, ["Quant Researcher", "Senior Quant Researcher", "Research Analyst"]),
    "Data":        (0.12, 42, ["Data Engineer", "Data Analyst", "Analytics Engineer"]),
    "Trading":     (0.10, 40, ["Execution Trader", "Trading Assistant", "Portfolio Analyst"]),
    "Operations":  (0.12, 30, ["Operations Analyst", "Middle Office Analyst", "Reconciliations Specialist"]),
    "Finance":     (0.07, 32, ["Financial Accountant", "FP&A Analyst", "Treasury Analyst"]),
    "HR":          (0.06, 28, ["HR Business Partner", "Talent Acquisition Partner", "HR Coordinator"]),
    "Legal":       (0.05, 38, ["Legal Counsel", "Compliance Analyst", "Paralegal"]),
}
DEPT_ALIASES = {"Engineering": ["Eng", "engineering"], "Operations": ["Ops"], "Research": ["research "]}

SOURCES = {
    # name: (share of candidates, quality shift, early-leave multiplier, ongoing-leave multiplier, offer acceptance)
    "LinkedIn":     (0.30,  0.00, 1.0, 1.00, 0.84),
    "Careers Site": (0.25,  0.00, 1.0, 1.00, 0.86),
    "Referral":     (0.12,  0.35, 0.5, 0.60, 0.93),
    "Agency":       (0.15, -0.10, 2.8, 1.25, 0.80),
    "University":   (0.13,  0.10, 0.8, 0.95, 0.88),
    "Other":        (0.05, -0.05, 1.2, 1.10, 0.82),
}

INTERVIEW_TYPES = ["Phone Screen", "Technical", "Case Study", "Final"]

EXIT_THEMES = {
    "compensation": [
        "I received an offer with significantly higher pay elsewhere.",
        "Compensation was below what the market is paying for my role.",
        "The bonus structure felt unclear and lower than expected.",
    ],
    "growth": [
        "I didn't see a clear path to promotion in my team.",
        "I wanted more ownership and wasn't getting it here.",
        "Limited opportunities to learn new skills in my current role.",
    ],
    "manager": [
        "My relationship with my manager made day-to-day work difficult.",
        "I rarely got feedback and felt unsupported by my line manager.",
        "Management priorities changed constantly with little explanation.",
    ],
    "workload": [
        "The workload was consistently too high to sustain.",
        "Long hours became the norm and it affected my wellbeing.",
        "Too many urgent requests and not enough people on the team.",
    ],
    "relocation": [
        "I'm relocating to another country for personal reasons.",
        "Moving closer to family, outside commuting distance.",
    ],
    "career_change": [
        "Leaving to pursue further study.",
        "I've decided to move into a different industry.",
    ],
}


def rand_date(rng, start, end):
    return start + timedelta(days=int(rng.integers(0, max(1, (end - start).days))))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--candidates", type=int, default=20_000)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", default="data/raw")
    p.add_argument("--clean", action="store_true", help="don't inject data-quality problems")
    args = p.parse_args()

    rng = np.random.default_rng(args.seed)
    random.seed(args.seed)
    fake = Faker("en_GB")
    Faker.seed(args.seed)
    dirty = not args.clean

    out = Path(args.out)
    (out / "greenhouse").mkdir(parents=True, exist_ok=True)
    (out / "workday").mkdir(parents=True, exist_ok=True)

    dept_names = list(DEPARTMENTS)
    dept_p = np.array([DEPARTMENTS[d][0] for d in dept_names])
    src_names = list(SOURCES)
    src_p = np.array([SOURCES[s][0] for s in src_names])

    # ---------- Jobs (requisitions) ----------
    n_jobs = max(50, args.candidates // 30)
    jobs = []
    for j in range(n_jobs):
        dept = rng.choice(dept_names, p=dept_p)
        opened = rand_date(rng, START, AS_OF - timedelta(days=60))
        jobs.append({
            "id": 100000 + j,
            "name": random.choice(DEPARTMENTS[dept][2]),
            "department": dept,
            "office": "London" if rng.random() < 0.75 else rng.choice(["New York", "Singapore", "Paris"]),
            "opened_at": opened.isoformat(),
            "status": "closed" if opened < AS_OF - timedelta(days=150) else "open",
        })
    jobs_df = pd.DataFrame(jobs)

    # ---------- Legacy managers (in Workday only, hired before Greenhouse) ----------
    workers = []
    managers_by_dept = {}
    team_effect = {}                       # manager -> engagement effect (some teams are happier)
    emp_counter = 1
    for dept in dept_names:
        n_mgr = max(2, int(round(DEPARTMENTS[dept][0] * 40)))
        managers_by_dept[dept] = []
        for _ in range(n_mgr):
            eid = f"E{emp_counter:05d}"
            emp_counter += 1
            first, last = fake.first_name(), fake.last_name()
            workers.append({
                "employee_id": eid, "greenhouse_candidate_id": None,
                "first_name": first, "last_name": last,
                "work_email": f"{first}.{last}{emp_counter}@talentflow.example".lower(),
                "department": dept, "job_title": f"Head of {dept}" if not managers_by_dept[dept] else f"{dept} Lead",
                "manager_id": None, "location": "London",
                "hire_date": rand_date(rng, date(2014, 1, 1), date(2020, 12, 31)).isoformat(),
                "termination_date": None, "termination_type": None, "hire_source": None,
                "_quality": rng.normal(0.5, 0.5),
            })
            managers_by_dept[dept].append(eid)
            team_effect[eid] = rng.normal(0, 0.8)

    # ---------- Candidates, applications, scorecards, offers ----------
    candidates, applications, scorecards, offers, hires = [], [], [], [], []
    app_id, sc_id = 500000, 900000
    jobs_by_dept = jobs_df.groupby("department")["id"].apply(list).to_dict()
    job_lookup = jobs_df.set_index("id").to_dict("index")

    for c in range(args.candidates):
        cid = 300000 + c
        source = rng.choice(src_names, p=src_p)
        quality = rng.normal(SOURCES[source][1], 1.0)
        first, last = fake.first_name(), fake.last_name()
        email = f"{first}.{last}{rng.integers(1, 999)}@{fake.free_email_domain()}".lower()
        candidates.append({
            "id": cid, "first_name": first, "last_name": last,
            "email_addresses": [{"value": email, "type": "personal"}],
            "phone": fake.phone_number(),
            "source": {"public_name": source},
            "created_at": None,  # filled from first application
        })

        n_apps = 1 if rng.random() < 0.88 else 2
        first_applied = None
        for _ in range(n_apps):
            dept = rng.choice(dept_names, p=dept_p)
            job_id = int(rng.choice(jobs_by_dept[dept]))
            job = job_lookup[job_id]
            opened = date.fromisoformat(job["opened_at"])
            applied = opened + timedelta(days=int(rng.integers(0, 45)))
            if applied >= AS_OF:
                continue
            first_applied = min(first_applied or applied, applied)

            # Funnel: each stage passed with odds that depend on quality
            status, stage, rejected_at, hired_at = "active", "Application Review", None, None
            cursor = applied
            base_days = DEPARTMENTS[dept][1] * (0.85 if source == "Agency" else 1.0)
            stage_gap = max(3, base_days / 5)

            pass_screen = rng.random() < 1 / (1 + np.exp(-(0.9 + 0.9 * quality)))
            if not pass_screen:
                status, rejected_at = "rejected", cursor + timedelta(days=int(rng.integers(2, 10)))
            else:
                passed_all = True
                for itype in INTERVIEW_TYPES:
                    cursor += timedelta(days=max(1, int(rng.normal(stage_gap, stage_gap / 3))))
                    if cursor >= AS_OF:
                        stage, passed_all = itype, False
                        break
                    score = int(np.clip(np.round(2.5 + 0.55 * quality + rng.normal(0, 0.6)), 1, 4))
                    scorecards.append({
                        "id": sc_id, "application_id": app_id, "interview": itype,
                        "submitted_at": cursor.isoformat(),
                        "overall_recommendation": {1: "definitely_not", 2: "no", 3: "yes", 4: "strong_yes"}[score],
                        "score": score,
                    })
                    sc_id += 1
                    stage = itype
                    if score <= 2 and rng.random() < 0.6:
                        status, rejected_at, passed_all = "rejected", cursor + timedelta(days=2), False
                        break
                if passed_all:
                    offered = cursor + timedelta(days=int(rng.integers(2, 8)))
                    accepted = rng.random() < SOURCES[source][4]
                    offers.append({
                        "id": app_id + 7_000_000, "application_id": app_id,
                        "created_at": offered.isoformat(),
                        "status": "accepted" if accepted else "rejected",
                        "resolved_at": (offered + timedelta(days=int(rng.integers(1, 10)))).isoformat(),
                    })
                    stage = "Offer"
                    if accepted:
                        status, hired_at = "hired", offered + timedelta(days=int(rng.integers(1, 10)))
                        start = hired_at + timedelta(days=int(rng.integers(14, 75)))
                        if start < AS_OF:
                            hires.append((cid, first, last, dept, job["name"], job["office"], start, source, quality, applied))
                    else:
                        status, rejected_at = "rejected", offered + timedelta(days=5)

            applications.append({
                "id": app_id, "candidate_id": cid, "job_id": job_id,
                "applied_at": applied.isoformat(), "status": status,
                "current_stage": {"name": stage},
                "rejected_at": rejected_at.isoformat() if rejected_at else None,
                "hired_at": hired_at.isoformat() if hired_at else None,
                "source": {"public_name": source},
            })
            app_id += 1
            if status == "hired":
                break                     # a hired candidate doesn't keep applying elsewhere
        candidates[-1]["created_at"] = (first_applied or AS_OF).isoformat()

    # ---------- Workers (hired through Greenhouse) ----------
    for cid, first, last, dept, title, office, start, source, quality, applied in hires:
        eid = f"E{emp_counter:05d}"
        emp_counter += 1
        mgr = random.choice(managers_by_dept[dept])
        hire_date = start
        if dirty and rng.random() < 0.003:               # data-entry error: hire date before applying
            hire_date = applied - timedelta(days=int(rng.integers(5, 60)))

        # Attrition: an early-leave chance in the first 90 days, then a monthly hazard
        _, _, early_mult, ongoing_mult, _ = SOURCES[source]
        perf_mult = np.exp(-0.35 * quality)                 # weaker people leave more
        team_mult = np.exp(-0.25 * team_effect[mgr])        # unhappy teams leave more
        term_date, term_type = None, None
        if rng.random() < 0.035 * early_mult * perf_mult:
            term_date = start + timedelta(days=int(rng.integers(10, 90)))
        else:
            monthly = 0.011 * ongoing_mult * perf_mult * team_mult
            months = rng.exponential(1 / monthly)
            term_date = start + timedelta(days=90 + int(months * 30.4))
        if term_date >= AS_OF:
            term_date = None
        else:
            term_type = "Voluntary" if rng.random() < (0.55 + 0.25 * np.tanh(quality)) else "Involuntary"

        workers.append({
            "employee_id": eid, "greenhouse_candidate_id": cid,
            "first_name": first, "last_name": last,
            "work_email": f"{first}.{last}.{eid}@talentflow.example".lower(),
            "department": dept, "job_title": title, "manager_id": mgr, "location": office,
            "hire_date": hire_date.isoformat(),
            "termination_date": term_date.isoformat() if term_date else None,
            "termination_type": term_type, "hire_source": source,
            "_quality": quality,
        })

    workers_df = pd.DataFrame(workers)
    mgr_of = workers_df.set_index("employee_id")["manager_id"].to_dict()

    # ---------- Performance reviews (year-end, needs 6+ months tenure) ----------
    reviews, surveys, exits = [], [], []
    for w in workers:
        hd = date.fromisoformat(w["hire_date"])
        td = date.fromisoformat(w["termination_date"]) if w["termination_date"] else AS_OF
        for yr in range(2021, 2026):
            cycle = date(yr, 12, 15)
            if hd + timedelta(days=180) <= cycle <= td:
                rating = int(np.clip(np.round(3.1 + 0.65 * w["_quality"] + rng.normal(0, 0.7)), 1, 5))
                reviews.append({"employee_id": w["employee_id"], "review_cycle": f"FY{yr}",
                                "review_date": cycle.isoformat(), "rating": rating,
                                "reviewer_id": w["manager_id"]})
        # Engagement surveys every March and September, ~80% response rate
        for yr in range(2021, 2027):
            for m in (3, 9):
                sd = date(yr, m, 10)
                if hd + timedelta(days=60) <= sd <= td and sd < AS_OF and rng.random() < 0.8:
                    te = team_effect.get(w["manager_id"], 0)
                    score = int(np.clip(np.round(7 + 0.5 * w["_quality"] + 0.6 * te + rng.normal(0, 1.2)), 1, 10))
                    surveys.append({"response_id": f"S{len(surveys)+1:06d}", "employee_id": w["employee_id"],
                                    "survey_date": sd.isoformat(), "engagement_score": score,
                                    "would_recommend": score >= 8})
        if w["termination_type"] == "Voluntary" and rng.random() < 0.7:
            te = team_effect.get(w["manager_id"], 0)
            weights = {"compensation": 3, "growth": 3, "manager": 2 + max(0, -2 * te), "workload": 2,
                       "relocation": 1, "career_change": 1}
            theme = random.choices(list(weights), weights=list(weights.values()))[0]
            exits.append({"employee_id": w["employee_id"], "exit_date": w["termination_date"],
                          "comment": random.choice(EXIT_THEMES[theme]),
                          "_true_theme": theme})

    # ---------- Inject data-quality problems ----------
    if dirty:
        for c in random.sample(candidates, k=int(len(candidates) * 0.01)):     # duplicates
            dup = json.loads(json.dumps(c))
            dup["id"] = 300000 + len(candidates)
            dup["first_name"] = " " + dup["first_name"] + " "
            candidates.append(dup)
        for c in random.sample(candidates, k=int(len(candidates) * 0.005)):    # missing emails
            c["email_addresses"] = []
        idx = rng.choice(workers_df.index, size=int(len(workers_df) * 0.01), replace=False)
        for i in idx:                                                           # messy dept names
            d = workers_df.at[i, "department"]
            if d in DEPT_ALIASES:
                workers_df.at[i, "department"] = random.choice(DEPT_ALIASES[d])

    # ---------- Write files ----------
    gh = out / "greenhouse"
    for name, rows in [("candidates", candidates), ("applications", applications), ("jobs", jobs),
                       ("scorecards", scorecards), ("offers", offers)]:
        (gh / f"{name}.json").write_text(json.dumps(rows, indent=1))

    wd = out / "workday"
    workers_df.drop(columns="_quality").to_csv(wd / "workers.csv", index=False)
    pd.DataFrame(reviews).to_csv(wd / "performance_reviews.csv", index=False)
    pd.DataFrame(surveys).to_csv(wd / "engagement_surveys.csv", index=False)
    exits_df = pd.DataFrame(exits)
    exits_df.drop(columns="_true_theme").to_csv(wd / "exit_surveys.csv", index=False)
    exits_df[["employee_id", "_true_theme"]].rename(columns={"_true_theme": "true_theme"}) \
        .to_csv(out / "exit_survey_true_themes.csv", index=False)   # answer key for testing the LLM later

    # ---------- Sanity summary ----------
    h = workers_df[workers_df["greenhouse_candidate_id"].notna()].copy()
    h["hire_date"] = pd.to_datetime(h["hire_date"])
    h["term"] = pd.to_datetime(h["termination_date"])
    h["tenure"] = (h["term"].fillna(pd.Timestamp(AS_OF)) - h["hire_date"]).dt.days
    eligible = h[h["hire_date"] <= pd.Timestamp(AS_OF) - pd.Timedelta(days=365)]
    summary = eligible.groupby("hire_source").apply(lambda g: pd.Series({
        "hires": len(g),
        "left_within_90d": f"{(g['term'].notna() & (g['tenure'] <= 90)).mean():.1%}",
        "retained_12m": f"{(g['tenure'] > 365).mean():.1%}",
    }), include_groups=False)
    print(f"Wrote {out}/\n  candidates={len(candidates):,} applications={len(applications):,} "
          f"scorecards={len(scorecards):,} offers={len(offers):,}\n  workers={len(workers_df):,} "
          f"reviews={len(reviews):,} surveys={len(surveys):,} exit_comments={len(exits):,}\n")
    print("Built-in pattern check (hires with 12+ months possible tenure):")
    print(summary.to_string())


if __name__ == "__main__":
    main()
