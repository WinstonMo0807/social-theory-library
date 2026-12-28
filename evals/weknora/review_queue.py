"""Private, text-free diagnostic review queue, separate from the formal Task 2B pool."""
from hashlib import sha256
import json

from library_audit import check_pressure
from sealed_replay import sealed


def identity(row):
    return sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()


def queue(base, runs, dest):
    """No answer key, grades, model text, channels or positions in the review copy."""
    if dest.parent.stat().st_mode & 0o077 or dest.exists():
        raise ValueError("new private destination required")
    questions, stamp = sealed(base,"questions")
    keys = {q["key"] for q in questions["questions"]}
    pooled = {k:{} for k in keys}
    generation = None
    for path in runs:
        records = list(map(json.loads,path.read_text().splitlines()))
        if len(records) != len(keys) or {r["key"] for r in records} != keys:
            raise ValueError("incomplete run")
        for r in records:
            cfg = r["config"]
            generation = generation or cfg["generation"]
            if cfg["questions"] != stamp or cfg["generation"] != generation or cfg["limit"] != 20:
                raise ValueError("inconsistent run")
            for hit in r["hits"]:
                key = hit["anchor"]
                old = pooled[r["key"]].setdefault(key, hit)
                if old != hit:
                    raise ValueError("unstable evidence")
    payload = []
    for key in sorted(keys,key=lambda k:identity([stamp,k])):
        check_pressure()
        candidates = []
        for anchor, hit in pooled[key].items():
            candidates.append(dict(candidate_id=identity([stamp,key,anchor]), anchor=anchor,
                edition=hit["edition"],revision=hit["revision"],segments=hit["segments"],
                relevance_grade=None, page_checked=None, quote_checked=None,
                attribution_checked=None, conditions_checked=None, review_seconds=None))
        payload.append(dict(query_id=key, candidates=sorted(candidates,key=lambda r:r["candidate_id"])))
    with dest.open("x") as out:
        json.dump(dict(questions_hash=stamp, generation=generation, items=payload),out)
    return dict(questions=len(payload), question_anchor_pairs=sum(map(len, pooled.values())), human_grades=0)


def resolve_for_review(actor, item):
    """Always use the existing reader ACL. Never render a withdrawn cached quote."""
    from reading.research_source_review import anchor_reference
    from catalog.services.retrieval.weknora import require

    result = anchor_reference(actor, item["anchor"], item["edition"])
    ref = result["reference"]
    parts = ref.get("anchors", [ref])
    require(all(p["document_revision_id"] == item["revision"] for p in parts) and
            item["segments"] == [[p["pdf_page"],p["selection_start"],p["selection_end"]] for p in parts])
    return result


def graded_scores(ranking, adjudicated):
    """Input is a single independently adjudicated human pool keyed by stable anchor."""
    from catalog.services.semantic_search_benchmark import _score_ranking
    if (len(set(ranking)) != len(ranking) or not set(ranking).issubset(adjudicated)
            or any(g.get("source") != "human" or not g.get("adjudicated")
                   or g.get("page_checked") is not True or g.get("quote_checked") is not True
                   or type(g.get("relevance_grade")) is not int or g["relevance_grade"] not in range(4)
                   for g in adjudicated.values())):
        raise ValueError("incomplete or nonhuman judgments")
    grades = {k:v["relevance_grade"] for k,v in adjudicated.items()}
    if not any(v >= 2 for v in grades.values()):
        raise ValueError("no confirmed relevant target")
    first = next((rank for rank,k in enumerate(ranking,1) if grades[k] == 3),None)
    return {**_score_ranking(grades,ranking), "first_direct_rank":first,
            "top3_direct":first is not None and first <= 3, "denominator":"adjudicated_pool"}
