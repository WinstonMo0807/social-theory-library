"""Counterbalanced local controls. Seal every arm before opening any scores."""
import argparse
from collections import Counter
from pathlib import Path
import json

from d2_discourse import Reader
from d2_dense import locked
from d2_discourse_plan import guarded, MODEL, ROOT
from d2_prefix import safe
from d2_unseen import valid, key, sha, freeze

# Synthetic independent statements. No real study topic, person, quotation or search label.
FIXTURE = [
    ["作为本书作者，我认为礼仪可以维持群体边界。", "作者", "肯定"],
    ["受访者回答：“我没有参加这次集会。”", "受访者", "否定"],
    ["研究者许杉在其论文中主张，公共承诺会提高合作意愿。", "被引学者", "肯定"],
    ["In this book I argue that kinship does not determine rank.", "作者", "否定"],
    ["据学者岑竹的论述，仪式的意义不能归结为功利计算。", "被引学者", "否定"],
    ["访谈对象回答：“我们每年都选举代表。”", "受访者", "肯定"],
    ["本文的作者认为，职业本身不会决定声望。", "作者", "否定"],
    ["In this article, I argue that language shapes collective identity.", "作者", "肯定"],
]
ARMS = ("structured", "compact", "json")
CELLS = ((False, False), (True, True), (True, False), (False, True))


def matrix(vp):
    requests = []
    for j, (reverse, invert) in enumerate(CELLS):
        rows = FIXTURE[::-1] if reverse else FIXTURE
        body = dict(before="", after="", focus=[[i, 1, s] for i,(s,_,_) in enumerate(rows,1)])
        for mode in ARMS[j%3:]+ARMS[:j%3]:
            prompt, request, shape = vp.render(body, mode, invert)
            # Preserve the delivered order of the choices as well as the values.
            handle = key([vp.VERSION, MODEL, prompt, json.dumps(request, ensure_ascii=False),
                          json.dumps(shape, ensure_ascii=False), 680])
            requests.append((handle, mode, reverse, invert, prompt, request, shape, body))
    valid(len({r[0] for r in requests}) == len(requests), "duplicate_request")
    return requests


def run(check, store, batches):
    from catalog.services.retrieval import voice_probe as vp
    requests = matrix(vp)
    design = dict(model=MODEL, program=[sha(Path(p)) for p in (__file__, vp.__file__, vp.dr.__file__)],
                  fixture=key(FIXTURE), arms=list(ARMS), cells=[list(t) for t in CELLS],
                  requests=[r[0] for r in requests])
    pin = "1e4e535fc4ba538a545a8bf6ec1fb2a0d3ba338374ef28b4913b6e32ac772455"
    old = locked(ROOT/"voice-isolation-1.json",pin)
    valid(old == dict(design, program=[
        "2356266d87685967b2ba511f65cf538fd19c0bd45dcf345474d4159948dddd62",
        "79b0a255130b66f40806e2255c38068deff7ce134f9a0d6ac3710de307b88c85",design["program"][2]]),
        "wire_drift")
    valid(batches == 0, "replay_only")
    print("design", pin, flush=True)
    reader = Reader(check, store, batches)
    sealed = []
    try:
        for handle, _, _, _, prompt, request, shape, _ in requests:
            answer = reader.ask("voice-isolation", handle, prompt, request, shape, check, limit=680)
            if answer is None:
                print("incomplete", len(sealed), flush=True)
                return
            sealed.append([handle, key(answer)])
    finally:
        reader.finish()
    check()
    seal = "5926e5f42619750f2ecb33b9b750372cca3f5d88e3dac1af7f2035f26a46e97c"
    valid(locked(ROOT/"voice-isolation-answers-1.json",seal) == dict(design=pin, answers=sealed),
          "changed_answers")
    outcomes = []
    for (handle, mode, reverse, invert, _, _, _, body), (_, stamp) in zip(requests, sealed, strict=True):
        check()
        answer = store.get(handle)
        valid(key(answer) == stamp, "answer_pin")
        scores = Counter(total=len(FIXTURE), voice=0, polarity=0, joint=0)
        try:
            rows = vp.decode(body, mode, invert, answer["reply"])
        except ValueError:
            scores["invalid_batch"] = 1
        else:
            for i, (_, v, p) in enumerate(FIXTURE[::-1] if reverse else FIXTURE,1):
                a, b = rows[str(i)]
                scores.update(voice=int(a == v), polarity=int(b == p), joint=int((a,b) == (v,p)))
        outcomes.append([mode, reverse, invert, dict(scores)])
    check()
    result = freeze(ROOT/"voice-isolation-grades-2.json", dict(
        answers=seal, outcomes=outcomes, code=design["program"], change="check_required_fields_with_free_text"))
    print("scores", seal, result, flush=True)
    for mode in ARMS:
        print(mode, [[int(rev), int(inv), s["voice"], s["polarity"], s["joint"], s.get("invalid_batch",0)]
                     for arm,rev,inv,s in outcomes if arm == mode])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=[0], default=0)
    args = parser.parse_args()
    safe(lambda: guarded("voice-isolation", lambda check, store: run(check, store, args.batches)))
