"""Fourth, catalogue-only theory replication. Run one CLI command per foreground session.

Do not modify the code or manifests of the first three studies. Use the original five
arms unchanged. Each model load still needs its own eight-sample reservation.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import os

from contexts import batch_guard
from contexts.batch_guard import BatchGuard
from scholar import paired_review, paired_trial as paired
from scholar.edition_trial import BASE, canonical, desk, first, key, locked, session, sha, valid

VERSION = "scholar-4"
ROOT = BASE / "scholar-trial-4"
SOURCE = BASE / "scholar-source-4"
PREVIOUS = ((first.ROOT, paired.trial.PRIOR), (paired.PREVIOUS, paired.SECOND),
            (paired.ROOT, paired_review.PLAN))
INPUTS = {
    "prompts.tsv": "aad6403b0cb0d3839a113122eac3a9ee6e8945b7b79d789f633144de53584953",
    "parallels.tsv": "033ab54611e182a3e57cdc4f23df59be23ee778bc02a6a0e646bfa0d1fc13d2e",
}
RULE = dict(paired.RULE, version=VERSION, inputs=INPUTS, excluded=615,
            purpose="replicate original-source retrieval across theory, qualifications and comparison",
            prior_plans=[digest for _, digest in PREVIOUS],
            grading="unjudged; distinguish a work hypothesis, a complete excerpt and a direct answer")
shared_pin = paired.pin


def pin(check):
    return key([RULE, shared_pin(check), *(sha(Path(p)) for p in (
        __file__, paired.__file__, paired_review.__file__, session.__file__, batch_guard.__file__))])


def extend_history(history, batches):
    valid(len(batches) == 2, "wrong_prior_plan")
    seen = set(history)
    valid(len(history) == len(seen), "duplicate_history")
    for batch in batches:
        valid(len(batch) == 24, "wrong_shard_size")
        for qid, text in batch.items():
            normalized = canonical(text)
            valid(qid == key(["trial-2", text]) and normalized and normalized not in seen,
                  "changed_or_duplicate_prior")
            seen.add(normalized)
    return sorted(seen)


def exclusions(check, items):
    history = list(map(canonical, first.previous(items)))
    for root, digest in PREVIOUS:
        check()
        record = locked(root / "plan.json", digest)
        batches = [locked(root / str(i) / "queries.json", h)
                   for i, h in enumerate(record["batches"], 1)]
        history = extend_history(history, batches)
    valid(len(history) == RULE["excluded"], "wrong_exclusions")
    return history


@contextmanager
def study():
    # These CLI modules use process-local module constants. Restore even on pressure exit.
    with patch.multiple(paired, ROOT=ROOT, SOURCE=SOURCE, INPUTS=INPUTS, RULE=RULE,
                        pin=pin, exclusions=exclusions), paired.study(), \
            patch.multiple(session, TrialGuard=BatchGuard, Probe=paired.trial.StrictProbe):
        yield


def retrieve(args):
    from books.argument_length import room_for_model
    from books.shelf_session import scheduled_pause
    from resource_cycle import host
    from d2_third import driver

    desk.verify_directory(ROOT)
    probe = paired.ModelProbe()
    try:
        with BatchGuard(ROOT, VERSION, read=probe.read) as monitor:
            paired.paired(monitor.check, args.plan, args.binding, args.companion)
            original = driver.engine

            def guarded(prior, check, guard):
                paired.reserve(check, host.sample, scheduled_pause, room_for_model)
                return original(prior, check, guard)

            with patch.object(driver, "engine", guarded):
                paired.trial.retrieve(monitor, args.plan, args.binding, args.number)
    except InterruptedError as exc:
        event = probe.pause_fields(exc)
        desk.append(BASE, "context-session.deferred.jsonl",
                    dict(event, step=VERSION, number=args.number, generation_requested=False))
        print("deferred", event, flush=True)
        raise


def work(check, store, args):
    if args.mode == "seal":
        return paired.seal(check, store, args.locator)
    if args.mode == "bind":
        return paired.trial.bind(check, store, args.plan)
    if args.mode == "qualify":
        return paired.qualify(check, store, args.plan, args.binding)
    if args.mode == "compare":
        return paired.analyze(check, store, args)
    valid(args.mode == "prepare", "wrong_mode")
    # The three inputs must match the fourth plan, not merely one another.
    paired.paired(check, args.plan, args.binding, args.companion)
    with patch.multiple(paired_review, PLAN=args.plan, BINDING=args.binding,
                        COMPANION=args.companion):
        return paired_review.work(check, store, args)


def run(args):
    os.umask(0o077)
    with study():
        if args.mode == "retrieve":
            return retrieve(args)
        return session.protected(VERSION + "-" + args.mode, False,
                                 lambda check, store: work(check, store, args))


def cli():
    parser = ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("seal").add_argument("locator")
    for mode in ("bind", "qualify", "retrieve", "compare", "prepare"):
        cmd = modes.add_parser(mode)
        cmd.add_argument("plan")
        if mode != "bind":
            cmd.add_argument("binding")
        if mode not in ("bind", "qualify"):
            cmd.add_argument("companion")
        if mode == "retrieve":
            cmd.add_argument("number", type=int, choices=(1, 2))
        if mode == "compare":
            cmd.add_argument("results", nargs=2)
        if mode == "prepare":
            cmd.add_argument("exposure")
            cmd.add_argument("comparison")
    session.safe(lambda: run(parser.parse_args()))


if __name__ == "__main__":
    cli()
