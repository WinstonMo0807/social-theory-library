"""Isolated, low-load trial of incremental publication to a private machine draft."""
from d2_discourse_plan import valid


def exercise(series,check,stats):
    """In-memory transport only. Do not send simulated holds to the real service."""
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.wiki_updates import synchronize
    from tests.test_citation_changes import Journal, Native
    j,r = Journal(),Native()
    stamps=[]
    def send(d):
        check()
        return synchronize(d,j,r,lambda:digest([r.kb,d]))
    earlier={}
    for at,page in enumerate(series):
        desired=page.render()
        valid(earlier.items()<=page.blocks.items(),"prior_draft_overwritten")
        earlier=page.blocks
        stamp=digest(desired)
        if not stamps or stamps[-1]["stamp"]!=stamp:
            valid(send(desired)=="written","revision_not_sent")
            stats["existing_additions"]+=int(bool(stamps))
            stamps.append(dict(at=at,stamp=stamp,units=len(page.blocks)))
        valid(send(desired)=="complete" and len(r.rows)==len(stamps),"repeated_write")
    stats["worksheets"]+=1
    # Hold one working judgment and test the response-loss boundary.
    uid=next(iter(page.blocks))
    change=page.render([uid])
    r.interrupt=True
    try:
        send(change)
    except TimeoutError:
        r.interrupt=False
    else:
        raise ValueError("unexercised_commit")
    valid(send(change)=="recovered" and send(change)=="complete" and len(r.rows)==len(stamps)+1,
          "uncertain_commit")
    valid(send(desired)=="written" and send(desired)=="complete" and
          r.read()["content"]==desired["draft"]["content"],"restore_failure")
    stats["ack_recoveries"]+=1
    r.rows[-1]["last_edit_source"]="manual"
    try:
        send(change)
    except ValueError as error:
        valid(str(error)=="foreign_version" and len(r.rows)==len(stamps)+2,"lost_manual")
        stats["manual_stops"]+=1
    else:
        raise ValueError("changed_manual")
    return stamps
