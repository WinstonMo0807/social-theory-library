"""Reopen a disputed speaker suggestion only inside a visibly annotated review draft."""
from ..academic_reading import digest, ensure
from .reading_attribution import CAUTION, SIGNS, VERSION

NOTICE = "发言归属有分歧，请核对引文边界和前后文。"


def revisions(sheet, previous, findings, visible):
    """Never reintroduce held context or silently turn a model's suggestion into attribution."""
    original = sheet.render()
    ensure(original == previous and sheet.spec["status"] == "draft"
           and sheet.spec["page_metadata"]["origin"] == "stl_machine_draft", "different_sheet")
    units = set(sheet.blocks)
    ensure(units <= findings.keys() and units <= set(visible), "source_unavailable")
    flags = {}
    for uid in units:
        report = findings[uid]
        ensure(report["hold"] is False and report["voice"] == "未明"
               and report["publication_eligible"] is False and report["retrieval_eligible"] is False,
               "not_for_review")
        reasons = sorted(CAUTION.intersection(report["reasons"]))
        if reasons:
            flags[uid] = "、".join(SIGNS[k] for k in reasons)
    ensure(0 < len(flags) < len(units), "no_partial_change")
    withheld = sheet.render(flags)
    ensure({uid for uid, _ in withheld["draft"]["dependencies"]} == units-flags.keys(),
           "unexpected_dependency")
    draft = original["draft"]
    body = draft["content"]
    for uid, block in sheet.blocks.items():
        ensure(body.count(block) == 1 and (block in withheld["draft"]["content"]) == (uid not in flags),
               "ambiguous_block")
        if uid in flags:
            body = body.replace(block, block + "\n\n> " + NOTICE + flags[uid] + "。仅供复核。")
    dependencies = [[uid, digest([proof, VERSION, findings[uid], NOTICE, flags[uid]])
                     if uid in flags else proof] for uid, proof in draft["dependencies"]]
    amended = dict(draft, content=body, dependencies=dependencies, revision=digest([body, dependencies]))
    return withheld, dict(spec=sheet.spec, draft=amended)
