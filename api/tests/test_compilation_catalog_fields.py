from types import SimpleNamespace

from catalog.services.intelligence_catalog_fields import attach_catalog_mentions, catalog_values, resolve_items
from catalog.services.intelligence_sentence_reading import Sentence
from catalog.services.knowledge_sources import digest


def test_catalog_term_and_method_stay_at_their_source_row():
    sentences = [Sentence(3, 70, 85, "张华用访谈研究邻里。"), Sentence(3, 90, 105, "社会\n资本出现在这里。")]
    good, held = resolve_items([
        {"row": 1, "kind":"method", "term":"访谈"}, {"row": 2, "kind":"concept", "term":"社会资本"},
        {"row": 2, "kind":"concept", "term":"传统"}, {"row": 7, "kind":"method", "term":"访谈"},
    ], sentences)
    assert [(pos,kind,term) for pos,kind,term,_ in good] == [(0,"method","访谈"),(1,"concept","社会\n资本")]
    assert len(held) == 2 and held[0]["source"] == sentences[1].source()
    rows = [{"kind":kind,"term":term,"source":src} for _,kind,term,src in good]
    values = catalog_values(rows)
    assert values["methods"] == [sentences[0].text]
    assert values["entities"][0]["context"] == sentences[1].text and values["entities"][0]["definition"] == ""


def test_draft_person_link_requires_matching_role_name_and_local_source():
    source = {"page_number":2,"start":0,"end":8,"exact":"李明讨论了调查。"}
    rows = [{"kind":"person","term":"李明","source":source},
            {"kind":"person","term":"张三","source":{**source,"page_number":3,"exact":"张三讨论了调查。"}}]
    raw = catalog_values(rows)["entities"]
    ids = {digest(row):f"person-{i}" for i,row in enumerate(raw)}
    art = SimpleNamespace(pk="window",input_manifest={"catalog_evidence":rows})
    claims = [{"source_artifact_id":"window","dependencies":[],"payload":{"text":"两人谈调查。","evidence":[{"segments":[source]}],
               "unresolved_names":["李明","张三"],"unresolved_participants":[{"role":"quoted","label":n} for n in ("李明","张三")]}}]
    attach_catalog_mentions([art], claims, ids)
    assert claims[0]["dependencies"] == ["person-0"]
    assert claims[0]["payload"]["participants"] == [{"role":"quoted","entity_id":{"change_item":"person-0"}}]
    assert claims[0]["payload"]["unresolved_names"] == ["张三"]
    # The name is on the same line but outside the cited fragment.
    other = {"source_artifact_id":"window", "dependencies":[], "payload":{
        "text":"讨论了调查。", "evidence":[{"segments":[{**source, "start":2}]}],
        "unresolved_participants":[{"role":"quoted", "label":"李明"}]}}
    attach_catalog_mentions([art], [other], ids)
    assert other["dependencies"] == [] and "participants" not in other["payload"]


def test_a_contrast_is_not_registered_as_a_person_or_a_school():
    sentence = "这些对立立场，比如上与下等，并不能解释调查差异。"
    src = Sentence(2, 0, len(sentence), sentence)
    accepted, held = resolve_items([{"row":1,"kind":k,"term":"上与下"} for k in ("person","school")], [src])
    assert not accepted and len(held) == 2
    assert all(r["source"] == src.source() for r in held)


def test_bounded_reread_keeps_original_offsets_when_an_output_is_split(monkeypatch):
    from ingestion.services.ai_client import AIOutputLimit
    from catalog.services import intelligence
    from catalog.services import intelligence_catalog_fields as fields
    rows = [Sentence(3, n*10,n*10+3,v) for n,v in enumerate(("访谈甲","访谈乙","访谈丙"))]
    from dataclasses import replace
    from unittest.mock import Mock
    from tests.test_candidate_exact_compilation_budget import config
    full = replace(config(), max_output_tokens=8192)
    artifacts = Mock()
    artifacts.filter.return_value.values_list.return_value = []
    budgets = []
    calls = []
    monkeypatch.setattr(fields, "fits_input", lambda *args:True)
    def read(run,stage,unit,data,prompt,schema,config,lease):
        budgets.append(config.max_output_tokens)
        calls.append(data["rows"])
        if len(data["rows"]) > 1:
            raise AIOutputLimit("out of tokens")
        return SimpleNamespace(pk=unit, output_hash="verified", output={"items":[{"row":1,"kind":"method","term":"访谈"}]})
    monkeypatch.setattr(intelligence,"_model_artifact",read)
    fields_by_row, receipts, held = fields.read_catalog_fields(SimpleNamespace(document_revision_id="r", artifacts=artifacts),full,None,rows)
    assert budgets == [2048 if len(batch)>1 else 8192 for batch in calls]
    assert not held and len(receipts)==len(rows)
    assert [fields_by_row[i][0]["source"] for i in range(3)]==[r.source() for r in rows]
    assert [b[0][1] for b in calls if len(b)==1]==[r.text for r in rows]


def test_existing_full_budget_catalog_receipt_keeps_its_unit_and_configuration(monkeypatch):
    from dataclasses import replace
    from unittest.mock import Mock
    from catalog.services import intelligence, intelligence_catalog_fields as fields
    from tests.test_candidate_exact_compilation_budget import config

    rows = [Sentence(1, 0, 3, "研究甲"), Sentence(1, 3, 6, "研究乙")]
    original = replace(config(), max_output_tokens=8192)
    key = "catalog-fields:" + digest(["edition-revision", [row.source() for row in rows]])
    artifacts = Mock()
    artifacts.filter.return_value.values_list.return_value = [key]
    run = SimpleNamespace(document_revision_id="edition-revision", artifacts=artifacts)
    monkeypatch.setattr(fields, "fits_input", lambda *args: True)
    def read(run, stage, unit, data, prompt, schema, cfg, lease):
        assert cfg == original and unit == key
        return SimpleNamespace(pk=unit, output_hash="verified", output={"items":[]})
    monkeypatch.setattr(intelligence, "_model_artifact", read)
    _, receipts, held = fields.read_catalog_fields(run, original, None, rows)
    assert set(receipts) == {0, 1} and not held


def test_overlong_catalog_and_wiki_go_straight_to_the_existing_splitter(monkeypatch):
    from catalog.services import intelligence_provider as provider, intelligence_catalog_fields as catalog
    from catalog.services.knowledge_compilation_plan import summary_schema, wiki_schema
    from tests.test_candidate_exact_compilation_budget import config

    monkeypatch.setattr(provider.AIClient, "generate_json", lambda client, **args: args["replan_on_length"])
    for schema in [catalog.SCHEMA, summary_schema(), wiki_schema()]:
        assert provider.map_analysis(config(), "复读", "{}", schema)
    assert not provider.map_analysis(config(), "核对", "{}", {"properties":{"items":{"type":"array"}}})
