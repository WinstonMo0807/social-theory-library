"""Read-only verification of the input actually used by each second reading."""
from collections import Counter, defaultdict
from pathlib import Path
from time import sleep

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_wiki_role_audit import coordinates
from d2_work import SHA

VERSION = "reading-context-audit-2"


def compare(book, rows, record, title, group, counts, distinct):
    """Check visibility against page coordinates independently of the desk's intervals."""
    from catalog.services.research import reading_context as rc
    oc = rc.oc
    entries = record["entries"]
    a, b = record["start"], record["stop"]
    method = oc.retry_request if record["source"].get("retry_of") else oc.request
    req = method(book, rows, a, b, record["source"]["model"])
    valid(req[0] == record["source"]["input"], "input_drift")
    counts.update(records=1, drafts=len(entries), sentences=b-a)
    if not entries:
        valid(group and not group["units"], "missing_original")
        counts.update(no_drafts=1, no_draft_sentences=b-a, no_draft_holds=len(record["holds"]))
    if group:
        valid(not any(group[k] for k in ("publication_eligible","retrieval_eligible","speaker_verified")),
              "unsafe_context")
    visible = req[2]
    wanted = set()
    near_cut = False
    for i in range(max(a-2, 0), min(b+2, len(rows))):
        if any(r.stream != rows[a].stream for r in rows[min(i,a):max(i+1,b)]):
            continue
        ref = rows[i].proof
        pos = coordinates(ref)
        text = "".join(book.verify(ref))
        unused = [e["unit"]["id"] for e in entries if not any(
            part["parent"] == ref for part in e["selected"])]
        distance = i-a if i < a else i-b+1 if i >= b else 0
        if not distance:
            if entries and not unused:
                continue
            offered = "".join(s for _, n, s in visible["原文"] if n == str(i-a+1))
            valid(offered.rstrip() == text.rstrip(), "focus_drift")
            sent = set(pos[:len(offered)])
        elif distance == -1:
            n = len(visible["前文"])
            valid(n and text[-n:] == visible["前文"], "suffix_drift")
            sent = set(pos[-n:])
        elif distance == 1:
            n = len(visible["后文"])
            valid(n and text[:n] == visible["后文"], "prefix_drift")
            sent = set(pos[:n])
        else:
            sent = set()
        head = rc.look.body_start(book, ref, title)
        marks = rc.offsets(text, head)
        if not marks:
            continue
        kind = ("focus" if not distance else "near" if abs(distance) == 1 else "far")
        counts[kind] += 1
        distinct[kind].add(ref["id"])
        if not distance:
            counts["unselected_pairs"] += len(unused)
            if len(unused) != len(entries):
                counts["sibling_used"] += 1
        elif kind == "near" and len(sent) < len(pos):
            counts["clipped"] += 1
        clipped = False
        for lo, hi, name in marks:
            chars = pos[lo:hi]
            state = ("selectable" if not distance else "outside" if sent.isdisjoint(chars)
                     else "background" if sent.issuperset(chars) else "partial")
            if kind == "near" and state in ("partial", "outside"):
                clipped = True
                counts["cut_" + name] += 1
            wanted.add((ref["id"], distance, name, chars, state, tuple(unused) if not distance else ()))
            counts[kind + "_" + state] += 1
        if clipped:
            counts["cut_sentences"] += 1
            distinct["cut"].add(ref["id"])
            near_cut = True
    actual = [(line["ref"]["id"], line["distance"], m["kind"], coordinates(m["ref"]),
               m["visibility"], tuple(line["unused"]))
              for line in (group["lines"] if group else []) for m in line["marks"]]
    valid(len(wanted) == len(actual) and wanted == set(actual)
          and bool(group) == (bool(wanted) or not entries), "visibility")
    if not entries and near_cut:
        counts["cut_without_draft"] += 1
    return near_cut


def operator(watch, expected, missing, counts):
    from django.contrib.auth import get_user_model
    import sequence_desk as desk
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    eds = sorted(expected["#语境"])
    def call(books, user=admin, **extra):
        watch()
        args = dict(discourse=True, view="sequence", section="continuous", mode="units",
                    editions=books, query="#语境")
        return desk.open_sequence(user, dict(args, **extra))
    def deny(code, books, **extra):
        try:
            call(books, **extra)
        except (ValueError, PermissionError) as exc:
            valid((code=="permission" and isinstance(exc, PermissionError)) or str(exc)==code, "wrong_denial")
            counts["denied"] += 1
        else:
            raise ValueError("admitted")
    valid({r["id"] for r in call([])["shelf"]} == set(eds), "wrong_scope")
    deny("permission", eds[:1], user=reader)
    deny("request", eds[:3])
    deny("request", eds[:1], decision={})
    deny("not_compiled", [missing])
    for query, by_book in expected.items():
        for i in range(0, len(eds), 2):
            pair = eds[i:i+2]
            wanted = [x for ed in pair for x in by_book[ed]]
            seen = []
            cursor = None
            while True:
                out = call(pair, query=query, cursor=cursor)
                watch()
                counts["batches"] += 1
                valid(len(out["blocks"]) <= 6, "oversize")
                seen.extend(key(block) for block in out["blocks"])
                valid(seen == wanted[:len(seen)], "wrong_order")
                if not out["cursor"]:
                    break
                valid(out["blocks"] and len(seen)<len(wanted), "stuck")
                cursor = [out["cursor"][k] for k in ("ordinal", "edition", "stamp")]
                if counts["batches"] == 1:
                    deny("stale_cursor", pair, query="#语境 截短", cursor=cursor)
                    deny("stale_cursor", pair[:1], cursor=cursor)
                sleep(.3)
            valid(seen == wanted and len(set(seen)) == len(seen), "lost_cards")
            print("desk", i, len(seen), flush=True)


def audit(check, store):
    import chapter_thread_desk as app
    from catalog.models import Work
    from catalog.services.research import reading_context as rc
    watch, budget = limited(store, check)
    items, access, manifest, stages, preview, edits, off, fresh = sources(watch)
    stage = stages[-1]
    totals = Counter()
    distinct = defaultdict(set)
    expected = {"#语境": {}, "#语境 截短": {}}
    for item in items:
        ed = item["edition"]
        if ed not in stage[2]["books"]:
            continue
        fresh()
        book = app.authorized_volume(item, access, watch)
        title = Work.objects.get(pk=item["work"]).title
        records, view = app.ui.rebuild(book, manifest[ed], stage, watch)
        atlas = app.artifact(manifest[ed]["atlas"])
        queue = app.artifact(stage[3]["index"][ed]["queue"])
        for by_book in expected.values():
            by_book[ed] = []
        for r, rows, heading in rc.windows(book, atlas, queue, records, view, watch):
            group = rc.inspect_record(book, rows, r, heading, withdrawn=off)
            cut = compare(book, rows, r, heading, group, totals, distinct)
            if group:
                card = app.ui.context_card(book, title, r, group)
                expected["#语境"][ed].append(key(card))
                if cut:
                    expected["#语境 截短"][ed].append(key(card))
                totals.update(cards=1, cut_cards=int(cut))
                valid(len({p["key"] for p in card["proofs"]})==len(card["proofs"]), "duplicate_piece")
                for p in card["proofs"]:
                    valid(p["edition"]==ed and book.pages[p["page"]-1].text[p["start"]:p["end"]]==p["exact"]
                          and p["url"]==app.page_link(dict(asset=item["asset"],rev=item["rev"],
                              segments=[dict(page_number=p["page"])])), "wrong_source")
                    totals["pieces"] += 1
        totals["editions"] += 1
        print("checked", totals["editions"], totals["records"], totals["cards"], flush=True)
        budget.measure(totals["records"], "context")
    valid(totals["drafts"]==stage[2]["counts"]["proposals"], "lost_drafts")
    operator(watch, expected, next(i["edition"] for i in items if i["edition"] not in expected["#语境"]), totals)
    watch()
    fresh()
    files = [Path(__file__), *(Path(m.__file__) for m in (app.ui, rc, rc.oc, rc.oc.cr, rc.transitions, rc.cues))]
    report = dict(protocol=VERSION, preview=preview, shelf=SHA, samples=key(expected), events=key(edits),
                  counts=dict(totals), unique={k:len(v) for k,v in distinct.items()},
                  code={p.name:sha(p) for p in files}, expert_judgment=None)
    stamp = key(report)
    store.put(stamp, report)
    valid(store.get(stamp)==report, "wrong_receipt")
    store.event(VERSION, stamp, "readonly", counts=dict(totals))
    print(stamp, dict(totals), report["unique"], flush=True)


if __name__ == "__main__":
    safe(lambda: guarded(VERSION, audit))
