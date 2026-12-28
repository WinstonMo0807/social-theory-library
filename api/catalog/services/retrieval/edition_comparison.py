"""Opt-in isolated Standard reading. Retrieval protects all native rows; notes have their own channel."""
from time import monotonic

from ..academic_reading import ensure
from . import comparison_reading as reading, edition_question as eq
from .locators import current_source_locators


def bind(rows,identity):
    _,statuses,bindings = identity
    sources = {b["info"]["source"]["edition"]:b["info"]["source"] for b in bindings.values()}
    locations = current_source_locators(rows,statuses) if rows else {}
    anchors = []
    for r in rows:
        loc = locations.get(r["anchor_id"])
        ensure(loc and loc["edition_id"] in sources and loc["segments"] and
               r["text"]==loc["exact"],"stale_source")
        item = sources[loc["edition_id"]]
        ensure((loc["asset_id"],loc["document_revision_id"],r["source_revision"])==
               (item["asset"],item["rev"],item["revision"]),"foreign_source")
        anchors.append(dict(edition=item["edition"],asset=item["asset"],revision=item["rev"],
                            segments=[{k:s[k] for k in ("page_number","start","end","content_hash")}
                                      for s in loc["segments"]]))
    return anchors


def retrieve(question,user,editions,shelf,generation,authorize,send,encode,check):
    """One hybrid call, one local ranking pass when nonempty, and source-only side readings.

    Scope, version and authentication failures propagate. A native retrieval or
    scoring failure must never be presented as a successful two-sided search.
    """
    ensure(isinstance(question,reading.Comparison) and type(editions) in (list,tuple),"input")
    editions = tuple(editions)
    started = monotonic()
    def fresh():
        check()
        return eq.scope_check(user,editions,shelf,generation,authorize)
    identity = fresh()
    ranked = eq.retrieve(eq.Question(question.original),user,editions,shelf,generation,
                         authorize,send,encode,limit=32)
    ensure(fresh()==identity,"stale_scope")
    seeds = bind(ranked[:3],identity)
    ranked_at = monotonic()
    extra = reading.supplement(question,user,editions,seeds,check)
    after = monotonic()
    ensure(fresh()==identity and bind(ranked,identity)[:3]==seeds and fresh()==identity,"stale_comparison")
    config = generation.config_snapshot
    return dict(rows=ranked[:20],order=[str(r["id"]) for r in ranked],supplement=extra,
                profile=dict(version=reading.VERSION,generation=str(generation.pk),
                    embedding=config["embedding_artifact"],reranker=config["reranker_artifact"],
                    ranked=bool(ranked),scope=len(editions),ranked_ms=round(1000*(ranked_at-started),2),
                    supplement_ms=round(1000*(after-ranked_at),2),
                    total_ms=round(1000*(monotonic()-started),2)))
