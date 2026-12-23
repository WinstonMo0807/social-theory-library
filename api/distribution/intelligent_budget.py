"""One machine, one UTC ledger for the two Intelligent contracts. No pay-as-you-go fallback."""
import math
import secrets
from datetime import datetime, timezone

from distribution import edge_budget as ledger
from distribution.edge_budget import BudgetUnavailable

# 1 unit = 0.0001 Neurons. GLM 4.7 Flash, including the bounded system template.
UNIT = 10_000
LIMIT = 8000 * UNIT
MAX_COST = 4096 * 55 + 256 * 364
CEILINGS = {"batch": 6000, "curation": 7000, "quality": 7000, "catalog": 8000}


# Shared Workers AI allocation. Before each call reserve the full input/output bound.
# Never add this to LIMIT: automation and interactive work draw from the same row.
DIALOG_LIMIT = 10_000 * UNIT
ANSWER_INPUT = 6144
ANSWER_OUTPUT = 1280
ANSWER_COST = ANSWER_INPUT * 55 + ANSWER_OUTPUT * 364
STUDY_INPUT, STUDY_OUTPUT = 20480, 2048
STUDY_COST = STUDY_INPUT * 55 + STUDY_OUTPUT * 364
INTERACTIVE = ("dialog", "answer", "study", "answer_trial", "study_trial")
CEILINGS.update(dict.fromkeys(INTERACTIVE,DIALOG_LIMIT // UNIT))


def _maximum(lane):
    if lane in ("study","study_trial"):
        return STUDY_COST
    return ANSWER_COST if lane in ("answer","answer_trial") else MAX_COST


def _read(actor, lane=None):
    state = ledger.load("budget.json")
    day = ledger.today()
    if state.get("schema") != 1 or type(state.get("day")) is not int or state["day"] > day:
        raise BudgetUnavailable("额度记录或时间异常。")
    state["day"] = day
    usage = state.get("usage")
    if not isinstance(usage, dict) or not isinstance(usage.get(str(day), {}), dict):
        raise BudgetUnavailable("额度账本无法核对。")
    row = usage.setdefault(str(day), {})
    who, used, left = measure(row, actor, lane)
    return state, row, who, used, left


def measure(row, actor, lane=None):
    """Same calculation for one atomic reservation and a read-only historic snapshot."""
    who = "admin:" + str(actor)
    calls = row.get("ai", 0)
    if type(calls) is not int or calls < 0:
        raise BudgetUnavailable("请求计数异常。")
    charged = row.get("ai_units", calls * MAX_COST)
    accounted = row.get("ai_counted", 0 if "ai_units" in row else calls)
    if (not actor or any(type(n) is not int or n < 0 for n in
                        (calls, charged, accounted, row.get(who, 0))) or accounted > calls
            or (accounted and not charged) or not isinstance(row.get("ai_pending", {}), dict)):
        raise BudgetUnavailable("模型额度记录不完整。")
    # A v1 process may still be serving requests during a rolling release.
    used = charged + (calls - accounted) * MAX_COST
    shared = row.get("dialog", 0)
    mine = row.get("dialog:"+who, 0)
    if (type(shared) is not int or type(mine) is not int or not 0 <= mine <= shared <= accounted
            or not mine <= row.get(who, 0) <= calls or row.get(who, 0)-mine > calls-shared
            or (accounted and "ai_units" not in row and shared)
            or any(not isinstance(v, str) or v not in CEILINGS for v in row.get("ai_pending", {}).values())
            or sum(_maximum(v) for v in row.get("ai_pending", {}).values()) > used):
        raise BudgetUnavailable("无法核对问答消耗。")
    if lane in INTERACTIVE:
        left = (DIALOG_LIMIT - used) // _maximum(lane)
    else:
        left = min(ledger.PER_ADMIN - (row.get(who, 0)-mine), ledger.DAILY_AI - (calls-shared),
                   (LIMIT - used) // _maximum(lane))
    return who, used, max(0, left)


def status(actor, lane=None):
    try:
        with ledger.lock("budget"):
            _, row, who, used, left = _read(actor, lane)
            resetting = datetime.now(timezone.utc).strftime("%H%M") >= "2358"
            available = not row.get("ai_stop") and not resetting
            return {"used": (used + UNIT - 1) // UNIT, "limit": (DIALOG_LIMIT if lane in INTERACTIVE else LIMIT) // UNIT,
                    "free_limit": DIALOG_LIMIT // UNIT, "used_neurons": ((used + 99) // 100) / 100,
                    "my_requests": row.get("dialog:"+who, 0), "resetting": resetting,
                    "answer_available": available and used + ANSWER_COST <= DIALOG_LIMIT,
                    "study_available": available and used + STUDY_COST <= DIALOG_LIMIT,
                    "calls": left if available else 0, "blocked": bool(row.get("ai_stop")),
                    "tier": "stop" if not available or not left else
                            "interactive" if lane in INTERACTIVE else "catalog" if used >= 7000*UNIT else "interactive" if used >= 6000*UNIT else "all"}
    except (BudgetUnavailable, OSError, ValueError, KeyError, AttributeError, TypeError):
        return {"calls": 0, "blocked": True, "tier": "offline"}


def reserve_model(actor, lane):
    with ledger.lock("budget"):
        state, row, who, used, left = _read(actor, lane)
        # Avoid billing an in-flight call against the next UTC day's allocation.
        if datetime.now(timezone.utc).strftime("%H%M") >= "2358":
            raise BudgetUnavailable("正在切换免费额度日，请在北京时间 08:00 后继续。")
        if not left or row.get("ai_stop") or used + _maximum(lane) > CEILINGS[lane] * UNIT:
            raise BudgetUnavailable("今日模型额度已保留或用完，仍可使用馆内材料和免费检索。")
        ticket = secrets.token_hex(16)
        row["ai"] = row["ai_counted"] = row.get("ai", 0) + 1
        row[who] = row.get(who, 0) + 1
        if lane in INTERACTIVE:
            row["dialog"] = row.get("dialog",0) + 1
            row["dialog:"+who] = row.get("dialog:"+who,0) + 1
        row["ai_units"] = used + _maximum(lane)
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
        lane = row["ai_pending"].pop(ticket)
        ceiling = _maximum(lane)
        measured = False
        max_input, max_output = (ANSWER_INPUT, ANSWER_OUTPUT) if lane in ("answer","answer_trial") else (4096, 256)
        if lane in ("study", "study_trial"):
            max_input,max_output = STUDY_INPUT,STUDY_OUTPUT
        if isinstance(usage, dict):
            prompt, output = usage.get("prompt_tokens"), usage.get("completion_tokens")
            if (type(prompt) is int and type(output) is int and prompt > 0 and output > 0
                    and usage.get("total_tokens", prompt + output) == prompt + output):
                actual = prompt * 55 + output * 364
                measured = True
                reported = usage.get("neurons")
                if reported is not None:
                    if type(reported) not in (int, float) or not 0 < reported < 1e10:
                        actual = ceiling
                        measured = False
                    else:
                        # Some responses include metered usage. Never refund below that value.
                        actual = max(actual, math.ceil(reported * UNIT))
                if prompt > max_input or output > max_output or actual > ceiling:
                    stop = True
                    actual = max(actual, ceiling)
                row["ai_units"] = used - ceiling + actual
                row["ai_counted"] = row["ai"]
        if stop:
            row["ai_stop"] = True
        ledger.save("budget.json", state)
        charged = row.get("ai_units", used) - used + ceiling
    # Notify only after the authoritative lock has been released. No journal retries here.
    from django.conf import settings
    if getattr(settings, "STL_ARCHIVE_ENABLED", False):
        from catalog.services.intelligent_capture import settled
        settled(receipt, charged, measured)
