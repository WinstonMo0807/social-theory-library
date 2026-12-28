"""Show a held reading against exactly what the second reader could see.

Never assign support from proximity or word overlap. No retrieval edges or
knowledge objects are created. Reopen only within an authorized book review.
"""
from difflib import SequenceMatcher

from ..academic_reading import digest, ensure
from ..retrieval import continuous_notes

VERSION = "pending-context-1"
LABELS = {"before":"前文", "after":"后文", "body":"本段"}


def visible(book, record, rows):
    """Use the same clipped surroundings as continuous_reading.context."""
    return _visible(book, record, [r.proof for r in rows])


def _visible(book, record, body):
    ensure(record["id"] == digest({k:v for k,v in record.items() if k != "id"})
           and record["source"]["edition"] == book.source["edition"], "changed_record")
    context = record["context"]
    ensure(body and [r["id"] for r in body] == [c["id"] for c in record["coverage"]]
           and len({p["id"] for p in context}) == len(context), "changed_sentences")
    start = int(context[0] != body[0])
    stop = start + len(body)
    ensure(context[start:stop] == body and len(context) - stop in (0, 1), "unbound_context")
    for i, ref in enumerate(context):
        text = "".join(book.verify(ref))
        if i < start:
            yield "before", continuous_notes.narrow(book, ref, max(0, len(text)-100), len(text))
        elif i >= stop:
            yield "after", continuous_notes.narrow(book, ref, 0, min(100, len(text)))
        else:
            yield "body", ref


def overlap(book, sources, statement):
    """Use exact characters. Six letters or digits is a display threshold only."""
    if not isinstance(statement, str) or not 0 < len(statement) <= 100:
        return
    for area, parent in sources:
        text = "".join(book.verify(parent))
        matches = SequenceMatcher(None, statement, text, autojunk=False).get_matching_blocks()
        # Preserve ties across sentences. Do not choose between duplicate locations.
        best = max(matches, key=lambda m:sum(c.isalnum() for c in text[m.b:m.b+m.size]))
        phrase = text[best.b:best.b+best.size]
        if sum(c.isalnum() for c in phrase) < 6:
            continue
        ensure(phrase == statement[best.a:best.a+best.size], "wrong_phrase")
        if text.find(phrase) != text.rfind(phrase):
            yield area, parent, True
        else:
            ref = continuous_notes.narrow(book, parent, best.b, best.b+best.size)
            ensure("".join(book.verify(ref)) == phrase, "changed_phrase")
            yield area, ref, False


def reading_aid(book, record, raw, rows, disputed):
    """Keep suggestions separate, even when two proposals share a source."""
    lines, refs = [], []
    missing = []
    for pos, code in record["holds"]:
        if code != "missing_basis":
            continue
        item = raw["判断"][pos]
        if item.get("依据") == []:
            missing.append((pos, item.get("释义")))
    if not missing:
        return lines, refs
    if disputed is None or any(p["id"] in disputed for p in record["context"]):
        return ["本段或相邻语境的版面尚未核清，暂不提供同文提示。"], []
    sources = list(visible(book, record, rows))
    refs.extend((ref, LABELS[area] + " · 当时可见的语境，未作依据")
                for area, ref in sources if area != "body")
    lines.append("原句编号只覆盖本段。相邻语境和相同字句供回读，不能直接补作依据。")
    for pos, statement in missing:
        locations = []
        for area, ref, multiple in overlap(book, sources, statement):
            label = LABELS[area]
            if label not in locations:
                locations.append(label)
            tag = "多处同文，回看原句" if multiple else "释义有相同字句"
            refs.append((ref, f"提议 {pos+1} · {label} · {tag}，作用待核"))
        detail = ("、".join(locations) + "有相同字句" if locations else
                  "未检出足够长的相同字句，仍须核读")
        lines.append(f"提议 {pos+1} · 缺依据 · {detail}")
    return lines, refs

QUERY = "#邻句同文"


def cards(view, records, term, disputed, check):
    """Return only visible drafts with a phrase in clipped context but none in the body."""
    from .reading_alternatives import _Comparison
    from .reading_markers import prepare

    ensure(disputed is not None, "missing_disputes")
    book = view.book
    for record in records:
        check()
        ids = view.packets.get(record["id"], ())
        if not ids or any(p["id"] in disputed for p in record["context"]):
            continue
        _, parents, _ = prepare(book, record)
        sources = list(_visible(book, record, parents))
        excerpts = {k:p for k,p in sources if k != "body"}
        if not excerpts:
            continue
        matches = []
        for uid in ids:
            check()
            unit = view.entries[uid]["unit"]
            hits = list(overlap(book, sources, unit["statement"]))
            if not hits or any(k=="body" for k,_,_ in hits):
                continue
            if term and not (any(term in unit[f] for f in ("statement","question","scope"))
                             or any(term in "".join(book.verify(p)) for p in parents)
                             or any(term in "".join(book.verify(excerpts[k])) for k,_,_ in hits)):
                continue
            matches.append((uid,hits))
        if not matches:
            continue
        members = [uid for uid,_ in matches]
        card, = _Comparison(view,members).cards("shared","",check)
        evidence = card["evidence"]
        numbers = {ref["id"]:i for i,(ref,_) in enumerate(evidence,1)}

        def add(ref,label):
            if ref["id"] not in numbers:
                n = len(evidence)+1
                numbers[ref["id"]] = n
                evidence.append((ref,f"〔{n}〕{label}"))
            return f"〔{numbers[ref['id']]}〕"

        text = ["释义与邻句有相同字句。本段也可能有意译，请核对原依据能否支持该稿、限定指向谁。"]
        text.append("本段原句 " + "、".join(add(ref,"本段原句") for ref in parents))
        for i,(uid,hits) in enumerate(matches,1):
            clues = []
            for k,ref,multiple in hits:
                label = LABELS[k]
                context = add(excerpts[k], label+" · 仅供核读")
                hint = "多处同文" if multiple else "同文"+add(ref,label+" · 相同字句，未作依据")
                clues.append(label+context+"内"+hint)
            text.append(f"稿 {i} · " + "、".join(clues) + " · 机器初判语气为" + view.entries[uid]["unit"]["stance"])
        yield dict(id=digest([VERSION,QUERY,book.snapshot,record["id"],members]),
                   kind=f"邻句同文 · {len(matches)} 份机稿待核",
                   text="\n".join(text)+"\n\n"+card["text"], evidence=evidence)
