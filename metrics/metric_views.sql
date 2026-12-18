-- TalentFlow Step 4: the metrics layer ("semantic layer").
--
-- Each metric is defined ONCE, here. Dashboards and reports read these views
-- and never re-implement the maths, so two reports can't disagree.
--
-- Design rules:
--   * Every metric view exposes the numerator and denominator, not just the rate,
--     so a dashboard can re-group (e.g. by department) by summing counts and
--     dividing, which is the only correct way to combine percentages.
--   * "Mature" cohorts: a person only counts toward a metric once they have had a
--     fair chance to show it (90 days for early attrition, 365 days for 12-month
--     retention). Measured against the as-of date 2026-12-01.
--   * Only people hired through Greenhouse have a source, so legacy staff are excluded.
--
-- Run in SSMS with the TalentFlow database selected (GO separates batches),
-- or run:  python etl/build_metrics.py --db sqlserver --server "<your server>"

DROP VIEW IF EXISTS vw_employee_outcomes;
GO

-- 1. Base view: one row per employee hired through Greenhouse, with everything a metric needs.
CREATE VIEW vw_employee_outcomes AS
SELECT
    e.employee_id,
    e.manager_id,
    d.department_name,
    s.source_name,
    e.hire_date,
    e.hire_year,
    e.is_active,
    e.termination_type,
    e.tenure_days,
    e.is_mature_90d,
    e.is_mature_12m,
    CASE WHEN e.is_active = 0 AND e.tenure_days <= 90 THEN 1 ELSE 0 END AS left_within_90d,
    CASE WHEN e.tenure_days > 365                      THEN 1 ELSE 0 END AS retained_12m,
    a.avg_interview_score,
    r.avg_rating,
    r.review_count,
    g.avg_engagement,
    -- Quality of hire (0-100): the average of three equally weighted parts, each scaled 0-100:
    --   performance (average rating, 1-5)  +  engagement (average score, 1-10)  +  still employed at 12 months (0 or 100).
    -- Only defined for people who are 12-month mature and have at least one review and one survey response.
    CASE WHEN e.is_mature_12m = 1 AND r.avg_rating IS NOT NULL AND g.avg_engagement IS NOT NULL
         THEN ( (r.avg_rating - 1) / 4.0 * 100
              + (g.avg_engagement - 1) / 9.0 * 100
              + (CASE WHEN e.tenure_days > 365 THEN 100.0 ELSE 0.0 END) ) / 3.0
    END AS quality_of_hire
FROM dim_employee e
JOIN dim_source s      ON s.source_id = e.hire_source_id
JOIN dim_department d  ON d.department_id = e.department_id
LEFT JOIN fct_application a ON a.application_id = e.hire_application_id
LEFT JOIN (SELECT employee_id, AVG(CAST(rating AS FLOAT)) AS avg_rating, COUNT(*) AS review_count
           FROM fct_performance_review GROUP BY employee_id) r ON r.employee_id = e.employee_id
LEFT JOIN (SELECT employee_id, AVG(CAST(engagement_score AS FLOAT)) AS avg_engagement
           FROM fct_engagement_response GROUP BY employee_id) g ON g.employee_id = e.employee_id;
GO

DROP VIEW IF EXISTS vw_metric_attrition_90d;
GO

-- 2. 90-day attrition: share of hires who left within 90 days of starting.
--    Counts only hires who started at least 90 days before the as-of date.
CREATE VIEW vw_metric_attrition_90d AS
SELECT department_name, source_name, hire_year,
       COUNT(*)                                             AS eligible_hires,
       SUM(left_within_90d)                                 AS left_within_90d,
       ROUND(100.0 * SUM(left_within_90d) / COUNT(*), 2)    AS attrition_90d_pct
FROM vw_employee_outcomes
WHERE is_mature_90d = 1
GROUP BY department_name, source_name, hire_year;
GO

DROP VIEW IF EXISTS vw_metric_retention_12m;
GO

-- 3. 12-month retention: share of hires still employed more than 365 days after starting.
--    Counts only hires who started at least 365 days before the as-of date.
CREATE VIEW vw_metric_retention_12m AS
SELECT department_name, source_name, hire_year,
       COUNT(*)                                             AS eligible_hires,
       SUM(retained_12m)                                    AS retained_12m,
       ROUND(100.0 * SUM(retained_12m) / COUNT(*), 2)       AS retention_12m_pct
FROM vw_employee_outcomes
WHERE is_mature_12m = 1
GROUP BY department_name, source_name, hire_year;
GO

DROP VIEW IF EXISTS vw_metric_time_to_hire;
GO

-- 4. Time to hire: days from application to the offer being accepted, for people who were hired.
CREATE VIEW vw_metric_time_to_hire AS
SELECT d.department_name, s.source_name, a.hired_year,
       COUNT(*)                                             AS hires,
       ROUND(AVG(CAST(a.days_to_hire AS FLOAT)), 1)         AS avg_days_to_hire,
       MIN(a.days_to_hire)                                  AS fastest_days,
       MAX(a.days_to_hire)                                  AS slowest_days
FROM fct_application a
JOIN dim_department d ON d.department_id = a.department_id
JOIN dim_source s     ON s.source_id = a.source_id
WHERE a.application_status = 'hired' AND a.days_to_hire IS NOT NULL
GROUP BY d.department_name, s.source_name, a.hired_year;
GO

DROP VIEW IF EXISTS vw_metric_offer_acceptance;
GO

-- 5. Offer acceptance: share of offers made that were accepted, grouped by the year the person applied.
CREATE VIEW vw_metric_offer_acceptance AS
SELECT d.department_name, s.source_name, a.applied_year,
       COUNT(*)                                                         AS offers_made,
       SUM(CASE WHEN a.offer_accepted = 1 THEN 1 ELSE 0 END)            AS offers_accepted,
       ROUND(100.0 * SUM(CASE WHEN a.offer_accepted = 1 THEN 1 ELSE 0 END) / COUNT(*), 2) AS offer_acceptance_pct
FROM fct_application a
JOIN dim_department d ON d.department_id = a.department_id
JOIN dim_source s     ON s.source_id = a.source_id
WHERE a.offer_made = 1
GROUP BY d.department_name, s.source_name, a.applied_year;
GO

DROP VIEW IF EXISTS vw_metric_quality_of_hire;
GO

-- 6. Quality of hire: average of the 0-100 score defined in vw_employee_outcomes.
CREATE VIEW vw_metric_quality_of_hire AS
SELECT department_name, source_name, hire_year,
       COUNT(*)                                             AS hires_scored,
       ROUND(AVG(quality_of_hire), 1)                       AS avg_quality_of_hire,
       ROUND(AVG(avg_rating), 2)                            AS avg_rating,
       ROUND(AVG(avg_engagement), 2)                        AS avg_engagement
FROM vw_employee_outcomes
WHERE quality_of_hire IS NOT NULL
GROUP BY department_name, source_name, hire_year;
GO

DROP VIEW IF EXISTS vw_metric_interview_vs_performance;
GO

-- 7. Do interview scores predict performance? One row per interview-score band.
--    Retention counts everyone in the band. Average rating uses only people who have a review
--    (reviews start after 6 months, so reviewed staff have already stayed that long).
CREATE VIEW vw_metric_interview_vs_performance AS
SELECT CASE WHEN avg_interview_score < 2.5 THEN '1: under 2.5'
            WHEN avg_interview_score < 3.0 THEN '2: 2.5 to 3.0'
            WHEN avg_interview_score < 3.5 THEN '3: 3.0 to 3.5'
            ELSE                                '4: 3.5 to 4.0' END AS interview_band,
       COUNT(*)                                             AS employees,
       ROUND(AVG(avg_rating), 2)                            AS avg_rating,
       ROUND(100.0 * SUM(retained_12m) / COUNT(*), 1)       AS retention_12m_pct
FROM vw_employee_outcomes
WHERE is_mature_12m = 1 AND avg_interview_score IS NOT NULL
GROUP BY CASE WHEN avg_interview_score < 2.5 THEN '1: under 2.5'
              WHEN avg_interview_score < 3.0 THEN '2: 2.5 to 3.0'
              WHEN avg_interview_score < 3.5 THEN '3: 3.0 to 3.5'
              ELSE                                '4: 3.5 to 4.0' END;
GO

DROP VIEW IF EXISTS vw_metric_team_engagement;
GO

-- 8. Engagement by team (one team = one manager): who has the least engaged and highest-leaving teams?
CREATE VIEW vw_metric_team_engagement AS
SELECT m.manager_id,
       d.department_name,
       COUNT(DISTINCT m.employee_id)                                             AS team_members_ever,
       COUNT(g.response_id)                                                      AS survey_responses,
       ROUND(AVG(CAST(g.engagement_score AS FLOAT)), 2)                          AS avg_engagement,
       ROUND(100.0 * SUM(CASE WHEN g.would_recommend = 1 THEN 1 ELSE 0 END)
             / NULLIF(COUNT(g.response_id), 0), 1)                               AS would_recommend_pct,
       SUM(CASE WHEN m.is_active = 0 THEN 1 ELSE 0 END)                          AS leavers
FROM dim_employee m
JOIN dim_department d ON d.department_id = m.department_id
LEFT JOIN fct_engagement_response g ON g.employee_id = m.employee_id
WHERE m.manager_id IS NOT NULL
GROUP BY m.manager_id, d.department_name;
GO
