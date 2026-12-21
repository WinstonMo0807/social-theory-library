"""Opt-in synthetic paired evaluation. No access to manuscripts or catalogue objects."""

import json
import re
import os
import subprocess
import time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from catalog import intelligent
from common.capabilities import Capability, has_capability, capability_snapshot
from distribution import intelligent_budget as budget
from distribution.edge_budget import BudgetUnavailable


def allowed(user):
    return (
        user.is_active
        and user.username == "stl-test-admin"
        and capability_snapshot(user).access_level in ("admin", "superadmin")
        and has_capability(user, Capability.RUN_ENRICHMENT)
    )


ROOT = Path(__file__).resolve().parents[4] / "deploy" / "cloudflare" / "pi-trial"


def local_turn(payload, user, account, token):
    """Run the official Pi adapter locally. Only the fixed seven questions may cross the bridge."""
    cases = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
    item = next((r for r in cases if r[1] == payload.get("question")), None)
    if not item or not allowed(user) or not token or not re.fullmatch("[a-f0-9]{32}", account):
        raise CommandError("缺少本次试验身份或账号。")
    receipt = budget.reserve_model(user.pk, "dialog")
    try:
        child = subprocess.run(
            ["node", str(ROOT / "live-round.mjs")], cwd=ROOT, timeout=32, check=True,
            input=intelligent.pack({"account": account, "token": token, "payload": payload}),
            capture_output=True, env={"PATH": os.environ["PATH"]},
        )
        reply = json.loads(child.stdout)
        if reply.get("status") != 200:
            if reply.get("status") == 429:
                budget.settle(receipt, user.pk, stop=True)
                raise BudgetUnavailable("Cloudflare 已限流。")
            raise CommandError(f"本地试验未完成，状态 {reply.get('status')} {reply.get('stage')} {reply.get('reason')}。")
        return receipt, reply["result"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise CommandError("本地适配器未正常返回，本轮保留预扣。") from exc


def run_case(editor, route, case, *, local=None):
    section, question, slots, target, expected = case
    if route not in ("A", "B") or not allowed(editor):
        raise CommandError("本次只允许固定测试管理员和预置的合成材料。")
    payload = {"route": route, "task": "native_trial", "question": question}
    usage = []
    elapsed = []
    for number in range(2):
        user = get_user_model().objects.get(pk=editor.pk)
        if user.token_version != editor.token_version or not allowed(user):
            raise CommandError("身份已变化。")
        if budget.status(user.pk,"dialog")["calls"] < 2 - number:
            raise BudgetUnavailable("本轮剩余额度不足。")
        started = time.monotonic()
        if local:
            ticket, reply = local_turn(payload, user, *local)
        else:
            ticket, reply = intelligent.signed_turn(intelligent.pack(payload), user.pk, "dialog")
        elapsed.append(round((time.monotonic() - started) * 1000))
        measured = reply.get("usage")
        budget.settle(ticket, user.pk, measured)
        measured = measured or reply.get("reported")
        usage.append(
            {k: measured.get(k) for k in ("prompt_tokens", "completion_tokens")}
            if isinstance(measured, dict)
            else None
        )
        if number == 0:
            c = reply.get("call")
            args = c.get("arguments") if isinstance(c, dict) else None
            if (
                not isinstance(args, dict)
                or set(args) != {"slot"}
                or type(args["slot"]) is not int
                or args["slot"] not in (0, 1)
                or set(c) != {"type", "id", "name", "arguments"}
                or c["name"] != "get_page_context"
                or c["type"] != "toolCall"
                or not isinstance(c["id"], str)
                or not re.fullmatch(r"[-\w]{1,64}", c["id"], re.ASCII)
            ):
                raise CommandError("模型没有返回允许的单项只读调用。")
            # Synthetic evaluation includes an explicit scope, independent of the expected verdict.
            # A wrong field is a failed selection. Never release it for a second turn.
            if args["slot"] != target:
                return {"section": section, "route": route, "usage": usage, "elapsed_ms": elapsed,
                        "field_match": False, "decision_match": False, "decision": None}
            payload.update(call=c, detail=slots[args["slot"]])
        elif "call" in reply or reply.get("decision") not in ("复核", "保留", "缺证"):
            raise CommandError("工具已返回，拒绝继续调用或执行其他操作。")
    return {
        "section": section,
        "route": route,
        "usage": usage,
        "elapsed_ms": elapsed,
        "decision": reply["decision"],
        "field_match": payload["call"]["arguments"]["slot"] == target,
        "decision_match": reply["decision"] == expected,
    }


class Command(BaseCommand):
    help = "Compare native tools on seven fixed synthetic cases. Offline inventory by default."

    def add_arguments(self, parser):
        parser.add_argument(
            "--section", choices=["work", "topic", "scholar", "issue", "publication", "reading_path", "node"]
        )
        parser.add_argument("--paired-live", action="store_true")
        parser.add_argument("--local-adapter", action="store_true", help="Use a temporary scoped Workers AI credential and the local SDK, without deployment.")

    def handle(self, *args, **options):
        source = ROOT / "cases.json"
        cases = json.loads(source.read_text(encoding="utf-8"))
        if not options["paired_live"]:
            self.stdout.write(json.dumps({"sections": [c[0] for c in cases], "calls": 0}))
            return
        if not options["section"]:
            raise CommandError("每次只对照一个场景。需要已启用的独立试验入口。")
        editor = get_user_model().objects.get(username="stl-test-admin")
        if budget.status(editor.pk, "dialog")["calls"] < 4:
            raise CommandError("剩余用量不足以预扣两组各两轮的对照。")
        local = None
        if options["local_adapter"]:
            from django.conf import settings

            local = (settings.R2_ACCOUNT_ID, os.environ.get("STL_TRIAL_OAUTH", ""))
        case = next(c for c in cases if c[0] == options["section"])
        for route in ("A", "B"):
            result = run_case(editor, route, case, local=local)
            self.stdout.write(json.dumps(result, ensure_ascii=False))
