"""Compiled hints are not scholarly judgments. No external calls in these tests."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as Obj
from uuid import UUID

import pytest

from catalog.services.retrieval import compiled_evidence as ce
from catalog.services.retrieval.weknora import Unavailable


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import compilation_trial, compilation_review
    return compilation_trial, compilation_review


def public_sources():
    def row(key, page, node, text):
        source = Obj(access="public",generation="generation",document=key,
                     scope="one",edition="edition",revision=str(UUID(int=3)),
                     revision_checksum="checksum",asset=str(UUID(int=4)),
                     anchor=str(UUID(int=100+page)),anchor_hash="current",
                     text_hash=sha256(text.encode()).hexdigest(),
                     segments=[dict(start=10,end=10+len(text),page_number=page,node_id=node)])
        return source,text
    return dict(a=row("a",1,"n1","开头。作者认为这种解释仅仅适用于本地市场的交换条件。"),
                b=row("b",2,"n2","开头。另一项调查中市场的含义不同，不能直接拿来比较。"))


def test_compiled_uses_are_not_inheritance_or_attribution(trial):
    _, review = trial
    sources = public_sources()
    artifact = ce.compile_edition(sources,{"市场"},lambda:None)
    assert len(artifact["cards"]) == 2 and artifact["topics"][0]["relation"]=="parallel_use"
    assert len(ce.inputs(artifact)) == 3
    assert all(c["attribution"]=="unresolved" and c["status"]=="pending" for c in artifact["cards"])
    rows = review.inspect(artifact, sources)
    assert rows[0]["start"]==13
    links = {"市场":[r["address"] for r in rows]}
    doc = review.checklist(artifact,rows,links)
    assert "第 1 页" in doc and "作者认为这种" not in doc
    assert review.impact(links,{rows[1]["address"]}) == ["市场"]
    assert review.impact(links,{"other"}) == []


@pytest.mark.parametrize("changed",["exact","end","revision","address","stance","status"])
def test_reject_bad_or_promoted_cards(trial, changed):
    _, review = trial
    sources = public_sources()
    artifact = ce.compile_edition(sources,{"市场"},lambda:None)
    artifact["cards"][0][changed] = 15 if changed=="end" else "wrong"
    with pytest.raises(Unavailable):
        review.inspect(artifact,sources)


def test_scopes_cannot_be_mixed_or_privately_compiled():
    for key in ("access","scope","revision","document","text_hash"):
        sources = public_sources()
        setattr(sources["b"][0],key,"other")
        with pytest.raises(Unavailable):
            ce.compile_edition(sources,{"市场"},lambda:None)


def test_query_vector_reused_and_only_source_ids_returned():
    sources = public_sources()
    artifact = ce.compile_edition(sources,{"市场"},lambda:None)
    c,d,paths = ce.shadow_leads(artifact,[1,0],[[1,0],[0,1],[1,0]],[],[])
    assert c==["a","b"] and d==c and set(paths)<=sources.keys()
    assert ce.verified_documents(["交换"],sources)==["a"]
    with pytest.raises(Unavailable):
        ce.shadow_leads(artifact,[1,0],[[1,0]],[],[])


def test_full_claim_span_and_revision_must_match(trial):
    compare,_ = trial
    src,text = public_sources()["a"]
    span = Obj(document_revision_id=src.revision,start_offset=13,end_offset=17,
               page_number=1,original_text=text[3:7],is_stale=False)
    assert compare.contains(src,text,span)
    for field,bad in [("page_number",2),("original_text","假"),("end_offset",300),
                      ("is_stale",True),("document_revision_id","old")]:
        assert not compare.contains(src,text,Obj(**{**vars(span),field:bad}))


def test_duplicate_windows_share_one_lookup_but_keep_all_documents(trial):
    _, review = trial
    sources = public_sources()
    src,text = sources["a"]
    sources["c"] = (Obj(**{**vars(src),"document":"c","anchor":str(UUID(int=203))}),text)
    artifact = ce.compile_edition(sources,{"市场"},lambda:None)
    assert artifact["eligible_sentences"]==2
    assert artifact["cards"][0]["documents"] == ["a","c"]
    assert len(review.inspect(artifact,sources))==2


def test_a_topic_link_never_establishes_influence(trial, monkeypatch):
    _, review = trial
    sources = public_sources()
    artifact = ce.compile_edition(sources,{"市场"},lambda:None)
    seen = []
    monkeypatch.setattr(review,"revalidate_public",lambda rows,g: seen.extend(rows))
    _,links = review.topics(artifact,sources,None,lambda:None)
    assert len(links["市场"])==2 and sorted(seen)==["a","b"]
    artifact["topics"][0]["relation"] = "influence"
    with pytest.raises(Unavailable):
        review.topics(artifact,sources,None,lambda:None)


def test_cross_page_anchor_binds_excerpt_to_segment(trial):
    _, review = trial
    sources = public_sources()
    source,text = sources["a"]
    source.segments.insert(0,dict(page_number=20,start=11,end=12,node_id="start"))
    source.segments[1]["page_number"]=21
    value="序\n"+text
    source.text_hash=sha256(value.encode()).hexdigest()
    sources["a"]=(source,value)
    artifact=ce.compile_edition(sources,{"市场"},lambda:None)
    refs = review.inspect(artifact,sources)
    assert any(r["page"]==21 and r["start"]==13 for r in refs)


def test_published_claim_requires_every_span_in_scope_and_returns_roles(trial,monkeypatch):
    compare,_=trial
    sources=public_sources()
    s,text=sources["a"]
    one=Obj(document_revision_id=s.revision,start_offset=13,end_offset=17,
            page_number=1,original_text=text[3:7],is_stale=False)
    two=Obj(**vars(one))
    s.work="book"
    claim=Obj(title="市场交易",proposition="本地安排",status="published")
    rows=[Obj(curated_claim_id=1,curated_claim=claim,evidence_span=v,role=role)
          for v,role in [(one,"primary"),(two,"qualifies")]]
    class Links:
        def filter(self,**kw):return self
        def values_list(self,*args,**kw):return self
        def distinct(self):return self
        def select_related(self,*args):return self
        def order_by(self,*args):return [1] if args==("curated_claim_id",) else rows
    monkeypatch.setattr(compare,"models",Obj(ClaimEvidence=Obj(objects=Links())))
    assert compare.claim_leads("市场",sources,[])==[("primary","a"),("qualifies","a")]
    two.is_stale=True
    assert not compare.claim_leads("市场",sources,[])
    two.is_stale=False
    claim.status="draft"
    assert not compare.claim_leads("市场",sources,[])


def test_empty_trial_never_caches_absence_or_bypasses_scope(monkeypatch):
    from catalog.services.retrieval import published_leads as pl
    seen = []
    states = iter((False, True, False))
    monkeypatch.setattr(pl,"available",lambda:next(states))
    def scoped(query,rows,access,**opts):
        seen.append((query,rows,access,opts))
        return [],{}
    monkeypatch.setattr(pl,"scoped_recall",scoped)
    for _ in range(3):
        pl.recall("text", [], ["public"], generation=1, scopes=["one"],filters={"languages":["zh"]}, limit=8)
    assert [args[-1]["limit"] for args in seen]==[0,8,0]
    assert all(args[2]==["public"] and args[3]["scopes"]==["one"] and
               args[3]["filters"]=={"languages":["zh"]} for args in seen)


def test_database_error_does_not_admit_an_empty_shortcut(monkeypatch):
    from catalog.services.retrieval import published_leads as pl
    from django.db import DatabaseError
    def failed():
        raise DatabaseError("offline")
    monkeypatch.setattr(pl,"available",failed)
    with pytest.raises(DatabaseError):
        pl.recall("text", [], ["public"],generation=1,scopes=["one"],filters={})


@pytest.mark.django_db
def test_empty_union_sees_publication_in_either_table(monkeypatch):
    from catalog.services.retrieval import published_leads as pl
    # Use transaction-scoped fixtures and the actual union SQL.
    from django.db import connection
    if connection.vendor not in ('postgresql','sqlite'):
        pytest.skip('This test uses transactional temporary tables')
    with connection.cursor() as cursor:
        cursor.execute("CREATE TEMP TABLE trial_a (id integer, status text)")
        cursor.execute("CREATE TEMP TABLE trial_b (id integer, status text)")
        cursor.execute("INSERT INTO trial_a VALUES (1, 'draft')")
        from django.db import models
        from django.test.utils import isolate_apps
        with isolate_apps():
            class First(models.Model):
                status = models.CharField(max_length=32)
                class Meta:
                    app_label = "temporary_trial"
                    db_table = "trial_a"
                    managed = False

            class Second(models.Model):
                status = models.CharField(max_length=32)
                class Meta:
                    app_label = "temporary_trial"
                    db_table = "trial_b"
                    managed = False
            a,b = First,Second
        monkeypatch.setattr(pl,"m",Obj(Assertion=a,KnowledgePage=b))
        assert not pl.available()
        cursor.execute("INSERT INTO trial_b VALUES (2, 'published')")
        assert pl.available()
        monkeypatch.setattr(pl,"m",Obj(Assertion=b,KnowledgePage=a))
        assert pl.available()
