"""The chart's dashboard and alerts must only refer to what this release exports."""
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from pifanctl.metrics import AgentMetrics
from pifanctl.topology.worker import Worker

CHART = Path('charts/pifanctl-operator')
DASHBOARD = CHART / 'dashboards' / 'pifanctl.json'
ENABLED = ('--set', 'serviceMonitor.enabled=true',
           '--set', 'monitoring.prometheusRule.enabled=true',
           '--set', 'monitoring.grafanaDashboard.enabled=true')
# `pifanctl:...` recording rules and `pifanctl-...` job names do not match.
METRIC = re.compile(r'\bpifanctl_[a-z0-9_]+')


def helm(*args):
    return subprocess.run(['helm', 'template', 'test', str(CHART), '-n', 'system', *args],
                          capture_output=True, text=True)


def render(*args):
    result = helm(*args)
    assert result.returncode == 0, result.stderr
    return [item for item in yaml.safe_load_all(result.stdout) if item]


def one(objects, kind):
    found = [item for item in objects if item['kind'] == kind]
    assert len(found) == 1, kind
    return found[0]


def rules(*args):
    spec = one(render(*ENABLED, *args), 'PrometheusRule')['spec']
    return {rule.get('alert', rule.get('record')): rule for group in spec['groups'] for rule in group['rules']}


def dashboard_expressions():
    board = json.loads(DASHBOARD.read_text())
    queries = [target['expr'] for panel in board['panels'] for target in panel['targets']]
    return queries, [variable['query']['query'] for variable in board['templating']['list']
                     if variable['type'] == 'query']


def exported_metrics():
    """Names from the registries the chart's ServiceMonitors scrape. The legacy
    controller and the unscraped operator registry are left out on purpose."""
    names = set()
    for registry in (AgentMetrics('node').registry, Worker('node', mock=True).registry):
        for family in registry.collect():
            names.add(family.name + '_total' if family.type == 'counter' else family.name)
    return names


def test_monitoring_is_opt_in():
    kinds = {item['kind'] for item in render()}
    assert not kinds & {'PrometheusRule', 'GrafanaDashboard'}
    assert not any('dashboard' in item['metadata']['name'] for item in render())


def test_every_referenced_metric_is_exported():
    queries, variables = dashboard_expressions()
    expressions = queries + variables + [rule['expr'] for rule in rules().values()]
    referenced = {name for expression in expressions for name in METRIC.findall(expression)}
    assert referenced, 'the check found nothing to verify'
    assert referenced - exported_metrics() == set()


def test_read_errors_are_exported_before_the_first_failure():
    registry = AgentMetrics('node').registry
    assert registry.get_sample_value('pifanctl_temperature_read_errors_total', {'node': 'node'}) == 0


def test_dashboard_queries_do_not_expose_one_series_per_pod():
    queries, _ = dashboard_expressions()
    aggregated = re.compile(r'^(max|min|sum)( by \([a-z, ]+\))? ?\(')
    assert [query for query in queries if not aggregated.match(query)] == []


def test_alerts_select_the_jobs_of_this_installation():
    alerts = rules('--set', 'workerNamespace=hardware')
    worker = 'job="test-operator-worker", namespace="hardware"'
    agent = 'job="test-operator-agent", namespace="hardware"'
    for name, rule in alerts.items():
        selector = worker if name.startswith(('PifanctlFan', 'PifanctlWorker', 'PifanctlTachometer')) else agent
        assert selector in rule['expr'], name
    monitors = [item for item in render(*ENABLED, '--set', 'workerNamespace=hardware')
                if item['kind'] == 'ServiceMonitor']
    services = {item['metadata']['name'] for item in render() if item['kind'] == 'Service'}
    # A ServiceMonitor job is named after its Service.
    assert {item['metadata']['name'] for item in monitors} == services


def test_reused_agents_keep_temperature_alerts_without_a_job_selector():
    alerts = rules('--set', 'agent.mode=reuse')
    assert 'PifanctlAgentDown' not in alerts
    assert alerts['PifanctlNodeHot']['expr'] == 'max by (node) (pifanctl_node_temperature_max_celsius{}) > 75'
    assert 'job="test-operator-worker"' in alerts['PifanctlFanNotReady']['expr']


def test_alerts_require_the_service_monitors():
    result = helm('--set', 'monitoring.prometheusRule.enabled=true')
    assert result.returncode != 0
    assert 'serviceMonitor.enabled' in result.stderr


def test_config_map_dashboard_embeds_the_packaged_json():
    objects = render('--set', 'monitoring.grafanaDashboard.enabled=true')
    config = next(item for item in objects if item['metadata']['name'] == 'test-operator-dashboard')
    assert config['metadata']['labels']['grafana_dashboard'] == '1'
    assert json.loads(config['data']['pifanctl-v1.json']) == json.loads(DASHBOARD.read_text())


def test_grafana_operator_dashboard_can_live_in_another_namespace():
    objects = render('--set', 'monitoring.grafanaDashboard.enabled=true',
                     '--set', 'monitoring.grafanaDashboard.mode=grafanaOperator',
                     '--set', 'monitoring.grafanaDashboard.namespace=observability',
                     '--set', 'monitoring.grafanaDashboard.folder=Hardware')
    board = one(objects, 'GrafanaDashboard')
    assert board['metadata']['namespace'] == 'observability'
    assert board['spec']['folder'] == 'Hardware'
    assert json.loads(board['spec']['json'])['uid'] == 'pifanctl-v1'


def test_dashboard_does_not_collide_with_the_legacy_one():
    legacy = json.loads(Path('charts/pifanctl/dashboards/pifanctl.json').read_text())
    board = json.loads(DASHBOARD.read_text())
    assert board['uid'] != legacy['uid']
    assert board['title'] != legacy['title']


@pytest.mark.parametrize('value', ['monitoring.grafanaDashboard.mode=sidecar',
                                   'monitoring.prometheusRule.fanNotReadyFor=soon'])
def test_invalid_monitoring_values(value):
    assert helm('--set', value).returncode != 0
