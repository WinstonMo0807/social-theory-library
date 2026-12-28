"""Only synthetic local documents. No session, keys, passwords or network calls."""
from copy import deepcopy
from dataclasses import asdict
import json
from uuid import uuid4

import httpx
import pytest
from django.core.exceptions import PermissionDenied

from accounts.models import User
from catalog.services.retrieval import weknora as wk
from catalog.services.retrieval.weknora_study import wiki_draft
from catalog.services.retrieval.weknora_wiki import inspect_draft, pin_draft, reconcile, review_packet
from tests.test_weknora_standard import book


@pytest.fixture
def draft(book):
    edition, asset, docs, generation, scopes = book
    sources = wk.approved(generation, scopes, ["public"], {})
    bindings = {k: dict(source=asdict(s), knowledge=str(uuid4()), chunk=str(uuid4()))
                for k, (s, t) in sources.items()}
    manifest = dict(version=1, generation=str(generation.pk), bindings=bindings,
                    model=generation.config_snapshot["embedding_artifact"], kb=str(uuid4()))
    sent = wiki_draft("experience", sources, manifest, generation)
    kb, slug = str(uuid4()), "stl-review"
    page = dict(**sent, knowledge_base_id=kb, id=str(uuid4()), slug=slug, version=2)
    return asset, page, pin_draft(kb, slug, sent, page)


def test_recheck_before_read_never_reuses_stale_or_revised_wiki(draft):
    asset, page, receipt = draft
    admin = User(username="stl-test-admin", role=User.Role.ADMIN)
    reader = User(pk=1, username="stl-test-reader", role=User.Role.READER)
    with pytest.raises(PermissionDenied):
        review_packet(reader, receipt, page)
    packet = review_packet(admin, receipt, page)
    assert len(packet["sources"]) == 2 and page["content"] not in str(packet)
    assert not packet["implies_agreement"] and not packet["assertions"]
    changed = deepcopy(page)
    changed["content"] = "后来的编辑说明"
    assert inspect_draft(receipt, changed) == "manual_review"
    changed = deepcopy(page)
    changed["page_metadata"]["evidence"].pop()
    assert inspect_draft(receipt, changed) == "manual_review"
    asset.access_status = "registered"
    asset.save(update_fields=["access_status"])
    assert inspect_draft(receipt, page) == "blocked"
    with pytest.raises(wk.Unavailable):
        review_packet(admin, receipt, page)


@pytest.mark.parametrize("scenario", ["conflict", "ok", "false_success", "edited", "published"])
def test_conditional_archive_never_overwrites_or_trusts_http_200(draft, scenario):
    asset, page, receipt = draft
    writes = []
    def upstream(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 59445
        if request.method == "GET":
            return httpx.Response(200, json=page)
        assert request.method == "PUT"
        writes.append(json.loads(request.content))
        if scenario == "conflict":
            return httpx.Response(409)
        if scenario == "ok":
            page.update(status="archived", version=3)
        return httpx.Response(200, json=page)
    def run(archive=False):
        return reconcile(receipt, {}, archive=archive, transport=httpx.MockTransport(upstream))
    assert run(True) == "reviewable" and not writes
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    assert run() == "blocked" and not writes
    if scenario in ("edited", "published"):
        page.update(version=3) if scenario == "edited" else page.update(status="published")
        assert run(True) == "manual_review" and not writes
        return
    if scenario == "false_success":
        with pytest.raises(wk.Unavailable):
            run(True)
    elif scenario == "ok":
        assert run(True) == run(True) == "archived"
    else:
        assert run(True) == "manual_review"
    assert writes == [{"version":2, "status":"archived"}]


def test_paused_import_preserves_receipt_and_rechecks_source(book, tmp_path):
    from catalog.services.retrieval.weknora_import import stage_edition, import_staged
    from unittest.mock import Mock
    edition, asset, docs, generation, scopes = book
    path = tmp_path/"stage.json"
    def pause():
        if path.exists():
            raise InterruptedError
    with pytest.raises(InterruptedError):
        stage_edition(generation, scopes, path, guard=pause, batch_size=1)
    prior = json.loads(path.read_text())
    assert len(prior["sources"]) == 1 and not prior["complete"]
    state = stage_edition(generation, scopes, path, guard=lambda:None, batch_size=1)
    assert state["complete"] and len(state["sources"]) == 2
    assert docs[0].text not in path.read_text()
    client = Mock()
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(wk.Unavailable):
        import_staged(client,generation,scopes,path,tmp_path/"receipt.json",guard=lambda:None)
    client.request.assert_not_called()


def test_fast_preflight_and_post_recall_checks(book):
    edition, asset, docs, generation, scopes = book
    sources = wk.approved(generation, scopes, ["public"], {})
    bindings = {k: dict(source=asdict(s), knowledge=str(uuid4()), chunk=str(uuid4()))
                for k, (s, t) in sources.items()}
    manifest = dict(version=1, generation=str(generation.pk), bindings=bindings,
                    model=generation.config_snapshot["embedding_artifact"], kb=str(uuid4()))
    def check(filters=None):
        return wk.checked_bindings(generation, scopes, ["public"], filters or {}, manifest)
    assert len(check()) == 2
    with pytest.raises(wk.Unavailable):
        check({"work_ids":[str(uuid4())]})
    key = next(iter(sources))
    row = bindings.pop(key)
    with pytest.raises(wk.Unavailable):
        check()
    bindings[key] = row
    row["source"]["segments"][0]["end"] -= 1
    with pytest.raises(wk.Unavailable):
        wk.verify_hits(generation,["public"],{},manifest,[{"id":key}])
    row["source"]["text_hash"] = "0"*64
    with pytest.raises(wk.Unavailable):
        check()
    row["source"] = asdict(sources[key][0])
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(wk.Unavailable):
        check()
    with pytest.raises(wk.Unavailable):
        wk.verify_hits(generation,["public"],{},manifest,[{"id":key}])


def test_reader_selection_round_trip_and_revocation(book, monkeypatch):
    from types import SimpleNamespace
    from reading import research_source_review as review
    from reading import research
    from catalog.services.knowledge_sources import create_anchor
    from rest_framework.exceptions import ValidationError, NotFound, PermissionDenied as ReaderDenied
    from django.contrib.auth.models import AnonymousUser

    edition, asset, docs, generation, scopes = book
    reader = User(pk=1, username="stl-test-reader", role=User.Role.READER)
    anchor = create_anchor(docs[0].document_revision, [
        dict(page_number=1,start=1,end=4),dict(page_number=2,start=0,end=6)])
    selection = review.anchor_reference(reader,anchor.pk,edition.pk)
    assert str(anchor.pk) in selection["reader_url"]
    ref = selection["reference"]
    assert len(ref["anchors"]) == 2 and "quote" not in str(ref)
    verified = research.resolve_reference(ref, reader, strict=True)
    assert verified["quote"] == docs[0].text[1:4]+"\n"+docs[1].text[:6]
    with pytest.raises(ValidationError):
        review.anchor_reference(reader, anchor.pk, uuid4())
    with pytest.raises(ReaderDenied):
        review.anchor_reference(AnonymousUser(), anchor.pk, edition.pk)

    project = SimpleNamespace(pk=uuid4())
    turn = SimpleNamespace(pk=uuid4(), revision=3)
    with pytest.raises(NotFound):
        review.review_turn_sources(reader, project.pk, turn.pk)
    monkeypatch.setattr(research, "owned", lambda *args:project)
    monkeypatch.setattr(review, "turn_for", lambda *args:turn)
    monkeypatch.setattr(research, "unpack", lambda t:{"selected_refs":[ref],"notes":"私有笔记"})
    def read():
        return review.review_turn_sources(reader, project.pk, turn.pk)
    packet = read()
    assert "私有笔记" not in str(packet) and not packet["implies_agreement"]
    assert packet["references"][0]["status"] == "current"
    prior = deepcopy(ref["anchors"][0])
    prior["document_revision_id"] = str(uuid4())
    # Unknown old identifiers cannot mint a valid selection or a quote.
    revised = review._review_part(reader, prior)
    assert revised == {"status":"unavailable"}
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    assert read()["references"] == [{"index":0,"status":"unavailable"}]
    with pytest.raises(ValidationError):
        review.anchor_reference(reader, anchor.pk, edition.pk)


def test_only_edge_whitespace_can_be_rebased():
    original = "\u3000\n六次　与\n六人\t"
    text, offsets = wk.manual_projection(original)
    assert original[offsets["start"]:offsets["end"]] == text == "六次　与\n六人"
    assert wk.manual_projection("\x1c甲")[1] is None
    with pytest.raises(wk.Unavailable):
        wk.manual_projection("\n\t")
    binding = dict(chunk="id", projection=offsets,
                   source=dict(length=len(original), text_hash=wk.fingerprint(original)))
    hit = dict(id="id", chunk_type="text", start_at=0, end_at=len(text), content=text)
    wk.verify_chunk(hit, binding)
    with pytest.raises(wk.Unavailable):
        wk.verify_chunk(dict(hit, content=text.replace("六人","信任")),binding)


def test_outline_keeps_selection_order_and_does_not_infer_influence(book):
    from catalog import models as m
    from catalog.services.retrieval.weknora_study import history_outline
    edition, asset, docs, generation, scopes = book
    actor = User(pk=1, username="stl-test-reader", role=User.Role.READER)
    ids = [s.anchor for s, t in wk.approved(generation, scopes, ["public"], {}).values()][::-1]
    def outline():
        return history_outline(actor, ids, [edition.pk])
    assert [e["anchor_id"] for e in outline()["entries"]] == ids
    edge = m.Assertion.objects.create(status="published", text="明确引用", predicate="cites")
    origin = m.AssertionSource.objects.create(assertion=edge, work=edition.work,
        edition=edition, document_revision=docs[0].document_revision)
    m.AssertionEvidence.objects.create(assertion=edge,anchor_id=ids[0],stance="context")
    result = outline()
    assert result["assertions"][0]["predicate"] == "cites"
    assert result["inferred_edges"] == result["review"] == []
    edge.predicate = "influences"
    edge.save(update_fields=["predicate"])
    assert outline()["review"][0]["has_support"] is False
    origin.work = m.Work.objects.create(title="未选的另一作品", document_type="book")
    origin.save(update_fields=["work"])
    assert outline()["assertions"] == []


@pytest.mark.parametrize("change", ["withdrawn", "conditions", "stance", "direction", "superseded"])
def test_wiki_assertion_dependencies_fail_even_if_quote_survives(book, draft, change):
    from catalog import models as m
    from catalog.services.retrieval.weknora_wiki import select_assertions

    edition, _, docs, generation, scopes = book
    _, old, _ = draft
    admin = User(username="stl-test-admin", role=User.Role.ADMIN)
    anchor = old["page_metadata"]["evidence"][0]["anchor"]
    edge = m.Assertion.objects.create(status="published", text="不能把访问次数当成关系持续性", predicate="critiques")
    m.AssertionSource.objects.create(assertion=edge, work=edition.work, edition=edition,
                                     document_revision=docs[0].document_revision)
    evidence = m.AssertionEvidence.objects.create(assertion=edge, anchor_id=anchor, stance="limits")
    page = select_assertions(admin, old, [edge.pk])
    assert edge.text not in str(page)
    pin = pin_draft(page["knowledge_base_id"], page["slug"], page, page)
    assert review_packet(admin, pin, page)["assertions"][0]["id"] == str(edge.pk)
    if change == "stance":
        evidence.stance = "supports"
        evidence.save(update_fields=["stance"])
    elif change == "conditions":
        edge.conditions = {"period":"另一时期"}
        edge.save(update_fields=["conditions"])
    elif change == "direction":
        edge.direction = "undirected"
        edge.save(update_fields=["direction"])
    else:
        edge.status = change
        edge.save(update_fields=["status"])
    assert inspect_draft(pin, page) == "blocked"
    with pytest.raises(wk.Unavailable):
        review_packet(admin, pin, page)
    assert len(wk.approved(generation, scopes, ["public"], {})) == 2


def test_resume_staged_after_upstream_write_and_verify_every_chunk(book, tmp_path):
    from catalog.services.retrieval.weknora_import import import_staged, stage_edition

    _, _, docs, generation, scopes = book
    stage, receipt = tmp_path/"plan.json", tmp_path/"receipt.json"
    plan = stage_edition(generation, scopes, stage, guard=lambda:None, batch_size=1)
    seen = {}
    calls = []

    class Pilot:
        kb = str(uuid4())

        def request(self, method, path, **kwargs):
            if method == "POST":
                body = kwargs["json"]
                key = str(uuid4())
                seen[key] = (body["title"], body["content"])
                calls.append(key)
                if len(calls) == 1:
                    raise TimeoutError
                return {"data":{"id":key}}
            if path.startswith("chunks/"):
                key = path.split("/")[1]
                text = seen[key][1]
                return dict(total=1,data=[dict(id="chunk"+key,knowledge_id=key,knowledge_base_id=self.kb,
                    index_status="ready",is_enabled=True,chunk_type="text",content_revision=0,
                    start_at=0,end_at=len(text),content=text)])
            return dict(total=len(seen), data=[dict(id=k,title=t) for k,(t,_) in seen.items()])

    def execute():
        return import_staged(Pilot(),generation,scopes,stage,receipt,guard=lambda:None,batch_size=1)

    with pytest.raises(TimeoutError):
        execute()
    assert len(json.loads(receipt.read_text())["pending"]) == 1
    done = execute()
    assert done == execute() and len(calls) == len(plan["sources"]) == len(done["bindings"]) == 2
    assert not done["pending"]
    key = calls[0]
    seen[key] = (seen[key][0], "已修改")
    with pytest.raises(wk.Unavailable):
        execute()
    assert len(calls) == 2


def test_grading_requires_full_human_decision_and_separates_direct(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from review_queue import graded_scores

    ranking = ["a","b","c"]
    grades = {k:dict(relevance_grade=g,source="human",adjudicated=True,page_checked=True,quote_checked=True)
              for k,g in zip(ranking+["missed"], [1,2,3,3])}
    scores = graded_scores(ranking,grades)
    assert scores["recall_at_20"] == pytest.approx(2/3) and scores["precision_at_5"] == .4
    assert scores["top3_direct"] and scores["first_direct_rank"] == 3 and scores["ndcg_at_10"] < 1
    with pytest.raises(ValueError):
        graded_scores(ranking+["missing"], grades)
    for bad in (dict(source="machine"),dict(relevance_grade=None),dict(adjudicated=False),
                dict(page_checked=False),dict(quote_checked=False)):
        with pytest.raises(ValueError):
            graded_scores(ranking, dict(grades,a=dict(grades["a"],**bad)))


def test_ingest_stops_before_post_without_creating_uncertain_receipt(book, tmp_path):
    from unittest.mock import Mock
    from catalog.services.retrieval.weknora_import import ingest

    _, _, docs, generation, scopes = book
    client = Mock(kb=str(uuid4()))
    client.request.return_value = {"total":0, "data":[]}
    checks = iter((False, False, True))
    receipt = tmp_path/"interrupted.json"
    with pytest.raises(InterruptedError):
        ingest(client, generation, wk.approved(generation, scopes, ["public"], {}), receipt,
               canceled=lambda:next(checks))
    assert not receipt.exists()
    assert client.request.call_count == 1 and client.request.call_args.args[0] == "GET"


@pytest.mark.parametrize("marker", ["![图](图一)", "<IMG ", "data:image/png", "resource://", "provider://"])
def test_pilot_stops_before_request_for_unreviewed_media(tmp_path, marker):
    from unittest.mock import Mock
    from catalog.services.retrieval.weknora_import import ingest

    client = Mock()
    with pytest.raises(wk.Unavailable):
        ingest(client, None, {"doc": (None, marker)}, tmp_path/"receipt.json")
    client.request.assert_not_called()


def test_literal_bracket_after_sentence_is_not_an_image():
    from catalog.services.retrieval.weknora_import import _plain_text
    source = {"doc":(None, "一次也没有![12]")}
    assert _plain_text(source) == source
