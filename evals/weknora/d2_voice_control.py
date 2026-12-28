"""Predeclared artificial minimal pairs. Never use them as quotations or as retrieval labels."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from d2_work import BASE, TrialGuard, desk


def contrasts():
    # The expected fields belong to the control only. Never include them or the pair ID in a request.
    return [
        ("polarity", [
            ("我认为，交换关系能够解释这一差异。", dict(voice="作者", mode="自述", polarity="肯定")),
            ("我认为，交换关系不能解释这一差异。", dict(voice="作者", mode="自述", polarity="否定"))]),
        ("mode", [
            ("学者陈宁认为，制度改变了行动成本。", dict(voice="被引学者", mode="转述", speaker="陈宁")),
            ("学者陈宁写道：“制度改变了行动成本。”", dict(voice="被引学者", mode="引语", speaker="陈宁"))]),
        ("interview", [
            ("受访者何平告诉我：“队里从来没有这样分配过。”", dict(voice="受访者", mode="引语", polarity="否定")),
            ("受访者何平告诉我：“队里一直这样分配。”", dict(voice="受访者", mode="引语", polarity="肯定"))]),
        ("scope", [
            ("交易网络扩大了分工。", dict(limit=0, polarity="肯定")),
            ("仅在交通便利的地区，交易网络扩大了分工。", dict(limit=1, polarity="肯定"))]),
        ("attitude", [
            ("学者陈宁认为礼仪维持秩序，我明确反对这个判断。", dict(attitude="反对", polarity="肯定", speaker="陈宁")),
            ("学者陈宁认为礼仪维持秩序，我明确赞同这个判断。", dict(attitude="赞同", polarity="肯定", speaker="陈宁"))]),
        ("note", [
            ("译者注：这里的单位指户而非个人。", dict(voice="译者")),
            ("编者注：这里的单位指户而非个人。", dict(voice="编者"))]),
        ("name", [
            ("在与陈宁的讨论中，学者周岚提出村庄边界会变化。", dict(speaker="周岚", mode="转述")),
            ("在与周岚的讨论中，学者陈宁提出村庄边界会变化。", dict(speaker="陈宁", mode="转述"))]),
        ("english", [
            ("We argue that shared interests do not imply common action.", dict(mode="自述", polarity="否定")),
            ("We argue that shared interests imply common action.", dict(mode="自述", polarity="肯定"))])]


def protection(check):
    check()
    if desk.request(BASE) != "release":
        raise InterruptedError("operator hold")


class Serial:
    """One foreground writer. Reapply the Mac idle gate before every four new calls."""
    def __init__(self, check, store, batches):
        from theory_local import Local
        self.model = None
        self.store, self.check = store, check
        self.maximum = 4*batches
        self.calls = 0
        self.usage = Counter()
        client = Local(check, lambda _: None)
        try:
            self.identity = client.digest
        finally:
            client.http.close()

    def close(self):
        if self.model:
            self.usage.update(self.model.usage)
            self.model.http.close()
            self.model = None

    def next(self, job, key, request, shape, scope):
        from catalog.services.academic_reading import ensure
        from catalog.services.retrieval import source_reading as sr
        from deep_jobs import start_model
        scope()
        raw = self.store.get(key)
        if raw is None:
            if self.calls >= self.maximum:
                return None
            if self.calls % 4 == 0:
                self.close()
                if self.calls:
                    time.sleep(1)
                self.model = start_model(self.check, self.store, BASE)
                ensure(self.model.digest == self.identity, "changed_model")
            def infer():
                scope()
                result = self.model.generate(sr.INSTRUCTION, request, shape, 310)
                sr.validate(result, shape)
                return result
            raw = self.store.step(job, key, infer, scope)
            self.calls += 1
        sr.validate(raw, shape)
        return raw


def run(check, store, serial):
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval import source_reading as sr
    cases = []
    for group, pair in contrasts():
        for text, expected in pair:
            data, shape = sr.packet(text, people=("陈宁", "何平", "周岚"))
            cases.append((group, data, shape, expected))
    code = {m: sha256(Path(path).read_bytes()).hexdigest()
            for m, path in (("protocol", sr.__file__), ("challenge", __file__))}
    plan = dict(version=sr.VERSION, model=serial.identity, prompt=digest(sr.INSTRUCTION),
                cases=[digest(c) for c in cases], code=code, artificial=True, eligible=False)
    seal = digest(plan)
    store.put(seal, plan)
    print("sealed", seal, flush=True)
    # Read all cases in fixed digest order. Score only after the last output has been recorded.
    rows = []
    for group, data, shape, expected in sorted(cases, key=lambda case: digest(case[1])):
        key = digest([seal, data, shape])
        answer = serial.next("artificial-voice", key, data, shape, check)
        if answer is None:
            continue
        rows.append((key, group, data, answer, expected))
    check()
    if len(rows) != len(cases):
        return dict(seal=seal, pending=len(cases)-len(rows), scores=None)
    scores = Counter()
    failures = Counter()
    for _, group, data, raw, expected in rows:
        fields = dict(raw, speaker=data["people"].get(raw["speaker"], ""))
        errors = [k for k, v in expected.items() if fields[k] != v]
        scores[group] += int(not errors)
        failures.update(errors)
    record = dict(seal=seal, replies=[[k, digest(raw)] for k, _, _, raw, _ in rows],
                  all_fields=sum(scores.values()), pair_success=sum(n == 2 for n in scores.values()),
                  per_pair=dict(scores), errors=dict(failures), expert_grade=None, publishable=False)
    receipt = digest(record)
    store.put(receipt, record)
    return dict(receipt=receipt, pending=0, **{k:v for k,v in record.items() if k!="replies"})


def main(job, stage):
    cli = argparse.ArgumentParser()
    cli.add_argument("--batches", type=int, choices=range(16), default=0)
    args = cli.parse_args()
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE, stage) as monitor:
            def check():
                protection(monitor.check)
            check()
            from readonly import g
            from theory_jobs import Archive
            with Archive(BASE/"artifacts") as store:
                serial = Serial(check, store, args.batches)
                try:
                    report = job(check, store, serial)
                finally:
                    serial.close()
                    print("usage", dict(serial.usage), flush=True)
                check()
        print(json.dumps(report, ensure_ascii=False))
    except InterruptedError:
        print("deferred or paused")
        raise SystemExit(42)


if __name__ == "__main__":
    main(run, "d2-voice-control")
