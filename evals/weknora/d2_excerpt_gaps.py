"""Classify exact holes from source coordinates. Never assume the omissions are whitespace."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns
from unicodedata import category

from d2_excerpt_windows import (BASE, STATUS, current_windows, desk, freeze, guarded, locked, safe,
                                sha, shelf, valid, volume)
from d2_continuation_audit import reopen


def audit(check, store, args):
    from django.contrib.auth import get_user_model
    from readonly import g
    from catalog.services.discovery_projection import verify_generation_index
    from catalog.services.retrieval import excerpt_windows as ew
    from catalog.services.retrieval import excerpt_readback as rb

    valid(Path(args.file).name == args.file and args.file.startswith("excerpt-windows-"), "path")
    data = locked(BASE/args.file, args.seal)
    reader = get_user_model().objects.get(username="stl-test-reader", is_active=True, is_staff=False)
    items, access, current = shelf(check)
    def stable():
        current()
        valid(data["state"] == "locations_only" and data["generation"] == str(g.pk)
              and verify_generation_index(g) == data["index"]
              and data["code"][1] == sha(Path(ew.__file__))
              and data["units"] == desk.last(BASE/STATUS)["checkpoint"], "moved")
    stable()
    counts, details = Counter(), {}
    for n, item in enumerate(items, 1):
        ed = item["edition"]
        if ed not in data["editions"]:
            continue
        current()
        book, _ = volume(item, access, store, check, current)
        pages = {p.key:p for p in book.pages}
        target = data["editions"][ed]
        expected = target["locators"]
        proofs, classes, tally = {}, {}, Counter()
        for uid, row in expected.items():
            check()
            spans, holes = [], []
            for r in row["ranges"]:
                page = pages[r["page"]]
                bounds = [*r["pieces"], *r["gaps"]]
                spans.append((page.number, min(s[0] for s in bounds), max(s[1] for s in bounds)))
                holes.extend((page.number, a, b) for a,b in r["gaps"])
            proof = book.evidence(spans)
            valid(proof["id"] == uid, "different_excerpt")
            proofs[uid] = proof
            tally["checked"] += 1
            if not holes:
                continue
            reopen(book, proof, reader, check)
            raw = "".join(book.verify(book.evidence(holes)))
            types = Counter("space" if ch.isspace() else category(ch)[0] for ch in raw)
            kind = "whitespace" if raw.isspace() else "punctuation" if types.keys() <= {"P","space"} else "other"
            classes[uid] = kind
            tally[kind] += 1
            tally.update(gaps=len(holes), chars=len(raw), cross=int(len(spans)>1))
            tally.update({"chars_"+k:v for k,v in types.items()})
        anchors = current_windows(book, item, proofs.values(), access, check)
        rebuilt = ew.resolve(book, proofs.values(), anchors, generation=str(g.pk))
        valid(ew.digest(rebuilt) == ew.digest(expected), "different_map")
        matches = rb.from_windows(book, proofs.values(), anchors, generation=str(g.pk))
        valid(not rb.from_windows(book, proofs.values(), anchors, generation=str(g.pk),
                                 withdrawn=[item["rev"]]), "withdrawn_source")
        for uid, proof in proofs.items():
            check()
            if expected[uid]["state"] == "absent" or classes.get(uid) in {"other","punctuation"}:
                valid(uid not in matches, "silently_filled")
                continue
            match = matches[uid]
            valid(match["segments"] == tuple(book.verify(proof)) and
                  ew.digest(match["coverage"]) == ew.digest(expected[uid]), "different_text")
            tally.update(read_back=1, exact_spaces=sum(b-a for _,a,b in match["source_spaces"]))
        for links in target["links"].values():
            causes = {classes[k] for _,k in links if k in classes}
            if causes:
                tally["affected"] += 1
                tally["only_space"] += int(causes == {"whitespace"})
        counts.update(tally)
        details[ed] = dict(counts=dict(tally), gaps=classes)
        print(n, dict(tally), flush=True)
    stable()
    valid(details.keys() == data["editions"].keys() and counts["checked"] == data["counts"]["excerpts"]
          and counts["affected"] == data["counts"]["drafts"] - data["counts"]["all_covered"], "partial")
    report = dict(locations=args.seal, code=sha(Path(__file__)), readback=sha(Path(rb.__file__)),
                  books=details, counts=dict(counts))
    path = BASE/("excerpt-gaps-"+str(time_ns())+".json")
    print(path.name, freeze(path, report), dict(counts), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("seal")
    args = parser.parse_args()
    safe(lambda:guarded("excerpt-gaps", lambda check, store: audit(check, store, args)))
