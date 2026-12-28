"""Read-only public Reader test. No login, no stored pages, excerpts, URLs or session data."""
from collections import Counter
from itertools import pairwise
from pathlib import Path
import json

from library_audit import check_pressure, append


def run(generation, plan_path, checkpoint):
    from django.contrib.auth.models import AnonymousUser
    from rest_framework.exceptions import ValidationError
    from catalog.models import RevisionPage
    from catalog.services.retrieval.weknora import preflight_sources, require, fingerprint
    from reading import research

    plan = json.loads(Path(plan_path).read_text())
    require(plan["complete"] and plan["header"]["generation"] == str(generation.pk))
    staged = plan["sources"]
    scopes = sorted({s["scope"] for s in staged.values()})
    require(len(scopes) == 1)
    check_pressure()
    sources = preflight_sources(generation, scopes, ["public"], {}, staged)
    s = next(iter(sources.values()))[0]
    viewer = AnonymousUser()
    pages = RevisionPage.objects.filter(document_revision_id=s.revision).order_by("page_number").values_list(
        "page_number", "content_hash", "text").iterator(chunk_size=16)
    marker = fingerprint(json.dumps(plan, sort_keys=True))
    checkpoint = Path(checkpoint)
    states = {}
    if checkpoint.exists():
        for record in map(json.loads, checkpoint.read_text().splitlines()):
            require(record["plan"] == marker)
            states[record["first"]] = record["outcome"]
    for (n, h, t), (m, j, u) in pairwise(pages):
        if n in states:
            continue
        check_pressure()
        require(h == fingerprint(t) and j == fingerprint(u))
        if n+1 != m or min(len(t), len(u)) < 12 or not t[-12:].strip() or not u[:12].strip():
            result = "ineligible"
        else:
            base = dict(asset_id=s.asset, edition_id=s.edition, work_id=s.work, document_revision_id=s.revision)
            left = dict(base, pdf_page=n, content_hash=h, selection_start=len(t)-12, selection_end=len(t))
            right = dict(base, pdf_page=m, content_hash=j, selection_start=0, selection_end=12)
            current = research.resolve_reference({"anchors":[left,right]}, viewer, strict=True)
            compact = research.compact_reference(current)
            restored = research.resolve_reference(compact, viewer, strict=True)
            require(restored["quote"] == current["quote"] == t[-12:]+"\n"+u[:12]
                    and restored["reader_url"] == current["reader_url"]
                    and restored["reference_id"] == current["reference_id"]
                    and all("quote" not in p for p in compact["anchors"]))
            try:
                research.resolve_reference({"anchors":[dict(left, content_hash="invalid"),right]}, viewer, strict=True)
            except ValidationError:
                result = "verified_and_rejected_stale"
            else:
                raise RuntimeError("stale page accepted")
        append(checkpoint, {"plan":marker, "first":n, "outcome":result})
        states[n] = result
    return dict(Counter(states.values()))
