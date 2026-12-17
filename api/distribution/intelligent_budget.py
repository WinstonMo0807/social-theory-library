"""One machine, one UTC ledger for the two Intelligent contracts. No pay-as-you-go fallback."""
import math
import secrets
from datetime import datetime, timezone

from . import edge_budget as ledger
from .edge_budget import BudgetUnavailable

# 1 unit = 0.0001 Neurons. GLM 4.7 Flash, including the bounded system template.
UNIT = 10_000
LIMIT = 8000 * UNIT
MAX_COST = 4096 * 55 + 256 * 364
CEILINGS = {"batch": 6000, "curation": 7000, "quality": 7000, "catalog": 8000}


def _read(actor):
    state = ledger.load("budget.json")
    day = ledger.today()
    if state.get("schema") != 1 or type(state.get("day")) is not int or state["day"] > day:
        raise BudgetUnavailable("额度记录或时间异常。")
    state["day"] = day
    row = state["usage"].setdefault(str(day), {})
    who = "admin:" + str(actor)
    calls = row.get("ai", 0)
    charged = row.get("ai_units", calls * MAX_COST)
    accounted = row.get("ai_counted", 0 if "ai_units" in row else calls)
    if (not actor or any(type(n) is not int or n < 0 for n in
                        (calls, charged, accounted, row.get(who, 0))) or accounted > calls
            or (accounted and not charged) or not isinstance(row.get("ai_pending", {}), dict)):
        raise BudgetUnavailable("模型额度记录不完整。")
    # A v1 process may still be serving requests during a rolling release.
    used = charged + (calls - accounted) * MAX_COST
    left = min(ledger.PER_ADMIN - row.get(who, 0), ledger.DAILY_AI - calls,
               (LIMIT - used) // MAX_COST)
    return state, row, who, used, max(0, left)


def status(actor):
    try:
        with ledger.lock("budget"):
            _, row, _, used, left = _read(actor)
            return {"used": (used + UNIT - 1) // UNIT, "limit": LIMIT // UNIT,
                    "calls": 0 if row.get("ai_stop") else left, "blocked": bool(row.get("ai_stop")),
                    "tier": "stop" if row.get("ai_stop") or not left else
                            "catalog" if used >= 7000*UNIT else "interactive" if used >= 6000*UNIT else "all"}
    except (BudgetUnavailable, OSError, ValueError, KeyError, AttributeError, TypeError):
        return {"calls": 0, "blocked": True, "tier": "offline"}


def reserve_model(actor, lane):
    with ledger.lock("budget"):
        state, row, who, used, left = _read(actor)
        # Avoid billing an in-flight call against the next UTC day's allocation.
        if datetime.now(timezone.utc).strftime("%H%M") == "2359":
            raise BudgetUnavailable("正在切换免费额度日，请在北京时间 08:00 后继续。")
        if not left or row.get("ai_stop") or used + MAX_COST > CEILINGS[lane] * UNIT:
            raise BudgetUnavailable("今日模型额度已保留或用完，仍可使用馆内材料和免费检索。")
        ticket = secrets.token_hex(16)
        row["ai"] = row["ai_counted"] = row.get("ai", 0) + 1
        row[who] = row.get(who, 0) + 1
        row["ai_units"] = used + MAX_COST
        row.setdefault("ai_pending", {})[ticket] = lane
        ledger.save("budget.json", state)
        return state["day"], ticket


def settle(receipt, actor, usage=None, *, stop=False):
    """Missing usage, invalid response, crash or timeout retains the full reservation."""
    day, ticket = receipt
    with ledger.lock("budget"):
        state, row, _, used, _ = _read(actor)
        if state["day"] != day or ticket not in row.get("ai_pending", {}):
            return
        del row["ai_pending"][ticket]
        if isinstance(usage, dict):
            prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
            if (type(prompt) is int and type(output) is int and prompt > 0 and output > 0
                    and usage.get("total_tokens", prompt + output) == prompt + output):
                actual = prompt * 55 + output * 364
                reported = usage.get("neurons")
                if reported is not None:
                    if type(reported) not in (int, float) or not 0 < reported < 1e10:
                        actual = MAX_COST
                    else:
                        # Some responses include metered usage. Never refund below that value.
                        actual = max(actual, math.ceil(reported * UNIT))
                if prompt > 4096 or output > 256 or actual > MAX_COST:
                    stop = True
                    actual = max(actual, MAX_COST)
                row["ai_units"] = used - MAX_COST + actual
                row["ai_counted"] = row["ai"]
        if stop:
            row["ai_stop"] = True
        ledger.save("budget.json", state)
