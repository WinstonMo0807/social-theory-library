"""Verify a completed Standard import. No login, provisioning or mutation of the KB.

The caller owns the session, the approved pilot and a separate private replay file.
Do not pass any credentials via the CLI. Keep the receipt and source IDs local.
"""
from collections import Counter
import json
from pathlib import Path
import time

from catalog.services.retrieval.weknora import require, verify_chunk
from catalog.services.retrieval.weknora_import import import_staged


def expected_documents(client, original, added):
    expected = {}
    chunks = set()
    for manifest in (original, added):
        require(manifest["kb"] == client.kb and not manifest["pending"]
                and manifest["model"] == added["model"] and manifest["generation"] == added["generation"])
        for key, row in manifest["bindings"].items():
            require(row["source"]["document"] == key and row["source"]["access"] == "public")
            require(row["knowledge"] not in expected and row["chunk"] not in chunks)
            expected[row["knowledge"]] = row
            chunks.add(row["chunk"])
    require(len({r["source"]["document"] for r in expected.values()}) == len(expected))
    return expected


def inventory(client, expected, embedding_id, guard):
    """Exhaust the complete private pilot, including the original sample."""
    seen = set()
    statuses = Counter()
    page = 1
    while True:
        guard()
        res = client.request("GET", f"knowledge-bases/{client.kb}/knowledge",
                             params={"page_size":100, "page":page})
        require(res["total"] == len(expected) and res["data"])
        for row in res["data"]:
            key = row["id"]
            require(key not in seen and key in expected)
            seen.add(key)
            source = expected[key]["source"]
            require(row["knowledge_base_id"] == client.kb and row["title"] == "STL-"+source["document"])
            require(row["parse_status"] == "completed" and row["enable_status"] == "enabled"
                    and row["type"] == "manual" and row["embedding_model_id"] == embedding_id)
            statuses[row.get("summary_status") or "unspecified"] += 1
        if len(seen) == len(expected):
            break
        page += 1
    require(seen == set(expected))
    return {"pages":page, "documents":len(seen), "summary_states":dict(statuses)}


class ReadOnlyReplay:
    """Exercise the actual import logic again, stopping before any attempted write."""
    def __init__(self, client, expected, guard):
        self.client = client
        self.kb = client.kb
        self.expected = expected
        self.guard = guard
        self.checked = set()
        self.calls = 0

    def request(self, method, path, **kwargs):
        require(method == "GET")
        self.guard()
        listing = path == f"knowledge-bases/{self.kb}/knowledge"
        key = path.removeprefix("chunks/")
        require(listing or (path.startswith("chunks/") and key in self.expected))
        result = self.client.request(method, path, **kwargs)
        self.calls += 1
        if listing:
            require(result["total"] == len(self.expected))
            return result
        require(result["total"] == len(result["data"]) == 1)
        chunk = result["data"][0]
        require(chunk["knowledge_id"] == key and chunk["knowledge_base_id"] == self.kb
                and chunk["is_enabled"] is True and chunk["index_status"] == "ready"
                and chunk["content_revision"] == 0)
        verify_chunk(chunk, self.expected[key])
        self.checked.add(key)
        return result


def verify_edition(client, generation, scopes, plan_path, receipt_path, baseline_path,
                   replay_path, embedding_id, *, guard, batch_size=20):
    """Recheck every original and new chunk on an independent, read-only pass."""
    guard()
    begin = time.monotonic()
    plan = json.loads(Path(plan_path).read_text())
    src = Path(receipt_path).read_bytes()
    old = Path(baseline_path).read_bytes()
    added, baseline = json.loads(src), json.loads(old)
    require(set(plan["sources"]) == set(added["bindings"]) and plan["complete"] is True)
    expected = expected_documents(client, baseline, added)
    before = inventory(client, expected, embedding_id, guard)
    copy = Path(replay_path)
    require(not copy.parent.stat().st_mode & 0o077 and not copy.is_symlink())
    with copy.open("xb") as stream:
        stream.write(src)
    reader = ReadOnlyReplay(client, expected, guard)
    for row in baseline["bindings"].values():
        reader.request("GET", "chunks/"+row["knowledge"])
    replay = import_staged(reader, generation, scopes, plan_path, copy, guard=guard,
                           batch_size=batch_size)
    require(added == replay and set(expected) == reader.checked)
    after = inventory(client, expected, embedding_id, guard)
    require(before == after and Path(receipt_path).read_bytes() == src
            and Path(baseline_path).read_bytes() == old)
    rows = list(added["bindings"].values())
    return dict(catalog=after, new_verified=len(rows), original_verified=len(baseline["bindings"]),
                anchors=len({r["source"]["anchor"] for r in rows}),
                pages=len({s["page_number"] for r in rows for s in r["source"]["segments"]}),
                rebased=sum("projection" in r for r in rows), replay_reads=reader.calls,
                replay_writes=0, original_receipts_unchanged=True,
                elapsed_seconds=round(time.monotonic()-begin,3))


def reader_readback(manifest, generation, scopes, *, guard):
    """Read original, untrimmed selections from the serving Reader as a public visitor."""
    from django.contrib.auth.models import AnonymousUser
    from catalog.models import RevisionPage
    from catalog.services.retrieval.weknora import checked_bindings, fingerprint
    from reading import research

    guard()
    bindings = checked_bindings(generation, scopes, ["public"], {}, manifest)
    require(len(bindings) == len(manifest["bindings"]))
    viewer = AnonymousUser()
    pages = {}
    rebased = 0
    for i,row in enumerate(bindings.values()):
        guard()
        s = row["source"]
        anchors = []
        for part in s["segments"]:
            page = (s["revision"], part["page_number"])
            if page not in pages:
                pages[page] = RevisionPage.objects.values_list("content_hash",flat=True).get(
                    document_revision_id=page[0], page_number=page[1])
            anchors.append(dict(asset_id=s["asset"], work_id=s["work"], edition_id=s["edition"],
                document_revision_id=page[0], pdf_page=page[1], content_hash=pages[page],
                selection_start=part["start"], selection_end=part["end"]))
        ref = research.resolve_reference(anchors[0] if len(anchors) == 1 else {"anchors":anchors}, viewer, strict=True)
        require(fingerprint(ref["quote"]) == s["text_hash"] and ref["reader_url"]
                and len(ref["quote"]) == s["length"])
        if "projection" in row:
            p = row["projection"]
            require(fingerprint(ref["quote"][p["start"]:p["end"]]) == p["text_hash"])
            rebased += 1
        compact = research.compact_reference(ref)
        again = research.resolve_reference(compact, viewer, strict=True)
        require(again["reference_id"] == ref["reference_id"] and again["quote"] == ref["quote"]
                and again["reader_url"] == ref["reader_url"])
        if i%20 == 19:
            time.sleep(.1)
    guard()
    require(checked_bindings(generation,scopes,["public"],{},manifest) == bindings)
    return dict(verified=len(bindings),rebased=rebased,pages_with_anchors=len(pages))
