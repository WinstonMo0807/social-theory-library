import json
from pathlib import Path
from unittest.mock import patch

import pytest

from maintenance import survey_readback as readback,serial_review


def test_measure_only_the_own_compiler_group():
    output=("22 125 /path with space/swift-frontend\n"
            "23 300 /different/swift-frontend\n22 26 /bin/builder\n")
    with patch.object(serial_review.subprocess,"check_output",return_value=output):
        assert serial_review.sample(22)==(151,1)
        assert serial_review.sample(8)==(0,0)


def record(tmp_path,monkeypatch,**changes):
    monkeypatch.setattr(readback,"BASE",tmp_path)
    name="scholar-desk-example"
    folder=tmp_path/name
    folder.mkdir(mode=0o700)
    (folder/"survey").mkdir(mode=0o700)
    path=folder/"metrics.json"
    data=dict(mode="survey-package",binary="a"*64,human=None,published=False,counts=dict(editions=58),
              program=readback.sha(Path(readback.verify_survey.__file__)))
    data.update(changes)
    with path.open("x") as out:
        json.dump(data,out)
    path.chmod(0o600)
    return name,readback.key(data)


def test_source_and_package_must_not_share_receipts(tmp_path,monkeypatch):
    name,key=record(tmp_path,monkeypatch)
    folder,report=readback.seed(name,key,"a"*64)
    assert folder==tmp_path/name/"survey" and report["mode"]=="survey-package"
    for binary in (None,"b"*64):
        with pytest.raises(ValueError,match="wrong_control"):
            readback.seed(name,key,binary)


@pytest.mark.parametrize("changes",[{"program":readback.PREVIOUS[2]},{"mode":"survey-source"},
                                      {"published":True},{"human":False},{"counts":{"editions":57}}])
def test_no_reclassification_of_historical_or_incomplete_check(tmp_path,monkeypatch,changes):
    name,key=record(tmp_path,monkeypatch,**changes)
    with pytest.raises(ValueError,match="wrong_control"):
        readback.seed(name,key,"a"*64)


def test_do_not_load_an_app_from_a_different_directory(tmp_path,monkeypatch):
    root=tmp_path/"STL-Review.app/Contents/Resources"
    monkeypatch.setattr(readback,"BASE",tmp_path)
    monkeypatch.setenv("DEST",str(tmp_path))
    monkeypatch.setenv("ST",str(tmp_path))
    with patch.object(readback.subprocess,"run") as check,pytest.raises(ValueError,match="wrong_bundle"):
        readback.signed_binary(root)
    check.assert_not_called()
