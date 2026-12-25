"""The generated worker and the admission policy must describe the same shape.

The rules run in a real API server in CI (scripts/verify_worker_admission.py). These checks
are the part that needs no cluster.
"""
import importlib.util
import pathlib
import shutil

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_worker_admission', ROOT / 'scripts/verify_worker_admission.py')
check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)


@pytest.fixture(scope='module')
def validations():
    if not shutil.which('helm'): pytest.skip('helm is not installed')
    return next(i for i in check.rendered() if i['kind'] == 'ValidatingAdmissionPolicy')['spec']['validations']


def test_every_rule_has_a_tampered_worker(validations):
    messages = {message for _, message in check.tampered().values()} | {'generated worker name'}
    for rule in validations:
        assert any(message in rule['message'] for message in messages), rule['message']
    for message in messages:
        assert any(message in rule['message'] for rule in validations), message


def test_policy_allows_every_field_the_operator_generates(validations):
    pod = check.generated()['spec']['template']['spec']
    rules = {rule['message']: rule['expression'] for rule in validations}
    for item, message in ((pod, 'a worker Pod must not set fields that the operator does not generate'),
                          (pod['containers'][0], 'a worker container must not set fields that the operator does not generate')):
        for field in item: assert f"'{field}'" in rules[message]


def test_only_a_disposable_cluster_is_accepted():
    with pytest.raises(SystemExit, match='disposable'): check.Cluster('microk8s')
