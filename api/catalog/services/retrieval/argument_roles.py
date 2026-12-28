"""Private sentence-level relations. A retrieval match is never a relation between books."""
from dataclasses import dataclass
import re

from ..academic_links import relation
from ..academic_notebook import Notebook
from ..academic_reading import digest, ensure
from . import argument_ranges as ar, chapter_lookups as look

VERSION = "argument-roles-2"
LABELS = {
    "qualifies": ("条件项", "受限项", "前项可能是后项的必要条件。不能据此推出充分性。"),
    "distinguishes": ("否定项", "另说项", "前项被否定，后项是另说。两项都需放回原句核对。"),
    "reports": ("发言主语", "所述内容", "原句用发言动词连接这两处。主语指代及转述准确性待核。"),
}
UNCERTAIN = re.compile(r"[?？]|是否|难道|難道|假如|假若|倘若|如果|假设|假設|据说|據說|"
                       r"并不|並不|未必|未尝|未嘗|或许|或許|不一定|不能说|不能說|"
                       r"\b(?:whether|if|unless|suppose|perhaps|might|would|allegedly)\b", re.I)
RISK = ar.speech.DANGER - {"structure_review"}


def interval(book, parent, part):
    """Use exact page coordinates even if the same spelling occurs on both sides."""
    size = sum(map(len, book.verify(part)))
    first = part["segments"][0]
    offset = 0
    for seg in parent["segments"]:
        if seg["page_id"] == first["page_id"] and seg["start"] <= first["start"] < seg["end"]:
            x = offset + first["start"] - seg["start"]
            ensure(look.narrow(book, parent, x, x+size) == part, "detached_phrase")
            return x, x+size
        offset += seg["end"] - seg["start"]
    ensure(False, "outside_phrase")


BREAK = re.compile(ar.CUT.pattern + r'|[“”‘’「」『』"（()）【】]|[.](?!\d)')


def nearby(book, basis, word):
    """Locate separate printed cues within the same punctuation boundaries. No polarity inferred."""
    text = "".join(book.verify(basis))
    a,b = interval(book,basis,word)
    lo,hi = 0,len(text)
    for m in BREAK.finditer(text):
        if m.end() <= a:
            lo = m.end()
        elif m.start() >= b:
            hi = m.start()
            break
        else:
            return {}
    return {look.cues.ROLES[k]:look.narrow(book,basis,x,y)
            for k,x,y in look.cues.signals(text[lo:hi],lo) if y<=a or b<=x}


def bound_cues(book, basis, word, title):
    if not title or look.body_start(book,basis,title):
        return {}
    return nearby(book,basis,word)


@dataclass
class Reading:
    parent: dict
    records: list
    holds: set

    def edges(self):
        return [v for v in self.records if v["kind"] == "relation"]

    def roles(self, book, word):
        x,y = interval(book, self.parent, word)
        matched = []
        nodes = {v["id"]:v for v in self.records}
        for edge in self.edges():
            for side,uid in enumerate(edge["parents"]):
                proof = nodes[uid]["evidence"][0]["ref"]
                a,b = interval(book, self.parent, proof)
                if a <= x < y <= b:
                    peer = nodes[edge["parents"][1-side]]["evidence"][0]["ref"]
                    matched.append((edge, side, proof, peer))
        return matched


def project(book, ref, frames, turns, title):
    """Input is the output of argument_ranges.resolve on a verified, live table."""
    text = "".join(book.verify(ref))
    result = Reading(ref, [], set())
    if not title:
        result.holds.add("unmapped")
    elif look.body_start(book, ref, title):
        result.holds.add("heading")
    if UNCERTAIN.search(text):
        result.holds.add("modal")
    if result.holds:
        return result

    def connect(predicate, a, b, cues, source, flags):
        labels = LABELS[predicate]
        endpoints = []
        for i,part in enumerate((a,b)):
            data = dict(kind="wording_role", protocol=VERSION, edition=ref["edition"],
                        source=source, side=labels[i], statement=labels[i], voice="未明",
                        review_flags=sorted(set(flags)|{"meaning"}),
                        evidence=[dict(role="source",ref=part), dict(role="context",ref=ref),
                                  *(dict(role="cue",ref=c) for c in cues)])
            endpoints.append(dict(data, id=digest(data), state="machine_candidate",
                                  speaker_verified=False, approval="unreviewed",
                                  publication_eligible=False, retrieval_eligible=False))
        edge = relation(endpoints[0]["id"], predicate, endpoints[1]["id"],
                        list(dict.fromkeys(p["id"] for p in (a,b,ref,*cues))), labels[2],
                        provenance=dict(protocol=VERSION, source=source, title=title["id"]))
        result.records.extend([*endpoints, dict(edge, voice="未明", approval="unreviewed",
                              review_flags=["meaning"], speaker_verified=False,
                              publication_eligible=False, retrieval_eligible=False)])

    # An explicit report is distinct from a denied speech act or a reply.
    if turns:
        turn, parts = turns[0]
        problems = set(turn["issues"]) - {"structure_review"}
        if (len(turns) != 1 or problems or turn["mode"] == "reply"
                or turn["kind"] not in {"role","lexicon"} or "denial" in parts
                or set(turn["guards"]) & RISK):
            result.holds.add("voice")
            return result
        a,b = turn["spans"]["words"]
        start = turn["spans"]["actor"][0]
        if (text[:start].strip() or text[b:].strip(" \t\n\r。，,；;！!.")
                or re.search(r"(?:可能|据传|據傳|似乎|不会|不會|未曾|可以|应该|應該|不曾)", text[:a])
                or any(v in text[a:b] for v in ("；",";","然而","但是","不过","而我","而他","而她"))):
            result.holds.add("voice_boundary")
            return result
        connect("reports", parts["actor"], parts["words"], [parts["verb"]],
                ar.speech.record_id(book, ref, turn), turn["guards"])

    binary = [(node, parts) for node,parts in frames if node["family"] in {"condition","distinction"}]
    if not binary:
        if frames:
            result.holds.add("one_sided")
        return result
    node, parts = binary[0]
    if len(frames) != 1 or set(node["flags"]) - {"structure_review"}:
        result.holds.add("scope")
        return result
    mark, link = ("".join(book.verify(parts[k])) for k in ("mark","link"))
    begin,_ = interval(book, ref, parts["mark"])
    a,b = interval(book, ref, parts["right"])
    if turns:
        x,y = turn["spans"]["words"]
        if not (x <= begin < b <= y):
            result.holds.add("split_voice")
            return result
    else:
        x,y = 0,len(text)
    if (any(c in text[x:begin] for c in "，,：:；;。！") or text[b:y].strip(" \n\t\r。！!.”’」』\"")
            or (not turns and any(c in text for c in "“”‘’「」『』\""))
            or re.search(r"(?:not\s+(?:only|just|merely)|并不只是|並不只是|不是只有|不是仅仅|不只是)",text,re.I)
            or re.search(r"[“”「」『』\"]",text[begin:b].rstrip("”’」』\""))
            or re.search(r"(?:不|未|非|无|無|没有|沒有|不能|并非|並非|\bnever)\s*$", text[x:begin], re.I)):
        result.holds.add("boundary")
        return result
    # Remove a closing quotation from the narrow endpoint, keep it in the full source.
    b = a + len(text[a:b].rstrip(" \n\t\r”’」』\""))
    if node["family"] == "condition":
        if (mark == "除非" or link not in {"才能","才会","才會"}
                or text[x:begin].strip(" \t\r\n“「『\"") or
                re.match(r"[的和与與、是]", text[interval(book,ref,parts["link"])[1]:b])):
            result.holds.add("condition")
            return result
        predicate = "qualifies"
    else:
        predicate = "distinguishes"
    if not any(c.isalnum() for c in text[a:b]) or not any(
            c.isalnum() for c in "".join(book.verify(parts["left"]))):
        result.holds.add("empty")
        return result
    connect(predicate, parts["left"], look.narrow(book, ref, a, b), [parts["mark"],parts["link"]],
            node["id"], node["flags"])
    return result


class Positions:
    """Reopen only the supplied authorized volume and only the selected sentences."""
    def __init__(self, book, atlas, voices, forms, table):
        ar.verify(book, atlas, voices, forms, table)
        self.book, self.atlas, self.voices, self.forms = book, atlas, voices, forms
        self.rows = {row[4]:row for row in table["rows"]}
        ensure(len(self.rows) == len(table["rows"]), "duplicate_position")

    def read(self, ref):
        self.book.verify(ref)
        row = self.rows.get(ref["id"])
        if row is None:
            return Reading(ref, [], {"unmarked"})
        parent, frames, turns = ar.resolve(self.book, self.atlas, self.voices, self.forms, row)
        ensure(parent == ref, "changed_parent")
        return project(self.book, parent, frames, turns, self.atlas["runs"][row[0]].get("title"))

    def notebook(self, readings, *, withdrawn=()):
        rows = {v["id"]:v for r in readings for v in r.records}
        gone = set(withdrawn)
        for v in rows.values():
            if v["kind"] == "relation" and v["provenance"]["title"] in gone:
                gone.update(v["parents"])
            if v["kind"] == "wording_role":
                if v["source"] in gone or self.book.source["rev"] in gone or any(
                        s["page_id"] in gone for e in v["evidence"] for s in e["ref"]["segments"]):
                    gone.add(v["id"])
        return Notebook(rows.values(), {self.book.source["edition"]:self.book}, withdrawn=gone)
