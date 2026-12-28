"""Propose one research question per window as a first pass. A hold remains a hold."""
import argparse
from d2_chapter_revisit import ask, roles
from d2_chapter_pass import source, Reader, MODEL, guarded, safe, key, valid, read

TRIAL = "44de6149c59579e8591a316d95e1700111d8fb4f78b82fa704a0cf98f12d8b67"


def initial(check, store, data):
    current, book, plan, row, atlas, left, _ = data
    replay = Reader(check,store,0)
    original = read(replay,current,book,plan,row,left)
    valid(key(dict(atlas=key(atlas),results=[[i,key(v)] for i,v in original.items()])) ==
          "49d506beb514c03d5909fe6f27f7b65d25ee19848e00cbd0522fc9994773ef85","changed replies")
    checks, receipts = roles(replay,current,book,plan,row,left,original)
    valid(key(receipts)==TRIAL, "changed roles")
    responses = [[v["input"],v["response"]] for v in original.values()] + receipts
    return checks, responses


def notes(reader, data, checks, responses):
    from catalog.services.retrieval import chapter_notes as cn
    current, book, plan, row, _, left, _ = data
    saved = {}
    for i, labels in checks.items():
        req = cn.request(book,plan,row,i,MODEL)
        answer = ask(reader,req,current)
        if not answer:
            break
        responses.append([req[0],key(answer)])
        n = cn.bind(book,plan,row,i,MODEL,labels,answer)
        saved[i] = n
        item = n.get("unit",{})
        print("note",i,n["status"],item.get("kind"),item.get("voice"),item.get("stance"),
              len(item.get("evidence",[])),len(n.get("followup",[])),flush=True)
    current()
    return saved


def run(check, store, batches):
    data = source(check, store)
    checks, responses = initial(check, store, data)
    reader = Reader(check,store,batches)
    try:
        saved = notes(reader,data,checks,responses)
    finally:
        reader.finish()
    print("remaining",len(checks)-len(saved), "all",key(responses),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=[0,1], default=0)
    args = parser.parse_args()
    safe(lambda:guarded("chapter-notes",lambda check,store:run(check,store,args.batches)))
