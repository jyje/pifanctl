---
"pifanctl": patch
"pifanctl-operator": patch
---
Fix(chart): admit only the exact worker the operator generates

The optional worker admission policy listed what a worker must not do and left gaps: the security
context, lifecycle hooks, probes, environment, extra arguments, other image tags, other ConfigMaps
and mount targets were not checked. It now allows only the generated shape, so unknown fields are
denied too. CI checks the policy and the generated worker together on Kubernetes 1.30 and 1.37.
Workers that were edited by hand can be denied on the next update. App and operator chart advance
together to 1.6.3.
