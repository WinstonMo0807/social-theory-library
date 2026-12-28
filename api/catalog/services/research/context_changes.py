"""Index changes by the same source interval, without pairing unrelated interpretations."""
from ..academic_reading import ensure
from . import context_reread as rr

VERSION = "neighbour-comparison-1"
FILTERS = {
    "#补读核引": "全部对照",
    "#补读核引 归属": "发言者建议不同",
    "#补读核引 范围": "范围或语气不同",
    "#补读核引 用法": "引据作用不同",
    "#补读核引 选段": "仅一遍选用",
    "#补读核引 多稿": "同处多稿",
    "#补读核引 重试": "首次未完成",
}


def excerpts(book,before,after):
    """Group by exact clause in this reading, conserving every associated voice and role."""
    groups = {}
    for side,reading in (("before",before),("after",after)):
        if reading is None:
            continue
        for n,entry in enumerate(reading["entries"],1):
            unit = entry["unit"]
            ensure(unit["edition"]==book.source["edition"] and unit["state"]=="machine_candidate"
                   and unit["approval"]=="unreviewed" and not unit["speaker_verified"] and not unit.get("owner")
                   and not unit["publication_eligible"] and not unit["retrieval_eligible"],"wrong_source")
            selected = entry["selected"]
            ensure([(p["role"],p["ref"]) for p in selected]==
                   [(p["role"],p["ref"]) for p in unit["evidence"] if p["role"]!="context"],"wrong_evidence")
            seen = set()
            for piece in selected:
                ref = piece["ref"]
                rid = ref["id"]
                ensure(rid not in seen and piece["role"] in rr.oc.FUNCTIONS.values(),"repeated_excerpt")
                seen.add(rid)
                if rid not in groups:
                    book.verify(ref)
                    groups[rid] = dict(ref=ref,before=[],after=[])
                ensure(groups[rid]["ref"]==ref,"changed_excerpt")
                groups[rid][side].append(dict(role=piece["role"],number=n,unit=unit["id"],
                                              voice=unit["suggested_voice"],stance=unit["stance"],
                                              scope=unit["scope"]))
    if after is None:
        return []
    ordered = sorted(groups.values(),key=lambda g:tuple(
        (s["page_number"],s["start"],s["end"]) for s in g["ref"]["segments"]))
    for group in ordered:
        left,right = group["before"],group["after"]
        flags = []
        if max(len(left),len(right))>1:
            flags.append("多稿")
        if not left or not right:
            flags.append("选段")
        else:
            for field,label in (("voice","归属"),("stance","范围"),("scope","范围"),("role","用法")):
                if label not in flags and {a[field] for a in left}!={b[field] for b in right}:
                    flags.append(label)
        group["flags"] = flags
    return ordered


def choose(query,groups,first_state):
    ensure(query in FILTERS,"unknown_comparison")
    category = query.partition(" ")[2]
    if category=="重试":
        return first_state=="incomplete"
    return not category or any(category in group["flags"] for group in groups)
