"""Stage2 planning contracts; SQLite fixtures never substitute for model acceptance."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError
from catalog.services import intelligence as engine, knowledge_compilation_plan as plan
from catalog.services.intelligence_provider import identity, prepare_call, SYSTEM, TASK
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIClient, structured_messages
from tests.test_candidate_exact_compilation_budget import config, node
from tests.test_knowledge_core import source


def opted(limit=12000):
    original = config()
    return replace(original, reasoning={**original.reasoning, "stage2_max_input_chars": limit})


@pytest.mark.parametrize("value", [None, True, False, "12000", 12000.0, 0, -1, 24001])
def test_explicit_invalid_stage2_limit_is_rejected_before_source_access(monkeypatch, value):
    monkeypatch.setattr("catalog.services.knowledge_sources.current_structure",
        lambda *a, **k: pytest.fail("Invalid option reached source access"))
    with pytest.raises(ValidationError, match="stage2_max_input_chars"):
        plan.analysis_windows(SimpleNamespace(), opted(value), None)


def test_absent_stage2_option_preserves_legacy_configuration_and_plan_hash():
    original = config()
    assert plan.stage2_planning_config(original) is original
    # Interactive agent configurations have no provider profile opt-in.
    agent = SimpleNamespace(reasoning="", max_input_chars=20000)
    assert plan.stage2_planning_config(agent) is agent
    run = SimpleNamespace(scope={"mode": "whole"})
    structure = SimpleNamespace(input_hash="source", parser_version="fixture")
    expected = digest([engine.PROMPT_VERSION, engine.ANALYSIS_SCHEMA, identity(original),
        structure.input_hash, structure.parser_version, run.scope])
    assert engine._analysis_plan_hash(run, original, structure) == expected


def fixture_run(monkeypatch):
    texts = ["第一章。否定。条件？😀！" * 250, "第二章。范围。例外！" * 250]
    nodes = [node("one", texts[0], 1), node("two", texts[1], 2)]
    nodes[0].parent_id, nodes[1].parent_id = "chapter-one", "chapter-two"
    structure = SimpleNamespace(pk="structure", input_hash="source", parser_version="fixture")
    run = SimpleNamespace(document_revision=object(), document_revision_id="revision", work_id="work",
        work=SimpleNamespace(title="Synthetic book"), structure=structure, structure_id=structure.pk,
        scope={"mode": "whole"}, coverage={"source_manifest_hash": "source-manifest"}, plan_version=2,
        artifacts=SimpleNamespace(filter=lambda **k: SimpleNamespace(first=lambda: None)))
    monkeypatch.setattr("catalog.services.knowledge_sources.current_structure", lambda *a, **k: structure)
    monkeypatch.setattr(engine, "prepare", lambda *a: nodes)
    paths = {"chapter-one": ["Book", "Chapter one"], "chapter-two": ["Book", "Chapter two"]}
    groups = {key: {"node_id": key, "kind": "chapter", "title": path[-1]} for key, path in paths.items()}
    monkeypatch.setattr(engine, "chapter_paths", lambda *a, **k: (paths, groups))
    saved = []
    monkeypatch.setattr(engine, "_save_artifact", lambda *a, **k: saved.append((deepcopy(a[3]), deepcopy(a[4]))))
    return run, nodes, texts, saved


def test_stage2_opt_in_preserves_all_codepoints_order_and_completion(monkeypatch, settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    run, nodes, texts, saved = fixture_run(monkeypatch)
    original = opted()
    before = deepcopy(original)
    planned = plan.analysis_windows(run, original, None)
    baseline = plan.analysis_windows(run, config(), None)
    assert len(planned) > len(baseline)
    assert original == before and original.max_input_chars == 24000
    assert saved[0][0]["stage2_max_input_chars"] == 12000
    assert "stage2_max_input_chars" not in saved[1][0]
    assert saved[0][0]["model"]["max_input_chars"] == 24000
    assert saved[0][0]["model"]["reasoning"]["stage2_max_input_chars"] == 12000
    completions = [key for entry in planned for key in entry["completed_node_ids"]]
    assert completions == ["one", "two"]
    for page_number, text in enumerate(texts, 1):
        rows = [r for e in planned for r in e["ranges"] if r["page_number"] == page_number]
        assert rows[0]["start"] == 0 and rows[-1]["end"] == len(text)
        assert all(left["end"] == right["start"] for left, right in zip(rows, rows[1:]))
        assert "".join(r["text"] for r in rows) == text
    assert [r["page_number"] for e in planned for r in e["ranges"]] == sorted(
        r["page_number"] for e in planned for r in e["ranges"])
    assert [e["group"]["node_id"] for e in planned] == sorted(
        [e["group"]["node_id"] for e in planned])
    for entry in planned:
        source = engine.analysis_data(run, entry["chapter_path"], entry["ranges"])
        prompt, packet, schema, _, _ = prepare_call(original, 2, engine.ANALYSIS_PROMPT, source, engine.ANALYSIS_SCHEMA)
        document = prompt + "\n<source_data>" + json.dumps(packet, ensure_ascii=False) + "</source_data>"
        messages = structured_messages(config=plan.stage2_planning_config(original), task=TASK,
            system_prompt=SYSTEM, document_text=document, schema=schema, strict=True)
        assert len(json.dumps({"messages": messages, "schema": schema}, ensure_ascii=False)) <= 12000
        # Actual dispatch still receives the original provider configuration.
        assert structured_messages(config=original, task=TASK, system_prompt=SYSTEM,
            document_text=document, schema=schema, strict=True) == messages


def test_stage2_limit_is_in_planner_and_completed_analysis_cache_identity(monkeypatch, settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    run, _, _, saved = fixture_run(monkeypatch)
    hashes = []
    for cfg in (config(), opted(12000), opted(16000)):
        plan.analysis_windows(run, cfg, None)
        hashes.append(engine._analysis_plan_hash(run, cfg, run.structure))
    assert len(set(hashes)) == 3
    assert len({digest(manifest) for manifest, _ in saved}) == 3
    assert [m.get("stage2_max_input_chars") for m, _ in saved] == [None, 12000, 16000]


def test_later_stage_transport_and_budget_remain_unchanged(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    base, original = config(), opted()
    local = plan.stage2_planning_config(original)
    assert local is not original and local.max_input_chars == 12000
    assert original.max_input_chars == base.max_input_chars == 24000
    assert original.max_output_tokens == local.max_output_tokens == 4096
    assert original.timeout == local.timeout == 120
    from catalog.services.intelligence_social import schema as social_schema
    schemas = {3: plan.summary_schema(), 5: social_schema(), 6: plan.wiki_schema()}
    for stage in (3, 5, 6):
        packet = {"assertions": [], "existing_blocks": [], "context": "完整后续语境" * 2300}
        prompt, prepared, adapted, _, _ = prepare_call(original, stage, "Keep full context", packet, schemas[stage])
        text = prompt + "\n<source_data>" + json.dumps(prepared, ensure_ascii=False) + "</source_data>"
        # This real transport input is above12k and fits24k; no stage2 clone leaks.
        messages = structured_messages(config=original, task=TASK, system_prompt=SYSTEM,
            document_text=text, schema=adapted, strict=True)
        assert 12000 < len(json.dumps({"messages": messages, "schema": adapted}, ensure_ascii=False)) < 24000
        a = AIClient(config=original)._request_payload(model=original.model, messages=messages, schema=adapted, task=TASK)
        b = AIClient(config=base)._request_payload(model=base.model, messages=messages, schema=adapted, task=TASK)
        assert a == b and a[0]["max_tokens"] == 4096


@pytest.mark.django_db
def test_persisted_stage2_plan_reuses_matching_limit_and_replans_changed_limit(source, admin_user, monkeypatch, settings):
    from uuid import uuid4
    from catalog.models import CurationRun
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    run = CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), plan_version=2,
        scope={"mode": "whole"})
    cfg = opted()
    initial = plan.analysis_windows(run, cfg, None)
    saved = run.artifacts.get(stage=1, unit="windows")
    original_key = saved.cache_key
    assert saved.input_manifest["stage2_max_input_chars"] == 12000
    assert all("text" not in row for entry in saved.output["windows"] for row in entry["ranges"])
    # A fresh ORM instance must read verified immutable snapshots from the plan.
    run.refresh_from_db()
    with monkeypatch.context() as context:
        context.setattr(engine, "prepare", lambda *a: pytest.fail("Matching plan was rebuilt"))
        assert plan.analysis_windows(run, cfg, None) == initial
    calls = []
    original_prepare = engine.prepare
    def prepare(current, lease):
        calls.append(current.pk)
        return original_prepare(current, lease)
    monkeypatch.setattr(engine, "prepare", prepare)
    plan.analysis_windows(run, opted(16000), None)
    saved.refresh_from_db()
    assert calls == [run.pk]
    assert saved.input_manifest["stage2_max_input_chars"] == 16000
    assert saved.cache_key != original_key
    assert run.artifacts.filter(stage=1, unit="windows").count() == 1
    assert not run.artifacts.filter(stage__gte=2).exists()


@pytest.mark.django_db
def test_later_claim_protocol_can_reuse_only_a_verified_complete_split_plan(source, admin_user):
    from uuid import uuid4
    from catalog.models import CurationArtifact, CurationRun

    def make_run(scope, stage, completed):
        return CurationRun.objects.create(
            work=source.asset.edition.work, edition=source.asset.edition, document_revision=source,
            created_by=admin_user, request_id=uuid4(), plan_version=2, scope=scope, stage=stage,
            coverage={"completed_windows": completed},
        )

    def save_plan(run, spans):
        source_record = {"scope": run.scope, "characters": 8, "page_count": 1}
        source_hash = digest(source_record)
        CurationArtifact.objects.create(run=run, stage=1, unit="source", status="succeeded",
            output=source_record, output_hash=source_hash)
        entries = [
            {"unit": f"window:{i}", "group": ["chapter"], "chapter_path": ["chapter"],
             "completed_node_ids": ["node"] if i == len(spans)-1 else [],
             "ranges": [{"page_number": 1, "kind": "paragraph", "start": start, "end": end}]}
            for i, (start, end) in enumerate(spans)
        ]
        output = {"reading_plan_version": "native-chapters-adaptive-v1", "windows": entries}
        return CurationArtifact.objects.create(run=run, stage=1, unit="windows", status="succeeded",
            input_manifest={"scope": run.scope, "source_manifest_hash": source_hash, "model": "fixture"},
            output=output, output_hash=digest(output))

    prior = make_run({"mode": "whole"}, 3, 2)
    current = make_run({"mode": "whole", "claim_reading": "evidence_check_v4"}, 2, 0)
    refined = save_plan(prior, [(0, 4), (4, 8)])
    base = save_plan(current, [(0, 8)])
    CurationArtifact.objects.create(run=prior, stage=2, unit="window:0", status="empty")
    assert plan._completed_split_plan(current, base) is None
    CurationArtifact.objects.create(run=prior, stage=2, unit="window:1", status="succeeded")
    assert plan._completed_split_plan(current, base) == refined
    base.input_manifest["model"] = "another"
    assert plan._completed_split_plan(current, base) is None
    base.refresh_from_db()
    base.output["windows"][0]["ranges"][0]["end"] = 9
    assert plan._completed_split_plan(current, base) is None
    base.refresh_from_db()
    CurationArtifact.objects.create(run=current, stage=2, unit="window:0", status="succeeded")
    assert plan._completed_split_plan(current, base) is None
