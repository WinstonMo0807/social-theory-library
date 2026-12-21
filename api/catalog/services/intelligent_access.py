"""Per-source backoff shared by public lookup, scholarship and discovery."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil

import httpx
from django.core.cache import cache


def pause_key(provider):
    return "stli:research:pause:" + provider


def cooldown(provider, exc):
    answer = exc.response if isinstance(exc, httpx.HTTPStatusError) else None
    busy = getattr(exc, "code", "") == "rate_limited"
    if not busy and (answer is None or answer.status_code not in (429, 503)):
        return 0
    key = pause_key(provider)
    raw = answer.headers.get("Retry-After", "").strip() if answer is not None else ""
    try:
        if raw.isdecimal() and len(raw) < 10:
            seconds = int(raw)
        else:
            seconds = ceil((parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        retry = key + ":backoff"
        cache.add(retry, 0, 86400)
        seconds = min(3600, (180 if busy or answer.status_code == 429 else 45) * 2 ** min(6, cache.incr(retry)-1))
    # Never replace a longer server-requested wait with a shorter local fallback.
    now = int(datetime.now(timezone.utc).timestamp())
    seconds = max(1, seconds, int(cache.get(key) or 0)-now)
    cache.set(key, now + seconds, seconds)
    return seconds


def pause_note(provider):
    until = cache.get(pause_key(provider)) or 0
    minutes = ceil((int(until)-datetime.now(timezone.utc).timestamp())/60)
    return f"此库限流或暂不可用，约 {minutes} 分钟后可再查。" if minutes > 0 else "此库已限流，请稍后再查。"


def permitted(actor, *, fulltext=False, bibliography=False, publisher=False):
    # Reopening confirmed articles shares the site ceiling and has a separate, smaller per-editor limit.
    personal=("text:"+str(actor.pk),6) if fulltext else (str(actor.pk),12)
    if bibliography:
        personal=("bibliography:"+str(actor.pk),5)
    if publisher:
        personal=("publisher:"+str(actor.pk),12)
    for scope, limit in (("site", 50), personal):
        name = "stli:public:limit:" + scope
        cache.add(name, 0, 60)
        if cache.incr(name) > limit:
            return False
    return True
