---
"pifanctl": minor
"pifanctl-operator": minor
---
Feature(monitoring): ship the v1 dashboard and alerts with the operator chart

The operator chart can now create a Grafana dashboard (`monitoring.grafanaDashboard`) and a
PrometheusRule (`monitoring.prometheusRule`) built on the v1 worker and agent metrics. Both are
off by default. Alerts cover node temperature, a fan that is not ready, stalled or missing, and
missing temperature or tachometer data. Queries aggregate by node and fan, so replacing a Pod does
not duplicate series. Tests keep every referenced metric name in step with what the code exports.
Agents now export the read error counter as 0 before the first failure.
App and operator chart advance together to 1.6.0.
