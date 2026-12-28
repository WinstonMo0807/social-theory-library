"""Reuse layout decisions for unchanged reading packets, never permissions, prose or ranks."""
from collections import Counter

from ..academic_reading import digest, ensure
from . import scan_layout


class PacketChecks:
    """The parent is a previously verified, content-addressed layout report.

    Packets are bound by EditionReview before this stage. Reopen page text and
    geometry on every pass. Only the decision involving a particular selection
    and its context is reusable. Rebuild links across packets separately.
    """
    def __init__(self, rule, previous, load, put):
        self.rule = rule
        self.previous = previous
        self.load, self.put = load, put
        self.pointers = {}
        self.counts = Counter()

    def assess(self, review, records, pages, check):
        book = review.book
        result = {}
        for record in records:
            check()
            ensure(record["id"] == digest({k:v for k,v in record.items() if k != "id"}), "changed_input")
            context = {r["id"]:r for r in record["context"]}
            selected = [part for entry in record["entries"] if entry["unit"]["id"] in review.entries
                        for part in entry["selected"]]
            for ref in context.values():
                book.verify(ref)
            for part in selected:
                book.verify(part["ref"])
                ensure(context[part["parent"]["id"]] == part["parent"], "different_parent")
            used = {s["page_id"] for r in context.values() for s in r["segments"]}
            ensure(used <= pages.keys() and all(s["page_id"] in used
                   for p in selected for s in p["ref"]["segments"]), "missing_input_page")
            units = sorted(e["unit"]["id"] for e in record["entries"] if e["unit"]["id"] in review.entries)
            token = digest([self.rule, book.snapshot, record["id"], units, {p:pages[p] for p in used}])
            ensure(token not in self.pointers, "repeated_packet")
            if token in self.previous:
                stamp = self.previous[token]
                body = self.load(stamp)
                ensure(digest(body) == stamp and body["packet"] == token, "wrong_packet")
                findings = {mid:dict(fields, ref=context[mid]) for mid,fields in body["risks"].items()}
                self.counts["reused"] += 1
            else:
                findings = scan_layout.risks(review, [record], pages, check)
                # No page content, statements, credentials, or text excerpts in this cache.
                risks = {mid:{k:v[k] for k in ("record","alerts","uses","flagged")}
                         for mid,v in findings.items()}
                body = dict(packet=token, risks=risks)
                stamp = digest(body)
                check()
                self.put(stamp, body)
                ensure(self.load(stamp) == body, "lost_decision")
                self.counts["computed"] += 1
            ensure(not findings.keys() & result.keys() and all(
                row["record"] == record["id"] and row["ref"] == context[mid] and
                all(uid in units for uid,_,_,_ in row["uses"]) for mid,row in findings.items()),
                "invalid_decision")
            self.pointers[token] = stamp
            result.update(findings)
        return result
