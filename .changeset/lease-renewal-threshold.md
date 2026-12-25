---
"pifanctl": patch
"pifanctl-operator": patch
---
Fix(operator): renew the leader Lease at most every five seconds

The operator renewed its Lease before every API write, which measured about 1.4 to 1.9 updates per
second. Checks within 5 seconds of the last successful renewal now send no request. Another holder
can take over only 30 seconds after that renewal. A failed renewal still counts as lost leadership,
and the next check asks the API again. App and operator chart advance together to 1.6.2.
