"""Audit role collisions on every proposed note. No alteration of the first reading."""
import argparse
from d2_chapter_notes import initial, notes, source, Reader, MODEL, guarded, safe, key, valid, ask

BASELINE = "8646b737820943793851de7b0cdb6179b548c924315838ebd853e330b37ea058"


def run(check, store, batches):
    from catalog.services.retrieval import clause_review as cr
    data = source(check,store)
    current, book, plan, row, atlas, left, _ = data
    checks, responses = initial(check,store,data)
    saved = notes(Reader(check,store,0), data, checks, responses)
    valid(key(responses)==BASELINE, "changed drafts")
    reader = Reader(check,store,batches)
    try:
        for i, d in saved.items():
            first = store.get(d["input"])
            req = cr.request(book,plan,row,i,MODEL,first)
            a = ask(reader,req,current)
            if not a:
                break
            responses.append([req[0],key(a)])
            result = cr.bind(book,plan,row,i,MODEL,checks[i],first,a)
            print("check",i,result["status"],result.get("coverage"),
                  [(x["role"],len(book.verify(x["ref"])[0])) for x in result.get("selected",[])],
                  result.get("same_sentence"), result.get("aligned"), flush=True)
    finally:
        reader.finish()
    current()
    print(len(responses),key(responses),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=[0,1], default=0)
    args = parser.parse_args()
    safe(lambda:guarded("chapter-clauses",lambda check,store:run(check,store,args.batches)))
