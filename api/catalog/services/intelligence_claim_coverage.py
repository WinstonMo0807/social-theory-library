"""Account for each upstream assertion by its immutable window and ordinal."""
from collections import defaultdict


def _overlap(first, second):
    if first["page_number"] != second["page_number"]:
        return None
    left, right = max(first["start"], second["start"]), min(first["end"], second["end"])
    if left >= right:
        return None
    a = first["exact"][left-first["start"]:right-first["start"]]
    b = second["exact"][left-second["start"]:right-second["start"]]
    return (left, right) if len(a) == right-left and a == b else None


def _covers(segment, intervals):
    cursor = segment["start"]
    for left, right in sorted(intervals):
        if left > cursor:
            return False
        cursor = max(cursor, right)
    return cursor >= segment["end"] > segment["start"]


def coverage_ledger(analyses, proposals):
    by_window = defaultdict(list)
    for proposal in proposals:
        by_window[proposal["source_artifact_id"]].append(proposal)
    rows = []
    for artifact in analyses:
        key = str(artifact.pk)
        for index, original in enumerate(artifact.output.get("assertions", [])):
            evidence = original.get("evidence", [])
            related, literal = [], []
            for proposal in by_window[key]:
                payload = proposal["payload"]
                intervals = [[] for _ in evidence]
                for group in payload["evidence"]:
                    for n, raw in enumerate(evidence):
                        if group["stance"] != raw.get("stance"):
                            continue
                        for segment in group["segments"]:
                            match = _overlap(raw, segment)
                            if match:
                                intervals[n].append(match)
                if any(intervals):
                    related.append(proposal["id"])
                if (evidence and original["text"] == payload["text"] and
                        all(_covers(raw, spans) for raw, spans in zip(evidence, intervals))):
                    literal.append(proposal["id"])
            rows.append({"source_artifact_id": key, "source_output_hash": artifact.output_hash,
                         "assertion_index": index, "related_candidate_ids": related,
                         "literal_candidate_ids": literal,
                         "status": "same_text_and_evidence" if literal else
                                   "overlap_requires_review" if related else "unmapped"})
    return rows
