---
"pifanctl": patch
"pifanctl-operator": patch
---
Dependency(runtime): release updated Python dependencies

Ships PyYAML 6.0.5, prometheus-client 0.27.0 and typer 0.29.5, which reached `main` after the
1.6.0 image was published. PyYAML 6.0.5 limits base 60 integer parsing (CVE-2026-142207).
CI now warns when runtime dependencies change without a new version. The chart README describes
the current image tag default. Control behavior, failsafe duty and CRDs are unchanged.
App and operator chart advance together to 1.6.1.
