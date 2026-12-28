"""Explicit return to the reading unit cut by a verified single-page hit.

Private STL research consumer. Called for a selected edition, never inside
scoring. All scope, passage and line data are rebound before leaving the call.
"""
from urllib.parse import urlencode

from ..academic_reading import authorized_volume, digest, ensure
from . import reading_queue
from .academic_exact import live_scope


def clipped(book, line, segment):
    """Only add a sentence extending beyond this hit and touching it in real text."""
    spans = line.proof["segments"]
    page, a, b = segment["page_number"], segment["start"], segment["end"]
    for part in spans:
        if part["page_number"] != page:
            continue
        start, end = part["start"], part["end"]
        left, right = max(a,start), min(b,end)
        if left >= right or not book.pages[page-1].text[left:right].strip():
            continue
        if len(spans) == 1 and a <= start and end <= b:
            continue
        return (page,left,right)
    return None


def continuation(book, line, locator):
    segment, = locator["segments"]
    hit = clipped(book,line,segment)
    if hit is None:
        return None
    fragments = book.verify(line.proof)
    pieces = []
    for part, fragment in zip(line.proof["segments"],fragments,strict=True):
        page = part["page_number"]
        target = "/reader/" + book.source["asset"] + "?" + urlencode(
            {"page":page,"revision":book.source["rev"]})
        pieces.append(dict(part,exact=fragment,reader_url=target))
    return dict(evidence=line.proof,segments=pieces,flags=list(line.flags),
                overlap=list(hit),origin=locator["reader_url"],anchor_id=locator["anchor_id"],
                status="context_only",requires_review=True)


def locate(user, edition, anchors, check):
    from django.contrib.auth import get_user_model
    from .locators import current_source_locators
    check()
    ensure(user is not None and user.is_authenticated and user.is_active
           and get_user_model().objects.filter(pk=user.pk,is_active=True).exists(),"login_required")
    principal,statuses,items = live_scope(user,[edition])
    ensure(principal == str(user.pk) and len(items) == 1, "no_access")
    locators = current_source_locators([{"anchor_id":k} for k in anchors],statuses)
    ensure(set(anchors) == locators.keys(), "missing_anchor")
    item, = items
    for k in anchors:
        loc = locators[k]
        ensure(loc["anchor_id"] == k and loc["edition_id"] == edition and loc["work_id"] == item["work"]
               and loc["asset_id"] == item["asset"] and loc["document_revision_id"] == item["rev"]
               and len(loc["segments"]) == 1 and loc["reader_url"], "different_source")
    return principal,statuses,item,locators


def read(user, edition, anchors, atlas, queue, check):
    """The caller supplies verified server-side reading plans, never request payloads or text."""
    ensure(type(anchors) in (tuple,list) and 1 <= len(anchors) <= 8
           and all(type(v) is str and v for v in anchors) and len(set(anchors)) == len(anchors),
           "invalid_selection")
    anchors = tuple(anchors)
    binding = locate(user,edition,anchors,check)
    _, statuses, item, locators = binding
    book = authorized_volume(item,statuses,check)
    ensure(queue["snapshot"] == book.snapshot and queue["atlas"] == digest(atlas)
           and len(queue["runs"]) == len(atlas["runs"]), "changed_shelf")
    plan = book.plan(check,width=780)
    reading_queue.anchors(book,plan,atlas)
    output = {k:[] for k in anchors}
    touched = set()
    for i,run in enumerate(atlas["runs"]):
        candidates = []
        for anchor in anchors:
            s, = locators[anchor]["segments"]
            first = (s["page_number"],s["start"])
            last = (s["page_number"],s["end"])
            if tuple(run["start"]) < last and first < tuple(run["end"]):
                candidates.append(anchor)
        if not candidates:
            continue
        check()
        rows = list(reading_queue.cr.lines(book,plan,run,check))
        expected = queue["runs"][i]
        ensure(digest([vars(r) for r in rows]) == expected["route"] and
               len(rows) == expected["counts"]["lines"], "changed_lines")
        for k in candidates:
            touched.add(k)
            for line in rows:
                view = continuation(book,line,locators[k])
                if view is not None:
                    output[k].append(view)
    ensure(touched == set(anchors) and all(len(v) <= 2 for v in output.values()), "invalid_boundary")
    ensure(locate(user,edition,anchors,check) == binding, "source_changed")
    check()
    return output
