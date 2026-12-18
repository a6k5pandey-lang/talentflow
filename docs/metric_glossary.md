# TalentFlow metric glossary

One agreed definition per metric. Every dashboard and report reads these views and never re-calculates the maths.
Source of truth: `metrics/metric_views.sql`. As-of date for all metrics: **2026-12-01**.

| Metric | Plain meaning | Formula | Who counts | View | Grain |
|---|---|---|---|---|---|
| **90-day attrition** | Share of new hires who left within 90 days of starting | hires who left with tenure <= 90 days / eligible hires | Hired through Greenhouse and started at least 90 days before the as-of date | `vw_metric_attrition_90d` | department, source, hire year |
| **12-month retention** | Share of new hires still employed after one year | hires with tenure > 365 days / eligible hires | Hired through Greenhouse and started at least 365 days before the as-of date | `vw_metric_retention_12m` | department, source, hire year |
| **Time to hire** | Days from application to the offer being accepted | accepted-offer date minus application date, averaged | Applications with status "hired" | `vw_metric_time_to_hire` | department, source, hire year |
| **Offer acceptance** | Share of offers made that candidates accepted | offers accepted / offers made | Applications where an offer was made | `vw_metric_offer_acceptance` | department, source, application year |
| **Quality of hire** | One 0-100 score for how well a hire turned out | average of three parts, each 0-100: performance, engagement, retained at 12 months | 12-month-mature hires with at least one review and one survey response | `vw_metric_quality_of_hire` | department, source, hire year |
| **Interview vs performance** | Whether higher interview scores lead to higher ratings and retention | average rating and 12-month retention per interview-score band | 12-month-mature hires with an interview score | `vw_metric_interview_vs_performance` | interview band |
| **Team engagement** | How engaged each manager's team is | average survey score (1-10) and share who would recommend | Everyone with a manager | `vw_metric_team_engagement` | manager |

## Quality of hire in detail

```
performance score = (average rating - 1) / 4 x 100          rating is 1 to 5
engagement score  = (average engagement - 1) / 9 x 100       engagement is 1 to 10
retention score   = 100 if still employed after 365 days, else 0

quality of hire   = (performance + engagement + retention) / 3
```

The three parts are weighted equally. That is a judgement call and the weights could be changed.

## Rules that apply to every metric

- **Fair chance.** A person only counts toward a metric once they could have shown it. Someone hired last month can't have reached 12 months, so they are left out of retention rather than counted as "retained".
- **Counts as well as rates.** Each view shows the numerator and denominator. To combine groups (for example all departments), add the counts and then divide. Never average the percentages.
- **Legacy staff are excluded.** Only people hired through Greenhouse have a hiring source.
- **Performance reviews start after six months.** Average rating therefore only covers people who stayed at least that long, so it should not be compared with retention across all hires.
- **Synthetic data.** The figures demonstrate the method and are not facts about any real company.
