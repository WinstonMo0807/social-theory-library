"""Compare complete source sentences near an actual basis without assigning an argument role."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import chapter_qualifiers as cq
from .book_review import ROLES

VERSION = "source-neighbours-2"


def groups(dossier, check, *, radius=2, withdrawn=()):
    """The only draft field used for retrieval is its list of direct source ids."""
    ensure(type(radius) is int and 0 <= radius <= 2, "invalid_radius")
    off = set(withdrawn)
    # Rebuild against the current book before showing any part of a stale chapter.
    if dossier.invalidators.intersection(off):
        return
    off.update(dossier.graph.affected(off))
    thread = dossier.thread
    for i, source in enumerate(thread.rows):
        check()
        claims = defaultdict(list)
        for uid, role, pid in source["uses"]:
            if role == "supports" and uid in dossier.graph.nodes and uid not in off and pid not in off:
                claims[uid].append(pid)
        if not claims:
            continue
        indices = [j for j in range(max(0,i-radius), min(len(thread.rows),i+radius+1))
                   if thread.rows[j]["run"] == source["run"]]
        ensure([thread.rows[j] for j in indices] == thread.around(i,radius), "wrong_context")
        refs = []
        parents = list(claims)
        for j in indices:
            row = thread.rows[j]
            parents.append(row["id"])
            refs.extend((row["original"], row["heading"]))
        refs.extend(pid for values in claims.values() for pid in values)
        if (off.intersection(refs + parents) or not set(parents) <= dossier.graph.nodes.keys() or
                any(seg["page_id"] in off for k in refs for seg in dossier.proofs[k]["segments"])):
            continue
        # A withdrawal is checked again when reading a card. No window is stored as an assertion.
        row = cq.ct._draft("reading_neighbourhood", refs, parents, anchor=i,
                 indices=indices, group=thread.group["id"], claims=dict(claims),
                 version=VERSION, meaning="unverified")
        if row["id"] not in off:
            yield row


def compact(windows):
    """Join only overlapping views of one run. Keep each judgement's own direct anchors."""
    pending = []
    for window in windows:
        if pending and (window["anchor"] - pending[0]["anchor"] > 2
                        or not set(window["indices"]).intersection(pending[-1]["indices"])
                        or len(set(window["claims"]).union(*(w["claims"] for w in pending))) > 5):
            yield joined(pending)
            pending = []
        pending.append(window)
    if pending:
        yield joined(pending)


def joined(windows):
    anchors = defaultdict(list)
    for w in windows:
        for uid in w["claims"]:
            anchors[uid].append(w["anchor"])
    return dict(id=windows[0]["id"] if len(windows)==1 else digest([VERSION, [w["id"] for w in windows]]),
                indices=sorted({i for w in windows for i in w["indices"]}),
                centres=[w["anchor"] for w in windows], claims=dict(anchors))


def cards(review, dossier, query, check):
    rows = dossier.thread.rows
    for window in compact(groups(dossier, check)):
        centres, indices, claims = window["centres"], window["indices"], window["claims"]
        origin = rows[centres[0]]
        ensure(len(indices) <= 7 and all(rows[i]["run"] == origin["run"] for i in indices), "wrong_join")
        labels = {rows[j]["original"]:str(n) for n,j in enumerate(indices,1)}
        proof = dossier.proofs[origin["heading"]]
        header = "".join(review.book.verify(proof)).strip()
        lines = [f'{header} · 区间 {origin["run"]+1} 第 {rows[indices[0]]["ordinal"]+1}–{rows[indices[-1]]["ordinal"]+1} 句',
                 "同句和前后各两句按页序显示，遇小节边界停止。相邻依据的上下文合并显示，以下作用均由机器提出。"]
        evidence, used = [], {}
        for j in indices:
            row = rows[j]
            key = row["original"]
            evidence.append((dossier.proofs[key], f'〔{labels[key]}〕' +
                             ("依据所在原句" if j in centres else "邻句") + f' · {row["second"]}'))
        for n,uid in enumerate(claims,1):
            entry = review.entries[uid]
            unit = entry["unit"]
            ensure(all(dossier.graph.nodes[uid][k] == v for k,v in unit.items()), "changed_unit")
            basis = "、".join("〔"+labels[rows[j]["original"]]+"〕" for j in claims[uid])
            lines.extend([f'释义 {n} · 依据所在原句 {basis}　{unit["statement"]}', f'问题　{unit["question"]}',
                          f'原稿范围　{unit["scope"] or "未写明"}'])
            # Annotate the completed window only after selection. Off-screen citations are
            # reported as such, never silently attributed to one of the displayed sentences.
            extra, links = 0, []
            for piece in entry["selected"]:
                mid = piece["parent"]["id"]
                if mid not in labels:
                    extra += 1
                    continue
                pid = piece["ref"]["id"]
                ensure(dossier.proofs[pid] == piece["ref"] and
                       dossier.proofs[mid] == piece["parent"], "wrong_piece")
                if pid not in used:
                    used[pid] = len(used) + 1
                    evidence.append((piece["ref"], f'选段 {used[pid]} · 原句〔{labels[mid]}〕'))
                links.append(f'{ROLES[piece["role"]]} {used[pid]}')
            lines.append("选段　"+"、".join(links)+(f"。另有 {extra} 处在本窗口外。" if extra else ""))
        if query and not any(query in s for s in lines) and not any(
                query in "".join(review.book.verify(ref)) for ref,_ in evidence):
            continue
        yield dict(id=window["id"], kind=f'对照上下文 · {len(claims)} 份释义',
                   text="\n".join(lines), evidence=evidence)
