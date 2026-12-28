from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.research.result_readings import ResultReadings
from catalog.services.retrieval.route_search import VERSION
from .test_academic_reading import volume
from .test_result_readings import case, guard


@pytest.fixture
def bundle(case,monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    import compiled_sources_desk as app
    from books.compiled_sources import partition
    graph,state,actor,g,view,support,limit,lookup = case
    guide = view()
    groups = ResultReadings(actor,g,guide,graph,guard).groups
    data, = partition(guide,groups,guard).values()
    data["version"] = VERSION
    ed = data["edition"]
    slots = {ed:dict(handle="one",revision=data["revision"],count=len(groups)),
             "foreign":dict(handle="not_allowed",revision="no",count=1)}
    index = dict(volumes=slots,generation=guide.generation)
    seen = []
    def load(visible=groups.keys()):
        def fetch(handle):
            seen.append(handle)
            assert handle=="one"
            return data
        return app.scoped(index,guide.scope,visible,guard,fetch)
    return SimpleNamespace(**locals())


def test_scope_precedes_loading_and_all_roles_survive(bundle,monkeypatch):
    b=bundle
    guide,units=b.load()
    assert b.seen==["one"] and set(units)==set(b.groups)
    rows=b.app.matches(guide,[b.support,b.limit])
    uid, = [uid for uid,seeds in rows if b.support in seeds]
    assert dict(rows)[uid]=={b.support,b.limit}
    monkeypatch.setattr(b.app,"pages",lambda *a:object())
    monkeypatch.setattr(b.app,"pieces",lambda book,ref,label:[(ref["id"],label)])
    ed=b.ed
    cards=b.app.read_cards(b.actor,b.g,guide,units,{ed:{}},[],{ed:"书"},[(uid,{b.limit})],guard)
    assert cards[0]["proofs"]==[(b.limit,"匹配原文 · 限定"),(b.support,"同稿补读 · 依据")]
    assert set(b.lookup.call_args.args[4])=={b.limit,b.support}


@pytest.mark.parametrize("fault",["held","no_limit","link","revision","wrong_role","wrong_book"])
def test_incomplete_or_changed_proofs_cannot_be_displayed(bundle,fault):
    b=bundle
    if fault=="held":
        with pytest.raises(ValueError):
            b.load(set())
        return
    if fault=="no_limit":
        b.data["paths"]=[p for p in b.data["paths"] if p["origin"]!=b.limit]
    elif fault=="link":
        b.data["paths"][0]["edge"]="derived"
    elif fault=="revision":
        b.index["volumes"][b.ed]["revision"]="changed"
    elif fault=="wrong_role":
        next(iter(b.data["groups"].values()))["evidence"][0][1]="unknown"
    else:
        next(iter(b.data["groups"].values()))["edition"]="foreign"
    with pytest.raises(ValueError):
        b.load()


def test_moved_head_or_model_prose_cannot_be_a_source(bundle):
    b=bundle
    h=[dict(checkpoint=k) for k in ("a","b","c")]
    data=dict(version=b.app.VERSION,code="p",generation=b.g.pk,heads=["a","b","c"],
              publication=False,academic_acceptance=None)
    b.app.validate(data,h,b.g,"p")
    for changed in (dict(heads=["a","b","z"]),dict(generation="old"),dict(academic_acceptance=True),
                    dict(publication=True),dict(code="old")):
        with pytest.raises(ValueError):
            b.app.validate(data|changed,h,b.g,"p")
    assert all(set(g)=={"edition","version","needs_scope","revisit","evidence"}
               for g in b.data["groups"].values())


def test_recheck_each_companion_window_even_if_it_does_not_match_query(bundle):
    b=bundle
    guide,units=b.load()
    uid,= [p["unit"] for p in guide.paths[b.support]]
    b.lookup.side_effect=lambda *a:{b.support:None}
    with pytest.raises(ValueError,match="incomplete_readback"):
        b.app.read_cards(b.actor,b.g,guide,units,{},[],{},[(uid,{b.support})],guard)


def test_explicit_phrase_and_short_concepts_preserve_spelling(bundle):
    app=bundle.app
    assert app.literal("权威")=="权威" and app.literal("éthos")=="éthos"
    assert app.literal("理论研究问题") is None
    for query in ('“ A B ”','" A B "','「 A B 」'):
        assert app.literal(query)==" A B "
    for query in ('“未闭合','""'):
        with pytest.raises(ValueError):
            app.literal(query)
    book=volume("双 义aba尾","首句隐含范围","余下段落")
    match=app.contains
    ref=book.evidence([(1,0,7),(2,0,6)])
    assert match(book,ref,"尾首") and match(book,ref,"双 义")
    assert not match(book,ref,"双义") and not match(book,ref,"ABA")
    assert not match(book,book.evidence([(1,3,6),(2,0,2)]),"a首")
    assert not match(book,book.evidence([(1,6,7),(3,0,1)]),"尾余")
    assert not match(book,book.evidence([(1,0,1),(1,2,3)]),"双义")


def test_first_false_join_does_not_hide_later_contiguous_match(bundle):
    book=volume("理念甲","型中的理念型")
    ref=book.evidence([(1,0,2),(2,0,6)])
    assert bundle.app.contains(book,ref,"理念型")
