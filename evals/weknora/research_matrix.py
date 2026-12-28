"""Single-process matched retrieval tests; no production hooks or persistent candidate index."""
from time import monotonic
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.test import override_settings

from catalog.services import discovery_projection as dp, discovery_sessions as sessions
from catalog.services.retrieval import research_review as desk
from catalog.services.retrieval.budget import RequestBudget, evidence_key
from catalog.services.retrieval.search import retrieve_channel
from catalog.services.retrieval.weknora import require
from research_tasks import check_scope, locations, address


def design(scope, standard, approved):
    """Eligibility is a prerequisite to a measurement, never a zero score."""
    common = set(scope).intersection(standard)
    output = {}
    for family, coverage in (("S", set(scope)), ("W", common)):
        for suffix in ("0","1"):
            ready = bool(scope) and coverage == set(scope)
            reason = "incomplete_index" if not ready else (
                "no_approved_material" if suffix == "1" and not approved else "requires_run")
            output[family + suffix] = {"state":reason, "editions":len(coverage), "score":None}
    return output


def trial(question, generation, items, statuses, blocks, refs, check, *, filters=None):
    """S0 is live. SM reuses the same first-stage candidates and nominates draft sources.
    Drafts cannot supply result text. The service revalidates every ID before scoring.
    """
    check()
    require(urlsplit(settings.DISCOVERY_INFERENCE_URL).hostname in ("127.0.0.1","localhost","::1"))
    check_scope(generation, statuses, items)
    allowed = {i["edition"]:i for i in items}
    current = {k:i["revision"] for k,i in allowed.items()}
    expected = {i["scope"] for i in items}
    proofs = desk.live_proofs(refs, current, statuses)
    visible = {b["id"] for b in desk.project(blocks, proofs)}
    leads = desk.question_leads(question, blocks, visible)
    discovery, rank, admit = dp.discovery_candidates, sessions._rerank, RequestBudget.passages
    original = []
    filters = filters or {}
    measures = {}

    def capture(*args, **kwargs):
        check()
        require(not original)
        first = discovery(*args, **kwargs)
        require(first["version"] == str(generation.pk) and first["index_uid"] == generation.uid)
        require(set(kwargs["request_context"]["passage_scopes"]) == expected)
        original.append(first)
        check()
        return first

    def replay(*args, **kwargs):
        require(args == (question, "passages", filters, statuses))
        kwargs["request_context"]["passage_scopes"] = sorted(expected)
        require(set(dp.current_scopes("passages", statuses, filters)) == expected)
        return original[0]

    def inject(budget, primary, auxiliary, limit, rerank_limit):
        require(not auxiliary)
        nominations = [{"id":refs[k]["doc"], "source_revision":refs[k]["source_revision"]} for k in leads]
        live = dp.validate_discovery_results("passages", nominations, statuses, filters=filters)
        verified = {refs[k]["doc"]:refs[k]["ref"] for k in leads}
        checked = []
        for row, loc in locations(live, statuses, allowed):
            require(verified[row["id"]] == address(loc))
            checked.append(row)
        return admit(budget, primary, checked, limit, rerank_limit)

    def evaluate(mode):
        check()
        t = monotonic()
        pool = []

        def observe(q, rows, limit, *args, **kwargs):
            check()
            pool.extend(r["id"] for r in rows[:limit])
            require(len(pool) == len(set(pool)) <= 32)
            return rank(q, rows, limit, *args, **kwargs)

        with patch.object(dp, "discovery_candidates", capture if mode=="S0" else replay), \
             patch.object(RequestBudget, "passages", admit if mode=="S0" else inject), \
             patch.object(sessions, "_rerank", observe):
            result = retrieve_channel(question,"passages",filters,statuses,limit=100,
                                      request_context={"generation":generation, "phase_rerank_limit":32})
        check()
        elapsed = round(1000*(monotonic()-t),2)
        verified = list(locations(result["rows"][:20], statuses, allowed))
        meta = result["retrieval"]
        require(not result["canceled"] and meta["unique_evidence"] <= 120)
        measures[mode] = dict(ms=elapsed,pool=pool,trace=meta["ranking"],inference=meta["inference"]["calls"],
            timings=meta["timings"],warnings=[x["code"] for x in result["warnings"]],
            evidence=meta["unique_evidence"],top=[r["id"] for r,_ in verified],
            addresses=[address(loc) for _,loc in verified])

    with override_settings(MAC_KNOWLEDGE_AUXILIARY_ENABLED=False,
            CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}):
        evaluate("S0")
        # No nomination is an observed miss, never fabricate a second run.
        if leads:
            evaluate("SM")
    check_scope(generation, statuses, items)
    ids = lambda arm: set(measures[arm]["pool"])
    return {"arms":measures, "draft_matches":leads,
            "first_stage":{k:len(original[0].get(k,[])) for k in ("sparse","contextual","dense")},
            "enter":sorted(ids("SM") - ids("S0")) if leads else [],
            "exit":sorted(ids("S0") - ids("SM")) if leads else []}
