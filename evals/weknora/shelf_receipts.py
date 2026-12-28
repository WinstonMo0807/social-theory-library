"""Verify bounded shelf trial receipts. Never count a timeout or retry as a new source."""
from collections import Counter
from uuid import UUID


def check(condition, stage):
    if not condition:
        raise ValueError(stage)


def audit_batches(items, batches, *, scope, points, unacknowledged=0):
    """A recovered write can account for verified-but-not-added points, exactly once."""
    shelf = {}
    for item in items:
        edition = str(UUID(item["edition"]))
        check(edition not in shelf and item["access"] in ("public", "registered"), "permission")
        check(0 < item["kw"] == item["vec"] <= item["n"], "ineligible records")
        shelf[edition] = item
    check(scope and shelf and 0 <= unacknowledged <= 128, "run identity")
    done, crosses, cursor = Counter(), Counter(), {}
    inserted = retries = count = 0
    for row in batches:
        ed = row["edition"]
        check(ed in shelf and row["scope"] == scope, "unrequested edition")
        current = UUID(row["cursor"])
        check(ed not in cursor or current > cursor[ed], "cursor replay")
        cursor[ed] = current
        size = row["verified"] - done[ed]
        check(0 < size <= 128 and 0 <= row["added"] <= size, "batch size")
        check(0 <= row["cross"] - crosses[ed] <= size, "page count")
        done[ed] = row["verified"]
        crosses[ed] = row["cross"]
        inserted += row["added"]
        retries += size - row["added"]
        count += 1
    check(retries == unacknowledged, "unexplained prior points")
    check(done == {k:v["kw"] for k,v in shelf.items()}, "partial shelf")
    check(sum(done.values()) == points == inserted + retries, "engine inventory")
    return dict(works=len({v["work"] for v in items}), editions=len(shelf),
                visibility=dict(Counter(v["access"] for v in items)),
                pending=sum(v["n"] - v["kw"] for v in items), batches=count,
                verified=points, recovered=retries, cross_page=sum(crosses.values()))


def audit_browser(actions):
    """Separate observed controls from failing/empty management views."""
    results = {}
    for row in actions:
        key = row["op"]
        if key != "state" and key in results:
            raise ValueError("repeated action")
        results[key] = row.get("value", {}) if row.get("ok") else {}
    state = results.get("state", {})
    seen = state.get("seen", {})
    check(state.get("login") == 1 and state.get("authStatus") == 200 and
          state.get("refresh") == 0, "unverified session")
    def visible(name, key):
        return results.get(name, {}).get(key, 0) > 0
    return {
        "documents":visible("inventory", "visible") and seen.get("docs", 0)>0,
        "chunks":visible("chunks","chunks") and results["chunks"].get("merged") is True
                 and seen.get("chunk", 0)>0,
        "models":visible("models","cards") and seen.get("models",0)>0,
        "queues":results.get("queue",{}).get("visible") is True
                 and results["queue"].get("error") == 0 and seen.get("queue",0)>0,
        "wiki":visible("wiki","pages") and seen.get("wiki",0)>0,
        "revision_drawer":visible("history","items") and seen.get("history",0)>0,
        "older_revision":results.get("history",{}).get("items",0)>1 and visible("history","selected")
                         and seen.get("history",0)>0,
        "requests_with_errors":state.get("errors"),
        "blocked_writes":state.get("blocked"),
        "hybrid_requests":seen.get("search",0),
    }
