"""Audit frozen navigation against STL's current, authorized PDF and revision. No structure writes."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from books import verify_physical
from contexts.session import protected, safe
from d2_discourse_plan import SHA, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited

FOLDER = Path(__file__).resolve().parents[5]/"audit"/"智能书签逐本核验-20261225"/"核验数据"
SEAL = "3fba989f72244b7212c188c521c82d2ff6b3581b91275712ca88008aeef9e7ee"


def inventory(watch):
    valid(not FOLDER.is_symlink(), "redirected_audit")
    result = {}
    for n in range(1, 59):
        watch()
        path = FOLDER/f"{n:02}.json"
        valid(not path.is_symlink() and path.is_file() and path.stat().st_size < 1000000, "bad_file")
        result[path.name] = sha(path)
    valid(key(result) == SEAL, "changed_inventory")
    return result


def one(book, proposal, watch, off):
    import fitz
    from catalog.models import Asset, RevisionPage
    from catalog.services.research import outline_evidence as oe

    asset = Asset.objects.get(pk=book.source["asset"], edition_id=book.source["edition"],
                              kind=Asset.Kind.NORMALIZED)
    path, st = verify_physical.verified(asset, book, watch)
    grouped = defaultdict(list)
    for i, entry in enumerate(proposal["proposed"]):
        grouped[entry["pdf_page"]].append((i, entry))
    rows = {}
    with fitz.open(str(path)) as pdf:
        valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count == len(book.pages), "bad_pdf")
        for n, entries in sorted(grouped.items()):
            watch()
            page = pdf[n-1]
            snap = RevisionPage.objects.get(pk=book.pages[n-1].key, document_revision_id=book.source["rev"])
            for i, entry in entries:
                watch()
                rows[i] = oe.compare(book, entry, snap, page)
    valid(st == path.stat(), "changed_file")
    ordered = [rows[i] for i in range(len(proposal["proposed"]))]
    for row, verdict in zip(ordered, oe.triage(ordered), strict=True):
        row["review"] = verdict
        if row["anchor"]:
            valid(row["anchor"]["id"] not in off and row.get("heading") not in off, "retired_source")
    return dict(rows=ordered, pages=len(grouped), size=st.st_size, headings=len(book.headings))


def run(check, store, first, books, summarize):
    import fitz
    from catalog.services import academic_reading, page_geometry
    from catalog.services.research import outline_evidence as oe
    watch, _ = limited(store, check)
    files = inventory(watch)
    items, access, _, _, _, edits, off, fresh = sources(watch)
    code = [sha(Path(m.__file__)) for m in (oe, oe.revision_boxes, page_geometry,
                                             academic_reading, verify_physical)]
    rule = key([SHA, SEAL, fitz.VersionBind, sha(Path(__file__)), code, edits, sorted(off)])
    receipts, stats = {}, defaultdict(Counter)
    totals = Counter()
    for i in (range(1, 59) if summarize else range(first, first+books)):
        fresh()
        item = items[i-1]
        ed = item["edition"]
        path = FOLDER/f"{i:02}.json"
        raw = path.read_bytes()
        valid(sha256(raw).hexdigest() == files[path.name], "moved_proposal")
        proposal = json.loads(raw)
        book = academic_reading.authorized_volume(item, access, watch)
        oe.bind(book, proposal, i, off)
        identity = dict(rule=rule, ordinal=i, edition=ed, snapshot=book.snapshot, file=files[path.name])
        token = key(["outline-audit", identity])
        if summarize:
            data = store.get(token)
            valid(data and data["source"] == identity, "missing_audit")
        else:
            data = dict(source=identity, **one(book, proposal, watch, off))
            fresh()
            store.put(token, data)
        valid(ed not in receipts and data["headings"] == len(book.headings), "duplicate_or_moved")
        receipts[ed] = [token, key(data)]
        for k in ("size", "headings", "pages"):
            totals[k] += data[k]
        for entry, row in zip(proposal["proposed"], data["rows"], strict=True):
            valid(row["nav"] == oe.digest(entry) and row["page"] == entry["pdf_page"], "changed_entry")
            if row["anchor"]:
                book.verify(row["anchor"])
                valid(row["anchor"]["id"] not in off and row.get("heading") not in off, "retired_source")
            for k in ("match", "review", "relation", "point", "block", "origin"):
                stats[k][row[k]] += 1
            totals["entries"] += 1
        fresh()
        del book
    valid(files == inventory(watch), "changed_audit")
    fresh()
    print(first, len(receipts), dict(totals), dict(stats["review"]), flush=True)
    if summarize:
        valid(len(receipts) == 58 and totals["entries"] == 2890, "incomplete")
        result = dict(rule=rule, code=code, inventory=SEAL, shelf=SHA, receipts=receipts, totals=dict(totals),
                      stats={k:dict(v) for k,v in stats.items()}, publication=False, academic_acceptance=None)
        store.put(key(result), result)
        print(key(result), result["stats"], flush=True)


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("--first", type=int, default=1)
    p.add_argument("--books", type=int, default=4)
    p.add_argument("--summarize", action="store_true")
    args = p.parse_args()
    if not 1 <= args.books <= 4 or not 1 <= args.first <= 59-args.books:
        p.error("Choose 1 to 4 consecutive editions in the frozen shelf.")
    safe(lambda: protected("outline-audit", False, lambda check, store: run(check, store, **vars(args))))
