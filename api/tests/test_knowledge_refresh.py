import pytest

from catalog.services.research.knowledge_refresh import ReplayWindow
from .test_book_compilation import prepare, bc, digest, guard, answer


@pytest.fixture
def sample():
    (book, plan, atlas, queue, history), raw, _ = prepare()
    # The existing miniature chapter fixture uses 32-character physical windows.
    book.plan = lambda check, width: plan
    ledger = bc.rp.project(queue, atlas, history, {})
    group = bc.select(bc.summarize(atlas, queue, ledger, []), 0)
    archive = dict(raw)

    def second(rows, packet, a, b):
        request = bc.oc.request(book, rows, a, b, "m")
        response = answer(request, dict(判断=[], 待查="不同说法需复核"))
        archive[request[0]] = response
        yield bc.oc.bind(book, rows, packet, a, b, "m", response)

    ledger, records, summary = bc.advance(book, plan, atlas, queue, history, ledger, [], group, guard,
                                           lambda req, expected=None: raw[req[0]], second)
    for obj in (atlas, queue, ledger, history):
        archive[digest(obj)] = obj
    part = dict(edition=book.source["edition"], queue=digest(queue), legacy=digest(history),
                entry=bc.edition_entry(book, ledger, records), summary=summary)
    return book, part, archive, records


def read(window, sample, check=guard):
    book, part, archive, _ = sample

    def fetch(key, stamp=None):
        row = archive[key]
        if digest(row) != (stamp or key):
            raise ValueError("bad_artifact")
        return row

    with window.batch({part["edition"]: digest(part)}, check) as recover:
        with recover(book, part, fetch, guard) as (records, queue, view):
            assert digest(view.dependency_map()) == part["entry"]["graph"]
            assert digest(queue) == part["queue"]
            return records


def test_unmodified_records_reused_in_isolation_with_immutable_contents(sample):
    window = ReplayWindow()
    result = read(window, sample)
    result[0]["check"] = "错误"
    assert read(window, sample) == sample[-1]
    assert (window.hits, window.misses) == (1, 1)
    assert 0 < window.used <= window.limit
    with window.batch({}, guard) as expired:
        assert window.used == 0
    with pytest.raises(ValueError, match="expired_replay"):
        with expired(None, None, None, guard):
            pytest.fail("expired holder gained access")


@pytest.mark.parametrize("change", ("first", "second", "atlas", "history", "ledger", "queue", "snapshot"))
def test_any_missing_input_invalidates_warm_reading(sample, change):
    window = ReplayWindow()
    read(window, sample)
    book, part, archive, records = sample
    row = records[0]["source"]
    keys = dict(first=row["initial"], second=row["input"], ledger=part["entry"]["ledger"],
                atlas=archive[part["queue"]]["atlas"], history=part["legacy"], queue=part["queue"])
    if change == "snapshot":
        book.snapshot = "new"
    else:
        archive[keys[change]] = {}
    with pytest.raises(ValueError):
        read(window, sample)
    assert window.used == 0


def test_changed_receipt_reruns_and_bad_summary_fails(sample):
    window = ReplayWindow()
    read(window, sample)
    sample[1]["summary"] = {}
    with pytest.raises(ValueError, match="different_summary"):
        read(window, sample)
    assert window.used == 0


@pytest.mark.parametrize("moment", (1, 2, 3, 4))
def test_interruption_or_rights_loss_discards_all_records(sample, moment):
    window = ReplayWindow()
    read(window, sample)
    count = 0

    def current():
        nonlocal count
        count += 1
        if count == moment:
            raise InterruptedError

    with pytest.raises(InterruptedError):
        read(window, sample, current)
    assert window.used == 0


def test_small_budget_keeps_all_checks_and_falls_back_to_full_processing(sample):
    window = ReplayWindow(limit=1)
    assert read(window, sample) == read(window, sample) == sample[-1]
    assert (window.hits, window.misses, window.used) == (0, 2, 0)
