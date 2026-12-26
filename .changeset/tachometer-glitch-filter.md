---
"pifanctl": patch
"pifanctl-operator": patch
---
Fix(feedback): ignore short spikes on the tachometer input

PWM switching puts very short spikes on the tachometer input, and the reader counted each one as a
pulse. It now requests both edges and counts only a real change from high to low, so a spike that
repeats the known level is ignored. Reported speeds drop to the real value, and spikes no longer
make a stopped fan look like a turning one. `maxRpm` stays as a second guard. No CRD, RBAC or
setting changes, and thermal control is not affected. App and operator chart advance together to
1.7.1.
