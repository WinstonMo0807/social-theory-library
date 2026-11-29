"""Even Django startup must be inside the model diagnostic's database guard."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import django
from django.db import connection
from django.db.backends.base.base import BaseDatabaseWrapper
import pytest


@pytest.mark.parametrize('endpoint_role', ['candidate', 'production_model_only'])
def test_startup_query_is_blocked_before_connection_or_model(monkeypatch, tmp_path, endpoint_role):
    path = Path(__file__).resolve().parents[2] / 'tools/evaluation/run_external_retrieval.py'
    spec = importlib.util.spec_from_file_location('external_diagnostic_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv('STL_CANDIDATE', 'mac-intelligence-20261117')
    monkeypatch.setattr(module, 'load_inputs', lambda root: ([], [], {}))
    monkeypatch.setattr(BaseDatabaseWrapper, 'ensure_connection',
                        lambda *args: pytest.fail('Startup escaped the database guard'))
    monkeypatch.setattr(django, 'setup', lambda: connection.ensure_connection())
    output = tmp_path / 'diagnostic'
    args = SimpleNamespace(evaluation_root=tmp_path, output=output, dimensions=1024,
                           embedding_artifact='fixture', reranker_artifact='fixture',
                           endpoint_role=endpoint_role)
    with pytest.raises(RuntimeError, match='never connect'):
        module.run(args)
    report = json.loads((output / 'report.json').read_text())
    assert report['status'] == 'failed' and report['completed'] == []
    assert report['inference_endpoint_role'] == endpoint_role
    assert report['production_touched'] is (endpoint_role == 'production_model_only')
    assert report['production_business_data_touched'] is False
    assert not list(output.glob('*.jsonl'))
