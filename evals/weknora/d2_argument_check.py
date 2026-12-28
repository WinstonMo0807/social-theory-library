"""Exercise the actual Mac bundle against the frozen shelf. No decisions or questions in the receipt."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import time

from pressure_guard import TrialGuard

BASE = Path.home()/".local/share/stl/weknora-standard/d2-20261225"


def audit(monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import blind_review as blind
    import context_desk as desk
    import research_desk as app
    from catalog.services.academic_reading import ensure, digest
    from catalog.services.retrieval import argument_reading
    from reading import academic_reference
    from compilation_status import request

    root = Path(os.environ["ST"]).resolve()
    ensure(root.name == "Resources" and root.parent.parent.suffix == ".app", "wrong_target")
    code = {}
    for m in (desk, app, blind, argument_reading, academic_reference):
        path = Path(m.__file__).resolve()
        ensure(path.is_relative_to(root), "unbundled")
        code[m.__name__] = sha256(path.read_bytes()).hexdigest()

    def check():
        monitor()
        if request(BASE) != "release":
            raise InterruptedError("operator")

    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        ensure(cursor.fetchone()[0] == "on", "read_only")
    users = get_user_model().objects.filter(is_active=True)
    reader = users.get(username="stl-test-reader")
    admin = users.get(username="stl-test-admin")
    desk.access(admin)
    guide = desk.artifact(desk.MANIFEST)
    scope = desk.authorized(admin, guide, [])
    allowed = scope[-1]
    ensure(len(allowed) == 58, "scope_drift")
    stats = Counter()
    elapsed = defaultdict(list)

    def deny(user, req, name, error=ValueError):
        check()
        try:
            app.serve(user, req)
        except error:
            stats[name] += 1
        else:
            raise ValueError(name)

    def fetch(seed, item, **filters):
        check()
        masked = "index" in seed
        kind = "masked" if masked else "literal" if filters.get("word") else "linked"
        t0 = time.monotonic()
        result = app.serve(admin, dict(supplement=seed, **filters))
        elapsed[kind].append(round(1000*(time.monotonic()-t0)))
        stats[kind] += 1
        ensure(masked == result["masked"] and result["offset"] == filters.get("offset", 0), "wrong_mode")
        focus = [p for p in result["local"] if p["kind"] == "focus"]
        if masked:
            _, candidate = queue[seed["index"]]
            expected = candidate["segments"]
            ensure(not any(result[k] for k in ("total", "related", "words", "sections")), "revealed_hints")
        else:
            expected = [[seed["page"], seed["start"], seed["end"]]]
            ensure(focus[0]["section"], "no_focus_heading")
            count = 0
            for entry in result["sections"]:
                ensure(entry["first"] == count and entry["count"] > 0, "skipped_section")
                count += entry["count"]
            ensure(count == result["total"], "section_count")
            for pos, piece in enumerate(result["related"], result["offset"]):
                section, = [s for s in result["sections"] if s["first"] <= pos < s["first"]+s["count"]]
                ensure(section["label"] == piece["section"], "jump_target")
        ensure([[p["target"]["page"], p["start"], p["end"]] for p in focus] == expected, "moved_hit")
        if len({p["target"]["page"] for p in result["local"]}) > 1:
            stats["adjacent_requests"] += 1
        segments = result["local"] + result["related"]
        numbers = {p["target"]["page"] for p in segments} | set(result["blank"])
        pages = {p.page_number:p for p in desk.RevisionPage.objects.filter(
            document_revision_id=item["rev"], page_number__in=numbers)}
        ensure(numbers == pages.keys() and all(not pages[n].text.strip() for n in result["blank"]),
               "wrong_blank")
        for p in segments:
            n = p["target"]["page"]
            a, b = p["start"], p["end"]
            page = pages[n]
            ensure(p["target"] == dict(asset=item["asset"], revision=item["rev"], page=n)
                   and p["printed"] == page.printed_label and 0 <= a < b <= len(page.text)
                   and digest(page.text) == page.content_hash and page.text[a:b] == p["text"], "wrong_cut")
            stats["pieces"] += 1
            if p["kind"] == "related":
                ensure(p["signals"] and p["forms"] and filters.get("word", "") in p["text"]
                       and not any(n == m and a < y and b > x for m,x,y in expected), "wrong_link")
                stats["linked_pieces"] += 1
            else:
                fields = {"target","printed","id","text","start","end","kind"}
                if not masked and p["kind"] == "focus":
                    fields.add("section")
                ensure(set(p) == fields, "non_raw")
        return result

    queue = blind.load_queue()
    samples = {}
    for i, (_, c) in enumerate(queue):
        samples.setdefault(c["edition"], dict(index=i, id=c["id"]))
    ensure(len(samples) == 57, "masked_shelf")
    masked = next(iter(samples.values()))
    deny(reader, dict(supplement=masked), "reader_denied", PermissionError)
    for bad in (dict(cue="note"), dict(word="A"), dict(decision={}), dict(offset=6)):
        deny(admin, dict(supplement=masked, **bad), "masked_bad_request")
    deny(admin, dict(supplement=dict(masked, id="other")), "masked_bad_id")
    for i, (ed, item) in enumerate(allowed.items()):
        check()
        if ed in samples:
            fetch(samples[ed], item)
        page = app.serve(admin, dict(context=True, role="any", editions=[ed]))
        seed = page["hits"][0]["selection"]
        ensure(seed["edition"] == ed, "out_of_scope")
        fetch(seed, item)
        stats["editions"] += 1
        if i % 4 == 3:
            time.sleep(.3)
    seed = app.serve(admin, dict(context=True, role="person_across"))["hits"][0]["selection"]
    item = allowed[seed["edition"]]
    deny(reader, dict(supplement=seed), "reader_denied", PermissionError)
    for key in ("checksum", "revision", "stamp", "edition"):
        deny(admin, dict(supplement=dict(seed, **{key:"changed"})), "stale_selection")
    first = fetch(seed, item)
    ensure(first["words"] and first["total"] > 6, "no_pages")
    stamp = first["stamp"]
    for bad in (dict(word="不存在的选区词"), dict(offset=6, stamp="stale"),
                dict(offset=6, stamp=stamp, cue="note"), dict(offset=1, stamp=stamp),
                dict(offset=6*(1+first["total"]//6), stamp=stamp)):
        deny(admin, dict(supplement=seed, **bad), "bad_filter")
    ids = [p["id"] for p in first["related"]]
    for offset in range(6, first["total"], 6):
        page = fetch(seed, item, stamp=stamp, offset=offset)
        ensure(first["total"] == page["total"] and page["stamp"] == stamp
               and page["sections"] == first["sections"], "drift")
        ids.extend(p["id"] for p in page["related"])
        if offset % 24 == 0:
            time.sleep(.3)
    ensure(len(set(ids)) == len(ids) == first["total"], "skip_or_repeat")
    stats["paged_links"] = len(ids)
    stats["paged_sections"] = len(first["sections"])
    literal = fetch(seed, item, word=first["words"][0])
    ensure(literal["total"] > 0, "literal_not_found")
    stats["literal_links"] = literal["total"]
    # Select by chapter coverage alone, with no use of the old ranking pool or its topics.
    from catalog.services.academic_reading import authorized_volume
    vocab = desk.MentionIndex(desk.vocabulary({v["work"] for v in allowed.values()}))
    for ed,item in allowed.items():
        check()
        book = authorized_volume(item,scope[1],check)
        if len(book.headings) < 2:
            continue
        ptr = guide["books"][ed]
        lookup = argument_reading.ArgumentIndex(book,desk.artifact(ptr["key"],ptr["body"]),vocab,check)
        coverage = defaultdict(set)
        for forms in lookup.by_target.values():
            for addr,key,_,_ in forms:
                group,_ = lookup.outline.locate(*addr)
                if group:
                    coverage[key].add(group)
        if not coverage:
            continue
        best = max(coverage,key=lambda k:len(coverage[k]))
        if len(coverage[best]) < 3:
            continue
        query = vocab.entries[best]["term"]
        page = app.serve(admin,dict(context=True,role="any",editions=[ed],query=query))
        seed = page["hits"][0]["selection"]
        first = fetch(seed,item)
        if len(first["sections"]) < 2 or first["sections"][-1]["first"] < 6:
            continue
        last = first["sections"][-1]
        offset = last["first"]//6*6
        jumped = fetch(seed,item,stamp=first["stamp"],offset=offset)
        focused = jumped["related"][last["first"]-offset]
        ensure(first["sections"] == jumped["sections"] and focused["section"] == last["label"]
               and focused["section"] == lookup.outline.locate(focused["target"]["page"],
                   focused["start"],focused["end"])[1], "missed_jump")
        stats["jumped_books"] += 1
        stats["jump_sections"] += len(first["sections"])
        if stats["jumped_books"] == 4:
            break
    ensure(stats["jumped_books"] > 0, "no_section_jumps")
    check()
    ensure(scope == desk.authorized(admin, guide, []), "lost_access")
    timings = {k:[sorted(values)[ceil(len(values)*q)-1] for q in (.5, .95)] for k,values in elapsed.items()}
    return dict(stats=stats, timings_ms=timings, guide=desk.MANIFEST, masked=blind.MASKED,
                code=code, audit=sha256(Path(__file__).read_bytes()).hexdigest(),
                model_calls=0, decisions=0, publication=False)


if __name__ == "__main__":
    os.umask(0o077)
    with TrialGuard(BASE, "argument-bundle") as guard:
        result = audit(guard.check)
    data = json.dumps(result, sort_keys=True).encode()
    key = sha256(data).hexdigest()
    with (BASE/("argument-bundle-"+key+".json")).open("xb") as out:
        out.write(data)
    print(key, result["stats"], result["timings_ms"])
