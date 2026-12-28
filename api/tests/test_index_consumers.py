"""Offline source inventory tests. No service imports or real process calls."""
import json
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from maintenance import index_consumers
    return index_consumers


def packages(api, audit):
    for name in audit.PACKAGES:
        (api/name).mkdir(parents=True)
    return api


def test_scan_handles_aliases_and_never_records_text(tmp_path, audit):
    api = packages(tmp_path, audit)
    (api/"reading/new.py").write_text(
        'from shadow import candidate_search as find\n'
        'class View:\n'
        '    async def get(self):\n'
        '        return find("do-not-log")\n')
    (api/"config/settings.py").write_text('url = os.getenv("MEILISEARCH_URL")')
    (api/"catalog/tests").mkdir()
    (api/"catalog/tests/bad.py").write_text("meili(")
    (api/"catalog/migrations").mkdir()
    (api/"catalog/migrations/history.py").write_text('meili()')
    (api/"distribution/index_backup.py").write_text('def run(): return _request("GET", "/version")')
    table = audit.scan(api, lambda:None)
    assert "do-not-log" not in json.dumps(table)
    assert len(table["files"]) == 3
    assert table["references"]["reading/new.py"]["sites"] == [["View.get",4,"candidate_search"]]
    assert table["references"]["distribution/index_backup.py"]["sites"] == [["run",1,"backup_request"]]
    delta = audit.compare(table, table)
    assert delta["unmapped"] == ["reading/new.py"]
    assert delta["same"] == 3 and delta["changed"] == []


@pytest.mark.parametrize("defect", ["link","parse","missing","hold"])
def test_partial_scans_do_not_pass(tmp_path, audit, defect):
    api = packages(tmp_path, audit)
    path = api/"reading/entry.py"
    def check():
        if defect=="hold":
            raise InterruptedError()
    if defect=="link":
        path.symlink_to(api/"other")
    else:
        path.write_text("meili(" if defect=="parse" else "meili()")
    with pytest.raises({"link":ValueError,"parse":SyntaxError,"missing":ValueError,"hold":InterruptedError}[defect]):
        audit.scan(tmp_path/"absent" if defect=="missing" else api, check)


@pytest.mark.parametrize("change", ["stable","missing","restart","moved"])
def test_inventory_binds_observed_release_and_refuses_churn(tmp_path, audit, monkeypatch, change):
    workspace = packages(tmp_path/"work",audit)
    deployed = packages(tmp_path/"native/release/api",audit)
    (workspace/"catalog/new.py").write_text('meili()')
    (deployed/"catalog/old.py").write_text('meili()')
    (workspace/"config/settings.py").write_text('x = "MEILISEARCH_URL"')
    (deployed/"config/settings.py").write_text('x = "MEILI_URL"')
    before = [dict(role=role, pid=i, cwd="release/api")
              for i,role in enumerate(("api","index","ingestion","worker","query","meilisearch"),1)]
    after = [dict(r) for r in before]
    if change=="missing":
        before.pop()
    if change=="restart":
        after[0]["pid"] = 60
    if change=="moved":
        after[0]["cwd"] = "another/api"
    sample = iter([before,after])
    monkeypatch.setattr(audit,"operating",lambda native:next(sample))
    def run():
        return audit.inventory(workspace,tmp_path/"native",lambda:None)
    if change!="stable":
        with pytest.raises(ValueError):
            run()
        return
    report = run()
    assert not report["loaded_code_verified"] and not report["retirement_approved"]
    delta = report["units"]["release/api"]["comparison"]
    assert delta["only_workspace"] == ["catalog/new.py"]
    assert delta["only_deployment"] == ["catalog/old.py"]
    assert delta["changed"] == ["config/settings.py"]
    assert delta["affected"] == ["catalog/new.py","catalog/old.py","config/settings.py"]
