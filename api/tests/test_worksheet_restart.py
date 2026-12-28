"""Version history must survive the loss of the local third acknowledgment."""
from pathlib import Path

import pytest

from .test_ordered_wiki import page


@pytest.fixture
def run(tmp_path,monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from corrections import restart
    sheet,ref=page()
    all_off=sheet.render(list(sheet.blocks))
    versions=[all_off,sheet.render(),sheet.render([ref]),sheet.render()]
    def call(mode):
        def stop():
            raise InterruptedError("simulated")
        return restart.simulate(tmp_path,versions,mode,lambda:None,stop)
    with pytest.raises(InterruptedError):
        call("interrupt")
    return call


def test_new_process_resumes_without_recreating_old_versions(run,tmp_path):
    from corrections.restart import Journal
    old={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    assert len(old)==8 and Journal(tmp_path).read(3,"verified") is None
    assert run("recover")==["recovered","written","complete","complete","complete"]
    assert all((tmp_path/k).read_bytes()==v for k,v in old.items())
    files={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    assert run("verify")==["complete","complete"]
    assert len(files)==12 and files=={p.name:p.read_bytes() for p in tmp_path.iterdir()}


@pytest.mark.parametrize("fault",["v1-intent.json","v2-verified.json","v3-intent.json","simulated-1.json"])
def test_faulty_private_simulation_record_refuses_reconstruction(run,tmp_path,fault):
    (tmp_path/fault).write_text('{"version": 1}')
    with pytest.raises((KeyError,ValueError)):
        run("recover")
    assert not (tmp_path/"v4-intent.json").exists()


def test_journal_rejects_ambiguous_or_linked_key(run,tmp_path):
    from corrections.restart import Journal
    j=Journal(tmp_path)
    for n,k in ((0,"intent"),(True,"verified"),(1,"../other")):
        with pytest.raises(ValueError):
            j.read(n,k)
    (tmp_path/"v3-verified.json").symlink_to(tmp_path/"v2-verified.json")
    with pytest.raises(ValueError,match="bad_receipt"):
        run("recover")
