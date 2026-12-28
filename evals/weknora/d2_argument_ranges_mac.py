"""Exercise both curator views using existing, read-only authorization and the real Swift DTOs."""
from collections import Counter
import os
from pathlib import Path
from unittest.mock import patch


def exercise(root,view,inspect,deny,eds,reader,targets,page,check):
    import argument_ranges_desk as spans
    from catalog.services.academic_reading import ensure
    ensure(all(Path(m.__file__).resolve().is_relative_to(root)
               for m in (spans,spans.paths,spans.ar,spans.speech)),"outside")
    source,report,*_=spans.current()
    audit=view.read(os.environ["RANGE_AUDIT"],os.environ["RANGE_SEAL"])
    ensure(source["checkpoint"]==audit["table"] and audit["units"]==page["checkpoint"] and
           audit["reading"]==view.current()[1]["checkpoint"] and audit["checked"].keys()==set(eds),"wrong_table")
    counts=Counter()
    for mode,pool in (("range_words",eds+targets),("range_paths",eds)):
        check()
        ensure({b["id"] for b in inspect([],mode=mode)["shelf"]}==set(pool),"different_shelf")
        deny(eds[:1],reader,mode=mode)
        deny(eds[:1]*2,mode=mode)
        deny(eds[:3],mode=mode)
        deny(["unknown"],mode=mode)
        deny(eds[:1],mode=mode,decision={})
        if mode=="range_paths":
            deny(targets[:1],mode=mode)
        changed=False
        for ix,ed in enumerate(pool,1):
            check()
            ids=set()
            data=inspect([ed],mode=mode)
            while True:
                for block in data["blocks"]:
                    ensure(block["id"] not in ids and any(x["role"]=="线索原句" for x in block["proofs"]),
                           "repeated")
                    ids.add(block["id"])
                    counts.update([mode])
                    if mode=="range_paths":
                        roles={x["role"] for x in block["proofs"]}
                        lines=block["text"].splitlines()
                        entries=[s for s in lines if s.startswith("稿 ")]
                        basis=[s.split("、") for s in lines if s.startswith("依据 ")]
                        ensure(len(entries)==len(basis)>0 and all(set(row)<=roles for row in basis),"no_basis")
                        counts.update(links=len(entries))
                        counts.update(steps=sum(x["role"].startswith("顺读") for x in block["proofs"]))
                        counts.update(elsewhere=sum(" · 前文" in s or " · 后文" in s for s in entries))
                tail=data.get("cursor")
                if not tail:
                    break
                cursor=[tail[k] for k in ("ordinal","edition","stamp")]
                if not changed:
                    deny([ed],mode=mode,query="其他",cursor=cursor)
                    deny([ed],mode="units" if ed in eds else "unit_links",cursor=cursor)
                    changed=True
                elif mode=="range_words":
                    break
                data=inspect([ed],mode=mode,cursor=cursor)
            if mode=="range_words":
                ensure(len(ids)>=min(6,report["books"][ed]["counts"]["wording"]),"missing_words")
            if ix%8==0:
                print("checked",mode,ix,flush=True)
        ensure(changed,"no_paging")
        inspect(pool[:2],mode=mode)
        phrase="后文" if mode=="range_paths" else "例外"
        for b in inspect(pool[:1],mode=mode,query=phrase)["blocks"]:
            ensure(phrase in b["kind"]+b["text"]+"".join(p["exact"] for p in b["proofs"]),"query")
        actor=view.current_operator
        def disallow_after_read(user):
            if disallow_after_read.called:
                raise PermissionError
            disallow_after_read.called=True
            return actor(user)
        disallow_after_read.called=False
        with patch.object(view,"current_operator",side_effect=disallow_after_read):
            deny(eds[:1],mode=mode)
    ensure(counts["links"]==audit["measures"]["paths"] and
           counts["range_paths"]==audit["radius"]["10"]["lines"] and
           counts["elsewhere"]==audit["measures"]["prior"]+audit["measures"]["later"],"missing_path")
    return dict(receipt=source["checkpoint"],counts=dict(counts))
