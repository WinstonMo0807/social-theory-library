"""Which existing private Wiki drafts need the rest of a reported quotation?"""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_edition_proofs import load
from d2_page_witness import SOURCE
from d2_report_origin import ROOT, QUOTES, locked, guarded, safe, key, sha, freeze, valid
from d2_work import SHA, shelf, desk as panel


def audit(check, store):
    import context_desk as desk
    from catalog.services.academic_reading import authorized_volume, Volume
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.retrieval import edition_proofs as ep, page_witness as witness, report_backlinks as links
    from catalog.services.retrieval.locators import current_source_locators
    from django.db import connection

    panel.verify_directory(ROOT)
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        valid(c.fetchone()[0] == "on", "read_only")
    items, statuses, current = shelf(check)
    source = locked(ROOT/"passages.json", QUOTES)
    documents = desk.artifact(SOURCE)
    wording = desk.artifact(documents["wording"])
    code = [sha(Path(m.__file__)) for m in (ep, ep.wording, ep.wording.speech, ep.wording.context_names)]
    valid(documents["scope"] == wording["scope"] == SHA and documents["code"] == code and
          documents["state"] == "internal_only" and source["code"] == sha(Path(links.reports.__file__)),
          "snapshot")
    code.extend(sha(Path(m.__file__)) for m in (witness, links))
    code.append(sha(Path(__file__)))
    works = {row["work"] for row in items}
    def authorize():
        current()
        valid(MentionIndex(vocabulary(works)).fingerprint == source["lexicon"], "changed_lexicon")

    stats, books = Counter(), {}
    for i, item in enumerate(items, 1):
        authorize()
        ed = item["edition"]
        bundle = load(documents["books"][ed], desk)
        rows = load(wording["books"][ed], desk)["rows"]
        book = authorized_volume(item, statuses, check)
        receipt, stamp = source["entries"][ed]["receipt"]
        data = store.get(receipt)
        valid(key(data) == stamp and data["snapshot"] == book.snapshot and
              all(book.source[k] == v for k,v in bundle["source"].items()), "different_volume")
        raw = Volume(bundle["source"], book.pages, [])
        keys, locs = sorted(bundle["anchors"]), {}
        for j in range(0, len(keys), 64):
            check()
            locs.update(current_source_locators([{"anchor_id":k} for k in keys[j:j+64]], [item["access"]]))
        valid(locs.keys() == bundle["anchors"].keys(), "stale_locator")

        def render(off):
            return witness.PageProjection(bundle, rows, raw, locs, check, withdrawn=off)

        def review(*off):
            return links.review_graph(book, render, data["reports"], check, current, withdrawn=off)

        graph = review()
        edges = graph.collection(kind="quotation_review")
        valid(not graph.collection(kind="reading_lead") and len(graph.collection(kind="wiki_block"))
              == len(rows) + len(data["reports"]), "incomplete")
        stats.update(books=1, reports=len(data["reports"]), drafts=len(rows), proofs=len(bundle["proofs"]),
                     matches=len(edges), affected_books=int(bool(edges)),
                     affected_drafts=len({e["parents"][0] for e in edges}),
                     cited_ranges=len({e["parents"][1] for e in edges}),
                     incomplete_drafts=len({e["parents"][0] for e in edges if not e["complete_context"]}),
                     direct_drafts=len({e["parents"][0] for e in edges if e["position"]!="outside_focus"}))
        for edge in edges:
            valid(not edge["speaker_verified"] and not edge["publication_eligible"] and
                  not edge["retrieval_eligible"] and edge["voice"] == "未明" and
                  all(edge in graph.backlinks(p) for p in edge["parents"]), "link")
            stats.update([edge["focus"]+"_"+edge["position"]])
            stats.update(incomplete=int(not edge["complete_context"]))
        if edges:
            # Removing a single draft must not invalidate its independent counterpart.
            for uid in edges[0]["parents"]:
                held = review(uid)
                valid(set(held.nodes) == set(graph.nodes)-graph.affected([uid]), "over_removal")
                stats.update(block_withdrawals=1)
            valid(review().nodes == graph.nodes, "failed_restore")
        books[ed] = dict(snapshot=book.snapshot, edges=edges)
        authorize()
        if not i%4 or i==len(items):
            print("through", i, stats["affected_drafts"], flush=True)
            sleep(.45)
    authorize()
    valid(len(books) == 58 and stats["drafts"] == 2260 and stats["reports"] == 1183
          and stats["proofs"] == 7803, "changed_counts")
    result = dict(wiki=SOURCE, quotes=QUOTES, scope=SHA, code=code, books=books,
                  stats=dict(stats), state="review_only")
    print("backlinks", freeze(ROOT/"backlinks.json",result), dict(stats), flush=True)


if __name__ == "__main__":
    safe(lambda:guarded("report-backlinks", audit))
