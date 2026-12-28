"""Serial, resumable integrity inventory. Read-only PostgreSQL, no inference, no body in reports."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time


def check_pressure():
    level = subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"], timeout=5).strip()
    if level not in (b"1", b"2"):
        raise InterruptedError("memory")


def append(path, data):
    with path.open("a", encoding="utf8") as dst:
        print(json.dumps(data, ensure_ascii=False, sort_keys=True), file=dst, flush=True)


def inspect_batch(rows):
    from catalog.models import EvidenceSegment, KnowledgeLegacyMapping
    from catalog.services.knowledge_sources import digest

    ids = [r["id"] for r in rows]
    mapping = dict(KnowledgeLegacyMapping.objects.filter(
        source_type="discovery_document", source_id__in=ids, target_type="anchor",
        quality="verified_text").values_list("source_id", "target_id"))
    # The legacy fallback may be a span; never silently infer a location from an ID.
    missing = {r["id"]: r["span"] for r in rows if r["id"] not in mapping and r["span"]}
    if missing:
        by_span = {str(k): v for k, v in KnowledgeLegacyMapping.objects.filter(
            source_type="evidence_span", source_id__in=list(missing.values()), target_type="anchor",
            quality="verified_text").values_list("source_id", "target_id")}
        mapping.update({key: by_span.get(str(span)) for key, span in missing.items()})
    segments = {}
    for s in EvidenceSegment.objects.filter(anchor_id__in=list(mapping.values())).order_by(
            "anchor_id", "order").values("anchor_id", "anchor__document_revision_id",
            "anchor__validation", "anchor__content_hash", "start", "end", "content_hash",
            "page__page_number", "page__document_revision_id", "page__text", "page__content_hash"):
        segments.setdefault(s["anchor_id"], []).append(s)
    counts = Counter()
    for r in rows:
        counts["rows"] += 1
        counts["keyword"] += int(r["keyword_ready"])
        counts["vector"] += int(r["vector_ready"])
        counts["empty"] += int(not r["text"].strip())
        counts["edge_space"] += int(r["text"].strip() != r["text"])
        parts = segments.get(mapping.get(r["id"]))
        if not parts:
            counts["missing"] += 1
            continue
        last = (0, 0)
        pieces = []
        valid = True
        for s in parts:
            start, end, page = s["start"], s["end"], s["page__page_number"]
            text = s["page__text"]
            exact = text[start:end]
            valid &= (s["anchor__document_revision_id"] == r["document_revision_id"]
                      == s["page__document_revision_id"] and s["anchor__validation"] == "verified_text"
                      and (page, start) >= last and 0 <= start < end <= len(text)
                      and digest(text) == s["page__content_hash"] and digest(exact) == s["content_hash"])
            pieces.append(exact)
            last = (page, end)
        if not valid or digest(pieces) != parts[0]["anchor__content_hash"]:
            counts["invalid_segment"] += 1
        elif "\n".join(pieces) != r["text"]:
            counts["text_mismatch"] += 1
        else:
            counts["verified"] += 1
            counts["cross_page"] += int(len({p["page__page_number"] for p in parts}) > 1)
            if not r["keyword_ready"]:
                counts["verified_not_ready"] += 1
    return counts


def audit(directory, mode, *, batch=200):
    from django.db import connection
    from django.db.models import Count, Q
    from django.db.models.fields.json import KeyTextTransform
    from catalog.discovery_index_models import DiscoveryDocument, DiscoverySourceState
    from catalog.services.discovery_projection import active_generation
    from catalog.services.discovery_sources import edition_scope_records

    if mode not in ("inventory", "verify") or not 1 <= batch <= 400:
        raise ValueError("mode or batch")
    directory = Path(directory)
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        if c.fetchone()[0] != "on":
            raise RuntimeError("requires read-only connection")
    check_pressure()
    generation = active_generation()
    catalog = sorted(edition_scope_records(["public", "registered", "inherit"]))
    identity = sha256(json.dumps([str(generation.pk), catalog]).encode()).hexdigest()
    path = directory / (mode + "-" + identity + ".jsonl")
    done = {}
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            done[r["index"]] = r
    for i, (edition, revision, token) in enumerate(catalog):
        previous = done.get(i, {})
        if previous.get("complete"):
            continue
        check_pressure()
        docs = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
            source_type="edition", source_id=edition, source_revision=revision, scope_token=token)
        state = DiscoverySourceState.objects.filter(generation=generation, source_type="edition",
            source_id=edition, source_revision=revision).first()
        counts = docs.aggregate(n=Count("pk"), k=Count("pk",filter=Q(keyword_ready=True)),
            v=Count("pk",filter=Q(vector_ready=True)))
        stamp = dict(index=i, access=state.indexed_access_status if state else "missing",
            expected=state.expected_count if state else None,
            completed=state.completed_count if state else None,
            receipt=bool(state and state.indexed_at and state.coverage_verified_at and not state.error),
            **counts)
        if previous and any(previous.get(k) != v for k, v in stamp.items()):
            raise RuntimeError("source changed during audit")
        if mode == "inventory":
            append(path, dict(stamp, complete=True))
            continue
        observed = Counter(previous.get("observed", {}))
        cursor = previous.get("cursor")
        while True:
            check_pressure()
            qs = docs.filter(pk__gt=cursor) if cursor else docs
            rows = list(qs.order_by("pk").annotate(span=KeyTextTransform("evidence_span_id","payload"))
                        .values("id","document_revision_id","text","span","keyword_ready","vector_ready")[:batch])
            if not rows:
                if observed["rows"] != counts["n"]:
                    raise RuntimeError("row count changed")
                append(path, dict(stamp, observed=observed, complete=True))
                break
            observed.update(inspect_batch(rows))
            cursor = str(rows[-1]["id"])
            append(path, dict(stamp, observed=observed, complete=False, cursor=cursor))
            time.sleep(.1)
    check_pressure()
    if active_generation() != generation or sorted(edition_scope_records(["public","registered","inherit"])) != catalog:
        raise RuntimeError("catalog changed")
    print(mode, len(catalog), "scopes completed", flush=True)


def gaps(text, ranges):
    """Yield half-open gaps, preserving whitespace and combining overlapping windows once."""
    end = 0
    for lo, hi in sorted(ranges):
        if not 0 <= lo < hi <= len(text):
            raise ValueError("invalid page bounds")
        if lo > end:
            yield end, lo
        end = max(end, hi)
    if end < len(text):
        yield end, len(text)


def page_coverage(directory):
    """Reverse direction: include every revision page even when no indexed segment exists."""
    from collections import defaultdict
    from django.db import connection
    from catalog.models import RevisionPage, KnowledgeLegacyMapping, EvidenceSegment
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services.discovery_projection import active_generation
    from catalog.services.discovery_sources import edition_scope_records, source_queryset
    from catalog.services.knowledge_sources import digest
    from catalog.services.semantic_search import viewer_access_statuses

    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        if cursor.fetchone()[0] != "on":
            raise RuntimeError("requires read-only connection")
    access = viewer_access_statuses(authenticated=True)
    generation = active_generation()
    catalog = sorted(edition_scope_records(access))
    identity = sha256(json.dumps([str(generation.pk),catalog]).encode()).hexdigest()
    path = Path(directory) / ("pages-"+identity+".jsonl")
    done = {}
    if path.exists():
        done = {r["index"]:r for r in map(json.loads,path.read_text().splitlines())}
    for index, (edition, revision, scope) in enumerate(catalog):
        if index in done:
            continue
        check_pressure()
        source = source_queryset("edition", access).filter(pk=edition).values_list(
            "active_catalog_revision__document_revision_id",
            "active_catalog_revision__reader_asset__access_status").get()
        rev, status = source
        documents = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
            source_type="edition", source_id=edition, document_revision_id=rev, source_revision=revision,
            scope_token=scope, access_status=status, keyword_ready=True).order_by()
        anchors = KnowledgeLegacyMapping.objects.filter(source_type="discovery_document",
            source_id__in=documents.values("pk"), target_type="anchor", quality="verified_text")
        positions = EvidenceSegment.objects.filter(anchor_id__in=anchors.values("target_id"),
            anchor__validation="verified_text", anchor__document_revision_id=rev,
            page__document_revision_id=rev).order_by().values_list("page_id","start","end")
        intervals = defaultdict(list)
        for j, (page, start, end) in enumerate(positions.iterator(chunk_size=500)):
            if j % 1000 == 0:
                check_pressure()
            intervals[page].append((start,end))
        counts = Counter()
        for j, (key, text, checksum) in enumerate(RevisionPage.objects.filter(
                document_revision_id=rev).values_list("pk","text","content_hash").iterator(chunk_size=50)):
            if j % 100 == 0:
                check_pressure()
            if digest(text) != checksum:
                raise ValueError("invalid revision page checksum")
            counts["pages"] += 1
            counts["characters"] += len(text)
            counts["nonspace"] += sum(not c.isspace() for c in text)
            counts["empty_pages"] += int(not text.strip())
            counts["unrepresented_pages"] += int(bool(text.strip()) and not intervals.get(key))
            misses = 0
            for a,b in gaps(text,intervals.pop(key, [])):
                counts["gap_chars"] += b-a
                consumed = sum(not c.isspace() for c in text[a:b])
                counts["gap_nonspace"] += consumed
                misses += consumed
            counts["pages_with_gap_nonspace"] += int(bool(misses))
        if intervals:
            raise ValueError("orphan segment")
        append(path,dict(index=index,access=status,observed=counts))
        time.sleep(.1)
    if generation != active_generation() or catalog != sorted(edition_scope_records(access)):
        raise RuntimeError("catalog changed")
    print("reverse coverage", len(catalog))


def index_coverage(directory, *, batch=160):
    """Inspect actual local index values. Use only reader-visible, current sources.

    Fetch by authoritative ID and scope. Count unexpected rows separately with
    an aggregate filter. Never persist document text or vector values.
    """
    from urllib.parse import urlsplit
    from django.conf import settings
    from django.db import connection
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services.discovery_indexing import _valid_cached_vector
    from catalog.services.discovery_projection import active_generation, meili, verify_generation_index
    from catalog.services.discovery_sources import edition_scope_records
    from catalog.services.semantic_search import viewer_access_statuses

    if not 1 <= batch <= 200 or urlsplit(settings.MEILISEARCH_URL).hostname not in ("localhost","127.0.0.1","::1"):
        raise ValueError("requires local index and bounded batch")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        if cursor.fetchone()[0] != "on":
            raise RuntimeError("read-only database required")
    access = viewer_access_statuses(authenticated=True)
    generation = active_generation()
    expected = verify_generation_index(generation)
    if not expected.get("updatedAt"):
        raise ValueError("cannot identify index state")
    catalog = sorted(edition_scope_records(access))
    identity = sha256(json.dumps([expected["updatedAt"], str(generation.pk), catalog]).encode()).hexdigest()
    path = Path(directory) / ("physical-"+identity+".jsonl")
    done = {}
    if path.exists():
        for row in map(json.loads, path.read_text().splitlines()):
            done[row["index"]] = row
    url = f"/indexes/{generation.uid}/documents/fetch"
    fields = ["id","channel","access_status","source_type","source_id","source_revision",
              "scope_token","input_hash","normalized_text"]
    for index, (edition, revision, scope) in enumerate(catalog):
        check_pressure()
        record = done.get(index, {})
        if record.get("complete"):
            continue
        if generation != active_generation() or expected != verify_generation_index(generation):
            raise RuntimeError("changed index")
        docs = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
            source_type="edition", source_id=edition, source_revision=revision, scope_token=scope,
            access_status__in=access)
        last = record.get("cursor")
        counters = Counter(record.get("observed",{}))
        while True:
            check_pressure()
            qs = docs.filter(pk__gt=last) if last else docs
            rows = list(qs.order_by("pk").values(*fields,"keyword_ready","vector_ready")[:batch])
            if not rows:
                if counters["sql"] != docs.count():
                    raise RuntimeError("source changed")
                # Count only, within this exact reader scope. No scan of private content.
                query = ['channel = "passages"', "scope_token = "+json.dumps(scope),
                         "access_status IN "+json.dumps(access)]
                total = meili("POST",url,dict(filter=query,limit=1,fields=["id"]))["total"]
                counters["in_scope"] = total
                append(path, dict(index=index,observed=counters,complete=True))
                break
            keys = [str(row["id"]) for row in rows]
            fetched = meili("POST",url,dict(ids=keys,limit=len(keys),retrieveVectors=True,
                                 fields=fields+["_vectors"]))["results"]
            by_id = {r["id"]:r for r in fetched}
            if len(by_id) != len(fetched) or not by_id.keys() <= set(keys):
                raise ValueError("unrequested record")
            for r in rows:
                counters["sql"] += 1
                row = by_id.get(str(r["id"]))
                if not r["keyword_ready"]:
                    counters["unready_present" if row else "unready_absent"] += 1
                    continue
                if row is None:
                    counters["missing"] += 1
                    continue
                for field in fields:
                    if row.get(field) != str(r[field]):
                        counters["mismatch_"+field] += 1
                if all(row.get(field) == str(r[field]) for field in fields):
                    counters["matched"] += 1
                vector = _valid_cached_vector((row.get("_vectors") or {}).get("discovery"), generation.dimensions)
                counters["valid_shape_norm" if r["vector_ready"] and vector is not None else "invalid_vector"] += 1
            last = keys[-1]
            append(path, dict(index=index,cursor=last,observed=counters,complete=False))
            if counters["sql"] >= 40 and counters["matched"] == 0:
                raise ValueError("unexpected response shape")
            time.sleep(.075)
    if (generation != active_generation() or expected != verify_generation_index(generation)
            or catalog != sorted(edition_scope_records(access))):
        raise RuntimeError("catalog or physical index changed")
    print("index inspected", len(catalog))
