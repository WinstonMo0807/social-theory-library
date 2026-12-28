"""Two bounded passes: literal naming frames, then independent uses of the same spelling."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from d2_work import BASE, TrialGuard, desk, shelf
from deep_read import SHA


def run(check):
    items, access, scope = shelf(check)
    import context_desk
    from theory_jobs import Archive
    from catalog.services.academic_reading import authorized_volume, digest, ensure
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.retrieval import context_names as cn
    from catalog.services.retrieval.compiled_evidence import identity

    start = time.monotonic()
    original = context_desk.artifact(context_desk.MANIFEST)
    code = sha256(Path(cn.__file__).read_bytes()).hexdigest()
    runner = sha256(Path(__file__).read_bytes()).hexdigest()
    works = {item["work"] for item in items}
    active = MentionIndex(vocabulary(works))
    ensure(original["scope"] == SHA and original["lexicon"] == active.fingerprint, "changed_inputs")
    verified = {entry["term"] for entry in active.entries.values()}
    counts = Counter()
    words, sources, uses = {}, defaultdict(set), defaultdict(set)
    records = {}

    def volumes(stage):
        for slot, item in enumerate(items):
            if slot and slot % 4 == 0:
                time.sleep(.5)
            scope()
            book = authorized_volume(item, access, check, raw_only=True)
            yield item, book
            scope()
            if slot % 8 == 7 or slot == len(items)-1:
                print(stage, slot+1, len(words), flush=True)

    with Archive(BASE/"artifacts") as store:
        for item, book in volumes("names"):
            job = digest(["quoted-wording", code, book.snapshot])
            page = store.step("quoted-wording", job, lambda: cn.catalog(book, check), scope)
            ensure(page == cn.catalog(book, check), "changed_wording")
            ed = item["edition"]
            records[ed] = dict(key=job, body=identity(page))
            counts["editions"] += int(bool(page["pages"]))
            for n, _, _, hits in page["pages"]:
                for _, _, a, b, key, _, _ in hits:
                    word = book.pages[n-1].text[a:b]
                    ensure(key == digest(word) and words.setdefault(key, word) == word, "name_conflict")
                    sources[key].add(item["work"])
                    counts["frames"] += 1
        scope()
        # This trie has no alias or entity identities. Enforce literal text after trie traversal.
        index = MentionIndex({"entries": [dict(key=k, term=v) for k, v in sorted(words.items())]})
        for item, book in volumes("spellings"):
            ed = item["edition"]
            job = digest(["unresolved-spelling", runner, code, book.snapshot, index.fingerprint])
            def scan():
                hits = defaultdict(list)
                candidates = index.scan(book, check)
                for k, positions in candidates["hits"].items():
                    for n, a, b in positions:
                        if book.pages[n-1].text[a:b] == words[k]:
                            hits[k].append([n, a, b])
                return dict(candidates, hits=dict(hits), state="spelling_only")
            posted = store.step("unresolved-spelling", job, scan, scope)
            # All signed naming occurrences must remain reachable, including those with no other uses.
            page = store.get(records[ed]["key"])
            expected = {(key, n, a, b) for n, _, _, hits in page["pages"]
                        for _, _, a, b, key, _, _ in hits}
            for entry, ref in index.resolved(book, posted, check):
                text, = book.verify(ref)
                key = entry["key"]
                ensure(text == words[key] and digest(text) == key, "normalized_wording")
                seg, = ref["segments"]
                expected.discard((key, seg["page_number"], seg["start"], seg["end"]))
                counts["uses"] += 1
                uses[key].add(item["work"])
            ensure(not expected, "missing_naming_position")
            records[ed].update(uses=job, positions=identity(posted))
        scope()
        ensure(MentionIndex(vocabulary(works)).fingerprint == active.fingerprint, "vocabulary_changed")
        counts.update(spellings=len(words), absent=sum(w not in verified for w in words.values()),
                      named_in_multiple=sum(len(ws)>1 for ws in sources.values()),
                      used_in_multiple=sum(len(ws)>1 for ws in uses.values()),
                      outside_naming_works=sum(bool(ws-sources[k]) for k, ws in uses.items()))
        manifest = dict(scope=SHA, inputs=context_desk.MANIFEST, books=records, counts=dict(counts),
                        code=code, runner=runner, state="unreviewed_wording", model_calls=0)
        receipt = digest(manifest)
        scope()
        store.put(receipt, manifest)
        size = sum((BASE/"artifacts"/(k+".json")).stat().st_size for k in
                   [receipt, *(v[f] for v in records.values() for f in ("key", "uses"))])
        scope()
    return dict(receipt=receipt, counts=counts, bytes=size, seconds=round(time.monotonic()-start, 2))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE, "quoted-wording") as monitor:
            def check():
                monitor.check()
                if desk.request(BASE) != "release":
                    raise InterruptedError("operator")
            result = run(check)
        print(json.dumps(result))
    except InterruptedError:
        raise SystemExit(42)
