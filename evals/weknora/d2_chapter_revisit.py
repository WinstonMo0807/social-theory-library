"""One bounded foreground batch; zero by default. Never use old labels in the prompt."""
import argparse
from collections import Counter
from d2_chapter_pass import source, Reader, MODEL, guarded, safe, key, valid, read


def ask(reader, request, current):
    handle, prompt, body, shape, limit = request
    return reader.ask("chapter-revisit",handle,prompt,body,shape,current,limit)


def roles(reader, current, book, plan, row, left, originals):
    from catalog.services.retrieval import chapter_revisit as rv
    results = {}
    responses = []
    for i, first in originals.items():
        pair = []
        for reverse in (False, True):
            req = rv.labels(book, plan, row, i, MODEL, reverse)
            a = ask(reader, req, current)
            if a is None:
                return results, responses
            pair.append(a)
            responses.append([req[0], key(a)])
        results[i] = rv.recheck(book, plan, row, i, MODEL, reader.store.get(first["input"]), pair)
        print("roles",i,dict(Counter(r["roles"][0] for r in results[i])),
              sum(r["conflict"] for r in results[i]),flush=True)
    return results, responses


def run(check, store, batches):
    current, book, plan, row, atlas, left, _ = source(check, store)
    originals = read(Reader(check,store,0),current,book,plan,row,left)
    valid(key(dict(atlas=key(atlas),results=[[i,key(v)] for i,v in originals.items()])) ==
          "49d506beb514c03d5909fe6f27f7b65d25ee19848e00cbd0522fc9994773ef85","unknown original")
    reader = Reader(check,store,batches)
    try:
        results, responses = roles(reader,current,book,plan,row,left,originals)
    finally:
        reader.finish()
    current()
    print(len(results), key(responses), "remaining", 2*len(originals)-len(responses),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=[0,1], default=0)
    args = parser.parse_args()
    safe(lambda:guarded("chapter-revisit",lambda check,store:run(check,store,args.batches)))
