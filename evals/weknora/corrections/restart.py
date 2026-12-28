"""Process-loss exercise with the existing disk journal and an offline transport.

Persist only receipts and content hashes. Never instantiate a network client or
mix this test with the journal of a real page.
"""
from argparse import ArgumentParser
from collections import defaultdict
import os
from pathlib import Path
import re
from tempfile import mkdtemp

import d2_ordered_native as native
from d2_discourse_plan import guarded, safe, key, valid, sha
from d2_scholar_trial import limited
from d2_unseen import BASE, desk, freeze


class Journal(native.Journal):
    """A continuing sequence must allow the sender to check revision n+1."""
    def path(self, number, kind):
        desk.verify_directory(self.home)
        valid(type(number) is int and number>0 and kind in ("intent","verified"),"bad_key")
        path=self.home/f"v{number}-{kind}.json"
        valid(not path.is_symlink() and (not path.exists() or
              (path.is_file() and path.stat().st_uid==os.getuid() and not path.stat().st_mode&0o077)),
              "bad_receipt")
        return path


def reconstitute(check,store,audit):
    report=store.get(audit)
    valid(key(report)==audit,"changed_audit")
    pages,current=native.current(check,report)
    items,access,manifest,stages,preview,events,held,fresh=native.pilot.sources(check)
    selected,=report["series"]
    item=items[selected["index"]-1]
    valid(item["access"]=="public" and events==report["events"] and preview==report["preview"],"moved")
    records,versions=native.pilot.reopen(item,access,manifest,stages,check)
    sheet,=(p for p in versions[-1] if p.spec==pages[-1]["spec"])
    valid(sheet.render(held)==pages[-1],"unavailable")
    dependencies=defaultdict(set)
    for record in records:
        for entry in record["entries"]:
            uid=entry["unit"]["id"]
            if uid in sheet.blocks:
                for ref in entry["selected"]:
                    dependencies[ref["ref"]["id"]].add(uid)
    shared=sorted(dependencies,key=lambda k:(-len(dependencies[k]),k))
    excerpt=next(k for k in shared if len(dependencies[k])>1 and
                 sheet.graph.affected([k])==dependencies[k] and len(dependencies[k])<len(sheet.blocks))
    removed=dependencies[excerpt]
    changed=sheet.render(held|{excerpt})
    valid(all((text in changed["draft"]["content"])==(uid not in removed)
              for uid,text in sheet.blocks.items()),"unrelated_text")
    def recheck():
        check()
        current()
        fresh()
    recheck()
    return [*pages,changed,pages[-1]],recheck


def simulate(home,versions,mode,recheck,interrupt):
    """No server content on disk. Bind reconstructed in-memory rows to all earlier hashes."""
    from tests.test_citation_changes import Native
    desk.verify_directory(home)
    journal=Journal(home)
    def file(i):
        return home/f"simulated-{i}.json"
    def stamp(row):
        return dict(version=row["version"],row=key(row))
    class Offline(Native):
        def apply(self,spec,content,n):
            valid(mode!="verify" and n==(3 if mode=="recover" else len(self.rows)) and
                  content==versions[n]["draft"]["content"] and spec==versions[n]["spec"],"unexpected_send")
            row=super().apply(spec,content,n)
            freeze(file(n+1),stamp(row))
            if mode=="interrupt" and n==2:
                valid(journal.read(3,"intent") and not journal.read(3,"verified"),"not_pending")
                interrupt()
                raise AssertionError("interrupt did not exit")
            return row

    remote=Offline()
    count={"interrupt":0,"recover":3,"verify":4}[mode]
    valid({p.name for p in home.glob("simulated-*")}=={file(i+1).name for i in range(count)},
          "wrong_start")
    for i,version in enumerate(versions[:count]):
        row=Native.apply(remote,version["spec"],version["draft"]["content"],i)
        path=file(i+1)
        valid(not path.is_symlink() and path.is_file() and native.read(path)==stamp(row),"changed_remote")
    if mode=="recover":
        valid(journal.read(3,"intent") and not journal.read(3,"verified"),"not_interrupted")
    result=native.write_series(versions,journal,remote,recheck)
    expected=["complete","complete"]
    if mode=="recover":
        expected=["recovered","written","complete",*expected]
    valid(result==expected and len(remote.rows)==4 and
          all(journal.read(i,k) for i in range(1,5) for k in ("intent","verified")),"wrong_recovery")
    return result


def execute(check,store,args):
    watch,budget=limited(store,check)
    valid(re.fullmatch("[0-9a-f]{64}",args.audit),"invalid_audit")
    versions,fresh=reconstitute(watch,store,args.audit)
    proof=dict(offline=True,audit=args.audit,versions=[key(v) for v in versions],
               counts=[len(v["draft"]["dependencies"]) for v in versions],
               program=[sha(Path(f)) for f in (__file__,native.__file__,native.adopted.__file__)])
    if args.mode=="interrupt":
        valid(args.home is None,"new_directory_only")
        home=Path(mkdtemp(dir=BASE,prefix="wiki-restart-"))
        freeze(home/"scope.json",proof)
    else:
        valid(args.home and re.fullmatch("wiki-restart-[a-z0-9_]+",args.home),"private_directory")
        home=BASE/args.home
        desk.verify_directory(home)
        scope=home/"scope.json"
        valid(not scope.is_symlink() and native.read(scope)==proof,"different_series")
    print(home.name,proof["counts"],flush=True)
    def interrupt():
        # Only this foreground simulator exits. No real transport, credentials or writes.
        print("simulated version 3 committed before local acknowledgment",flush=True)
        os._exit(75)
    results=simulate(home,versions,args.mode,fresh,interrupt)
    fresh()
    budget.measure(4,"restart")
    receipt=dict(scope=key(proof),states=results,files={p.name:sha(p) for p in home.glob("v*-*.json")},
                 simulated={p.name:sha(p) for p in home.glob("simulated-*.json")})
    valid(len(receipt["files"])==8 and len(receipt["simulated"])==4,"receipt_count")
    if args.mode=="verify":
        previous=native.read(home/"recover.json")
        valid(all(previous[k]==receipt[k] for k in ("scope","files","simulated")),"repeated_write")
    print(args.mode,freeze(home/(args.mode+".json"),receipt),results,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("mode",choices=("interrupt","recover","verify"))
    cli.add_argument("audit")
    cli.add_argument("--home")
    args=cli.parse_args()
    safe(lambda:guarded("worksheet-restart",lambda check,store:execute(check,store,args)))
