"""Read-only check of the local MCP formatter. No bridge, account changes, or text exports."""
from collections import Counter
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

from contexts import session
from d2_work import shelf
from scholar.edition_trial import StrictProbe, key, valid


def probe(check, store):
    from catalog.models import DocumentRevision
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval.route_documents import available
    from django.contrib.auth import get_user_model

    path = Path(__file__).resolve().parents[3] / "tools/stl_mcp/domain.py"
    spec = importlib.util.spec_from_file_location("mcp_source_check", path)
    domain = importlib.util.module_from_spec(spec)
    source = path.read_bytes()
    spec.loader.exec_module(domain)
    items, access, current = shelf(check)
    totals = Counter()
    records = []

    def permitted():
        current()
        actor = get_user_model().objects.get(username="stl-test-admin", is_active=True)
        valid(set(available(actor)) == set(access), "changed_access")

    for ordinal, item in enumerate(items, 1):
        permitted()
        volume = authorized_volume(item, access, check, raw_only=True)
        revision = DocumentRevision.objects.select_related("asset").get(
            pk=item["rev"], is_active=True, asset_id=item["asset"], asset__is_current=True,
            asset__edition_id=item["edition"], asset__kind="normalized", asset__status="ready",
            asset__validation_status="valid", asset__access_status__in=access,
            source_checksum=volume.source["asset_hash"], text_checksum=volume.source["text_hash"])
        # Repeat the four online controls on the same physical page across the shelf.
        numbers = {min(38, len(volume.pages))}
        numbers.update(p.number for p in volume.pages if len(p.text) > 9000)
        for number in sorted(numbers):
            check()
            page = volume.pages[number - 1]
            rows = list(domain.authorized_spans().filter(document_revision=revision, page__asset_id=revision.asset_id,
                        page__index=number).order_by("start_offset", "pk")[:8])
            spans, pages, issue = domain.revision_material(revision, rows, [number], "", 0)
            valid(not issue and len(spans) == len(rows) and len(pages) == 1, "unverified_source")
            for span in spans:
                a, b = span["start_offset"], span["end_offset"]
                valid(span["valid_locator"] and span["revision_page_id"] == page.key
                      and span["revision_page_hash"] == page.checksum and 0 <= a < b <= len(page.text)
                      and page.text[a:b][:9000] == span["text"] and span["has_more_text"] == (b-a > 9000),
                      "wrong_span")
            offset = 0
            legacy = sha256(json.dumps(page.text, ensure_ascii=False).encode()).hexdigest()
            while True:
                check()
                result = pages[0]
                end = min(len(page.text), offset + 9000)
                valid(not issue and result["page"] == number and result["revision_page_id"] == page.key
                      and result["revision_page_hash"] == page.checksum and result["page_text_hash"] == legacy
                      and result["page_length"] == len(page.text) and result["start_offset"] == offset
                      and result["text"] == page.text[offset:end] and result["has_more_text"] == (end < len(page.text))
                      and result["next_page_offset"] == (end if end < len(page.text) else None), "wrong_page")
                if end == len(page.text):
                    break
                offset = end
                totals["continuations"] += 1
                _, pages, issue = domain.revision_material(revision, [], [number], "", offset)
            totals.update(pages=1, spans=len(spans), no_spans=int(not spans), blank=int(not page.text),
                          codepoints=len(page.text), long_pages=int(len(page.text) > 9000))
            records.append([ordinal, number, page.checksum, len(spans)])
        del volume
        totals["editions"] += 1
        if ordinal % 8 == 0:
            print("editions", ordinal, flush=True)
    permitted()
    valid(source == path.read_bytes(), "changed_formatter")
    receipt = dict(checker=sha256(Path(__file__).read_bytes()).hexdigest(), code=sha256(source).hexdigest(), totals=dict(totals), selection=key(records),
                   online=False, models=0, academic_acceptance=None)
    stamp = key(receipt)
    store.put(stamp, receipt)
    valid(store.get(stamp) == receipt, "lost_receipt")
    print("formatter", stamp, receipt)


if __name__ == "__main__":
    with patch.object(session, "Probe", StrictProbe):
        session.safe(lambda: session.protected("revision-sample", False, probe))
