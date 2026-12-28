"""Read-only rendering of sealed Standard candidates through the existing Discovery GET payload.

No HTTP login, persisted search session, queues, tokens, ranking or reader history.
"""
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
from time import sleep, time_ns
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from d2_comparison_sample import guarded, safe, FOLDER, shelf, valid, locked, freeze, sha, ST
from d2_comparison_matrix import protocol
from d2_comparison_ablate import SCORES
from d2_comparison_score import combine


def check_card(card, ref, live, edition, counts):
    from research_tasks import address
    loc = card["locator"]
    valid(loc == live and address(loc) == ref, "source")
    valid(all(card[k] == loc[k] for k in ("edition_id", "document_revision_id", "asset_id",
                                           "anchor_id", "work_id")), "identity")
    valid(card["source_revision"] == edition["revision"] and card["work"]["id"] == loc["work_id"]
          and card["work"]["title"] and isinstance(card["authors"], list), "bibliography")
    valid(card["text"] == loc["exact"] and card["excerpt"], "text")
    valid(card["source_type"] == "original_text" and card["coverage"] == "verified_source_range"
          and not ({"paths", "metadata", "access_status", "family_ranks", "score", "embedding",
                    "rerank_score", "scope_token"} & card.keys()), "contract")
    page = ref["segments"][0]["page_number"]
    valid(card["pdf_page"] == page, "page")
    for name, url in (("card", card["reader_url"]), ("locator", loc["reader_url"])):
        parts = urlsplit(url)
        args = parse_qs(parts.query, keep_blank_values=True)
        valid(not parts.scheme and not parts.netloc and parts.path == "/reader/" + ref["asset"]
              and args.get("page") == [str(page)] and args.get("revision") == [ref["revision"]], "route")
        if "anchor" in args:
            valid(args["anchor"] == [ref["anchor"]], "anchor")
            counts[name + "_anchor"] += 1
        else:
            valid(name == "card", "locator_missing_anchor")
            counts["page_only"] += 1
    counts.update(cards=1, multipage=int(len(set(p["page_number"] for p in ref["segments"])) > 1),
                  excerpt_exact=int(card["excerpt"] == loc["exact"]),
                  excerpt_inside=int(card["excerpt"] in loc["exact"]))


def replay(check, store):
    from django.utils import timezone
    from django.contrib.auth import get_user_model
    from rest_framework.renderers import JSONRenderer
    from catalog.discovery_views import DiscoveryView
    from catalog.discovery_models import DiscoverySearchSession
    from catalog.services.discovery_sessions import request_access
    from catalog.services.retrieval.locators import current_source_locators
    from readonly import g

    scores = locked(FOLDER/"scores.json", SCORES)
    prepared = locked(FOLDER/"prepared.json", scores["input"])
    live = locked(FOLDER/"live.json", prepared["live"])
    _, orders, prompts = protocol(check, live["seal"], live["results"])
    items, statuses, current = shelf(check)
    allowed = {v["edition"]: v for v in items}
    user = get_user_model().objects.get(username="stl-test-reader", is_active=True, is_staff=False)
    request = SimpleNamespace(user=user, query_params={"limit": "32"})
    view, renderer = DiscoveryView(), JSONRenderer()
    stats = {k: Counter() for k in ("pool", "order", "narrow")}
    unique, editions = set(), set()
    valid(len(prompts) == 24, "coverage")
    for n, (qid, prompt) in enumerate(prompts.items(), 1):
        current()
        user.refresh_from_db()
        valid(user.is_active and not user.is_staff and set(request_access(request)) == set(statuses), "viewer")
        _, record = combine(store, qid, live, orders)
        refs = record["refs"]
        valid(len(refs) == 32, "size")
        now = timezone.now()
        session = DiscoverySearchSession(owner=user, query=prompt.original, access_statuses=statuses,
            created_at=now, updated_at=now, expires_at=now+timedelta(minutes=5), status="completed",
            channels={"passages":{"status":"completed"}}, versions={"_identity":{"index_generation":str(g.pk)}})
        for name, counts in stats.items():
            check()
            ids = record["pool" if name == "pool" else "order"]
            wanted = list(ids)
            session.results = {"passages":[{"id":k,"source_revision":allowed[refs[k]["edition"]]["revision"]}
                                            for k in ids]}
            if name == "narrow":
                # Corrupt one revision without changing the source, and exclude another edition.
                wrong = ids[0]
                blocked = next((refs[k]["edition"] for k in ids if refs[k]["edition"] != refs[wrong]["edition"]), None)
                session.results["passages"][0]["source_revision"] = "noncurrent"
                if blocked:
                    session.results["_excluded_editions"] = [blocked]
                wanted = [k for k in ids if k != wrong and refs[k]["edition"] != blocked]
                counts.update(stale=1, excluded=len(ids)-len(wanted)-1)
            result = json.loads(renderer.render(view.payload(request, session)))
            cards = result["passages"]
            valid(session._state.adding and not session.token_hash and result["query"] == prompt.original
                  and result["original_query"] == prompt.original and not result["next_cursor"]
                  and not result.get("access_token") and result["api_version"] and result["canonical_endpoint"]
                  and result["count"] == result["counts"]["passages"] == len(wanted)
                  and [r["id"] for r in cards] == wanted, "display_order")
            valid(result["source_changed"] == (name == "narrow") and
                  any(w["code"] == "sources_changed" for w in result["warnings"]) == (name == "narrow"), "changed")
            counts["responses"] += 1
            bound = current_source_locators(cards, statuses)
            for card in cards:
                ref = refs[card["id"]]
                check_card(card, ref, bound[card["anchor_id"]], allowed[ref["edition"]], counts)
                unique.add(card["id"])
                editions.add(ref["edition"])
        if n == 1 or n % 4 == 0:
            print("checked", n, stats["pool"], flush=True)
            sleep(.45)
    current()
    sources = [Path(__file__), ST/"api/catalog/discovery_views.py",
               ST/"api/catalog/services/discovery_sessions.py",
               ST/"web/components/discovery-search-workspace.tsx"]
    result = dict(scores=SCORES, code={path.name:sha(path) for path in sources}, groups=stats,
                  unique_documents=len(unique), editions=len(editions))
    path = FOLDER/f"display-{time_ns()}.json"
    print(path.name, freeze(path, result), result, flush=True)


if __name__ == "__main__":
    safe(lambda: guarded("comparison-display", replay))
