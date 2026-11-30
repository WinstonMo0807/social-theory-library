"""Route a selected citation by competing readings of the same passage."""
import re
from collections import defaultdict

from catalog.models import QueryLexiconState
from catalog.services.intelligence_sentence_reading import people_in, Sentence
from catalog.services.query_lexicon.search import resolve_search_query

REPORT = r"(?:认为|指出|主张|写道|强调|所讲|所说|所言|所述|称道|声称|转引|援引|引述|说)"
NEST = re.compile(r"(?:正如|犹如|正像|正如同|援引|转引|引述|引用)")
DEICTIC = re.compile(r"(?:他|她|其|后者|前者)(?:本人|也|曾|却|还)?(?:认为|指出|表示|主张|写道|批评|的观点)")
TITLE = re.compile(r"(?:^|[，。；：、！？\s])([一-鿿·]{2,5})(?:教授|先生|女士|博士|研究员)")
SENTENCE_END = re.compile(r"[。！？!?]|(?<=[a-z])\.(?=\s+[A-Z])")
SECONDARY_MARKER = re.compile(r"\b(?:(?:both|all|as)\s+)?(?:cited|quoted)\s+(?:in|by)\s+", re.I)
AUTHOR_YEAR = re.compile(r"(?P<name>[A-ZÀ-ÖØ-Þ][\w’'\-]*(?:\s+\[[A-ZÀ-ÖØ-Þ][\w’'\-]*\])?)"
                         r"\s*,?\s+(?:1[5-9]\d{2}|20\d{2})[a-z]?\b")
VERSION = "stl-ambiguity-2"


def secondary_citations(text):
    """Only explicit, parseable author-year chains warrant a note about a secondary source."""
    notes = []
    for group in re.finditer(r"\(([^()]{1,500})\)", text):
        body = group[1]
        marker = SECONDARY_MARKER.search(body)
        if not marker:
            continue
        through = AUTHOR_YEAR.fullmatch(body[marker.end():].strip())
        primary = body[:marker.start()].strip(" ,;\n\t")
        authors = list(AUTHOR_YEAR.finditer(primary))
        if not through or not authors:
            continue
        # Do not drop an unrecognised co-author or guess the role of intervening prose.
        residue = AUTHOR_YEAR.sub("", primary).strip(" ,;\n\t")
        if residue:
            continue
        names = list(dict.fromkeys(m["name"] for m in authors))
        if through["name"] in names:
            continue
        notes.append({"type": "secondary_citation", "label": "这里通过另一份文献转引原研究",
                      "candidates": [*names, through["name"]], "original_sources": names, "cited_through": through["name"],
                      "span_start": group.start(), "span_end": group.end()})
    return notes


def compact(text):
    return re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", text)


def readings(text, previous, meanings=()):
    def names(line):
        tokens = people_in([Sentence(1, 0, len(line), line)])[0]
        return list(dict.fromkeys([*TITLE.findall(line), *tokens]))

    line = compact(text)
    people = names(line)
    # A name followed by a reporting predicate belongs to that voice. Mere
    # co-occurrence (e.g. an author list) supplies no competing readings.
    speakers = []
    for person in people:
        pattern = re.escape(person) + r"(?:教授|先生|女士|博士|研究员)?(?:就|曾|也|则|所|又|还|曾经){0,2}" + REPORT
        if re.search(pattern, line):
            speakers.append(person)
    ambiguities = secondary_citations(text) if "(" in text else []
    if len(speakers) > 1 and NEST.search(line):
        ambiguities.append({"type": "nested_report", "label": "一句话里出现了两层引述", "candidates": speakers})
    if DEICTIC.search(line):
        antecedents = list(dict.fromkeys([*names(compact(previous)), *people]))
        if len(antecedents) > 1:
            ambiguities.append({"type": "speaker_reference", "label": "这个代词可能指向不同的人", "candidates": antecedents})
    for term, senses in meanings:
        if term in line and len(senses) > 1:
            ambiguities.append({"type": "term_sense", "label": "馆内词表收有多个义项", "term": term, "candidates": senses})
    return ambiguities


def authority_senses(term, *, exact=True):
    if not term:
        return []
    try:
        matches = resolve_search_query(term, expansion_limit=0).get("matched_entities", [])
    except QueryLexiconState.DoesNotExist:
        return []
    senses = defaultdict(list)
    for row in matches:
        mention = row["matched_term"]["term"]
        entity = row["canonical_entity"]
        if (not exact or mention.casefold() == term.casefold()) and row["ambiguity"]["is_ambiguous"]:
            senses[mention].append(f"{entity['canonical_label']} ({entity['entity_type']} {entity['entity_id']})")
    return [(name, list(dict.fromkeys(values))) for name, values in senses.items()]


def locate(text, start, end):
    # Bound an interpretation to the selected sentence(s). Other sentences on
    # the page may mention unrelated speakers.
    before = text[max(0, start-600):start]
    cuts = list(SENTENCE_END.finditer(before))
    left = start-len(before) + (cuts[-1].end() if cuts else 0)
    prior = before[(cuts[-2].end() if len(cuts)>1 else 0):cuts[-1].end()] if cuts else ""
    tail = text[end:end+400]
    stop = SENTENCE_END.search(tail)
    right = end if text[end-1:end] in "。！？!?" else end+(stop.end() if stop else len(tail))
    return left, right, prior[-300:]


def inspect_citation(citation, term=""):
    from .external_library import pages, validate, excerpt
    selected = validate(citation)
    page = pages(require_fulltext=False).get(document_revision_id=selected["document_revision_id"], page_number=selected["page"])
    left, right, previous = locate(page.text, selected["start"], selected["end"])
    context = excerpt(page, left, right)
    antecedent = previous
    senses = authority_senses(term) if term else authority_senses(context["quote"][:600], exact=False)
    decisions = []
    for pos in re.finditer(r"[^。！？!?]+[。！？!?]?", context["quote"]):
        sentence = pos.group()
        if sentence.strip():
            for note in readings(sentence, previous, senses):
                start = left + pos.start()
                note["evidence"] = excerpt(page, start + note.pop("span_start", 0),
                                           start + note.pop("span_end", len(sentence)))
                decisions.append(note)
            previous = sentence
    if antecedent and any(d["type"] == "speaker_reference" for d in decisions):
        left -= len(antecedent)
        context = excerpt(page, left, right)
    return {"source_kind":"ambiguity_note", "recognizer":VERSION, "source":selected, "context":context,
            "ambiguities":decisions, "model_called":False,
            "status":"needs_context" if decisions else "no_competing_reading",
            "guidance":"请对照原句和上下文判断。" if decisions else "在这段原文里没有发现需要标出的歧义。"}


def annotate_search(found, question, term=""):
    # Only interpret a passage relevant to the reader's attribution or sense
    # question. A book-location search should remain an ordinary retrieval.
    voice_question = re.search(r"谁|转述|转引|归属|引自|援引|说话者|原话|whose|who (?:said|wrote|cited|quoted|reported)|secondary source|as (?:cited|quoted)", question, re.I)
    sense_question = re.search(r"含义|义项|同名|歧义|所指|何谓|概念.{0,5}(?:意思|区别|区分)", question)
    if (not voice_question and not sense_question and not term) or found.get("reason") in {
        "source_scope_unconfirmed", "author_source_unconfirmed", "work_scope_needed", "work_index_pending"
    }:
        return found
    senses = authority_senses(term) if term else authority_senses(question, exact=False) if sense_question else ()
    for candidate in found.get("passages", [])[:4]:
        if not {"citation", "quote", "start"} <= candidate.keys():
            continue
        last = ""
        for match in re.finditer(r"[^。！？!?]+[。！？!?]?", candidate["quote"]):
            sentence = match.group()
            options = readings(sentence, last, senses)
            last = sentence
            if not options:
                continue
            from .external_library import validate
            focus = validate(candidate["citation"], selection=(candidate["start"] + match.start(), candidate["start"] + match.end()))
            return {**found, "attribution_review":inspect_citation(focus["citation"], term)}
    return found
