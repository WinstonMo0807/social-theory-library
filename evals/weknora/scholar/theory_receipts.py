"""Reopen the ungraded fourth trial only. No votes, rankings or source-head changes."""
from argparse import ArgumentParser
from unittest.mock import patch

from scholar import panel_witness, passage_coverage, reading_outcomes, theory_replication as replication
from scholar.edition_trial import key, session, valid

PLAN = "8af680d5fa1c2ae1b6c4721567155d6781b5a9cd77080670ba56bb05ff7f5e0c"
BINDING = "8b175328a8e2c7218daec28fab20baf5b1fadc0e6510774658a21cc36938ac7e"
COMPANION = "4bab8df06f1c6ec9443164847d15e6b602d89a9ad8e759da479fd6017d5db67c"


def require_packet(record, stamp, args):
    valid(record and key(record) == stamp and record["pilot"] is False
          and record["exposure"] == args.exposure and record["origin"] == args.comparison
          and record["publication"] is False and record["academic_scores"] is None,
          "different_replication_panel")


def work(check, store, args):
    paired, review = replication.paired, replication.paired_review
    plan, *_ = paired.paired(check, PLAN, BINDING, COMPANION)
    with patch.multiple(review, PLAN=PLAN, BINDING=BINDING, COMPANION=COMPANION):
        review.read_comparison(args.exposure, args.comparison)
        if args.mode == "positions":
            valid(args.source == plan["source"], "different_replication_reading")
            return passage_coverage.audit(check, store, args)
        if args.mode == "originals":
            require_packet(store.get(args.panel), args.panel, args)
            return reading_outcomes.inspect(check, store, args.panel, None)
        valid(args.mode == "scans", "wrong_mode")
        outcome = store.get(args.review)
        valid(outcome and key(outcome) == args.review and outcome["judgments"] is None
              and outcome["primary_scores"] is outcome["reading_outcomes"] is None
              and outcome["publication"] is False, "different_replication_review")
        require_packet(store.get(outcome["panel"]), outcome["panel"], args)
        return panel_witness.run(check, store, args)


def run(args):
    with replication.study():
        session.protected(replication.VERSION + "-" + args.mode, False,
                          lambda check, store: work(check, store, args))


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("exposure")
    cli.add_argument("comparison")
    modes = cli.add_subparsers(dest="mode", required=True)
    modes.add_parser("positions").add_argument("source")
    modes.add_parser("originals").add_argument("panel")
    scans = modes.add_parser("scans")
    scans.add_argument("review")
    scans.add_argument("worklist")
    scans.add_argument("--verify-pages", action="store_true")
    session.safe(lambda: run(cli.parse_args()))
