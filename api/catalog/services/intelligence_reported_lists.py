"""Recover complete source lists when model readings dispute an anaphoric attribution."""

import re

from rest_framework.exceptions import ValidationError

from .intelligence_claim_check import _candidate


def interpreted_list(rows, position, payload, revision):
    frames = payload["social_context"]["attributions"]
    if (
        position == 0
        or len(frames) != 2
        or frames[0]["speech_mode"] != "author_analysis"
    ):
        return None
    focus = rows[position]
    before = rows[position - 1]
    text = re.sub(r"\s+", "", focus.text)
    if before.page != focus.page or not re.match(
        r"^(?:他|她|其|他们|她们)(?:的)?(?:研究|著作|文章|分析|论文)", text
    ):
        return None
    if not text.endswith(("；", ";")):
        return None
    # Two independent clues bind the referent: the recent title and the named model reading.
    import jieba.posseg as posseg

    tokens = list(posseg.cut(re.sub(r"\s+", "", before.text)))
    names = {
        left.word
        for left, right in zip(tokens, tokens[1:])
        if right.word in {"教授", "博士", "先生", "女士", "研究员"}
        and left.flag in {"nr", "nrfg", "nrt", "ns", "nz"}
        and len(left.word) >= 2
    }
    if len(names) != 1:
        return None
    name = names.pop()
    if frames[1]["reason"] not in {name, "在" + name, "由" + name, "对" + name}:
        return None
    bounds = re.split(r"[，,:：]", text.rstrip("；;"))
    if len(bounds) < 2:
        return None

    def marker(clause):
        first = next(iter(posseg.cut(clause)), None)
        if first and (len(first.word) > 1 or first.flag in {"p", "v", "d"}):
            return first.word
        return None

    prefix = marker(bounds[-1])
    if not prefix:
        return None
    clauses = [focus]
    for row in rows[position + 1 : position + 7]:
        wording = re.sub(r"\s+", "", row.text)
        if row.page != focus.page or not wording or marker(wording) != prefix:
            return None
        clauses.append(row)
        if not wording.endswith(("；", ";")):
            if not wording.endswith(("。", ".", "！", "？")):
                return None
            break
    if len(clauses) < 2 or clauses[-1].text.rstrip().endswith(("；", ";")):
        return None
    # Re-use the interpretation selected by the model; the statements are the complete source list.
    excerpts = {str(i): clause.source() for i, clause in enumerate(clauses)}
    excerpts["source"] = before.source()
    keys = list(map(str, range(len(clauses))))
    statement = "".join(clause.text.strip() for clause in clauses)
    if len(statement) > 650:
        return None
    decision = {
        "text": statement,
        "focus": "0",
        "cites": keys,
        "qualifiers": [],
        "frames": [
            {
                "parent": 0,
                "speaker": "AUTHOR",
                "mode": "author_analysis",
                "stance": "uncommitted",
                "cite": "source",
            },
            {
                "parent": 1,
                "speaker": name,
                "mode": "paraphrase",
                "stance": "uncommitted",
                "cite": "source",
            },
        ],
    }
    try:
        return _candidate(decision, excerpts, {"0"}, {}, revision)
    except ValidationError:
        return None


ORDINAL = re.compile(r"^第[一二三四五六七八九十百0-9]+[、，,：:]")
HISTORICAL_EXAMPLE = re.compile(r"^(?:例如|比如|举例|以.{1,20}为例|在(?:上|本)?世纪|在.{0,12}(?:年代|年间))")


def separable_list_item(rows, claim):
    indices = claim["sentences"]
    if len(indices) < 2:
        return False
    first = "".join(rows[indices[0]].text.split())
    second = "".join(rows[indices[1]].text.split())
    return bool(ORDINAL.match(first) and first.endswith("。") and HISTORICAL_EXAMPLE.match(second))


# The surrounding discussion can include examples in other voices. Only include
# independently accepted ordinal sentences and their exact source locations.
COUNT_WORDS = "一二三四五六七八九"
LIST_SIZE = re.compile(r"(?:概括为|分为|归为|包括|有)(?:以下|如下)?([二三四五六七八九2-9])(?:个方面|个部分|点|项|类)[。：:]$")
ITEM_NUMBER = re.compile(r"^第([一二三四五六七八九1-9])[、，,:：]")


def author_lists(rows, readings, revision):
    accepted = {}
    disputed = set()
    narrator_readings = set()
    for pos, payload, receipt in readings:
        frames = payload["social_context"]["attributions"]
        if len(frames) != 1 or frames[0]["reason"] != "本文作者":
            disputed.add(pos)
        else:
            narrator_readings.add(pos)
            if "".join(payload["text"].split()) == "".join(rows[pos].text.split()):
                accepted[pos] = receipt
    for pos in disputed:
        accepted.pop(pos, None)

    def number(value):
        return int(value) if value.isdigit() else COUNT_WORDS.index(value) + 1

    for pos, receipt in accepted.items():
        size = LIST_SIZE.search("".join(rows[pos].text.split()))
        if not size:
            continue
        count = number(size[1])
        members = [pos]
        for i in range(pos + 1, min(pos + 41, len(rows))):
            wording = "".join(rows[i].text.split())
            if rows[i].page > rows[pos].page + 2 or LIST_SIZE.search(wording):
                break
            ordinal = ITEM_NUMBER.match(wording)
            if not ordinal:
                other_speaker = i in disputed and i not in narrator_readings
                limitation = re.match(r"(?:但|然而|不过|例外|仅当|条件是)", wording)
                if len(members) == 1 or (limitation and not other_speaker):
                    break
                continue
            if number(ordinal[1]) != len(members) or i not in accepted or not wording.endswith("。"):
                break
            members.append(i)
            if len(members) == count + 1:
                text = " ".join(rows[k].text for k in members)
                after = "".join(rows[i + 1].text.split()) if i + 1 < len(rows) else ""
                if len(text) <= 650 and not re.match(r"(?:但|然而|不过|例外|仅当|条件是)", after):
                    excerpts = {str(k): rows[k].source() for k in members}
                    focus = str(pos)
                    claim = {"text": text, "focus": focus, "cites": list(excerpts), "qualifiers": [],
                             "frames": [{"parent": 0, "speaker": "AUTHOR", "mode": "author_analysis",
                                         "stance": "uncommitted", "cite": focus}]}
                    try:
                        payload = _candidate(claim, excerpts, {focus}, {}, revision)
                    except ValidationError:
                        break
                    yield pos, payload, receipt, [accepted[k] for k in members]
                break


# Both reporting verbs and their named subjects must occur in the same grammatical sentence.
NESTED = re.compile(
    r"^(?P<outer>[一-鿿·]{2,5})(?:教授|博士|先生|女士|研究员)(?:就|曾|也|则)?"
    r"(?:认为|指出|主张|写道)[，,:：](?P<claim>[^。！？；]{3,300}?)[，,]"
    r"(?P<link>(?:正如|犹如|正像)(?P<inner>[一-鿿·]{2,8})所(?:说|讲|言|述)(?:的|过的)?)[，,:：]?"
    r"(?P<quote>[^。！？；]{3,160}[。！？])$"
)


def quoted_judgments(row, candidates, revision):
    """Split a named scholar's argument from an explicitly introduced quotation inside it."""
    positions = [m.start() for m in re.finditer(r"\S", row.text)]
    compact = "".join(row.text[k] for k in positions)
    match = NESTED.fullmatch(compact)
    if not match or match["outer"] == match["inner"]:
        return ()
    if any(mark in match["quote"] for mark in ("我认为", "笔者", "转引", "不过", "但是")):
        return ()
    # The model can recognize quotation while reversing its two participants.
    # The honorific and the two explicit reporting verbs determine their order.
    named = {match["outer"], match["inner"]}
    if not any(any(frame["reason"] in named for frame in frames[1:]) for frames in candidates):
        return ()

    def span(i, j):
        a, b = positions[i], positions[j - 1] + 1
        return dict(page_number=row.page, start=row.start+a, end=row.start+b, exact=row.text[a:b])

    excerpts = {"outer": span(0, match.start("claim")), "claim": span(*match.span("claim")),
                "link": span(*match.span("link")), "quote": span(*match.span("quote"))}
    def frame(speaker, parent, cite):
        return dict(speaker=speaker, parent=parent, cite=cite, mode="paraphrase", stance="uncommitted")
    frames = [frame("AUTHOR", 0, "outer"), frame(match["outer"], 1, "outer")]
    proposals = []
    for key, chain in (("claim", frames), ("quote", [*frames, frame(match["inner"], 2, "link")])):
        choice = dict(text=excerpts[key]["exact"].strip(), focus=key, cites=[key], frames=chain, qualifiers=[])
        proposals.append(_candidate(choice, excerpts, {key}, {}, revision))
    return proposals
