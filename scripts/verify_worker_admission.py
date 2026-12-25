#!/usr/bin/env python3
"""Check the worker admission policy against the worker the operator generates.

Runs on a disposable kind cluster only. It installs the chart's policy and RBAC, then acts as
the operator ServiceAccount: the generated worker must be admitted on create and update, and
every tampered copy must be denied by the rule meant for it.

    kind create cluster --name admission
    python scripts/verify_worker_admission.py --context kind-admission
"""
import argparse
import copy
import json
import pathlib
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sources'))

from pifanctl.topology.operator import worker_deployment, worker_name  # noqa: E402

RELEASE, OPERATOR_NS, WORKER_NS = 'check', 'pifanctl', 'pifanctl-workers'
OPERATOR = f'system:serviceaccount:{OPERATOR_NS}:{RELEASE}-operator'
IMAGE = 'ghcr.io/jyje/pifanctl:v0.0.0-admission'
# No such Node exists, so the real create below never starts a Pod.
NODE = 'admission-missing-node'


def generated(owner_uid='00000000-0000-0000-0000-000000000001'):
    worker = worker_name(NODE)
    owner = {'apiVersion': 'v1', 'kind': 'Namespace', 'name': WORKER_NS, 'uid': owner_uid}
    return worker_deployment(WORKER_NS, 'check', NODE, '00000000-0000-0000-0000-000000000002', NODE,
                             worker + '-plan', IMAGE, owner, OPERATOR_NS)


def tampered():
    """Return {name: (deployment, expected message)}.

    Each copy differs from the worker in one way and is valid for the API. Validation runs
    before the policy, so an invalid copy would be rejected without testing a rule.
    """
    cases = {}

    def case(label, message, change):
        item = generated(); pod = item['spec']['template']['spec']
        change(item, pod, pod['containers'][0])
        assert item != generated(), label
        cases[label] = (item, message)

    def pod_field(field, value, message='Pod must not set fields'):
        case('pod ' + field, message, lambda d, p, c: p.update({field: value}))

    def container_field(field, value, message='container must not set fields', label=None):
        case(label or 'container ' + field, message, lambda d, p, c: c.update({field: value}))

    other = {'name': 'other', 'image': IMAGE}
    case('second container', 'exactly one container', lambda d, p, c: p['containers'].append(other))
    pod_field('initContainers', [other], 'init containers')
    # The API itself rejects a host network Pod whose port has no equal host port.
    def host_network(d, p, c): p['hostNetwork'] = True; c['ports'][0]['hostPort'] = 9103
    case('pod hostNetwork', 'share the host', host_network)
    for field in ('hostPID', 'hostIPC'):
        pod_field(field, True, 'share the host')
    pod_field('automountServiceAccountToken', True, 'ServiceAccount token')
    pod_field('serviceAccountName', 'default')
    pod_field('nodeName', 'other-node')
    pod_field('priorityClassName', 'system-node-critical')
    pod_field('runtimeClassName', 'other')
    pod_field('shareProcessNamespace', True)
    pod_field('imagePullSecrets', [{'name': 'other'}])
    pod_field('hostAliases', [{'ip': '127.0.0.1', 'hostnames': ['prometheus']}])
    pod_field('dnsConfig', {'nameservers': ['192.0.2.1']})
    pod_field('securityContext', {'runAsUser': 0}, 'Pod security context')
    pod_field('securityContext', {'sysctls': [{'name': 'kernel.msgmax', 'value': '1'}]}, 'Pod security context')

    hook = {'exec': {'command': ['sh', '-c', 'true']}}
    container_field('lifecycle', {'postStart': hook}, label='postStart hook')
    container_field('lifecycle', {'preStop': hook}, label='preStop hook')
    container_field('startupProbe', hook)
    container_field('args', ['--help'])
    container_field('workingDir', '/etc/pifanctl')
    container_field('envFrom', [{'secretRef': {'name': 'other'}}], label='envFrom Secret')
    container_field('envFrom', [{'configMapRef': {'name': 'other'}}], label='envFrom ConfigMap')
    container_field('stdin', True)

    for label, image in (('other tag', 'ghcr.io/jyje/pifanctl:v0.0.1'), ('longer tag', IMAGE + '-x'),
                         ('foreign image', 'docker.io/library/busybox:latest')):
        container_field('image', image, 'configured pifanctl image', label)

    command = generated()['spec']['template']['spec']['containers'][0]['command']
    for label, value in (('other program', ['sh', '-c', 'true']), ('extra argument', command + ['--verbose']),
                         ('other plan file', [*command[:9], '/tmp/plan.json', *command[10:]]),
                         ('option in place of the UID', [*command[:7], '--help', *command[8:]])):
        container_field('command', value, 'worker command', label)
    container_field('command', [*command[:5], 'other-node', *command[6:]], 'pinned to the Node', 'command for another Node')

    def unpinned(d, p, c):
        terms = p['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']
        terms.append({'matchExpressions': [{'key': 'kubernetes.io/os', 'operator': 'Exists'}]})
    case('second node term', 'pinned to the Node', unpinned)
    case('no affinity', 'pinned to the Node', lambda d, p, c: p.update(affinity=None))

    node_name = generated()['spec']['template']['spec']['containers'][0]['env'][0]
    for label, env in (
            ('extra variable', [node_name, {'name': 'PYTHONPATH', 'value': '/etc/pifanctl'}]),
            ('variable from a Secret', [{'name': 'NODE_NAME', 'valueFrom': {'secretKeyRef': {'name': 'x', 'key': 'y'}}}]),
            ('variable from a ConfigMap', [{'name': 'NODE_NAME', 'valueFrom': {'configMapKeyRef': {'name': 'x', 'key': 'y'}}}]),
            ('renamed variable', [{**node_name, 'name': 'PYTHONPATH'}])):
        container_field('env', env, 'environment variable', label)

    container_field('ports', [{'name': 'status', 'containerPort': 9103, 'hostPort': 9103}], 'host port', 'host port')
    for field in ('livenessProbe', 'readinessProbe'):
        container_field(field, hook, 'HTTP probes', field + ' with exec')
        container_field(field, {'httpGet': {'path': '/', 'port': 80, 'host': '192.0.2.1'}}, 'HTTP probes',
                        field + ' to another host')

    context = generated()['spec']['template']['spec']['containers'][0]['securityContext']
    for label, value in (('added capability', {**context, 'capabilities': {'add': ['SYS_ADMIN']}}),
                         ('writable root', {**context, 'readOnlyRootFilesystem': False}),
                         ('other user', {**context, 'runAsUser': 1})):
        container_field('securityContext', value, 'container security context', label)

    def mount(label, index, **change):
        case(label, 'generated paths', lambda d, p, c: c['volumeMounts'][index].update(change))
    mount('ConfigMap over the application', 0, mountPath='/app')
    mount('ConfigMap subPath', 0, subPath='plan.json')
    mount('writable ConfigMap mount', 0, readOnly=False)
    mount('host /dev at another path', 2, mountPath='/mnt')
    mount('mount propagation', 1, mountPropagation='Bidirectional')

    def volume(label, index, value):
        case(label, 'own plan ConfigMap', lambda d, p, c: p['volumes'].__setitem__(index, value))
    volume('another ConfigMap', 0, {'name': 'config', 'configMap': {'name': 'other'}})
    volume('ConfigMap items', 0, {'name': 'config', 'configMap': {
        'name': worker_name(NODE) + '-plan', 'items': [{'key': 'plan.json', 'path': 'x'}]}})
    volume('Secret volume', 0, {'name': 'config', 'secret': {'secretName': 'other'}})
    volume('host root', 1, {'name': 'sys', 'hostPath': {'path': '/', 'type': 'Directory'}})
    volume('host path below /dev', 2, {'name': 'dev', 'hostPath': {'path': '/dev/mem', 'type': ''}})
    volume('created host path', 1, {'name': 'sys', 'hostPath': {'path': '/sys', 'type': 'DirectoryOrCreate'}})
    return cases


def merge_patch(item):
    """The operator updates with a merge patch, which replaces lists as a whole."""
    return {'spec': {'template': {'spec': copy.deepcopy(item['spec']['template']['spec'])}}}


class Cluster:
    def __init__(self, context):
        if not context.startswith('kind-'):
            raise SystemExit('refusing to run outside a disposable kind cluster')
        self.base = ['kubectl', '--context', context, '--request-timeout=20s']

    def run(self, *args, body=None, check=True):
        result = subprocess.run([*self.base, *args], input=body, text=True, capture_output=True, timeout=60)
        if check and result.returncode:
            raise SystemExit(f'kubectl {" ".join(args)} failed: {result.stderr}')
        return result

    def apply(self, *items):
        self.run('apply', '-f', '-', body=yaml.safe_dump_all(items))

    def create(self, item, dry_run=True):
        flags = ['--dry-run=server'] if dry_run else []
        return self.run('create', *flags, '--as', OPERATOR, '-f', '-', body=yaml.safe_dump(item), check=False)

    def update(self, item):
        return self.run('patch', 'deployment', item['metadata']['name'], '-n', WORKER_NS, '--as', OPERATOR,
                        '--dry-run=server', '--type=merge', '-p', json.dumps(merge_patch(item)), check=False)


def rendered():
    output = subprocess.run(
        ['helm', 'template', RELEASE, str(ROOT / 'charts/pifanctl-operator'), '-n', OPERATOR_NS,
         '--set', f'workerNamespace={WORKER_NS},workerAdmission.enabled=true,image.tag={IMAGE.rsplit(":", 1)[1]}',
         '-s', 'templates/admission.yaml', '-s', 'templates/rbac.yaml'],
        check=True, capture_output=True, text=True).stdout
    items = [i for i in yaml.safe_load_all(output) if i]
    for item in items:
        if item['kind'] in ('Role', 'RoleBinding'): item['metadata'].setdefault('namespace', OPERATOR_NS)
    return items


def verify(cluster):
    account = {'apiVersion': 'v1', 'kind': 'ServiceAccount',
               'metadata': {'name': f'{RELEASE}-operator', 'namespace': OPERATOR_NS}}
    namespaces = [{'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': n}} for n in (OPERATOR_NS, WORKER_NS)]
    cluster.apply(*namespaces, account, *rendered())
    cases, failures = tampered(), []

    # A new policy is enforced after a short delay.
    probe, _ = cases['foreign image']
    for _ in range(30):
        if 'ValidatingAdmissionPolicy' in cluster.create(probe).stderr: break
        time.sleep(1)
    else:
        raise SystemExit('the policy was never enforced')

    def check(label, result, message=None):
        denied = 'ValidatingAdmissionPolicy' in result.stderr
        good = result.returncode == 0 if message is None else denied and message in result.stderr
        print(('ok    ' if good else 'FAIL  ') + label)
        if not good: failures.append(f'{label}: {result.stderr.strip() or "admitted"}')

    # Garbage collection removes an object whose owner does not exist, so the stored worker
    # needs a real cluster-scoped one. The Fan CRD is not installed here.
    uid = cluster.run('get', 'namespace', WORKER_NS, '-o', 'jsonpath={.metadata.uid}').stdout
    check('generated worker, create', cluster.create(generated(uid), dry_run=False))
    check('generated worker, update', cluster.update(generated()))
    restarted = generated()
    restarted['spec']['template']['metadata']['annotations'] = {'kubectl.kubernetes.io/restartedAt': 'now'}
    check('worker with a restart annotation, create', cluster.create({**restarted, 'metadata': {
        **restarted['metadata'], 'name': worker_name('second')}, 'spec': json.loads(
            json.dumps(restarted['spec']).replace(worker_name(NODE), worker_name('second')))}))
    renamed = generated(); renamed['metadata']['name'] = 'other'
    check('other name, create', cluster.create(renamed), 'generated worker name')
    with ThreadPoolExecutor(4) as pool:
        results = pool.map(lambda case: (cluster.create(case[0]), cluster.update(case[0])), cases.values())
        for (label, (_, message)), (created, updated) in zip(cases.items(), results):
            check(label + ', create', created, message)
            check(label + ', update', updated, message)
    # Only the operator is limited: the same object is fine for the cluster administrator.
    admin = copy.deepcopy(probe); admin['metadata']['name'] = 'admin'
    check('foreign image as administrator', cluster.run('create', '--dry-run=server', '-f', '-',
                                                        body=yaml.safe_dump(admin), check=False))
    warnings = json.loads(cluster.run('get', 'validatingadmissionpolicy', '-o', 'json').stdout)['items']
    for policy in warnings:
        for warning in policy.get('status', {}).get('typeChecking', {}).get('expressionWarnings', []):
            failures.append(f"type warning {warning['fieldRef']}: {warning['warning']}")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--context', required=True, help='a kind-* kubectl context')
    failures = verify(Cluster(parser.parse_args().context))
    for failure in failures: print('\n' + failure, file=sys.stderr)
    print(f'{len(failures)} failures')
    raise SystemExit(bool(failures))


if __name__ == '__main__':
    main()
