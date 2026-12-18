-- TalentFlow warehouse: starter queries
-- Run these in SQL Server Management Studio against the TalentFlow database.
-- (They're written in plain SQL, so they also work on the SQLite test copy.)

-- 1. Headcount and attrition by department
SELECT d.department_name,
       COUNT(*)                                                   AS employees_ever,
       SUM(CASE WHEN e.is_active = 1 THEN 1 ELSE 0 END)           AS active_now,
       SUM(CASE WHEN e.is_active = 0 THEN 1 ELSE 0 END)           AS leavers
FROM dim_employee e
JOIN dim_department d ON d.department_id = e.department_id
GROUP BY d.department_name
ORDER BY active_now DESC;

-- 2. 90-day attrition and 12-month retention by hiring source
--    (only people hired at least a year before 2026-12-01, so everyone had the chance to reach 12 months)
SELECT s.source_name,
       COUNT(*) AS hires,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days <= 90 THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_left_within_90d,
       ROUND(100.0 * SUM(CASE WHEN e.tenure_days > 365 THEN 1 ELSE 0 END) / COUNT(*), 1)                   AS pct_retained_12m
FROM dim_employee e
JOIN dim_source s ON s.source_id = e.hire_source_id
WHERE e.hire_date <= '2025-12-01'
GROUP BY s.source_name
ORDER BY pct_left_within_90d DESC;

-- 3. Average time to hire by department (days from application to offer accepted)
SELECT d.department_name,
       COUNT(*)                                  AS hires,
       AVG(CAST(a.days_to_hire AS FLOAT))        AS avg_days_to_hire
FROM fct_application a
JOIN dim_department d ON d.department_id = a.department_id
WHERE a.application_status = 'hired'
GROUP BY d.department_name
ORDER BY avg_days_to_hire DESC;

-- 4. Interview score vs. later performance (the dissertation-style question)
SELECT CASE WHEN a.avg_interview_score < 2.5 THEN '1: under 2.5'
            WHEN a.avg_interview_score < 3.0 THEN '2: 2.5-3.0'
            WHEN a.avg_interview_score < 3.5 THEN '3: 3.0-3.5'
            ELSE                                  '4: 3.5-4.0' END       AS interview_band,
       COUNT(DISTINCT e.employee_id)                                      AS employees,
       AVG(CAST(r.rating AS FLOAT))                                       AS avg_performance_rating
FROM dim_employee e
JOIN fct_application a        ON a.application_id = e.hire_application_id
JOIN fct_performance_review r ON r.employee_id = e.employee_id
GROUP BY CASE WHEN a.avg_interview_score < 2.5 THEN '1: under 2.5'
              WHEN a.avg_interview_score < 3.0 THEN '2: 2.5-3.0'
              WHEN a.avg_interview_score < 3.5 THEN '3: 3.0-3.5'
              ELSE                                  '4: 3.5-4.0' END
ORDER BY interview_band;

-- 5. Offer acceptance rate by source
SELECT s.source_name,
       SUM(CASE WHEN a.offer_made = 1 THEN 1 ELSE 0 END)                   AS offers,
       ROUND(100.0 * SUM(CASE WHEN a.offer_accepted = 1 THEN 1 ELSE 0 END)
             / NULLIF(SUM(CASE WHEN a.offer_made = 1 THEN 1 ELSE 0 END), 0), 1) AS pct_accepted
FROM fct_application a
JOIN dim_source s ON s.source_id = a.source_id
GROUP BY s.source_name
ORDER BY pct_accepted DESC;

-- 6. What did the cleaning step fix?
SELECT check_name, action_taken, COUNT(*) AS records
FROM dq_issue_log
GROUP BY check_name, action_taken
ORDER BY records DESC;
