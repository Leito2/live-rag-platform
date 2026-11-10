-- Cost per answer and cache hit rate per day (PLAN §15.3). cache_layer is NULL when the answer was generated.
SELECT
  DATE(ts) AS day,
  COUNT(*) AS answers,
  SUM(cost_usd) AS cost_usd,
  SAFE_DIVIDE(SUM(cost_usd), COUNT(*)) AS cost_per_answer,
  SAFE_DIVIDE(COUNTIF(cache_layer IS NOT NULL), COUNT(*)) AS cache_hit_rate
FROM qa_events
WHERE DATE(ts) >= DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)
GROUP BY day
ORDER BY day
