"""Explain a private layout hold in the direction from a draft back to its inputs."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import book_review, reading_terms, scan_layout
from .worksheet_sources import witnesses

VERSION = "held-readings-2"
CAUSES = {"area":"选段触及版面疑点", "sentence":"所引原句需核对",
          "companion":"同稿另引需核对", "context":"仅输入语境有疑点"}
ALERT = dict(same_row="同行多块", column_area="疑似分栏", layout_unknown="版面不明")
FILTERS = {"#选段":"area", "#原句":"sentence", "#语境":"context"}


def primary(uses):
    reasons = {why for _,_,why in uses}
    return next(k for k in ("area","sentence","context") if k in reasons)


def reasons(view, records, policy, pages, check):
    """Reconcile at sentence, excerpt and draft level. Never infer authorial error from a layout signal."""
    local = reading_terms.disputed_for(policy,view.book.source["edition"],records)
    exposures = witnesses(records,view.entries.keys())
    inputs = {}
    affected = defaultdict(list)
    flagged = {line["id"] for r in records for line in r["coverage"] if line["state"]=="原文异常"}
    for record in records:
        check()
        for ref in record["context"]:
            mid = ref["id"]
            if mid in inputs:
                ensure(inputs[mid][0]==ref,"changed_context")
                continue
            alerts = scan_layout.assess(view.book,ref,pages)
            ensure((bool(alerts) or mid in flagged)==(mid in local),"changed_concern")
            if mid not in local:
                continue
            inputs[mid] = (ref,alerts,mid in flagged)
            direct,context = exposures.get(mid,(set(),set()))
            ensure(policy["contexts"][mid]==dict(direct=sorted(direct),context=sorted(context)),
                   "changed_input_roles")
            for uid in direct|context:
                affected[uid].append(mid)
    expected = view.entries.keys()-policy["disputed"]["units"].keys()
    ensure(affected.keys()==expected and inputs.keys()==local,"changed_holds")
    # A new IPC process can serve each page. The hash order of an exposure set is not a cursor.
    for uid in sorted(affected):
        check()
        mids = affected[uid]
        entry = view.entries[uid]
        chosen = {p["parent"]["id"] for p in entry["selected"]}
        cited = set(mids)&chosen
        ensure(bool(cited)==(uid in policy["holds"]),"changed_direct_hold")
        uses = []
        for part in entry["selected"]:
            mid,ref = part["parent"]["id"],part["ref"]
            alerts = scan_layout.assess(view.book,ref,pages)
            ensure(not alerts or mid in cited,"unbound_excerpt")
            why = ("area" if alerts else "sentence" if mid in cited else
                   "companion" if cited else "context")
            uses.append((ref,part["role"],why))
        yield uid,uses,[(mid in cited,*inputs[mid]) for mid in mids]


def cards(view, records, policy, pages, query, check):
    tag,_,rest = query.partition(" ")
    wanted = FILTERS.get(tag)
    if wanted:
        query = rest.strip()
    for uid,uses,causes in reasons(view,records,policy,pages,check):
        why = primary(uses)
        if wanted and why!=wanted:
            continue
        unit = view.entries[uid]["unit"]
        evidence = [(ref,book_review.ROLES[role]+" · "+CAUSES[why]) for ref,role,why in uses]
        for selected,ref,alerts,flagged in causes:
            label = "选段所在原句" if selected else "输入语境，未用作引据"
            signals = list(dict.fromkeys(ALERT[code] for _,code in alerts))
            if flagged:
                signals.append("初读异常提示")
            exposure = policy["contexts"][ref["id"]]
            signals.append(f'共 {len(exposure["direct"])} 份引用、{len(exposure["context"])} 份仅作输入')
            evidence.append((ref," · ".join([label,*signals])))
        if query:
            if query.isdecimal():
                if not any(str(s["page_number"])==query for ref,_ in evidence for s in ref["segments"]):
                    continue
            elif not (any(query in unit[k] for k in ("question","statement","scope")) or
                      any(query in "".join(view.book.verify(ref)) for ref,_ in evidence)):
                continue
        yield dict(id=digest([VERSION,uid,evidence]),kind="暂缓复用 · "+CAUSES[why],
                   text="\n".join(["机器拟问 · "+unit["question"],"机器释义 · "+unit["statement"],
                                   "范围 · "+(unit["scope"].strip() or "待核"),
                                   "发言者和原意待核。核对下方原句与输入语境，版面提示不能判定引文有误。"]),
                   evidence=evidence)
