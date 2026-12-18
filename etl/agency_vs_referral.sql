-- TalentFlow: why do agency hires leave and referrals stay?
-- Run in SSMS with TalentFlow selected in the database dropdown. Press F5 to run all,
-- or highlight one query and press F5 to run just that one.
-- Cohort: people hired at least 12 months before 2026-12-01, so everyone had a fair chance to stay a year.


-- 1. The headline comparison
SELECT s.source_name,
       COUNT(*)                                                                   AS hires,
       SUM(CASE WHEN e.is_active = 0 THEN 1 ELSE 0 END)                           AS leavers,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days <= 90 THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_left_within_90d,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days <= 365 THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_left_within_1y,
       ROUND(100.0 * SUM(CASE WHEN e.termination_type = 'Voluntary' THEN 1 ELSE 0 END)
             / NULLIF(SUM(CASE WHEN e.is_active = 0 THEN 1 ELSE 0 END), 0), 1)    AS pct_of_leavers_voluntary,
       AVG(CASE WHEN e.is_active = 0 THEN CAST(e.tenure_days AS FLOAT) END)       AS avg_days_before_leaving
FROM dim_employee e
JOIN dim_source s ON s.source_id = e.hire_source_id
WHERE e.hire_date <= '2025-12-01'
  AND s.source_name IN ('Agency', 'Referral')
GROUP BY s.source_name;


-- 2. WHEN do they leave? Share of each source's hires leaving in each tenure window
SELECT s.source_name,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days <= 90                  THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_0_to_3_months,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days BETWEEN 91 AND 180     THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_3_to_6_months,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days BETWEEN 181 AND 365    THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_6_to_12_months,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days BETWEEN 366 AND 730    THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_1_to_2_years,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 0 AND e.tenure_days > 730                  THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_after_2_years,
       ROUND(100.0 * SUM(CASE WHEN e.is_active = 1                                          THEN 1 ELSE 0 END) / COUNT(*), 1) AS pct_still_here
FROM dim_employee e
JOIN dim_source s ON s.source_id = e.hire_source_id
WHERE e.hire_date <= '2025-12-01'
  AND s.source_name IN ('Agency', 'Referral')
GROUP BY s.source_name;


-- 3. Is it the same in every department?
SELECT d.department_name,
       SUM(CASE WHEN s.source_name = 'Agency'   THEN 1 ELSE 0 END) AS agency_hires,
       ROUND(100.0 * SUM(CASE WHEN s.source_name = 'Agency'   AND e.is_active = 0 AND e.tenure_days <= 365 THEN 1 ELSE 0 END)
             / NULLIF(SUM(CASE WHEN s.source_name = 'Agency'   THEN 1 ELSE 0 END), 0), 1) AS agency_pct_left_1y,
       SUM(CASE WHEN s.source_name = 'Referral' THEN 1 ELSE 0 END) AS referral_hires,
       ROUND(100.0 * SUM(CASE WHEN s.source_name = 'Referral' AND e.is_active = 0 AND e.tenure_days <= 365 THEN 1 ELSE 0 END)
             / NULLIF(SUM(CASE WHEN s.source_name = 'Referral' THEN 1 ELSE 0 END), 0), 1) AS referral_pct_left_1y
FROM dim_employee e
JOIN dim_source s     ON s.source_id = e.hire_source_id
JOIN dim_department d ON d.department_id = e.department_id
WHERE e.hire_date <= '2025-12-01'
GROUP BY d.department_name
ORDER BY agency_pct_left_1y DESC;


-- 4. Were the leavers weaker performers? (only people who stayed long enough to get a review)
SELECT s.source_name,
       CASE WHEN e.is_active = 1 THEN 'Stayed' ELSE 'Left' END AS outcome,
       COUNT(DISTINCT e.employee_id)                           AS employees,
       AVG(CAST(r.rating AS FLOAT))                            AS avg_rating,
       AVG(CAST(a.avg_interview_score AS FLOAT))               AS avg_interview_score
FROM dim_employee e
JOIN dim_source s             ON s.source_id = e.hire_source_id
JOIN fct_performance_review r ON r.employee_id = e.employee_id
LEFT JOIN fct_application a   ON a.application_id = e.hire_application_id
WHERE s.source_name IN ('Agency', 'Referral')
GROUP BY s.source_name, CASE WHEN e.is_active = 1 THEN 'Stayed' ELSE 'Left' END
ORDER BY s.source_name, outcome;


-- 5. Were they less engaged before they left?
SELECT s.source_name,
       CASE WHEN e.is_active = 1 THEN 'Stayed' ELSE 'Left' END AS outcome,
       COUNT(*)                                                AS survey_responses,
       AVG(CAST(g.engagement_score AS FLOAT))                  AS avg_engagement_out_of_10
FROM dim_employee e
JOIN dim_source s              ON s.source_id = e.hire_source_id
JOIN fct_engagement_response g ON g.employee_id = e.employee_id
WHERE s.source_name IN ('Agency', 'Referral')
GROUP BY s.source_name, CASE WHEN e.is_active = 1 THEN 'Stayed' ELSE 'Left' END
ORDER BY s.source_name, outcome;


-- 6. WHY did they leave? Exit-survey comments grouped by simple keywords
--    (a rough first pass - the LLM feature in week 6 does this properly)
SELECT s.source_name,
       CASE WHEN x.comment LIKE '%pay%' OR x.comment LIKE '%ompensation%' OR x.comment LIKE '%bonus%' THEN 'Pay'
            WHEN x.comment LIKE '%promotion%' OR x.comment LIKE '%ownership%' OR x.comment LIKE '%learn%' THEN 'Growth'
            WHEN x.comment LIKE '%manage%' OR x.comment LIKE '%feedback%'                              THEN 'Manager'
            WHEN x.comment LIKE '%workload%' OR x.comment LIKE '%hours%' OR x.comment LIKE '%urgent%'  THEN 'Workload'
            WHEN x.comment LIKE '%relocat%' OR x.comment LIKE '%family%'                               THEN 'Relocation'
            ELSE 'Career change / other' END AS reason,
       COUNT(*) AS leavers
FROM fct_exit_survey x
JOIN dim_employee e ON e.employee_id = x.employee_id
JOIN dim_source s   ON s.source_id = e.hire_source_id
WHERE s.source_name IN ('Agency', 'Referral')
GROUP BY s.source_name,
         CASE WHEN x.comment LIKE '%pay%' OR x.comment LIKE '%ompensation%' OR x.comment LIKE '%bonus%' THEN 'Pay'
              WHEN x.comment LIKE '%promotion%' OR x.comment LIKE '%ownership%' OR x.comment LIKE '%learn%' THEN 'Growth'
              WHEN x.comment LIKE '%manage%' OR x.comment LIKE '%feedback%'                              THEN 'Manager'
              WHEN x.comment LIKE '%workload%' OR x.comment LIKE '%hours%' OR x.comment LIKE '%urgent%'  THEN 'Workload'
              WHEN x.comment LIKE '%relocat%' OR x.comment LIKE '%family%'                               THEN 'Relocation'
              ELSE 'Career change / other' END
ORDER BY s.source_name, leavers DESC;
