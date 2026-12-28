"""Optional Standard + one local ranking pass for separately supplied bibliographic cues.

Only the trusted integration can pass in an extra heading. A title appearing
inside the user's own words stays there. Scope always comes from edition_search.
"""
from dataclasses import dataclass

from .edition_live import need
from .edition_search import plan, search


@dataclass(frozen=True)
class Question:
    original: str
    heading: str = ""

    def __post_init__(self):
        need(isinstance(self.original, str) and self.original.strip() and
             isinstance(self.heading, str) and (not self.heading or self.heading.strip()))

    @property
    def recall_text(self):
        if not self.heading:
            return self.original
        return f"相关书目线索《{self.heading}》。{self.original}"


def ordered(rows, scores):
    """Reject malformed, partial and failed model replies instead of silently ranking as success."""
    indices = [entry["index"] for entry in scores["results"]]
    need(all(type(i) is int for i in indices) and sorted(indices) == list(range(len(rows)))
         and type(scores["windows_executed"]) is int and len(rows) <= scores["windows_executed"] <= 32
         and not scores.get("query_truncated"))
    return [rows[i] for i in indices]


def scope_check(user, editions, shelf, generation, authorize):
    from ..discovery_projection import active_generation
    authorize()
    identity = plan(user, editions, shelf)
    need(active_generation() == generation and all(
        b["info"]["generation"] == str(generation.pk) and
        b["info"]["model"] == generation.config_snapshot["embedding_artifact"]
        for b in identity[2].values()))
    return identity


def retrieve(question, user, editions, shelf, generation, authorize, send, encode, *, limit=20):
    """One embedding and one hybrid request. Account for the question and catalog cue separately."""
    need(isinstance(question, Question) and type(limit) is int and 1 <= limit <= 32)
    def fresh():
        return scope_check(user, editions, shelf, generation, authorize)
    snapshot = fresh()
    vector = encode(question.recall_text)
    need(fresh() == snapshot)
    rows = search(send, user, editions, shelf, generation, question.recall_text, authorize,
                  mode="hybrid", vector=vector, limit=32)
    need(fresh() == snapshot)
    if not rows:
        return []
    from ..discovery_inference import rerank
    from ..discovery_context import bounded_parent_contexts
    from ..discovery_projection import validate_discovery_results
    from .locators import attach_locators, current_source_locators
    model = generation.config_snapshot["reranker_artifact"]
    access = snapshot[1]
    rows = attach_locators(rows)
    need(all(r.get("anchor_id") for r in rows))
    contexts = bounded_parent_contexts(rows, access) if model.startswith("stl-native-") else None
    need(fresh() == snapshot)
    response = rerank(question.original, [r["text"] for r in rows], top_n=len(rows),
                      expected_artifact=model, window_budget=32, contexts=contexts)
    need(fresh() == snapshot)
    ranked = ordered(rows, response)
    refs = [dict(id=str(r["id"]), source_revision=r["source_revision"]) for r in ranked]
    checked = attach_locators(validate_discovery_results("passages", refs, access, filters={}))
    locators = current_source_locators(checked, access)
    current = {str(r["id"]): r for r in checked}
    need(len(current) == len(rows) and all(
        r["anchor_id"] in locators and locators[r["anchor_id"]]["exact"] == r["text"] and
        (r["anchor_id"], r["text"]) == (current[str(r["id"])]["anchor_id"], current[str(r["id"])]["text"])
        for r in ranked) and fresh() == snapshot)
    return [current[str(r["id"])] for r in ranked[:limit]]
