"""Recover the last controlled batch in an isolated journal. Never generate or repeat an audit."""
from argparse import ArgumentParser
from pathlib import Path
import tempfile
from unittest.mock import patch

from books import reading_loop as loop
from contexts import session
from d2_discourse_plan import BASE, desk, key, safe, sha, valid


class Cut(Exception):
    """Distinct from a genuine stop request or pressure signal."""


def first_series(check,store,active):
    """Replay three actual consecutive receipts, keeping any merged inputs strictly in memory."""
    fetch = active.fetch
    rows = []
    cursor = active.pointer["checkpoint"]
    expected = active.state["plan"]
    valid(active.state["stage"]=="ready" and active.state["rounds"]>=3,"no_series")
    while len(rows)<3:
        check()
        record = fetch(cursor)
        loop.check_private(record)
        valid(record["start"]==active.start,"different_start")
        cursor = record["previous"]
        step = record["state"]
        if step["stage"]!="ready":
            continue
        prior = fetch(step["control"])
        done = fetch(prior["completion"])
        intent = fetch(done["session"])
        source = fetch(intent["plan"])
        loop.validate_plan(source)
        valid(step["plan"]==expected and loop.heads(fetch(expected))==loop.heads(done)
              and intent["batches"]==1 and done["disposition"]=="advanced","not_consecutive")
        loop.validate_completion(fetch,intent["plan"],source,prior["completion"],1)
        loop.control_delta(fetch,source,prior["completion"],done,prior)
        expected = intent["plan"]
        rows.append((prior["completion"],done))
    rows.reverse()
    source = fetch(expected)
    target = source["order"][0]
    valid(loop.first_batches(source,fetch,check,3)==3,"not_combinable")
    steps = [r["steps"][0] for _,r in rows]
    before = fetch(source["source"])
    now = rows[-1][1]
    via = loop.shelf_session.combine(before,[target],{target["book"]:steps[-1]["after"]},fetch,check)
    valid(via==fetch(now["source"]) and loop.heads(now)==loop.current_heads(),"wrong_combination")

    # This adapter retains hypothetical entries in its data dictionary, never forwarding put().
    memory = loop.verify_session.Control(store,"unused",before)
    read = loop.compile_book.fetcher(memory)
    idea = dict(fetch(rows[0][1]["session"]),batches=3)
    memory.put(key(idea),idea)
    merged = dict(now,session=key(idea),steps=steps,calls=sum(r["calls"] for _,r in rows))
    memory.put(key(merged),merged)
    loop.validate_completion(read,expected,source,key(merged),3)
    handle = loop.invoke(check,memory,loop.verify_session.run,key(merged))
    delta = loop.control_delta(read,source,key(merged),merged,read(handle))
    check()
    valid(desk.last(BASE/active.name)==active.pointer and loop.current_heads()==loop.heads(now)
          and store.get(key(merged)) is None and store.get(handle) is None,"modified_live_state")
    proof = dict(rehearsal=True,method="cached-first-series",receipts=[uid for uid,_ in rows],
                 program=loop.fingerprint(),verifier=sha(Path(__file__)),source=now["source"],
                 next_capacity=loop.first_batches(fetch(active.state["plan"]),fetch,check,3),
                 historical_project_ms=[r["project_ms"] for _,r in rows],
                 control_ms=read(handle)["elapsed_ms"],reproduced_delta=delta,
                 publication=False,academic_acceptance=None,model_calls=0)
    store.put(key(proof),proof)
    valid(fetch(key(proof))==proof,"lost_proof")
    print("series",key(proof),delta,proof["historical_project_ms"],proof["control_ms"],
          proof["next_capacity"],flush=True)


def run(check,store,start,*,series=False):
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","database_not_readonly")
    active = loop.Journal(store,start)
    if series:
        return first_series(check,store,active)
    fetch = active.fetch
    state = active.state
    valid(state["stage"]=="ready" and state["rounds"]>0,"need_controlled_batch")
    reference = fetch(state["control"])
    receipt = reference["completion"]
    intent = fetch(fetch(receipt)["session"])
    plan_id,batches = intent["plan"],intent["batches"]
    plan,next_plan = fetch(plan_id),fetch(state["plan"])
    loop.validate_plan(plan)
    loop.validate_plan(next_plan)
    finished = loop.validate_completion(fetch,plan_id,plan,receipt,batches)
    delta = loop.control_delta(fetch,plan,receipt,finished,reference)
    valid(finished["projections"]==1 and
          loop.current_heads()==loop.heads(finished)==loop.heads(next_plan),"stale_session")
    # Substitute only the directory for the rehearsal pointer. Source checks use the real heads.
    directory = Path(tempfile.mkdtemp(prefix="reading-handoff-",dir=BASE))
    desk.verify_directory(directory)
    print("rehearsal",directory.name,flush=True)

    class Private(loop.Journal):
        def __init__(self):
            with patch.object(loop,"BASE",directory):
                super().__init__(store,start)

        def save(self,**stage):
            check()
            with patch.object(loop,"BASE",directory):
                super().save(**stage)
            if stage["stage"] in ("control","audit"):
                raise Cut(stage["stage"])

    journal = Private()
    journal.save(stage="reading",plan=plan_id,rounds=state["rounds"]-1,batches=batches)
    for stage,completion in (("control",receipt),("audit",None)):
        try:
            loop.drive(check,store,journal,0,completion=completion)
        except Cut as exc:
            valid(str(exc)==stage,"wrong_interruption")
        else:
            raise ValueError("cut_not_observed")
        del journal
        check()
        journal = Private()
        valid(journal.state["stage"]==stage and journal.state["completion"]==receipt,
              "missing_handoff")
    # The fresh control must agree with the original before reusing the same immutable audit.
    repeated = journal.state["control"]
    after = fetch(repeated)
    valid(loop.control_delta(fetch,plan,receipt,finished,after)==delta and
          {k:v for k,v in after.items() if k!="elapsed_ms"}==
          {k:v for k,v in reference.items() if k!="elapsed_ms"},"different_control")
    journal.save(**dict(journal.state,stage="plan",audit=next_plan["audit"]))
    outcome = loop.drive(check,store,Private(),0)
    end = Private()
    valid(end.state==dict(state,control=repeated) and outcome["verified"]==1
          and outcome["issued"]==0 and outcome["receipt_calls"]==finished["calls"],
          "different_queue")
    check()
    valid(desk.last(BASE/active.name)==active.pointer and loop.current_heads()==loop.heads(next_plan),
          "moved")
    proof = dict(rehearsal=True,program=sha(Path(__file__)),original=state["control"],repeated=repeated,
                 verified=key(outcome),publication=False,academic_acceptance=None,model_calls=0,
                 reproduced_delta=delta,plan=state["plan"])
    store.put(key(proof),proof)
    valid(fetch(key(proof))==proof,"lost_proof")
    print("handoff",key(proof),delta,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan",required=True)
    cli.add_argument("--first-series",action="store_true")
    args = cli.parse_args()
    safe(lambda:session.protected("validate-foreground-handoff",False,
                                 lambda c,s:run(c,s,args.plan,series=args.first_series)))
