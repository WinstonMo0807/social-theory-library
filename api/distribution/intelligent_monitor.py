"""Bounded, passive native reads. No reservations, lock creation, probes or readiness claims."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import fcntl
import json
import os
import re
import stat

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Max
from django.db.models.functions import TruncDate
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.ownership import is_library_owner
from catalog import intelligent
from catalog.models import IntelligentStep
from common.capabilities import Capability, has_capability
from distribution import edge_budget as ledger
if __package__:
    from distribution import intelligent_budget as meter
else:  # Signed Mac bundle, isolated from the older desk ORM.
    import ops_meter as meter


def _file(path, max_bytes):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            raise ValueError
        body = f.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError
        return body, info.st_mtime


def _object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def _read():
    root = ledger.root()
    with os.fdopen(os.open(root / "budget.lock", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        body, modified = _file(root / "budget.json", 2_000_000)
        now = datetime.now(timezone.utc)
    return json.loads(body, object_pairs_hook=_object), modified, now


def _usage(row, actor):
    if not isinstance(row, dict) or type(row.get("ai_stop", False)) is not bool:
        raise ValueError
    _, used, _ = meter.measure(row, actor)
    people = {}
    calls, dialog = row.get("ai", 0), row.get("dialog", 0)
    for key, value in row.items():
        if key.startswith(("admin:", "dialog:admin:")):
            if type(value) is not int or not 0 <= value <= calls:
                raise ValueError
            uid = key.split(":")[-1]
            if not uid:
                raise ValueError
            total, chat = row.get("admin:"+uid, 0), row.get("dialog:admin:"+uid, 0)
            people[uid] = (total, chat)
    if (any(not 0 <= chat <= total for total, chat in people.values())
            or sum(c for _, c in people.values()) > dialog
            or sum(t-c for t, c in people.values()) > calls-dialog
            or len(row.get("ai_pending", {})) > calls
            or used > 2**63-1 or calls > 2**31-1
            or ("ai_units" in row and not calls and row["ai_units"])):
        raise ValueError
    return used, {int(k): v for k, v in people.items() if re.fullmatch(r"[1-9][0-9]{0,17}", k)}


def snapshot(state, modified, now, actor, days, threshold):
    day = int(now.timestamp() // 86400)
    usage = state["usage"]
    if (not isinstance(state, dict) or type(state["schema"]) is not int or state["schema"] != 1 or type(state["day"]) is not int
            or not 0 <= state["day"] <= day or not isinstance(usage, dict)
            or any(not k.isdecimal() or int(k) > state["day"] for k in usage)
            or (usage and str(state["day"]) not in usage)):
        raise ValueError
    today = usage.get(str(day), {})
    used, _ = _usage(today, actor)
    limit = meter.DIALOG_LIMIT
    resetting = now.strftime("%H%M") >= "2358"
    stopped = today.get("ai_stop", False)
    lanes, history, warnings = [], [], {}
    if stopped:
        warnings["stop"] = "账本已停止预留，可能收到限流回执"
    elif resetting:
        warnings["reset"] = "已进入 UTC 日切换保护"
    elif used >= limit:
        warnings["empty"] = "共享额度已用尽"
    elif used * 100 >= threshold * limit:
        warnings["near"] = f"共享额度占用达到 {threshold}%"
    for lane, ceiling in meter.CEILINGS.items():
        _, _, count = meter.measure(today, actor, lane)
        cost = meter._maximum(lane)
        left = max(0, min(count, (ceiling * meter.UNIT - used) // cost))
        reason = ("停止预留" if stopped else "日切换保护" if resetting else
                  "额度不足" if used + cost > ceiling * meter.UNIT else "次数限制" if not left else "")
        lanes.append(dict(name=lane, limit=ceiling, cost=cost/meter.UNIT,
                          calls=0 if reason else left, reason=reason))
    blocked = [l["name"] for l in lanes if not l["calls"]]
    if blocked and not (stopped or resetting or used >= limit):
        warnings["lane"] = "暂不能预留 · " + "、".join(blocked)
    activity = defaultdict(Counter)
    for d in range(day, day-32, -1):
        date = datetime.fromtimestamp(d*86400, timezone.utc).date().isoformat()
        item = dict(date=date)
        row = usage.get(str(d))
        if str(d) in usage:
            try:
                amount, people = _usage(row, actor)
                total = row.get("ai", 0)
                item.update(used=amount/meter.UNIT, calls=total, pending=len(row.get("ai_pending", {})),
                            unmatched=total-sum(t for t, _ in people.values()))
                if d > day-days:
                    for uid, (calls, chat) in people.items():
                        if calls:
                            activity[uid].update(calls=calls, chat=chat)
                            activity[uid][date] = 1
            except (ValueError, TypeError, AttributeError, ledger.BudgetUnavailable):
                item.update(invalid=True)
        history.append(item)
    pending = today.get("ai_pending", {})
    if any(d.get("invalid") for d in history):
        warnings["history"] = "部分历史账本无法核对"
    return dict(used=used/meter.UNIT, limit=limit/meter.UNIT, remaining=max(0, limit-used)/meter.UNIT,
                calls=today.get("ai", 0), pending=len(pending), stopped=stopped, resetting=resetting,
                pending_max=sum(meter._maximum(l) for l in pending.values())/meter.UNIT,
                estimated_calls=today.get("ai", 0)-(today.get("ai_counted", 0) if "ai_units" in today else 0),
                lanes=lanes, history=history, modified=modified, reset=(day+1)*86400,
                today_recorded=str(day) in usage, threshold=threshold), activity, warnings


def _continuity(now):
    try:
        data = json.loads(_file(ledger.root() / "continuity-health.json", 8192)[0])
        state, at = data["state"], data["checked_at"]
        if type(at) is int and 0 < at <= now and re.fullmatch("[a-z-]{2,40}", state):
            return dict(state=state, at=at, stale=now-at > 360)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, ledger.BudgetUnavailable):
        pass


def _activity(user, days, start, totals, page, archive):
    owner = is_library_owner(user)
    steps = IntelligentStep.objects.filter(created_at__gte=start)
    if not owner:
        steps = steps.filter(owner=user)
        totals = {user.pk: totals.get(user.pk, Counter())}
    counts = dict(steps.values_list("owner_id").annotate(n=Count("pk")).order_by())
    ids = sorted(set(totals) | set(counts) | set(archive))
    subset = ids[(page-1)*20:page*20]
    names = dict(get_user_model().objects.filter(pk__in=subset).values_list("pk", "display_name"))
    details = defaultdict(list)
    for uid, op, at, n in (steps.filter(owner_id__in=subset).values_list("owner_id", "operation")
                          .annotate(latest=Max("created_at"), n=Count("pk")).order_by("operation")):
        details[uid].append(dict(op=op, n=n, at=at.timestamp()))
    active = defaultdict(set)
    for uid, date in (steps.filter(owner_id__in=subset).annotate(d=TruncDate("created_at", tzinfo=timezone.utc))
                      .values_list("owner_id", "d").distinct()):
        active[uid].add(date.isoformat())
    items = []
    for uid in subset:
        row = totals.get(uid, Counter())
        dates = active[uid] | {k for k in row if "-" in k}
        info = archive.get(uid, {})
        dates.update(info.get("dates", []))
        items.append(dict(id=uid, name=names.get(uid) or f"账号 {uid}", calls=row["calls"], chat=row["chat"],
                          steps=counts.get(uid, 0), operations=details[uid], active=len(dates),
                          last_day=max(dates, default=None), archived=info or None))
    return dict(rows=items, page=page, total=len(ids), days=days, owner=owner)


def query(user, data):
    if not has_capability(user, Capability.VIEW_SYSTEM_STATUS):
        raise PermissionDenied
    if not isinstance(data, dict) or type(data.get("version")) is not int or data.get("version") != 1:
        raise ValidationError
    from catalog import models
    supported = hasattr(models, "IntelligentInteraction")
    if data.get("kind") in ("list", "detail", "export"):
        if not supported or not getattr(settings, "STL_ARCHIVE_ENABLED", False):
            raise ValidationError
        from catalog.services.intelligent_archive import browse
        return browse(user, data)
    days, page = data.get("days", 1), data.get("page", 1)
    if (data.keys() - {"version", "kind", "page", "days", "threshold"} or data.get("kind") != "snapshot"
            or type(days) is not int or days not in (1, 7, 30) or type(page) is not int or not 1 <= page <= 1000):
        raise ValidationError
    threshold = data.get("threshold", 80)
    if type(threshold) is not int or not 50 <= threshold <= 100:
        raise ValidationError
    now = datetime.now(timezone.utc)
    try:
        state, modified, now = _read()
        quota, people, warnings = snapshot(state, modified, now, user.pk, days, threshold)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, ledger.BudgetUnavailable) as exc:
        quota, people = None, {}
        warnings = {"ledger": "账本忙，请稍后再试" if isinstance(exc, BlockingIOError) else "本机账本缺失、损坏或不可读取"}
    start = datetime.fromtimestamp((int(now.timestamp()//86400)+1-days)*86400, timezone.utc)
    info, coverage = {}, None
    if supported and getattr(settings, "STL_ARCHIVE_ENABLED", False):
        from catalog.services.intelligent_archive import aggregate
        info, coverage = aggregate(user, start)
        if coverage["gaps"]:
            warnings["archive"] = "交互档案存在未完成或缺失的记录"
    return dict(version=1, generated=now.timestamp(), quota=quota, warnings=warnings,
                continuity=_continuity(now.timestamp()), configured=intelligent.configured(),
                activity=_activity(user, days, start, people, page, info), archive=coverage,
                source="STL_EDGE_STATE / budget.json · IntelligentStep", local_verified=False)
