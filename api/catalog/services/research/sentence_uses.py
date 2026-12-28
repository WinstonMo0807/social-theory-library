"""Compare how drafts use one sentence without assigning a speaker by proximity.

Only for a freshly authorized, layout-filtered EditionReview. Reuse the frozen
speech and quotation tables. New links live no longer than the review.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..retrieval import attribution_scope as speech, quote_continuation as quotes
from .book_review import ROLES
from .reading_alternatives import _Comparison

VERSION = "sentence-uses-1"
MODES = {"quoted":"引语", "reported":"转述", "reply":"回应"}
LINKS = {"inside":"位于所述内容内", "includes":"还含所述内容以外的字",
         "partial":"与所述内容仅部分重合", "elsewhere":"未落在所述内容内"}
PARTS = {"actor":"可能主语", "recipient":"可能听者", "denial":"发言行为被否定",
         "verb":"发言或回应动词", "words":"所述内容", "condition":"内容中的限定",
         "negation":"内容中的否定", "objection":"内容中的异议", "revision":"内容中的修正"}
TAGS = {"#共用":"shared", "#作用不同":"roles", "#归属不同":"voices", "#跨界":"boundary",
        "#发言":"speech", "#回应":"reply", "#跨句":"continued"}


def _uses(view, check):
    by_line = defaultdict(dict)
    for uid, entry in view.entries.items():
        check()
        unit = entry["unit"]
        ensure(unit["id"] == uid and unit["edition"] == view.book.source["edition"]
               and unit["approval"] == "unreviewed" and not unit["speaker_verified"]
               and not unit["publication_eligible"] and not unit["retrieval_eligible"], "wrong_unit")
        seen = set()
        for p in entry["selected"]:
            pid, mid = p["ref"]["id"], p["parent"]["id"]
            ensure(view.parents[pid] == mid and view.lines[mid] == p["parent"]
                   and (uid, p["role"]) in view.citations[pid] and pid not in seen, "wrong_use")
            seen.add(pid)
            row = by_line[mid].setdefault(pid, dict(ref=p["ref"], uses=[]))
            ensure(row["ref"] == p["ref"], "changed_excerpt")
            row["uses"].append((uid, p["role"]))
    return by_line


def _overlap(book, atlas, row, parent):
    """Check both ends without exposing text from a different reading packet."""
    a, b = tuple(row["start"]), tuple(row["stop"])
    if b <= quotes.edge(parent) or quotes.edge(parent, True) <= a:
        return False
    ensure(0 <= row["run"] < len(atlas["runs"]), "wrong_run")
    run = atlas["runs"][row["run"]]
    ensure(tuple(run["start"]) <= a < b <= tuple(run["end"])
           and quotes.span(book, a, b)["id"] == row["passage"], "wrong_pair")
    return True


def groups(view, atlas, table, continued, forms, check):
    book = view.book
    speech.check_table(book, atlas, table, forms)
    ensure(continued["version"] == quotes.VERSION and continued["snapshot"] == book.snapshot
           and continued["lexicon"] == forms.lexicon and continued["atlas"] == table["atlas"], "stale_quotes")
    frames = {r[3]:r for r in table["rows"]}
    ensure(len(frames) == len(table["rows"]), "duplicate_line")
    for mid, clips in _uses(view, check).items():
        check()
        parent = view.lines[mid]
        book.verify(parent)
        turns = []
        if mid in frames:
            origin, turns = speech.materialize(book, atlas, frames[mid], forms)
            ensure(origin == parent, "wrong_parent")
        flags = set()
        members = sorted({uid for clip in clips.values() for uid, _ in clip["uses"]})
        if len(members) > 1:
            flags.add("shared")
        if turns:
            flags.add("speech")
        if any(t["mode"] == "reply" for t in turns):
            flags.add("reply")
        if any(_overlap(book, atlas, row, parent) for row in continued["rows"]):
            flags.add("continued")
        for clip in clips.values():
            ref = clip["ref"]
            start, stop = quotes.edge(ref), quotes.edge(ref, True)
            ensure(quotes.edge(parent) <= start < stop <= quotes.edge(parent, True)
                   and quotes.span(book, start, stop) == ref, "wrong_excerpt")
            routes = [speech.clip_relation(book, parent, ref, t) for t in turns]
            clip["routes"] = routes
            if set(routes) & {"partial","includes"} or routes.count("inside") > 1:
                flags.add("boundary")
            # A different clause in the same sentence need not play the same role.
            if len({role for _, role in clip["uses"]}) > 1:
                flags.add("roles")
            if len({view.entries[u]["unit"]["suggested_voice"] for u, _ in clip["uses"]}) > 1:
                flags.add("voices")
        if flags:
            yield dict(id=digest([VERSION, book.snapshot, mid]), parent=parent, members=members,
                       clips=list(clips.values()), turns=turns, flags=sorted(flags))


def cards(view, rows, query, check):
    tag, _, rest = query.partition(" ")
    target = TAGS.get(tag)
    term = rest.strip() if target else query
    for row in rows:
        check()
        flags, members = row["flags"], row["members"]
        if target and target not in flags:
            continue
        base, = _Comparison(view, members).cards("shared", "", check)
        # A match in an unrelated support or a neighbouring line must not pull this card in.
        if term and term not in "".join(view.book.verify(row["parent"])) and not any(
                term in view.entries[uid]["unit"][k] for uid in members for k in ("question","statement")):
            continue
        evidence = base["evidence"]
        numbers = {ref["id"]:i for i,(ref,_) in enumerate(evidence,1)}
        def mark(ref, label):
            key = ref["id"]
            if key not in numbers:
                numbers[key] = len(evidence)+1
                evidence.append((ref, f'〔{numbers[key]}〕{label}'))
            return f'{label}〔{numbers[key]}〕'

        lines = [mark(row["parent"], "完整原句")+"。同句可有多种解释，稿数不增加独立来源。"]
        if "roles" in flags or "voices" in flags:
            lines.append("下列差异按完全相同的选段比较。请逐稿核对，差异本身不能证明矛盾。")
        if "continued" in flags:
            lines.append("原句与跨句引号相交。请回读引号两端，勿把整句归给同一人。")
        for i, turn in enumerate(row["turns"],1):
            fields = speech.parts(view.book, row["parent"], turn)
            desc = [mark(fields[k], label) for k,label in PARTS.items() if k in fields]
            lines.append(f'线索 {i} · {MODES[turn["mode"]]} · '+"、".join(desc))
            if "denial" in fields:
                lines.append("原文可能否定发言行为，不能据此归给当事人。")
            if "hypothetical" in turn["issues"]:
                lines.append("此处可能是假设的说法。")
            if turn["issues"]:
                lines.append("需另核主语、句界和上文。")
            if turn["mode"] == "reply":
                lines.append("请分辨回应者和原论点提出者，回应不必然是反对。")
        if not row["turns"]:
            lines.append("未定位完整的发言结构，不能默认是作者本人。")
        for clip in row["clips"]:
            links = [f'对线索 {i} {LINKS[v]}' for i,v in enumerate(clip["routes"],1)]
            uses = [f'稿 {members.index(u)+1} 作{ROLES[r]}' for u,r in sorted(clip["uses"])]
            lines.append(mark(clip["ref"],"选段")+" · "+"，".join(uses+links))
        title = " · ".join(k[1:] for k,v in TAGS.items() if v in flags)
        yield dict(id=row["id"], kind=f'{title} · {len(members)} 份待核稿',
                   text="\n".join(lines)+"\n\n"+base["text"], evidence=evidence)
