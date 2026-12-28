"""Keep the submitted name, canonical local ID and textual spelling separate."""
from copy import deepcopy

from ..academic_reading import digest, ensure
from . import source_reading as sr


VERSION = "speaker-choice-1"
ARMS = ("identifier", "literal")


def render(packet, shape, arm):
    """Only the representation of the speaker choices changes between the two arms."""
    ensure(arm in ARMS, "invalid_representation")
    names = packet["people"]
    ensure(list(names) == [f"p{i}" for i in range(len(names))] and
           len(set(names.values())) == len(names) and
           all(isinstance(n,str) and n.strip() and n!="0" for n in names.values()) and
           shape["properties"]["speaker"]["enum"] == ["0", *names], "bad_name_table")
    body, schema = deepcopy(packet), deepcopy(shape)
    instruction = sr.INSTRUCTION
    if arm == "literal":
        instruction = instruction.replace("人名编号", "姓名原文")
        ensure(instruction != sr.INSTRUCTION, "prompt_drift")
        body["people"] = list(names.values())
        schema["properties"]["speaker"]["enum"] = ["0", *names.values()]
    options = {k:v["enum"] for k,v in schema["properties"].items() if "enum" in v}
    return instruction, dict({"可选值": options}, **body), schema


def decode(packet, shape, arm, answer):
    """Reject invented spellings and never infer a name by searching the paraphrase."""
    _,_,schema = render(packet, shape, arm)
    sr.validate(answer, schema)
    value = answer["speaker"]
    if arm == "literal" and value != "0":
        value = {name:code for code,name in packet["people"].items()}[value]
    canonical = dict(answer, speaker=value)
    sr.validate(canonical, shape)
    return canonical


def call_key(packet, shape, arm, model, source):
    prompt, body, schema = render(packet, shape, arm)
    # The semantic digest sorts mapping keys. Preserve the on-wire order as well.
    import json
    payload = json.dumps(body,ensure_ascii=False)
    return digest([VERSION, arm, model, source, prompt, payload, schema])


def field_counts(results):
    """Paired comparisons. Do not turn unannotated fields into synthetic ground truth."""
    from collections import Counter
    ensure(results and len({x["id"] for x in results})==len(results),"duplicate_control")
    totals = Counter()
    failed = Counter()
    for item in results:
        expected, observed = item["expected"], item["observed"]
        ensure("speaker" in expected and set(expected)<=set(observed), "missing_control")
        wrong = [k for k in expected if expected[k]!=observed[k]]
        failed.update(wrong)
        totals.update(count=1, exact=int(not wrong))
        if expected["speaker"]:
            totals.update(named=1, correct=int(expected["speaker"]==observed["speaker"]),
                          missing=int(not observed["speaker"]),
                          substituted=int(bool(observed["speaker"]) and "speaker" in wrong))
        else:
            totals.update(negative=1, assigned=int(bool(observed["speaker"])))
    return dict(totals, errors=dict(failed))
