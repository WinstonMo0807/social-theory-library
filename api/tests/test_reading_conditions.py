from pathlib import Path
from types import SimpleNamespace
import json

import pytest


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import reading_conditions
    monkeypatch.setattr(reading_conditions, "time", SimpleNamespace(time=lambda: 1000))
    return reading_conditions


@pytest.fixture
def runtime(tmp_path):
    (tmp_path/"private").mkdir(mode=0o700)
    (tmp_path/"private/stl-edge").mkdir(mode=0o700)
    return tmp_path


def health(runtime, raw):
    path = runtime/"private/stl-edge/continuity-health.json"
    with path.open("x", encoding="utf-8") as f:
        f.write(raw)
    path.chmod(0o600)
    return path


def host(level="1", *, counter=True, swap="4942.81M", page=16384):
    data = (f"Mach Virtual Memory Statistics: (page size of {page} bytes)\n"
            "Pages wired down: 100.\nAnonymous pages: 500.\nPages occupied by compressor: 200.\n"
            + ("Swapouts: 999.\n" if counter else ""))
    ctl = {"kern.memorystatus_vm_pressure_level":level, "hw.memsize":str(24*2**30),
           "vm.swapusage":"total = 6144.00M  used = "+swap+"  free = 1201.19M  (encrypted)"}
    return SimpleNamespace(command=lambda cmd:data.encode(), sysctl=ctl.__getitem__)


@pytest.mark.parametrize("state,checked,expected",[
    ("current",641,"fresh"), ("prepared",1000,"fresh"), ("returned",999,"fresh"),
    ("current",640,"stale"), ("prepared",1001,"unknown"), ("failed",998,"failed"),
    ("current",True,"unknown"), ("failed",200,"stale"), ("other",999,"unknown"),
])
def test_continuity_matches_gate(panel, runtime, state, checked, expected):
    health(runtime,json.dumps(dict(state=state,checked_at=checked,extra="private note")))
    result=panel.observe(runtime,host())
    assert result["sync"]==expected and "private" not in str(result)
    assert result["pressure"]=="normal" and "admitted" not in result


@pytest.mark.parametrize("level,pressure",[("1","normal"),("2","warning"),("4","critical"),("","unknown")])
def test_monitor_keeps_pressure_when_counters_incomplete(panel,runtime,level,pressure):
    for mock in (host(level,counter=False),host(level,page=0),host(level,swap="not-reported")):
        assert panel.observe(runtime,mock)==dict(at=1000,sync="unknown",pressure=pressure,memory=None)


def test_scheduler_status_whitelist_and_ages(panel,monkeypatch,runtime):
    observed = dict(at=996,siteAge=415,site=False,lan=True,public=False,wx=[True,True],groups={"private":1})
    raw = dict(time=1000,protocol=21,mode="auto",apps=observed,events=["private"],
               storageError=False,registryError=False,archiveUnknown=False)
    report = panel.summary(raw,1000)
    assert report==dict(policy="auto",site=False,lan=True,public=False,foreground=True)
    assert panel.summary(dict(raw,time=989),1000) is None
    assert panel.summary(dict(raw,protocol=20),1000) is None
    assert panel.summary(dict(raw,storageError=True),1000)["policy"]=="unknown"
    assert panel.summary(dict(raw,mode="library",target="",until=1100),1000)["policy"]=="library"
    assert panel.summary(dict(raw,mode="library",target="",until=1000),1000)["policy"]=="other"
    assert panel.summary(dict(raw,apps=dict(observed,siteAge=416)),1000)==dict(
        policy="auto",site=False,foreground=True)
    assert panel.summary(dict(raw,apps=dict(observed,at=940)),1000)=={"policy":"auto"}
    monkeypatch.setattr(panel,"broker",lambda:None)
    assert panel.dashboard(runtime,host())["pressure"]=="normal"


@pytest.mark.parametrize("page", [4096,16384])
def test_history_stock_independent_of_swapouts(panel,runtime,page):
    a,b=[panel.observe(runtime,host(swap=x,page=page))["memory"] for x in ("4942.81M","80M")]
    assert a["room"]==b["room"]==24*2**30-800*page
    assert a["written"]==b["written"]==999*page
    assert a["stock"]>b["stock"]==80*2**20


@pytest.mark.parametrize("kind", ["symlink","oversize","broken","wrong_shape","not_private","directory"])
def test_unsafe_or_missing_health_is_unknown(panel,runtime,kind):
    payload = json.dumps(dict(state="current",checked_at=991))
    file=health(runtime,{"oversize":payload+" "*8192,"broken":"{","wrong_shape":"[]"}.get(kind,payload))
    if kind=="symlink":
        other=file.rename(file.with_suffix(".saved"))
        file.symlink_to(other)
    elif kind=="not_private":
        file.chmod(0o644)
    elif kind=="directory":
        file.rename(file.with_suffix(".saved"))
        file.mkdir(mode=0o700)
    result=panel.observe(runtime,host())
    assert result["sync"]=="unknown" and result["memory"]


def example_broker():
    rows = [dict(at=984+4*i, room=room, pressure=2 if i==2 else 1, swapouts=100+i)
            for i,room in enumerate((7800,6700,7680,8500,6600))]
    return dict(protocol=21,mode="auto",time=1000,system=dict(rows[-1],total=24576,swap=8160),
                history=rows,apps={},queue=[dict(lane="private")],active=None,
                status=dict(mlx=["private"],ollama=[],mlxBusy=True),
                storageError=False,registryError=False,archiveUnknown=False)


def test_past_samples_are_counts_not_permission(panel):
    report = example_broker()
    actual = panel.summary(report,1000)
    assert actual == dict(policy="auto",
        activity=dict(queued=1,loaded=1,active=False,mlxBusy=True),
        recent=dict(samples=5,seconds=16,above=3,low=6600,high=8500,warnings=1,written=4))
    report["system"]["swap"]=0
    assert panel.summary(report,1000)==actual
    report["active"]=dict(name="private")
    assert panel.summary(report,1000)["activity"]["active"] is True
    assert "private" not in str(panel.summary(report,1000))


@pytest.mark.parametrize("kind", ["other_boot","gap","repeat","bad_level","negative","bad_clock",
                                  "bad_order","float","huge","invalid_stock","missing","long","one",
                                  "wrong_tail","invalid_sample","stale"])
def test_recent_samples_fail_closed_without_losing_other_readings(panel,kind):
    report = example_broker()
    samples=report["history"]
    if kind=="other_boot": samples[1]["swapouts"]=0
    if kind=="gap": samples[0]["at"]=970
    if kind=="repeat": samples[0]["at"]=988
    if kind=="bad_level": samples[0]["pressure"]=True
    if kind=="negative": samples[3]["room"]=-1
    if kind=="bad_clock": samples[4]["at"]=1001
    if kind=="bad_order": samples[2]["at"]=981
    if kind=="float": samples[0]["room"]=7679.9
    if kind=="huge": samples[1]["room"]=24577
    if kind=="invalid_stock": samples[1]["swapouts"]=2**63
    if kind=="missing": samples[3].pop("room")
    if kind=="long": report["history"]=samples*37
    if kind=="one": report["history"]=samples[-1:]
    if kind=="wrong_tail": report["system"]["swapouts"]=900
    if kind=="invalid_sample": samples[3]=None
    if kind=="stale":
        for sample in samples+[report["system"]]:
            sample["at"]-=11
    summary=panel.summary(report,1000)
    assert "recent" not in summary and summary["policy"]=="auto"
    assert ("activity" in summary)==(kind!="stale")


@pytest.mark.parametrize("kind", ["unreachable","bad_queue","no_active","bad_active","nonbool","missing_list"])
def test_unavailable_models_are_never_reported_idle(panel,kind):
    report=example_broker()
    if kind=="unreachable": report["status"]["mlx"]=None
    if kind=="bad_queue": report["queue"]="private"
    if kind=="no_active": report.pop("active")
    if kind=="bad_active": report["active"]=False
    if kind=="nonbool": report["status"]["mlxBusy"]=0
    if kind=="missing_list": report["status"].pop("ollama")
    summary=panel.summary(report,1000)
    assert "activity" not in summary and summary["recent"]["samples"]==5
