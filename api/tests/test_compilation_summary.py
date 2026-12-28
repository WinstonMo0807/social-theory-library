from pathlib import Path
import pytest


@pytest.fixture
def panel(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import compilation_status
    monkeypatch.setattr(compilation_status,"local_runtime",lambda:None)
    return compilation_status


def test_monitoring_exposes_counts_only_and_never_adopts_stale_reviews(panel,tmp_path):
    def save(phase,tag,**values):
        panel.append(tmp_path,phase+".status.jsonl",dict(state=panel._PRIVATE[phase][0],
                     counts={"compared":3,"private_note":"sensitive"},checkpoint=tag*64,**values))
    save("context-reread","a")
    save("context-retry","b",original="a"*64)
    save("context-claims","c",parent="b"*64)
    monitor = panel.status(tmp_path)
    assert not monitor["busy"] and "sensitive" not in str(monitor) and "a"*64 not in str(monitor)
    assert monitor["reports"]["context-retry"]["counts"]==dict(compared=3,incomplete=0,pending=0)
    assert monitor["reports"]["context-claims"]["state"]=="private_receipt"
    save("context-reread","d")
    status = panel.status(tmp_path)
    for phase in ("context-retry","context-claims"):
        assert status["reports"][phase]["state"]=="stale_reading"
        assert not status["reports"][phase]["counts"]
    with pytest.raises(ValueError):
        panel.record(tmp_path,"context-claims","snapshot",{"drafts":3})


@pytest.mark.parametrize("pressure,room,reason",[
    ("normal",7637,"headroom"),("warning",10240,"pressure"),("critical",None,"pressure"),
    (None,6800,"unavailable"),("normal",None,"unavailable")])
def test_independent_scan_record_is_not_the_outer_guard_or_a_live_job(panel,tmp_path,pressure,room,reason):
    folder=tmp_path/"discourse-1"
    folder.mkdir(mode=0o700)
    panel.append(folder,"scan-reserve.jsonl",dict(stage="scan-remaining",pressure=pressure,room_mib=room,
                 reason=reason,limit_mib=7680,private_text="never shown"))
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="headroom",room_mib=7639))
    result=panel.status(tmp_path)
    inner=result["reports"]["scan-guard"]
    assert not result["busy"] and "never shown" not in str(result)
    assert result["reports"]["reading-guard"]["counts"]=={"room_mib":7639}
    assert inner["state"]=="guard_"+reason and inner["counts"]["threshold_mib"]==7680
    assert inner["counts"].get("room_mib")==room


@pytest.mark.parametrize("fault",[dict(stage="other"),dict(pressure="unexpected"),dict(room_mib=True),
                                  dict(limit_mib=0),dict(room_mib=7680),dict(reason="pressure")])
def test_invalid_scan_record_does_not_set_a_guard_reason(panel,tmp_path,fault):
    folder=tmp_path/"discourse-1"
    folder.mkdir(mode=0o700)
    row=dict(stage="scan-remaining",pressure="normal",room_mib=7599,limit_mib=7680,reason="headroom")
    panel.append(folder,"scan-reserve.jsonl",dict(row,**fault))
    with pytest.raises(ValueError,match="scan gate"):
        panel.status(tmp_path)


def test_deferred_work_is_historical_not_a_live_process(panel,tmp_path):
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="swap",swap_mib="5309.62",
                 limit_mib="5020.25",step="untrusted string"))
    data = panel.status(tmp_path)
    record = data["reports"]["reading-guard"]
    assert record["state"]=="guard_swap" and not data["busy"] and "untrusted" not in str(data)
    assert record["counts"]=={"swap_mib_hundredths":530962,"limit_mib_hundredths":502025}
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="other",swap_mib="NaN"))
    with pytest.raises(ValueError):
        panel.status(tmp_path)


@pytest.mark.parametrize("reason,cause,expected",[
    ("headroom",None,"headroom"), ("swap","recent_writes","recent_writes"),
    ("pressure","headroom","headroom"), ("idle_or_budget","continuity","continuity"),
    ("swap","untrusted","swap"), ("swap","cumulative_writes","cumulative_writes"),
    ("swap","net_growth","net_growth"), ("site_health_pending",None,"idle_or_budget")])
def test_historical_pressure_causes_are_scoped(panel,tmp_path,reason,cause,expected):
    panel.append(tmp_path,"context-session.deferred.jsonl",
                 dict(reason=reason,cause=cause,room_mib=7210,step="untrusted"))
    record=panel.status(tmp_path)["reports"]["reading-guard"]
    assert record["state"]=="guard_"+expected
    assert record["counts"]=={"room_mib":7210} and "untrusted" not in str(record)
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="pressure",room_mib=True))
    with pytest.raises(ValueError,match="invalid headroom"):
        panel.status(tmp_path)


@pytest.mark.parametrize("bad",[True,-1,1001,"8",2**63])
def test_pause_panel_only_displays_sane_host_write_counts(panel,tmp_path,bad):
    entry=dict(reason="idle_or_budget",cause="not_idle",total_out_bytes=1000,recent_out_bytes=20)
    panel.append(tmp_path,"context-session.deferred.jsonl",entry)
    record=panel.status(tmp_path)["reports"]["reading-guard"]
    assert record["state"]=="guard_in_use" and record["counts"]==dict(total_out_bytes=1000,recent_out_bytes=20)
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(entry,recent_out_bytes=bad))
    with pytest.raises(ValueError,match="invalid swapout"):
        panel.status(tmp_path)


@pytest.mark.parametrize("second",[True,11,-1,"8"])
def test_invalid_private_counts_are_not_exposed_as_progress(panel,tmp_path,second):
    panel.append(tmp_path,"book-compilation.status.jsonl",dict(state="private_compilation",checkpoint="0"*64,
                 counts=dict(lines=10,first=10,second=second)))
    with pytest.raises(ValueError):
        panel.status(tmp_path)


def _sample(panel,root,**kw):
    root.mkdir(mode=0o700,exist_ok=True)
    data=dict(stage="compiled-sources",checks=57,rows=12,low_room_mib=3980,high_room_mib=9800,
              start_swap_mib="5014.81",end_swap_mib="5006.8",out_bytes=20774912)
    from unittest.mock import patch
    with patch.object(panel.time,"time",return_value=kw.pop("at",8)):
        panel.append(root,"batch-guard.jsonl",dict(data,**kw))


def test_resource_digest_separates_observed_writes_and_decreasing_stock(panel,tmp_path):
    root=tmp_path/"discourse-1"
    _sample(panel,root,at=4,out_bytes=0)
    _sample(panel,root,at=5,private_text="never shown")
    _sample(panel,root,at=6,stage="scholar-4-scans",low_room_mib=100)
    _sample(panel,tmp_path/"scholar-trial-4",at=7,stage="scholar-4",out_bytes=0,low_room_mib=7811)
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="headroom",room_mib=7000))
    result=panel.status(tmp_path)
    rows=result["reports"]
    assert set(rows)=={"reading-guard","reading-sample","scholar-four-sample"}
    assert not result["busy"] and "never shown" not in str(result)
    assert rows["reading-guard"]["state"]=="guard_headroom"
    assert rows["reading-sample"]==dict(at=5,state="observed_resources",
        counts=dict(low_room_mib=3980,start_swap_mib_hundredths=501481,end_swap_mib_hundredths=500680,
                    out_bytes=20774912,checks=57))
    assert rows["scholar-four-sample"]["counts"]["out_bytes"]==0
    assert rows["scholar-four-sample"]["counts"]["low_room_mib"]==7811


@pytest.mark.parametrize("fault",[dict(checks=0),dict(low_room_mib=False),dict(high_room_mib=20),
    dict(start_swap_mib="-1"),dict(end_swap_mib="500.876"),dict(rows=58),dict(rows=0),
    dict(start_swap_mib=None),dict(at=0),dict(out_bytes=True),dict(out_bytes=-1),dict(at=2**63)])
def test_invalid_resource_receipt_cannot_imply_a_good_run(panel,tmp_path,fault):
    _sample(panel,tmp_path/"discourse-1",**fault)
    with pytest.raises(ValueError):
        panel.recent_resources(tmp_path)


@pytest.mark.parametrize("parent",[True,False])
def test_resource_history_rejects_symlinks(panel,tmp_path,parent):
    target=tmp_path/"other"
    _sample(panel,target)
    folder=tmp_path/"scholar-trial-4"
    if parent:
        folder.symlink_to(target)
    else:
        folder.mkdir(mode=0o700)
        (folder/"batch-guard.jsonl").symlink_to(target/"batch-guard.jsonl")
    with pytest.raises(ValueError):
        panel.recent_resources(tmp_path)


def test_resource_history_is_bounded_and_does_not_promote_other_jobs(panel,tmp_path):
    root=tmp_path/"discourse-1"
    _sample(panel,root)
    _sample(panel,root,stage="scan-remaining",extra="x"*66000)
    _sample(panel,root,stage="scholar-4")
    assert panel.recent_resources(tmp_path)=={}
    _sample(panel,root)
    assert set(panel.recent_resources(tmp_path))=={"reading-sample"}


def test_bad_observation_does_not_hide_a_guard_stop(panel,tmp_path):
    _sample(panel,tmp_path/"discourse-1",out_bytes=-1)
    panel.append(tmp_path,"context-session.deferred.jsonl",dict(reason="pressure"))
    reports=panel.status(tmp_path)["reports"]
    assert set(reports)=={"resource-error","reading-guard"}
    assert reports["reading-guard"]["state"]=="guard_pressure"
    assert reports["resource-error"]["state"]=="resource_unavailable"


def test_question_preparation_does_not_imply_a_ranking(panel,tmp_path):
    _sample(panel,tmp_path/"discourse-1",at=5,stage="scholar-5-qualify",private_text="omitted")
    _sample(panel,tmp_path/"discourse-1",at=6,stage="scholar-5-bind")
    _sample(panel,tmp_path/"scholar-trial-5",at=7,stage="scholar-5-qualify")
    states=panel.status(tmp_path)["reports"]
    assert set(states)=={"scholar-five-preparation-sample"}
    assert states["scholar-five-preparation-sample"]["at"]==5
    assert "omitted" not in str(states)


def test_fifth_trial_load_is_separate_from_prior_and_supplement(panel,tmp_path):
    _sample(panel,tmp_path/"discourse-1",at=4,stage="scholar-5-qualify")
    _sample(panel,tmp_path/"scholar-trial-4",at=3,stage="scholar-4")
    _sample(panel,tmp_path/"scholar-trial-5",at=5,stage="scholar-5",low_room_mib=2305)
    _sample(panel,tmp_path/"scholar-trial-5",at=6,stage="scholar-5-scans",low_room_mib=2222)
    states=panel.recent_resources(tmp_path)
    assert len(states)==3 and states["scholar-four-sample"]["at"]==3
    assert states["scholar-five-sample"]["counts"]["low_room_mib"]==2305
    assert all(v["state"]=="observed_resources" for v in states.values())
