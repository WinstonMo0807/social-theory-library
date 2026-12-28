"""Historical integrity check using immutable Git objects and sealed receipts only.

No queries, draft text, account identities or scores are emitted. No checkout,
execution of historic sources, service import, trial reopening or admission.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TREES = (
    ("scholar-trial", "599243e81a6d4527d97234211acd4b0c71983ef0"),
    ("current-routes", "02de6f2205f41c68b9d58bcdfb26e2927067997f"),
    ("paired-trial", "83e1fd12c419b3165dbc8aa23bccd42685ae9435"),
    ("theory-four", "9dbd7daae911f1ac576feea926aad471176f8feb"),
)
PLANS = (
    "a922c7ac34fb8aa1a345bf7799794e4a3e14fe876788c5762424d44e300381c6",
    "3c039b391c5f3207ee1fd6c079eb12acb35339d1e5c99e3db71fa2f0d5af21b1",
    "39ed4ff7250a8db6a729120497807fe6503b69c335665eef48cfa82baecabf3f",
    "8af680d5fa1c2ae1b6c4721567155d6781b5a9cd77080670ba56bb05ff7f5e0c",
)
# Published in SCHOLAR_RESULTS, CURRENT_ROUTES, PAIRED_RESULTS and THEORY_REPLICATION.
SHARDS = (
    ("6bbb43b0dcfbe7a9110dd4c149f548610f2c5e6a480bf0d0de69a867743c2b95",
     "0ffbcb6c50d6123e1f3d9607023def6f68b29e36e17889af5831d0d270c63bc4"),
    ("d92a09d40891186f8e4277bb0ef14d69b9c28b22b7e78669cefb388c8f31d808",
     "7838f58f7e92eac863f0fd0a8b34d3e8a9be1de7a54a0ce251d7eb944d49158f"),
    ("ae9dc7e3b0cd2ffdd2dc149d29569a9baac81bda3ded7de7ec34391a6bb75b71",
     "1f1697bbcf7f90d828596ab9728adba046cb1f7ad03b316c58b15986690d2c3f"),
    ("f1db6ede61d96d35ac393564f759ee1481307c6e1562c054ae406dbc98401af7",
     "9360a27e7c0398d2e6bf3d07d92f42d7a21b51a5ba92d1d17384b5e6d45d2f14"),
)
CORE = "api/catalog/services/"
EVAL = "evals/weknora/"
PAIRED = ("paired_trial", "edition_trial", "edition_review", "companion_reading",
          "current_routes", "desk_packet", "outside", "diagnostics")


def need(ok, label):
    if not ok:
        raise ValueError(label)


def key(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def digest(path):
    need(not path.is_symlink() and path.is_file(), "missing_file")
    with path.open("rb") as stream:
        from hashlib import file_digest
        return file_digest(stream,"sha256").hexdigest()


def record(path, expected=None):
    need(not path.is_symlink() and path.is_file() and path.stat().st_size<=4*1024**2, "invalid_record")
    raw = path.read_bytes()
    need(expected is None or sha256(raw).hexdigest()==expected, "changed_record")
    return json.loads(raw)


def projected(rel):
    return (rel.endswith(".py") and rel.rsplit("/",1)[0]+"/" in
            {CORE, CORE+"retrieval/", EVAL})


def program(number, plan, first, files):
    """Recompute the historical nested pins with the original absolute keys."""
    protocol = plan["protocol"]
    need(1<=number<=4 and protocol["version"]==f"scholar-{number}", "wrong_protocol")
    scholar = EVAL+"scholar/"
    if number==1:
        return first
    if number==2:
        return key([protocol, PLANS[0], first, files[scholar+"edition_trial.py"],
                    files[scholar+"current_routes.py"]])
    paths = [scholar+name+".py" for name in PAIRED]
    paths.extend([CORE+"research/result_readings.py", CORE+"research/reading_candidates.py",
                  scholar+"exit_coverage.py"])
    paired = key([protocol, PLANS[0], PLANS[1], first, [files[k] for k in paths]])
    if number==3:
        return paired
    # The fourth registration replaced paired.RULE in its process context.
    extra = (scholar+"theory_replication.py", scholar+"paired_trial.py", scholar+"paired_review.py",
             EVAL+"contexts/session.py", EVAL+"contexts/batch_guard.py")
    return key([protocol, paired, *(files[k] for k in extra)])


def tree_hashes(root, archive, tree, check, cache):
    """Stream each distinct program blob once. Never import or run the archived tree."""
    def git(*args, **kw):
        check()
        return subprocess.check_output(["git","--no-replace-objects",*args], cwd=root,
                                       stderr=subprocess.DEVNULL, timeout=15, **kw)
    objects = (root/git("rev-parse","--git-path","objects").decode().strip()).resolve()
    env = dict(os.environ, GIT_OBJECT_DIRECTORY=str(archive/"objects"),
               GIT_ALTERNATE_OBJECT_DIRECTORIES=str(objects))
    paths = [CORE, EVAL, "apps/stl-operations-macos/route_desk.py",
             "apps/stl-operations-macos/chapter_thread_desk.py",
             "deploy/weknora/keyword/matrix_overlay.py"]
    blobs = {}
    for line in git("ls-tree","-r","-z",tree,"--",*paths,env=env).split(b"\0"):
        if not line:
            continue
        identity, name = line.decode().split("\t",1)
        if not name.endswith(".py"):
            continue
        mode,kind,oid = identity.split()
        need(kind=="blob" and mode in ("100644","100755"), "non_file")
        blobs[name] = oid
    missing = sorted(set(blobs.values())-cache.keys())
    for start in range(0,len(missing),16):
        batch = missing[start:start+16]
        data = git("cat-file","--batch", input=("\n".join(batch)+"\n").encode(),env=env)
        offset = 0
        for oid in batch:
            end = data.index(b"\n",offset)
            obj,kind,size = data[offset:end].decode().split()
            offset = end+1
            stop = offset+int(size)
            need(obj==oid and kind=="blob" and data[stop:stop+1]==b"\n","invalid_blob")
            cache[obj] = sha256(data[offset:stop]).hexdigest()
            offset = stop+1
        need(len(data)==offset,"unexpected_blob")
    return {name:cache[oid] for name,oid in blobs.items()}


def historical(root, archive, plans, check):
    from d2_scholar_plan import OLD, LIVE, V1, SHELF, SHA, PROBE, DIGEST, CURRENT_GRAPH, OLD_GRAPH, ROUTES
    original = record(OLD/"four-seal.json",V1)
    need(len(original)==29 and plans[0]["baseline"]==V1 and plans[0]["catalogue"]==ROUTES
         and plans[0]["graph"]==CURRENT_GRAPH and digest(SHELF)==SHA and digest(PROBE)==DIGEST,
         "different_original_study")
    graph = str(root/CORE/"retrieval/knowledge_graph.py")
    need(original.get(graph)==OLD_GRAPH, "unknown_graph")
    external = {}
    for name,expected in original.items():
        check()
        if not Path(name).is_relative_to(root):
            need(digest(Path(name))==expected,"changed_external_source")
            external[name] = expected
    separate = (OLD/"source_graph.py", OLD/"dtrial.py", OLD/"relations.json",
                LIVE/"index.json", LIVE/"local.py", LIVE/"private-engine")
    extras = ("deploy/weknora/keyword/matrix_overlay.py", "apps/stl-operations-macos/route_desk.py",
              "apps/stl-operations-macos/chapter_thread_desk.py")
    cache = {}
    outputs = []
    for number, ((label,tree),plan) in enumerate(zip(TREES,plans,strict=True),1):
        manifest = record(archive/f"manifest-{label}.json")
        need(manifest["output_tree"]==tree and digest(archive/f"d2-{label}.patch")==manifest["sha256"],
             "changed_recovery_point")
        files = tree_hashes(root,archive,tree,check,cache)
        actual = {name:external[name] if name in external else
                  files[str(Path(name).relative_to(root))] for name in original}
        need(actual=={**original,graph:CURRENT_GRAPH}, "baseline_mismatch")
        index = {str(p):external[str(p)] for p in separate}
        index.update({str(root/path):value for path,value in files.items() if projected(path) or path in extras})
        first = key([plans[0]["protocol"],V1,CURRENT_GRAPH,DIGEST,SHA,ROUTES,index])
        code = program(number,plan,first,files)
        outputs.append(dict(round=number,tree=tree,files=len(index),program=code==plan["code"]))
    return outputs


def verify_shard(folder, plan, stamp, binding, result_digest, number, fetch, check):
    """Tie each private answer to one slot without interpreting prompts or assigning relevance."""
    result = record(folder/"results.json", result_digest)
    seal = record(folder/"seal.json", result["seal"])
    questions = plan["batches"][number-1]
    need(seal==dict(plan=stamp, code=plan["code"], binding=binding[0],
                    identity=binding[1]["identity"], questions=questions, number=number),
         "different_shard")
    entries = result["entries"]
    need(len(entries)==24 and entries.keys()==record(folder/"queries.json",questions).keys(),
         "incomplete_questions")
    for qid,(handle,signature) in entries.items():
        check()
        need(re.fullmatch("[0-9a-f]{64}",handle) is not None,"bad_handle")
        item = fetch(handle)
        need(item["key"]==handle and item["digest"]==signature==key(item["body"]) and
             item["body"]["query"]==qid and item["body"]["seal"]==result["seal"],"different_reply")
    return set(entries)


def verify_trial(base, plan, number, check, verify_directory):
    folder = base/f"scholar-trial-{number}"
    verify_directory(folder)
    stamp = PLANS[number-1]
    path = folder/"bindings.json"
    binding = digest(path)
    data = record(path, binding)
    need(data["plan"]==stamp and data["identity"]==plan.get("identity",data["identity"]) and
         len(plan["batches"])==2 and len(set(plan["batches"]))==2, "different_binding")
    def fetch(handle):
        return record(base/"artifacts"/(handle+".json"))
    keys = set()
    for n,signature in enumerate(SHARDS[number-1],1):
        shard = folder/str(n)
        verify_directory(shard)
        keys.update(verify_shard(shard,plan,stamp,(binding,data),signature,n,fetch,check))
    need(len(keys)==48 and record(folder/"hypotheses.json",plan["labels"]).keys()==keys
         and data["bindings"].keys()==keys, "incomplete_trial")
    return len(keys)


def audit(base, archive, root, check, verify_directory):
    from d2_scholar_plan import SHA
    verify_directory(base)
    verify_directory(base/"artifacts")
    verify_directory(archive)
    plans = []
    for n,stamp in enumerate(PLANS,1):
        check()
        folder = base/f"scholar-trial-{n}"
        verify_directory(folder)
        plan = record(folder/"plan.json", stamp)
        need(plan["scope"]==SHA,"different_shelf")
        plans.append(plan)
    reports = historical(root,archive,plans,check)
    need(len(reports)==4 and all(row["program"] for row in reports),"unverified_program")
    for row,plan in zip(reports,plans,strict=True):
        row["verified_entries"] = verify_trial(base,plan,row["round"],check,verify_directory)
    check()
    return dict(version=1, history=reports, grades=None, current_access_verified=False,
                execution_authorized=False)


def main():
    from contexts.session import BASE, Probe, TrialGuard, desk
    desk.verify_directory(BASE)
    folder = Path(tempfile.mkdtemp(dir=BASE,prefix="sealed-trials-"))
    desk.verify_directory(folder)
    probe = Probe()
    root = Path(__file__).resolve().parents[3]
    print(folder.name,flush=True)
    try:
        with TrialGuard(folder,"sealed-trials",read=probe.read) as guard:
            report = audit(BASE,BASE/"restore-1798137118804707000",root,guard.check,desk.verify_directory)
        data = json.dumps(report,sort_keys=True).encode()
        with (folder/"verification.json").open("xb") as out:
            out.write(data)
        print("verified", [row["verified_entries"] for row in report["history"]], sha256(data).hexdigest())
        return 0
    except InterruptedError as exc:
        print("held",probe.pause_fields(exc))
        return 42
    except Exception as exc:
        print("unverified", type(exc).__name__)
        return 1


if __name__=="__main__":
    sys.exit(main())
