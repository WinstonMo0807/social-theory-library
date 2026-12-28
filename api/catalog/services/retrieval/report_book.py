"""Trace an origin review to its quote without promoting an inferred name or opinion."""
from ..academic_links import ResearchLinks
from ..academic_reading import digest,ensure
from . import reported_passages as rp, report_origin as origin


def review_graph(book, report, context, trial, *, withdrawn=()):
    base = rp.graph(book,[report])
    block, = base.collection(kind="wiki_block")
    ensure(trial["parent"]==report["id"] and trial["source"]==origin.VERSION
           and trial["id"]==digest({k:v for k,v in trial.items() if k!="id"})
           and not (trial["speaker_verified"] or trial["publication_eligible"] or trial["retrieval_eligible"])
           and trial["voice"]=="未明" and trial["approval"]=="unreviewed" and
           context["quote"]==report["passage"],"modified_review")
    refs = [p for p in context.values() if p]+list(trial["refs"].values())+[p for _,p in rp.evidence(report)]
    for p in refs:
        book.verify(p)
    ids = list(dict.fromkeys(p["id"] for p in refs))
    ensure(ids==trial["dependencies"] and trial["state"]=="machine_candidate","missing_sources")
    row = dict(id=trial["id"],kind="origin_review",state=trial["state"],refs=ids,
               edition=book.source["edition"],parents=[block["id"]],voice="未明",
               retrieval_eligible=False,publication_eligible=False)
    return ResearchLinks([*base.nodes.values(),row],ids,withdrawn=withdrawn)


def selected(book, records, query, speaker, check, *, target=None):
    """The name filter only searches the literal construction. Never include a guessed speaker."""
    for i,record in enumerate(records):
        if not i%32:
            check()
        if target and record["id"]!=target:
            continue
        quote = "".join(book.verify(record["passage"]))
        if query and query not in quote[1:-1]:
            continue
        if speaker and not any(f["speaker"] and speaker=="".join(book.verify(f["speaker"]))
                               for f in record["frames"]):
            continue
        yield i,record


def cursor(identity, edition, ordinal):
    return dict(edition=edition,ordinal=ordinal,stamp=digest([identity,edition,ordinal]))


def resume(value, identity, editions):
    if value is None:
        return 0,0
    ensure(type(value) is list and len(value)==3 and type(value[0]) is int and value[0]>=0
           and type(value[1]) is str and value[1] in editions and
           value[2]==cursor(identity,value[1],value[0])["stamp"],"stale_cursor")
    return editions.index(value[1]),value[0]+1
