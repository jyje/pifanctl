---
"pifanctl": minor
"pifanctl-operator": minor
---
Feature(feedback): reject tachometer readings above an optional maxRpm

The tachometer counts every falling edge, so PWM noise on the input can show speeds the fan cannot
reach. `Fan.spec.feedback.tachometer.maxRpm` sets the highest believable speed. Above it the
tachometer is not ready with the reason `ImplausibleSpeed`, the RPM is left out, and the existing
`PifanctlTachometerUnavailable` alert covers it. Without the field nothing changes, and thermal
control is never affected. Apply the CRDs before the upgrade. App and operator chart advance together
to 1.7.0.
