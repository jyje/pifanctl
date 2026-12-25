# v1 alpha runtime manual

**Implemented alpha, not a stable hardware release.** Application
`1.0.0-alpha.5` includes the portable schema/planner, freshness metric, guarded
worker, official Kubernetes client, operator, CLI and operator chart. Mock tests
do not establish real PWM behavior. [PLAN.md](../../PLAN.md) records the staged
checks and remaining release gates. [Korean](runtime-ko.md).

## 01: choose the physical topology

Use the [scenario figures](../../README.md#cooling-systems-manual-scenario-figures)
and [examples](../../design/v1/examples): two shared rack fans, per-board fans,
or several fans on one Node. One `Fan` is one actuator. One
`CoolingZone` selects cooled Nodes by labels or names and references its fans.
Shared fans use the union of all assigned zones plus their own local sensor.
There are no separate per-node member/worker CRDs.

```sh
PYTHONPATH=sources python sources/main.py topology validate design/v1/examples/two-racks.yaml
PYTHONPATH=sources python sources/main.py topology plan design/v1/examples/two-racks.yaml
# Selectors need live Node identity; this only reads the API:
pifanctl --context lab topology plan design/v1/examples/two-racks.yaml --live
```

`validate` checks shape and static relationships; `plan` preserves unresolved or
unhealthy relationships as explicit issues. Node objects must have Ready=True
to count as healthy. A complete explicit `v1/List` with `items: []` is valid
for retiring a topology. Empty files, duplicate keys, NaN and recursive aliases
are rejected. Pin/chip/channel/node are immutable for an existing Fan identity.
Release an old identity before reusing its channel with a new name.

Selector members removed from the Node API remain in the last expected set and
force full duty. A changed member Node UID is also retained as `NodeReplaced`,
since node-name-only telemetry cannot prove which physical board was replaced.
Review the rack inventory and replace the zone or explicitly change membership
to acknowledge the new identity. Live label edits can remove an existing Node
from membership intentionally. These guards survive operator restart in plans.

## 02: operator-managed workers

The v1 operator creates and owns workers on the Nodes selected by each `Fan`.
Users do not run an independent local PWM controller. This keeps the CRD state,
worker plan, and hardware writer under one Kubernetes reconciliation path.
`start` is not a v1 command. `worker run --file` requires `--mock`; hardware
workers require `--plan-file`, `--heartbeat-file`, and `--uid` supplied by the
operator. `worker run --mock` remains useful for isolated software development, but local
hardware control is outside the v1 product contract.

### Electrical fail-open requirements

`100%` is a requested PWM duty, not a measured voltage, fan RPM, or guarantee
that the fan has power. The signal state during process termination, board
reboot, disconnected wiring, or controller power loss depends on the actual Pi,
driver, fan input polarity, and external circuit. Do not assume a floating input
or a GPIO HIGH state means maximum cooling. Before using the system as a cooling
safety control, measure the signal and fan rotation on each supported hardware
combination and provide an independent, correctly rated fan supply. The fan
input must have a verified hardware default that requests the fan's safe maximum
when software no longer controls the signal. This project does not prescribe a
universal pull-up, pull-down, or polarity. Complete the [release acceptance
field manual](release-acceptance.pdf) and retain its measured evidence before a
stable release. A fan-supply or mechanical failure cannot be corrected by
software.

## 03: prepare Kubernetes

The alpha image is **not available merely because this PR exists**. Build and
publish it through the main pipeline after review, or supply a test image tag
that contains this code. Stable v1.0.0 still needs hardware acceptance.

```sh
helm lint charts/pifanctl-operator
helm template pifanctl charts/pifanctl-operator -n pifanctl-system
# On an explicitly selected review cluster after making the image available:
helm upgrade --install pifanctl charts/pifanctl-operator \
  -n pifanctl-system --create-namespace
pifanctl --context lab topology apply topology.yaml --dry-run
pifanctl --context lab topology apply topology.yaml
kubectl --context lab get fans,coolingzones
kubectl --context lab wait --for=condition=Ready fan/fan-01
```

The chart manages agents or reuses agents exporting
`pifanctl_temperature_observed_timestamp_seconds`. Prometheus must scrape **each
agent endpoint**, retain its `node` identity, and expose the API URL configured
in each zone. A single Service scrape against one backend is insufficient.
Enable ServiceMonitor only if the Prometheus Operator CRD and selectors exist;
otherwise configure per-Pod/Endpoint scraping. Old agents without read-time
metrics make remote zones unhealthy and request full duty.

Helm installs CRDs but does not upgrade them. Review and apply
`charts/pifanctl-operator/crds/` explicitly for future schema upgrades. Use
`charts/pifanctl-operator` to install the runtime and render instances through
`extraResources`. Keep these values in the GitOps Application. The design chart
is not a supported v1 installation path.

## 04: CR instances and kubectl CLI

```sh
pifanctl --kubeconfig ./lab.config --context lab fan list
pifanctl --context lab zone describe rack-a
pifanctl --context lab fan watch
kubectl pifanctl --context lab fan list
```

Declare the cluster's `Fan` and `CoolingZone` objects in the operator chart's
`extraResources` values. The chart installs their CRDs and submits the instance
resources. For Argo CD, put the array in the operator Application's Helm values
and let GitOps own changes. `install.sh` installs `kubectl-pifanctl`, which
delegates to the same kubeconfig-aware inspection CLI. CLI `topology apply` uses
server-side apply with `fieldManager=pifanctl-cli`, `force=false`; `--dry-run`
sends `dryRun=All`. Apply is not transactional across several resources. For
Helm/GitOps, edit the authoritative source instead of forcing managed-field
ownership.

### Curve and temperature hysteresis

`spec.control.curve` of a Fan maps the hottest assigned temperature to a duty. The
fields are `temperatureLow`, `temperatureHigh`, `dutyIdle`, `dutyStart`, `dutyMax`,
`dutyDownStep` and `temperatureHysteresis`.

`temperatureHysteresis` (default `5`, in degrees Celsius) is how far the temperature
must fall below its peak before the duty follows it down. The fan starts at
`temperatureLow` but only stops once the temperature is `temperatureHysteresis` below
that peak, so a fan that cools its own zone below the start point does not switch on
and off repeatedly. Rising temperatures are never delayed. Set `0` to turn it off. It
must be below `temperatureHigh - temperatureLow`, which the CRD and the planner both
enforce. `dutyDownStep` is separate: it limits how fast the duty falls once it may.

For graphs, a worked example and advice on the value, see
[Temperature hysteresis](../hysteresis.md).

## 05: verify convergence and failures

The operator renews a 30-second Lease before mutations. Node/CR watches wake
reconciliation; a five-second full resync recovers disconnects and detects
ConfigMap/workload/report changes. CR lists and Node lists are separate API
snapshots, not a transaction; cross-object changes may temporarily request full
duty. Operators claim CR metadata and refuse another operator's ownership.
One worker Deployment per actuator Node has Recreate/replicas=1, required name
and actual hostname affinity, and a plan containing Node UID. Workers have no
Kubernetes credentials. Leader loss stops heartbeat refresh.

CR-mode ownership records `namespace/operatorId`, so an identical ID in another
namespace cannot adopt the same CRs. This alpha uses one CR-mode installation
for the cluster-wide topology; replicas share its Lease. The alpha chart defaults
to one operator and uses Recreate for replacement because only the leader is
Ready. Worker heartbeat expiry remains active during replacement. Multi-replica
readiness and upgrade availability require further work.

ConfigMap directory projection can lag. The worker checks separate plan and
heartbeat files, matching hash and UID, allowing at most five seconds future
skew. **Watchdog default: 120 seconds**, chosen to tolerate common projection
delay; measure your environment. Projection lag can legitimately trigger full
duty. A healthy heartbeat does not bypass a zone's missing/stale sensor input.
The worker only decreases duty on each fan's refresh interval; rising demand
and failures are applied immediately when sampled.

A separate worker thread checks heartbeat expiry and control-loop progress every
second, independently of Prometheus queries. Its full-duty latch cannot be
overridden by a late query; the main loop must revalidate before clearing it.

| Observation | Meaning |
| --- | --- |
| `/status`, `/metrics` on worker :9103 | Applied hash, requested duty, member temperatures and reasons |
| `/healthz` | Process HTTP endpoint alive, not proof of cooling |
| `/readyz` | All desired fans are currently regulating safely; unhealthy returns 503 |
| Fan/CoolingZone `status.conditions[Ready]` | Fresh worker report with matching hash/UID and healthy inputs |
| Operator :9104 | `/healthz`, `/readyz`, `/metrics`; only the Lease leader is ready |

Reports must be at most 90 seconds old. Steady-state status writes are capped at
one per 30 seconds per object; readiness/reason/config changes are immediate.
Events are emitted on transitions and limited per reason in each process.
Cluster scoped CR Events live in `default`; the chart grants only Event creation
in that namespace. Event API failures are logged and retried without blocking
heartbeat renewal.
The alpha implements one Ready condition with detailed reasons; additional
diagnostic conditions remain a future enhancement.
Metrics contain node/fan/zone labels, never a stream of config-hash labels.
Duty is requested PWM, not RPM. The system does not detect a mechanically stuck
fan or guarantee power-loss cooling.

### Per-node temperatures in CoolingZone status

`CoolingZone.status.nodeTemperatures` lists every resolved member, sorted and keyed by `nodeName`, so `kubectl get coolingzone NAME -o yaml` and `kubectl describe coolingzone NAME` show the member-level view without a Prometheus query. Each entry carries `ready`, `reason` and, when a sample exists, `temperatureCelsius` and the sample time `observedAt`.

| `reason` | Meaning |
| --- | --- |
| `Fresh` | Sample is within `maxSampleAgeSeconds`; `ready: true`. |
| `Stale` | A sample exists but is too old (or ahead of the clock). The old value and its time are kept, with `ready: false`. |
| `Missing` | Prometheus returned no usable sample for the node. |
| `Unavailable` | The actuator worker reported nothing for this node (no fresh heartbeat, failsafe before reading, or query failure). |

The worker collects all members with one query pair per zone and derives the zone maximum from the same observations. `temperatureCelsius`, `temperatureObservedAt`, `missingNodeNames` and the `Ready` condition keep their previous meaning. When a zone has several fans, the freshest usable entry per node is shown. Members selected by names or labels are listed alike.

### Worker egress limit

Workers need only cluster DNS and Prometheus. With a CNI that enforces NetworkPolicy, set `networkPolicy.workerEgress.enabled=true` and point `dnsNamespaceSelector`, `dnsPodSelector`, `prometheusNamespaceSelector`, `prometheusPodSelector` and `prometheusPort` at your installation. They must match the `telemetry.prometheusURL` of every CoolingZone. If they do not, telemetry is blocked and workers request failsafe duty, so enable it on one Node first and confirm that `kubectl get coolingzone -o yaml` still reports fresh `nodeTemperatures`. Hardening that requires dropping `privileged` is tracked in [#86](https://github.com/jyje/pifanctl/issues/86).

### Separate worker namespace and admission policy

Hardware workers and temperature agents need host paths, so their namespace must allow them (`pod-security.kubernetes.io/enforce: privileged`). Both `baseline` and `restricted` reject hostPath volumes, including the unprivileged agent. Set `workerNamespace` to move workers, plans, the worker Service and agents into a namespace you create and label. The release namespace then holds only the operator and can be `restricted`.

```sh
kubectl create namespace pifanctl-workers
kubectl label namespace pifanctl-workers pod-security.kubernetes.io/enforce=privileged
helm upgrade --install pifanctl charts/pifanctl-operator -n pifanctl-system --set workerNamespace=pifanctl-workers
```

The operator Role in the release namespace then holds only Leases and Events. A second Role in the worker namespace manages Deployments, ConfigMaps and Pods. The ownership annotation keeps the operator's own namespace.

Moving an existing installation: workers in the old namespace are not removed automatically, because that would need broader RBAC. Delete the old worker Deployments after switching. The shared host lock keeps two workers from driving one Node at once, but plan a window, since the fan follows failsafe duty while no worker holds a fresh heartbeat. This procedure is verified only in a disposable cluster, not on the live rack.

`workerAdmission.enabled=true` adds a `ValidatingAdmissionPolicy` (Kubernetes 1.30+) for the operator ServiceAccount in the worker namespace. It admits only the exact worker the operator generates, including the image and tag, the full command, probes, environment, security context, volumes and mount targets. Fields the operator does not set are denied. A field added to a worker Deployment by hand, such as a priority class, therefore blocks the operator's next update of that worker until you remove it. See [what the policy does and does not protect against](worker-isolation.md#what-the-policy-protects-against). It needs cluster-scoped permission to install.

### Scrape safety state

Enable the chart's `serviceMonitor.enabled` and configure its selector labels
and monitoring namespace NetworkPolicy. The worker Service includes unready
endpoints, so `pifanctl_worker_fan_ready == 0` remains visible during failsafe.
Both reused-agent and managed-agent installations get a worker ServiceMonitor.
Legacy controller alerts and dashboard queries read metrics that v1 does not
export. Enable the chart's `monitoring.prometheusRule` and
`monitoring.grafanaDashboard` instead, confirm that they receive data, then remove
the legacy ones. See [Monitoring](../../charts/pifanctl-operator/README.md#monitoring).

## 06: retire and migrate

Remove zones/Fans while the operator remains running.
For Argo CD, remove them from the desired `extraResources` configuration rather
than issuing a direct delete that self-heal could recreate. Use
`PrunePropagationPolicy=background` and `PruneLast=true`, and follow the
[staged Application example](../../design/v1/examples/argocd.yaml). Set
`extraResources: []` and wait for all installation CRs and workers to retire
before removing the operator Application. Include any CRs created by CLI in
this inventory. Shared CRDs are retained during automatic prune/deletion.
Use `kubectl delete ... --cascade=background` (the default). Foreground garbage
collection can remove owned workers before the release acknowledgement and
leave the application's finalizer pending; it is not a supported retirement path
in this alpha. It publishes replacement plans and waits for matching worker acknowledgements.
A fan with no zone stays at 100%. Removing a Fan drives full duty, closes its
driver, and acknowledges a plan without that fan. For the last fan, the worker
Deployment is deleted and Pods must disappear before finalization. Empty-plan
acknowledgements survive operator restart in the ConfigMap until owner GC.
If other fans remain on the same Node, ownership transfers first. Unreachable
workers leave finalizers pending. A forced finalizer removal proves no hardware
safety and must be an explicit administrator decision.

Inventory wiring, compare a read-only plan, leave full duty, stop old v0 writers,
verify the processes are gone, then start the alpha on **one actuator host at a
time**. Roll back by stopping the alpha and releasing its lock before restoring
the legacy controller. Do not uninstall the operator before resources finish
release. Node/power loss, real Pi 4/Pi 5 PWM, server CEL/defaulting and fleet load
remain acceptance gates in PLAN.md. Live deployment requires an explicitly authorized trial and an archived rollback plan.

## Runtime compatibility with legacy cluster CAs

Python 3.14 is the only supported runtime for development, CI and new image
publication. Existing Python 3.12 images are historical rollback artifacts and
are not a remedy for malformed CA certificates.

The current cluster CA was checked on 2026-10-09. Python 3.14 strict verification
failed with code 92: `CA cert does not include key usage extension`. The official
Kubernetes client's read-only version request also failed. The CA has critical
Basic Constraints with CA:TRUE but lacks Key Usage.

Correct the certificate and propagate the resulting trust bundle before switching
existing workloads to Python 3.14. Keep certificate-chain, hostname and strict
X.509 verification enabled. Follow the [CA maintenance plan](cluster-ca.md).


## CRD API versions

The candidate serves `v1` with `v1alpha1` compatibility. Read the [storage migration and rollback procedure](api-migration.md) before upgrading an existing installation.

### Upgrading from 1.2.x to 1.5.x

Apply the CRDs first, then upgrade the chart and image. Application 1.3.0 added `CoolingZone.status.nodeTemperatures`. Helm does not upgrade CRDs, and an operator that writes a field the installed schema does not know loses it silently, so `nodeTemperatures` would never appear.

```sh
kubectl diff -f charts/pifanctl-operator/crds/
kubectl apply -f charts/pifanctl-operator/crds/
```

Then upgrade the chart and the image together (1.5.1 is current). The CRD change is additive and status-only. The new options (`networkPolicy.workerEgress`, `workerNamespace`, `workerAdmission`) are off by default, so an upgrade without new values keeps workers in the release namespace.

While a new operator runs next to workers that still use the old image, their reports have no per-node data. The zone then lists each member as `Unavailable` until the workers are replaced. Zone temperature, the `Ready` condition and failsafe behavior are unaffected. Afterwards, `kubectl get coolingzone NAME -o yaml` should list every member with a `Fresh` reason.

This path is covered by chart and unit tests and a disposable cluster for the namespace options. It has not been run on the live rack, which still runs 1.2.2 (issue #91).

## Optional tachometer feedback

Application/chart 1.1.0 introduce opt-in Pi 4 RPM observation under
`Fan.spec.feedback.tachometer`. Existing values and thermal control remain
compatible. Read the [tachometer guide](tachometer.md) before enabling GPIO
bias, upgrading CRDs or rolling back an enabled feedback plan.
