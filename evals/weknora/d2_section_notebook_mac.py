"""All local, read-only. Compare the actual bundled cards with the independent note audit."""
import os
from collections import Counter
from pathlib import Path
from unittest.mock import patch


def exercise(root,view,inspect,deny,eds,reader,targets,page,check):
    from catalog.services.academic_reading import ensure
    import section_notebook_desk as local
    ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (local,local.sn)),"wrong_bundle")
    receipt=view.read(os.environ["SECTION_AUDIT"],os.environ["SECTION_SEAL"])
    ensure(receipt["units"]==page["checkpoint"] and receipt["review"]==view.last(view.REVIEW_LOG)["checkpoint"]
           and receipt["code"]==view.sha256(Path(local.sn.__file__).read_bytes()).hexdigest(),"different_review")
    counts=Counter()
    mode="section_notes"
    ensure(set(eds)=={r["id"] for r in inspect([],mode=mode)["shelf"]},"scope")
    deny(eds[:1],reader,mode=mode)
    deny(eds[:3],mode=mode)
    deny(eds[:1]*2,mode=mode)
    deny(eds[:1],mode=mode,decision={})
    deny(targets[:1],mode=mode)
    def scan(ed,query=""):
        seen={}
        req=dict(mode=mode,query=query)
        for _ in range(256):
            check()
            data=inspect([ed],**req)
            for row in data["blocks"]:
                ensure(row["id"] not in seen and row["proofs"],"unstable")
                seen[row["id"]]=row
            token=data.get("cursor")
            if not token:
                return seen
            cursor=[token[k] for k in ("ordinal","edition","stamp")]
            if not counts["tested_cursor"]:
                deny([ed],mode="units",cursor=cursor)
                deny([ed],mode=mode,query="换筛选",cursor=cursor)
                counts.update(tested_cursor=1)
            req["cursor"]=cursor
        raise ValueError("unbounded")
    for ed in eds:
        blocks=scan(ed)
        pages={k:row for k,row in receipt["pages"].items() if row["edition"]==ed}
        if not pages:
            ensure(not blocks,"partial_report")
            counts.update(incomplete=1)
            continue
        summaries={k for k,row in blocks.items() if "覆盖与缺口" in row["kind"]}
        ensure(summaries==pages.keys(),"different_pages")
        measures=sum((Counter(p["counts"]) for p in pages.values()),Counter())
        drafts={k:b for k,b in blocks.items() if " · 稿 " in b["kind"]}
        ensure(len(drafts)==measures["units"] and
               sum("作用分歧" in b["kind"] for b in drafts.values())==measures["changed"] and
               len(blocks)-len(summaries)-len(drafts)==measures["revisit"],"missing_items")
        for item in drafts.values():
            ensure("发言和证据作用均待核" in item["text"] and any("摘录" in r["role"] for r in item["proofs"]),
                   "unlabeled")
        for q in ("共用摘录","作用分歧","待补读"):
            filtered=scan(ed,q)
            expected={k for k,row in blocks.items() if k not in summaries and
                      (q in row["kind"]+row["text"] or any(q in r["role"] for r in row["proofs"]))}
            ensure(expected<=filtered.keys()<=blocks.keys() and not summaries&filtered.keys(),"filter")
            counts.update(filters=1)
        last=view.last
        with patch.object(view,"last",side_effect=lambda p: {} if p==view.REVIEW_LOG else last(p)):
            pending=scan(ed)
            ensure(set(pending)-summaries>=drafts.keys() and all(
                   "待复读" in pending[uid]["kind"] and "作用分歧" not in pending[uid]["kind"]
                   for uid in drafts),"unbound_opinion")
        counts.update(drafts=len(drafts),pages=len(summaries),revisit=measures["revisit"],
                      changed=measures["changed"])
    return dict(seal=os.environ["SECTION_SEAL"],counts=dict(counts))
