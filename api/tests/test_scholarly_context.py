import copy
import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from catalog import models as m
from catalog.services.academic_links import MentionIndex
from catalog.services.academic_reading import authorized_volume, digest
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval import scholarly_context as ctx
from tests.test_academic_reading import volume
from tests.test_discovery_sessions_v308 import fixture_source


@pytest.fixture
def desk(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import context_desk
    base=tmp_path/"context"
    base.mkdir(mode=0o700)
    (base/"artifacts").mkdir(mode=0o700)
    monkeypatch.setattr(context_desk,"BASE",base)
    return context_desk


def lexicon():
    return {"entries":[dict(key=str(i),term=term,kind="concept",target=target)
                       for i,(term,target) in enumerate([("群体","x"),("群體","x"),("群","b"),
                                                       ("行动","z"),("行动","b"),("Social fact","z")])]}


def test_quoted_wording_locks_the_frame_and_term_separately():
    from types import SimpleNamespace
    from catalog.services.retrieval import context_names as names
    v=volume("并非所谓“共同体”。「社会行动」是指什么？ By “value” I mean ...",
             "所谓，许多人都看过的“反例”。by “writer”. 所谓\n“跨行”。所谓“错配」。",
             "所谓“共同体”并未得到普遍承认。")
    page=SimpleNamespace(pk="1",text=v.pages[0].text)
    catalog=names.catalog(v,lambda:None)
    assert [n for n,*_ in catalog["pages"]]==[1,3]
    entries=catalog["pages"][0][-1]
    assert [names.verify(r,page,"rev") for r in entries]==["共同体","社会行动","value"]
    assert entries[0][4]==catalog["pages"][1][-1][0][4]
    assert entries[0][5:]!=catalog["pages"][1][-1][0][5:]
    assert "共同体" not in json.dumps(catalog,ensure_ascii=False)
    with pytest.raises(ValueError,match="changed_ref"):
        names.verify(entries[0],page,"new")
    with pytest.raises(ValueError,match="stale_pattern"):
        names.verify(entries[0],SimpleNamespace(pk="1",text=page.text.replace("所谓","据说")),"rev")


def test_naming_only_reads_requested_editions_and_checks_generation(desk, monkeypatch):
    names=desk.context_names
    src={"work":"work","rev":"revision"}
    config=dict(inputs=desk.MANIFEST,scope="s",state="unreviewed_wording",
                code=sha256(Path(names.__file__).read_bytes()).hexdigest(),
                books={"ed":dict(key="visible",body="checksum"),"hidden":dict(key="foreign",body="x")})
    indexed=names.catalog(volume("所谓“社会事实”。“群体”是指我们的研究对象。"),lambda:None)
    indexed["source"]=src
    def fetch(key,expected=None):
        if key==desk.WORDING:
            return config
        assert key=="visible" and expected=="checksum"
        return indexed
    monkeypatch.setattr(desk,"artifact",fetch)
    def select(query):
        return list(desk.naming(dict(scope="s"),{"ed":src},query,lambda:None))
    assert len(select(""))==2 and len(select("社会事实"))==1 and not select("事实")
    config["code"]="stale"
    with pytest.raises(ValueError):
        select("")


def test_pair_break_audit_keeps_only_the_relevant_trigger_class(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_pair_audit import separation
    text="所谓甲，而乙除非发生。"
    cues=[["definition","d",0,2],["condition","c",6,8]]
    assert separation(text,(5,6),cues,0)==dict(distance=3,breaks=1,trigger="definition")
    assert separation(text,(5,6),cues,1)==dict(distance=0,breaks=0,trigger="condition")
    with pytest.raises(ValueError,match="no matching cue"):
        separation(text,(5,6),cues[1:],0)


def dossier_data(work, edition, *texts):
    from catalog.services.academic_reading import Volume
    from catalog.services.academic_wiki import verify_withdrawal
    v = volume(*texts, rev=str(uuid4()))
    v = Volume(dict(v.source, edition=edition, work=work, asset=str(uuid4())), v.pages, [])
    vocab = lexicon()
    vocab["entries"].append(dict(key="6", term="专著", kind="work", target="other"))
    ix = MentionIndex({"entries": [dict(e, role="canonical") for e in vocab["entries"]]})
    postings = ix.scan(v, lambda: None)
    guide = ctx.compile_guide(v, ix, postings, lambda: None)
    wiki, _ = verify_withdrawal(v, ix.resolved(v, postings, lambda: None))
    return ix, v, guide, wiki


def test_pair_depends_on_both_works_and_withdrawal_never_mutates_history():
    from catalog.services.retrieval.context_dossiers import Dossiers
    a = dossier_data("w", "a", "所谓群体。专著。", *([""]*9), "群体不能解释。")
    b = dossier_data("w", "b", "群體不能解释。")
    c = dossier_data("other", "c", "群體应当修正。")
    with pytest.raises(ValueError, match="incomplete_scope"):
        Dossiers(a[0], {"a": a[1].source}).view(("concept", "x"))
    for sample in ((a, b), (a, b, c)):
        index = Dossiers(a[0], {v.source["edition"]: v.source for _, v, _, _ in sample})
        for _, v, guide, wiki in sample:
            index.add(v, guide, wiki, lambda: None)
        target = "concept", "x"
        before = index.view(target)
        assert before["works"] == len(sample)-1 and before["editions"] == len(sample)
        assert ("other_work" in before["examples"]) == (len(sample) == 3)
        assert (index.view(("work", "other")) is not None) == (len(sample) == 3)
        assert "same_edition" in before["examples"]
        graph = index.notebook(target)
        chosen = index.groups[target][0]
        assert {target, ("concept", "b")} <= index.affected([chosen.sentence])
        for key in chosen.dependencies():
            assert not index.notebook(target, withdrawn=[key]).collection(kind="reading_pair")
            assert all(pair["id"] in graph.affected([key]) for pair in graph.collection(kind="reading_pair"))
            assert index.view(target) == before
        assert all(r["kind"] != "relation" for r in graph.nodes.values())
        assert "群体" not in json.dumps(graph.nodes, ensure_ascii=False)


def test_dossiers_reject_changed_sources_and_exclude_ambiguous_forms_from_pairs():
    from catalog.services.retrieval.context_dossiers import Dossiers
    ix, v, guide, wiki = dossier_data("w", "a", "所谓行动。", *([""]*11), "行动不能解释。")
    with pytest.raises(ValueError, match="inactive_or_duplicate_volume"):
        Dossiers(ix, {"a": dict(v.source, rev="old")}).add(v, guide, wiki, lambda: None)
    index = Dossiers(ix, {"a": v.source})
    tampered = copy.deepcopy(wiki)
    tampered["entries"][0]["locations"][0]["start"] += 1
    with pytest.raises(ValueError, match="mention_substitution"):
        index.add(v, guide, tampered, lambda: None)
    with pytest.raises(ValueError, match="stale_dossier"):
        index.add(v, dict(guide, lexicon="another"), wiki, lambda: None)
    index.add(v, guide, wiki, lambda: None)
    with pytest.raises(ValueError, match="inactive_or_duplicate_volume"):
        index.add(v, guide, wiki, lambda: None)
    for target in ("z", "b"):
        view = index.view(("concept", target))
        assert view["uncertain_forms"] == len(view["blocks"]) == 2
        assert view["examples"] == {}


def test_desk_reselects_before_pairing_and_keeps_both_sides_together(desk, monkeypatch):
    a = dossier_data("a", "a1", "所谓群体。")
    b = dossier_data("b", "b1", "群体不能解释。")
    c = dossier_data("c", "c1", "群體应当修正。")
    ix = a[0]
    visible = {v.source["edition"]: v.source for _, v, _, _ in (a,b,c)}
    guides = {v.source["edition"]: guide for _, v, guide, _ in (a,b,c)}

    def derived(manifest, allowed, role, keys, check):
        for ed in allowed:
            for n, uid, checksum, row in ctx.browse(guides[ed]["pages"], role, keys, check):
                yield ed, n, uid, checksum, row, None

    monkeypatch.setattr(desk, "derived", derived)

    def choose(editions, keys):
        scope={k: visible[k] for k in editions}
        rows, more, counts, labels=desk.paired({}, scope, ix, "other_work", keys, [], lambda: None)
        assert len(rows) == len(labels) == sum(counts.values()) and not more
        return [ref[0] for _, ref in rows]

    assert choose(visible, {"0","1"}) == ["a1","b1"]
    assert choose(["a1","c1"], {"0","1"}) == ["a1","c1"]
    assert not choose(["a1","c1"], {"0"})
    assert not choose(["a1"], None)


def test_context_loci_overlap_and_stay_only_navigation():
    b=volume("字"*339+"群体。有人认为，只有在一定条件下才有反例。","群體。Social fact. ","没有词条的材料。","")
    ix=MentionIndex(lexicon())
    guide=ctx.compile_guide(b,ix,ix.scan(b,lambda:None),lambda:None)
    assert guide["counts"]["across_cut"]==1 and guide["counts"]["blank"]==1
    assert guide["classification"]=="navigation_only"
    assert "群体" not in json.dumps(guide,ensure_ascii=False)
    raw=list(ctx.browse(guide["pages"],"term",{"0"},lambda:None))
    assert len(raw)==1 and ctx.verify_row(b.pages[0].text,raw[0][3],ix.entries)==(0,341)
    lines=list(ctx.browse(guide["pages"],"objection",None,lambda:None))
    assert len(lines)==1
    row=copy.deepcopy(lines[0][-1])
    assert {"reported","objection","condition"}<={ctx.ROLES[k] for k,_,_ in row[2]}
    row[2][0][1]+=1
    with pytest.raises(ValueError):
        ctx.verify_row(b.pages[0].text,row,ix.entries)
    assert ctx.term_keys(ix.entries,"群体",False)=={"0"}
    assert ctx.term_keys(ix.entries,"群体",True)=={"0","1"}
    assert not ctx.term_keys(ix.entries,"不在词表",True)
    with pytest.raises(ValueError):
        ctx.term_keys(ix.entries,"行动",True)


def test_round_robin_exhausts_both_books_with_no_repeat(desk):
    rows=[("ed1",n) for n in range(20)]+[("ed2",n) for n in range(5)]
    batch,more,counts=desk.take(iter(rows),())
    assert [r for _,r in batch[:2]]==[("ed1",0),("ed2",0)]
    assert more and counts=={"ed1":20,"ed2":5}
    got=list(batch)
    while more:
        batch,more,_=desk.take(iter(rows),got[-1][0])
        got.extend(batch)
    assert len(got)==len(rows) and {row for _,row in got}==set(rows)


def test_private_guide_checks_identity_and_permissions(desk,reader_user):
    with pytest.raises(PermissionError):
        desk.open_context(reader_user,{})
    obj={"example":1}
    key=digest(obj)
    fp=sha256(b'{"example":1}').hexdigest()
    path=desk.BASE/"artifacts"/(key+".json")
    path.write_text(json.dumps(dict(key=key,digest=fp,body=obj)))
    path.chmod(0o600)
    assert desk.artifact(key)==obj
    with pytest.raises(ValueError):
        desk.artifact(key,"0"*64)
    path.write_text(json.dumps(dict(key=key,digest=fp,body={"example":2})))
    with pytest.raises(ValueError):
        desk.artifact(key)


@pytest.mark.django_db
def test_live_context_checks_range_source_paging_and_revocation(desk,admin_user,monkeypatch):
    ed,asset,_,docs=fixture_source(1)
    rev=docs[0].document_revision
    text="在一定条件下讨论群体。"*15+"朴素的日常说法。"
    m.RevisionPage.objects.create(document_revision=rev,page_number=1,text=text,content_hash=digest(text))
    m.Page.objects.filter(asset=asset,index=1).update(text=text)
    _,access,items=live_scope(admin_user,[str(ed.pk)])
    book=authorized_volume(items[0],access,lambda:None,raw_only=True)
    idx=MentionIndex(lexicon())
    guide=ctx.compile_guide(book,idx,idx.scan(book,lambda:None),lambda:None)
    monkeypatch.setattr(desk,"vocabulary",lambda works:lexicon())
    fixture=dict(protocol=ctx.PROTOCOL,lexicon=idx.fingerprint,stage="navigation_only",complete=True,
                 code=sha256(Path(ctx.__file__).read_bytes()).hexdigest(),
                 books={str(ed.pk):dict(stamp=items[0]["revision"],revision=str(rev.pk),
                    asset=str(asset.pk),work=str(ed.work_id),key="guide",body="fixture")})
    seen=[]
    def artifact(k,expected=None):
        if k=="guide":
            seen.append(k)
            return guide
        return fixture
    monkeypatch.setattr(desk,"artifact",artifact)
    def read(**kw):
        return desk.open_context(admin_user,dict(editions=[str(ed.pk)],**kw),monitor=lambda *a:None)
    first=read(role="condition",query="群體",expand=True)
    assert len(first["hits"])==12 and first["cursor"]
    cursor=[first["cursor"]["ordinal"],first["cursor"]["edition"]]
    second=read(role="condition",query="群體",expand=True,cursor=cursor,stamp=first["stamp"])
    assert len(second["hits"])==3 and not second["cursor"]
    assert len({r["id"] for r in first["hits"]+second["hits"]})==15
    with pytest.raises(ValueError):
        read(role="any",cursor=cursor,stamp=first["stamp"])
    other=read(role="any",query="朴素的日常说法",expand=True)
    assert len(other["hits"])==1 and "朴素" in other["hits"][0]["info"]
    assert not other["hits"][0]["url"]
    assert other["hits"][0]["pageTarget"]==dict(asset=str(asset.pk),revision=str(rev.pk),page=1)
    assert not read(role="condition",query="朴素")["hits"]
    count=len(seen)
    with pytest.raises(ValueError):
        desk.open_context(admin_user,dict(editions=[str(uuid4())]),monitor=lambda *a:None)
    fixture["books"][str(ed.pk)]["stamp"]="replaced"
    with pytest.raises(ValueError):
        read(role="condition")
    assert len(seen)==count
