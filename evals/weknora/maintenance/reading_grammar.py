"""Optional oMLX output grammar. Never route a request or replace evidence verification."""
from functools import lru_cache
import json


@lru_cache(maxsize=16)
def _grammar(schema):
    import xgrammar as xgr
    return str(xgr.Grammar.from_json_schema(schema, any_whitespace=False, separators=(",", ":")))


def constrained_output(schema):
    """Pass only the original second-pass schema, never an example or a prior answer."""
    return {"structured_outputs": {"grammar": _grammar(json.dumps(schema, ensure_ascii=False))}}


def verify(schema, reply):
    """Offline acceptance check only. Real calls still require the ordinary binder."""
    from xgrammar.testing import _is_grammar_accept_string as accepts
    grammar = constrained_output(schema)["structured_outputs"]["grammar"]
    text = json.dumps(reply, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if not accepts(grammar, text) or json.loads(text) != reply:
        raise ValueError("incompatible_response")
    if accepts(grammar, text[:-1]) or accepts(grammar, "{ " + text[1:]):
        raise ValueError("unenforced_grammar")
    return len(text)
