"""Offline contract checks. Do not import the server, Django or a production config."""
import ast
import json
import unittest
from pathlib import Path

if __package__:
    from .curation_pages import PAGE_CATALOG
else:
    from curation_pages import PAGE_CATALOG


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
API = ROOT / "api/catalog"


def _tree(path):
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def _constant(path, name):
    return next(node.value for node in _tree(path).body if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in node.targets))


class CurationPagesTests(unittest.TestCase):
    def test_json_and_links(self):
        self.assertEqual(json.loads(json.dumps(PAGE_CATALOG)), PAGE_CATALOG)
        literal = _constant(HERE / "curation_pages.py", "PAGE_CATALOG")
        self.assertEqual(len(literal.keys), len(PAGE_CATALOG), "duplicate page id")
        for key, page in PAGE_CATALOG.items():
            with self.subTest(key=key):
                self.assertRegex(key, r"^[a-z][a-z_]*$")
                for attr in ("label", "note", "section", "mode", "target_types", "fields"):
                    self.assertTrue(page[attr], attr)
                for attr in ("fields", "target_types"):
                    self.assertIsInstance(page[attr], list)
                    self.assertEqual(len(page[attr]), len(set(page[attr])))
                sections = page.get("sections", [])
                self.assertEqual(len(sections), len({s["key"] for s in sections}))
                for section in sections:
                    self.assertIn(section["page"], PAGE_CATALOG)
                    self.assertTrue(section["label"])

    def test_requirements_workflow_and_context_types(self):
        config = json.loads((HERE / "config.example.json").read_text(encoding="utf-8"))
        pages = PAGE_CATALOG.values()
        self.assertEqual({p["section"] for p in pages}, set(config["required_sections"]))
        steps = _constant(API / "services/admin_workflow.py", "WORKFLOW_STEPS")
        self.assertEqual({p["workflow_step"] for p in pages if "workflow_step" in p},
                         {key for key, label in ast.literal_eval(steps)})
        target = next(c for c in _tree(HERE / "server.py").body
                      if isinstance(c, ast.ClassDef) and c.name == "CurationTarget")
        types = next(a.annotation.slice for a in target.body
                     if isinstance(a, ast.AnnAssign) and a.target.id == "type")
        self.assertEqual({t for p in pages for t in p["target_types"]}, set(ast.literal_eval(types)))

    def test_editorial_fields_follow_api_policy(self):
        policies = _constant(API / "services/editorial_revision.py", "TARGET_POLICIES")
        allowed = {k.attr.lower(): ast.literal_eval(v.args[1].args[0])
                   for k, v in zip(policies.keys, policies.values) if isinstance(k, ast.Attribute)}
        for key, page in PAGE_CATALOG.items():
            with self.subTest(key=key):
                if page.get("operation") == "editorial":
                    self.assertEqual(page["mode"], "draft")
                    for target in page["target_types"]:
                        self.assertLessEqual(set(page["fields"]), allowed[target])
                if page["mode"] in {"draft", "evidence"}:
                    self.assertTrue(page["operation"])
                    self.assertFalse({"status", "review_status", "approved", "human_reviewed"}
                                     .intersection(page["fields"]))
                else:
                    self.assertIn(page["mode"], {"admin_only", "read_only", "upload"})
                    self.assertNotIn("operation", page)
                    self.assertNotIn("create_operation", page)

    def test_work_wrappers_match_serializer_values(self):
        classes = {c.name: c for c in _tree(API / "workflow_serializers.py").body
                   if isinstance(c, ast.ClassDef)}
        for key in ("bibliography", "contributors", "classification", "work_knowledge", "reader"):
            with self.subTest(key=key):
                page = PAGE_CATALOG[key]
                self.assertEqual(page["fields"], [page["workflow_step"]])
                serializer = classes[page["workflow_step"].title() + "SectionSerializer"]
                fields = {t.id for a in serializer.body if isinstance(a, ast.Assign)
                          for t in a.targets if isinstance(t, ast.Name)}
                self.assertEqual(set(page["value_fields"]), fields)

    def test_path_stages_keep_material_fields_without_status(self):
        classes = {c.name: c for c in _tree(API / "reading_path_serializers.py").body
                   if isinstance(c, ast.ClassDef)}
        for field, inputs in (
            ("stage_groups", ["PathStageInput", "PathStageGroupInput"]),
            ("stage_groups.items", ["PathMaterialInput", "PathStageItemInput"]),
            ("stage_groups.items.dependencies", ["PathDependencyInput"]),
        ):
            names = {t.id for name in inputs for a in classes[name].body if isinstance(a, ast.Assign)
                     for t in a.targets if isinstance(t, ast.Name)}
            self.assertEqual(set(PAGE_CATALOG["reading_path"]["object_fields"][field]), names - {"status"})

    def test_evidence_and_non_editable_boundaries(self):
        self.assertEqual({k: p["operation"] for k, p in PAGE_CATALOG.items() if p["mode"] == "evidence"},
                         {"claims": "claim_candidate", "knowledge_source": "knowledge_draft",
                          "evidence": "evidence_curation", "concept_usage": "concept_usage"})
        self.assertEqual(set(PAGE_CATALOG["evidence"]["kinds"]), {"node", "topic", "scholar"})
        self.assertIn("candidate_id", PAGE_CATALOG["claims"]["fields"])
        for key in ("publication", "ocr", "page_mapping", "files", "recommendation", "outline"):
            self.assertEqual(PAGE_CATALOG[key]["mode"], "admin_only")
        for key in ("work_relations", "graph", "research", "previews"):
            self.assertEqual(PAGE_CATALOG[key]["mode"], "read_only")

    def test_routes_have_frontend_pages(self):
        app = ROOT / "web/app"
        paths = {p.parent.relative_to(app).parts for p in app.rglob("page.tsx")}
        for key, page in PAGE_CATALOG.items():
            for row in [page, *page.get("sections", [])]:
                for attr in ("route", "admin_route"):
                    if attr not in row:
                        continue
                    route = row[attr].split("?")[0].split("#")[0]
                    segments = route.strip("/").split("/")
                    with self.subTest(key=key, route=route):
                        self.assertTrue(any(len(path) == len(segments) and all(
                            (s.startswith("[") and s.endswith("]")) or s == v
                            for s, v in zip(path, segments)) for path in paths))


if __name__ == "__main__":
    unittest.main()
