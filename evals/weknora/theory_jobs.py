"""Resumable, append-only private draft jobs. No business DB writes or publishing."""
import fcntl
import json
import os
from pathlib import Path
import time
from datetime import datetime

from catalog.models import Contribution
from catalog.services.retrieval import theory_compiler as tc, research_review as desk
from catalog.services.retrieval.weknora import require, Unavailable
from django.core.exceptions import ValidationError
from research_tasks import documents, locations, check_scope
from theory_local import array, schema, text


def responsibilities(item):
    query = Contribution.objects.filter(edition_id=item["edition"], approved=True,
                                        role__in=["author","chief_editor"]).select_related("person")
    return [dict(id=str(v.person_id),name=v.person.preferred_name,original=v.person.original_name,
                 role=v.role) for v in query.order_by("order","pk")]


class Archive:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700,exist_ok=True)
        require(not self.root.is_symlink() and self.root.stat().st_uid==os.getuid()
                and not self.root.stat().st_mode & 0o077)
        self.log=self.root/"jobs.jsonl"

    def __enter__(self):
        self.lock=(self.root/"writer.lock").open("a")
        try:
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except Exception:
            self.lock.close()
            raise
        return self

    def __exit__(self,*_):
        self.lock.close()

    def event(self, job, key, status, **attrs):
        row=dict(job=job,key=key,status=status,at=datetime.now().astimezone().isoformat(timespec="seconds"),**attrs)
        with self.log.open("a",encoding="utf8") as f:
            print(json.dumps(row,ensure_ascii=False),file=f,flush=True)
            os.fsync(f.fileno())

    def get(self, key):
        require(len(key)==64 and all(c in "0123456789abcdef" for c in key))
        path=self.root/(key+".json")
        require(not path.is_symlink())
        if not path.exists():
            return None
        obj=json.loads(path.read_bytes())
        require(obj["key"]==key and tc.identity(obj["body"])==obj["digest"])
        return obj["body"]

    def put(self, key, body):
        if self.get(key) is None:
            stage=self.root/(key+f".{time.time_ns()}.part")
            with stage.open("x",encoding="utf8") as f:
                json.dump(dict(key=key,digest=tc.identity(body),body=body),f,ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(stage,self.root/(key+".json"))
        require(self.get(key)==body)

    def step(self, job, key, fn, guard):
        guard()
        value=self.get(key)
        if value is not None:
            self.event(job,key,"reused")
            return value
        if (self.root/"PAUSE").exists():
            self.event(job,key,"paused")
            raise InterruptedError("operator hold")
        self.event(job,key,"started")
        try:
            value=fn()
            guard()
            self.put(key,value)
        except Exception as exc:
            self.event(job,key,"paused" if isinstance(exc,InterruptedError) else "failed",error=type(exc).__name__)
            raise
        self.event(job,key,"saved",digest=tc.identity(value))
        return value


def packet(generation, item, statuses, authors, words, guard):
    docs=documents(generation,item).filter(vector_ready=True).order_by("pk")
    rows=docs.values_list("pk","text","payload__pdf_page").iterator(chunk_size=128)
    counts,chosen=tc.scan(rows,words,guard)
    composite = False
    if len(chosen)<2:
        # Some projections hold a single printed line. Recover the *preceding*
        # punctuation from the immutable page, never append text to the quote.
        from catalog.models import RevisionPage
        pages=dict(RevisionPage.objects.filter(document_revision_id=item["rev"])
                   .values_list("page_number","text"))
        chunks=docs.values_list("pk","text","payload__pdf_page","start_offset",
                                "payload__source_start_offset").iterator(chunk_size=128)
        counts,chosen=tc.scan(tc.with_boundary(chunks,pages),words,guard)
        for c in chosen:
            c["at"]-=1
        counts["boundary_from_revision"]=True
        if len(chosen)<2:
            # A printed sentence can straddle multiple short discovery windows.
            # Use the page itself for the quote; its largest overlap only opens
            # the reader and nominates a *single* current discovery result.
            composite = True
            by_page = {}
            for pk,body,page,start,base in docs.values_list("pk","text","payload__pdf_page",
                    "start_offset","payload__source_start_offset").iterator(chunk_size=128):
                pos=int(base or 0)+int(start)
                by_page.setdefault(int(page),[]).append((str(pk),pos,pos+len(body)))
            metrics,chosen=tc.scan(((n,pages[n],n) for n in sorted(by_page)),words,guard)
            counts.update(eligible=metrics["eligible"], selected=len(chosen),page_windows=True)
            for c in chosen:
                a=c["at"]
                b=a+len(c["exact"])
                c["doc"]=max(by_page[c["page"]],key=lambda seg:min(b,seg[2])-max(a,seg[1]))[0]
    require(counts["read"]==item["kw"]==item["vec"] and len(chosen)>=2)
    cards=[]
    from catalog.services.discovery_projection import validate_discovery_results
    for first in range(0,len(chosen),32):
        guard()
        batch=chosen[first:first+32]
        refs=[dict(id=c["doc"],source_revision=item["revision"]) for c in batch]
        live=validate_discovery_results("passages",refs,statuses)
        positions={r["id"]:(r,l) for r,l in locations(live,statuses,{item["edition"]:item})}
        for c in batch:
            row,loc=positions[c["doc"]]
            cards.append(tc.bind(item,c,row,loc,page_text=pages[c["page"]] if composite else None))
    require(len({c["id"] for c in cards})==len(cards))
    return dict(edition=item,authors=authors,policy=tc.VERSION,counts=counts,cards=cards)


def verify_cards(packets, statuses, guard, *, depth=None):
    current={p["edition"]["edition"]:p["edition"]["revision"] for p in packets}
    for p in packets:
        cards=p["cards"][:depth]
        for n in range(0,len(cards),48):
            guard()
            entries={c["id"]:c for c in cards[n:n+48]}
            proofs=desk.live_proofs(entries,current,statuses)
            require(proofs.keys()==entries.keys() and all(proofs[k]["exact"]==v["exact"] for k,v in entries.items()))


def draft(source, model, guard, note):
    cards=source["cards"][:8]
    data=dict(book=source["edition"]["title"],
              passages=[dict(i=i,body=tc.compact(c["exact"])) for i,c in enumerate(cards,1)])
    block=schema(dict(i={"type":"integer","enum":list(range(1,len(cards)+1))},
                      term=text(12),claim=text(78),role={"type":"string","enum":list(tc.ROLES)},
                      voice={"type":"string","enum":list(tc.VOICES)}))
    shape=schema(dict(title=text(45),blocks=array(block,2),check=text(55)))
    for attempt in range(3):
        guard()
        try:
            extra="" if not attempt else "上次结果结构不符。两个编号必须不同，论断完整具体，术语必须在对应原文内。"
            raw=model.generate(tc.PROMPT+extra,data,shape,400,seed=185+attempt)
            return tc.article(source,raw,model.digest)
        except (ValueError, KeyError, TypeError, RuntimeError, Unavailable, ValidationError) as error:
            note(type(error).__name__,attempt)
            if attempt==2:
                raise

