# pifanctl operator chart

This is the single supported pifanctl chart for v1. It installs the CRDs,
operator, temperature agents, and the managed workers created for physical
actuator Nodes. Declare the cluster's `Fan` and `CoolingZone` custom resources
in `extraResources`; the chart submits them alongside the runtime. Standalone
fan control and ConfigMap topology input are outside the v1 contract.

See [English runtime instructions](../../docs/v1/runtime.md),
[Korean](../../docs/v1/runtime-ko.md) and the [implementation checklist](../../PLAN.md).

```sh
helm lint charts/pifanctl-operator
helm template pifanctl charts/pifanctl-operator -n pifanctl-system
# Add Fan and CoolingZone instances through valuesObject.extraResources in GitOps.
# Only after choosing a disposable cluster and making the pinned image available:
helm upgrade --install pifanctl charts/pifanctl-operator \
  -n pifanctl-system --create-namespace
```

| Value | Purpose |
| --- | --- |
| `operatorId` | Short, unique identity; another operator cannot adopt its CRs |
| `replicas` | 1 by default; only the active Lease holder is Ready |
| `agent.mode` | `managed` or `reuse`; reused agents must export read timestamps |
| `image.tag` | Defaults to pinned `v1.1.0`; never `latest` |
| `extraResources` | Kubernetes resources submitted with the release; use `Fan` and `CoolingZone` CRs for the cooling topology |
| `networkPolicy.monitoringNamespaceSelector` | Namespaces allowed to read worker metrics/status |
| `workerNamespace` | Namespace for workers, plans, the worker Service and agents. It must exist and allow privileged Pods. Empty keeps them in the release namespace |
| `workerAdmission.enabled` | Opt in to a ValidatingAdmissionPolicy that limits operator-created Deployments to the worker shape (Kubernetes 1.30+) |
| `networkPolicy.workerEgress.enabled` | Opt in to a worker egress policy allowing only DNS and Prometheus (default `false`) |
| `networkPolicy.workerEgress.*Selector`, `prometheusPort` | Where DNS and Prometheus run. They must match every CoolingZone `telemetry.prometheusURL` |
| `serviceMonitor.enabled` | Create worker and managed-agent ServiceMonitors if Prometheus Operator is installed |
| `monitoring.prometheusRule.enabled` | Create the v1 alerts and recording rule. Requires `serviceMonitor.enabled` |
| `monitoring.grafanaDashboard.enabled` | Create the v1 dashboard as a ConfigMap or a `GrafanaDashboard` |

The canonical default uses Python 3.14. For the documented legacy-CA path, select
`image.tag: v1.1.0-py312` explicitly and retain TLS verification. The app version
is still 1.1.0. See [runtime compatibility](../../docs/v1/runtime.md#runtime-compatibility-with-legacy-cluster-cas).

Example values for a shared rack fan:

```yaml
extraResources:
  - apiVersion: pifanctl.jyje.online/v1
    kind: Fan
    metadata:
      name: rack-fan-01
    spec:
      nodeName: raspi-40
      hardware:
        rpigpio: {pin: 18, frequencyHz: 1000}
      control:
        curve:
          temperatureLow: 50
          temperatureHigh: 70
          dutyIdle: 0
          dutyStart: 30
          dutyMax: 100
          dutyDownStep: 5
        refreshIntervalSeconds: 5
        failsafeDuty: 100
        exitDuty: 100
  - apiVersion: pifanctl.jyje.online/v1
    kind: CoolingZone
    metadata:
      name: rack-a
    spec:
      fanRefs: [rack-fan-01]
      telemetry:
        source: prometheus
        prometheusURL: http://prometheus-operated.monitoring.svc:9090
        maxSampleAgeSeconds: 30
      nodeSelector:
        matchLabels:
          pifanctl.jyje.online/rack: a
```

For Argo CD, place this array in the operator Application's Helm values. Keep the
CR instances in GitOps and update them through the Application source.

CRDs in `crds/` are installed by Helm, but Helm does not upgrade or delete them.
The shared definitions also carry Argo CD `Prune=false,Delete=false` annotations
so automatic pruning or Application deletion cannot remove the cluster-wide API.

Operator replacement uses `Recreate` because leader-only readiness would block
a surge rollout. The worker keeps its last plan during operator replacement and
requests failsafe duty if the heartbeat expires. Multi-replica readiness and
availability during operator upgrades remain follow-up work; one replica is the supported configuration.

Review and apply schema upgrades explicitly. Namespace-scoped permissions create
workloads/config, publish Events and update the Lease. The operator patches CR
metadata/status, never user specs. Cluster scoped
CR Events are written in `default` using an additional Role granting only Event
creation there. Event publication failure is logged and retried without blocking
heartbeat renewal. There is
no Secret read, Node label write, namespace creation or CRD write permission.

Worker Pods are privileged/root with `/sys`, `/dev` and a shared host lock.
Operator/agents are non-root and receive no hardware access. Workers/agents have
no Kubernetes token. Privileged workloads need an explicitly suitable namespace
Pod Security policy. NetworkPolicy requires a CNI that enforces it. Ingress is
restricted; worker egress must reach DNS and the configured Prometheus endpoint.
Set `networkPolicy.workerEgress.enabled` to enforce that. A wrong selector blocks telemetry and
workers then request failsafe duty, so verify it on one Node first.
The DNS rule matches the cluster DNS Pods; clusters that resolve through NodeLocal DNSCache
need a matching rule. Selectors cannot be empty, so the policy never widens to all namespaces.
While workers stay privileged, a host escape bypasses any Pod NetworkPolicy, so treat this as
defense in depth and not as a security boundary (see issue 86).
Specify image digests via `image.tag` is not supported: use an immutable version
tag here; digest-based image configuration is a future packaging enhancement.

Remove Fans/zones from their desired configuration while the operator is still
running and wait for finalizers before uninstalling. An unreachable worker
deliberately blocks deletion. Never delete CRDs or force finalizers to claim
hardware safety.

## Argo CD lifecycle

Use the [declarative Application example](../../design/v1/examples/argocd.yaml).
Pin a published chart release tag or immutable commit. Configure
`PrunePropagationPolicy=background` and `PruneLast=true`: foreground pruning is
not a supported claim-retirement path because garbage collection
can remove a worker before its release acknowledgement.

Remove retired Fans from zone references and `extraResources` in the desired
GitOps configuration, then let Argo CD synchronize and prune. For complete
retirement, set `extraResources: []` first. Inventory CLI-created CRs belonging
to this installation as well; an empty array alone does not prove they are gone.
Wait for all associated Fan/CoolingZone finalizers, worker Deployments and Pods
to disappear while the operator remains Ready. Only then delete the operator
Application. The CRDs remain installed with their UIDs intact for other
installations and future reinstallations.

## Monitoring

Worker metrics use `pifanctl_worker_*` names labeled by node and fan. The headless
worker Service publishes unready endpoints so failsafe metrics remain scrapeable.
Set `serviceMonitor.enabled=true`, the monitoring selector labels, and
`networkPolicy.monitoringNamespaceSelector` for your Prometheus installation.
This works with reused agents as well as chart-managed agents.

```yaml
serviceMonitor:
  enabled: true
  labels: {release: prometheus}
monitoring:
  prometheusRule:
    enabled: true
    labels: {release: prometheus}
  grafanaDashboard:
    enabled: true
    mode: grafanaOperator      # or configMap for the Grafana sidecar
    namespace: monitoring
    instanceSelector:
      matchLabels: {dashboards: example}
```

| Alert | Fires when |
| --- | --- |
| `PifanctlFanNotReady` | A fan stays not ready for `fanNotReadyFor` (default 2m) |
| `PifanctlFanStalled` | Duty is requested and the tachometer reads 0 RPM for 5m |
| `PifanctlTachometerUnavailable` | A configured tachometer gives no reading for 10m |
| `PifanctlFanMissing` | A fan seen within the last hour stops reporting for 5m |
| `PifanctlWorkerMissing` | No worker reports any fan for 5m |
| `PifanctlNodeHot`, `PifanctlNodeCritical` | A node is above `warningTemperature` or `criticalTemperature` |
| `PifanctlTemperatureMissing` | No agent reports a temperature for 10m |
| `PifanctlAgentDown` | A managed agent is not scraped for 5m |

The alerts select the jobs created by this chart's ServiceMonitors, so several
installations do not mask each other. With `agent.mode=reuse` the temperature
alerts have no job selector. An installation without any Fan raises
`PifanctlWorkerMissing`, so enable the rules once a Fan exists. The stall and
tachometer alerts need `spec.feedback.tachometer`; without it, requested duty
does not prove that a fan turns. The operator's own metrics are not scraped: a
stopped operator shows up through workers that lose their heartbeat.

When moving from the legacy `pifanctl` chart, enable the new rules and dashboard
first, confirm that both receive data, then disable or remove the legacy ones. The
legacy controller alerts query metrics that v1 does not export.

When migrating an existing operator Deployment from RollingUpdate with
server-side apply, remove its old rollingUpdate settings atomically before
synchronizing the new chart:

```sh
kubectl -n YOUR_NAMESPACE patch deployment YOUR_RELEASE-operator \
  --type=merge -p '{"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}'
```

This replaces operator Pods; the worker retains its plan and heartbeat failsafe.

## Optional RPM feedback (1.1.0)

Existing values remain compatible. Add `spec.feedback.tachometer` to an existing
Fan in `extraResources` only when its input wiring has been verified. Omitting
feedback allocates no input and leaves PWM behavior unchanged. See the comments
in [values.yaml](values.yaml), the [complete values fixture](../../tests/fixtures/operator-tachometer-values.yaml),
and the [tachometer guide](../../docs/v1/tachometer.md) for defaults, Pi 4 backend
limits, metrics and explicit CRD upgrade/rollback steps.

Chart `version` and `appVersion` follow the application version, starting with
1.1.0. An empty `image.tag` uses `v1.1.0`; explicit image overrides remain valid.
The proposed 1.1.0 artifacts must be published before deployment.
