"""Read-only Codex account queries. Keep credentials and raw responses in memory."""
import hashlib
import math
import re
from datetime import date, datetime

import http.client
import json
import os
import select
import subprocess
import time
from contextlib import contextmanager


@contextmanager
def server():
    # A separate stdio client avoids attaching to, or restarting, codex-rc.
    with subprocess.Popen(["codex", "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as p:
        buf = b""
        serial = 0

        def rpc(method, params=None, notify=False):
            nonlocal buf, serial
            serial += 1
            msg = dict(method=method, params=params or {})
            if not notify:
                msg["id"] = serial
            p.stdin.write((json.dumps(msg)+"\n").encode())
            end = time.monotonic() + 16
            while not notify:
                while b"\n" not in buf:
                    left = end - time.monotonic()
                    if left <= 0 or not select.select([p.stdout], [], [], left)[0]:
                        raise TimeoutError
                    chunk = os.read(p.stdout.fileno(), 65536)
                    if not chunk or len(buf) > 4_000_000:
                        raise EOFError
                    buf += chunk
                line, buf = buf.split(b"\n", 1)
                obj = json.loads(line)
                if obj.get("id") == serial and "method" not in obj:
                    if not isinstance(obj.get("result"), dict):
                        raise ValueError("Report unavailable")
                    return obj["result"]

        try:
            rpc("initialize", {"clientInfo": {"name": "codex_usage_local", "version": "2.0"}})
            rpc("initialized", notify=True)
            yield rpc
        finally:
            p.stdin.close()
            try:
                p.wait(1)
            except subprocess.TimeoutExpired:
                p.kill()


def plan_history(rpc, account_id):
    # Codex's Plan tab uses this read-only route. No redirects or third-party hosts.
    auth = rpc("getAuthStatus", {"includeToken": True, "refreshToken": False})
    if auth.get("authMethod") != "chatgpt" or not auth.get("authToken") or not account_id:
        raise ValueError("Plan history requires a signed-in ChatGPT account")
    conn = http.client.HTTPSConnection("chatgpt.com", timeout=15)
    try:
        conn.request("GET", "/backend-api/wham/usage/plan_limit_history?days=7", headers={
            "Authorization": "Bearer " + auth["authToken"],
            "ChatGPT-Account-Id": account_id,
            "Accept": "application/json",
            "User-Agent": "codex-usage-local/2.0",
        })
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Plan history HTTP {response.status}")
        data = response.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("Plan history too large")
        return json.loads(data)
    finally:
        conn.close()


# Only the public usage metrics below can leave this module.
FAILURES = (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError,
            EOFError, http.client.HTTPException, subprocess.SubprocessError)
DIMENSIONS = {"model": "Model", "surface": "App", "turn_trigger": "Started by",
              "thread_source": "Feature"}


def instant(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Missing time zone")
    return dt.timestamp()


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/ +()-]{0,99}", value):
        raise ValueError("Invalid metric label")
    return value


def percent(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Invalid quota amount")
    return round(value / 100, 10)


def clean_plan(raw):
    asof = instant(raw["data_as_of"])
    periods = []
    keys = set()
    for p in raw["periods"]:
        minutes = p["window_minutes"]
        if minutes not in (300, 10080):
            continue
        start, end = instant(p["starts_at"]), instant(p["ends_at"])
        if start >= end or start > asof or (minutes, start) in keys:
            raise ValueError("Invalid or duplicate quota window")
        keys.add((minutes, start))
        groups = {}
        for group in p.get("breakdowns") or []:
            dim = group["dimension"]
            if dim not in DIMENSIONS:
                continue
            rows = groups.setdefault(dim, {})
            for r in group["rows"]:
                key = label(r["key"])
                rows[key] = rows.get(key, 0) + percent(r["basis_points"])
        used = p.get("used_basis_points")
        periods.append(dict(minutes=minutes, start=start, end=end, asof=asof,
                            plan=label(p["plan_type"]), complete=p.get("accounting_complete") is True,
                            used=None if used is None else percent(used), groups=groups))
    if not periods:
        raise ValueError("No quota periods")
    return dict(asof=asof, approximate=raw.get("approximate") is not False,
                coverage=raw.get("coverage_complete") is True, periods=periods)


def clean_usage(raw):
    def count(value):
        if type(value) is not int or value < 0:
            raise ValueError("Invalid token count")
        return value
    summary = raw.get("summary") or {}
    totals = {k: count(summary[k]) for k in ("lifetimeTokens", "peakDailyTokens",
              "longestRunningTurnSec", "currentStreakDays", "longestStreakDays")
              if summary.get(k) is not None}
    days = {date.fromisoformat(r["startDate"]).isoformat(): count(r["tokens"])
            for r in raw.get("dailyUsageBuckets") or []}
    if not days and not totals:
        raise ValueError("No account activity")
    return dict(summary=totals, days=days)


def live():
    with server() as rpc:
        result = rpc("account/rateLimits/read")
        meter = (result.get("rateLimitsByLimitId") or {}).get("codex") or result["rateLimits"]
        measured = time.time()
        account_id = result.get("accountId")
        if not isinstance(account_id, str) or not account_id:
            return meter
        # Keep separate caches if the signed-in workspace changes.
        scope = hashlib.sha256(("usage-v1:" + account_id).encode()).hexdigest()[:20]
        extra = dict(scope=scope, measured=measured)
        resets = (result.get("rateLimitResetCredits") or {}).get("availableCount")
        if type(resets) is int and resets >= 0:
            extra["resets"] = resets
        try:
            extra["usage"] = clean_usage(rpc("account/usage/read"))
        except FAILURES:
            pass
        try:
            extra["plan"] = clean_plan(plan_history(rpc, account_id))
        except FAILURES:
            pass
        return dict(meter, _analytics=extra)


def merge(saved, fresh):
    """Keep older windows, replacing revisions by period start, never summing snapshots."""
    data = dict(saved)
    if fresh.get("scope") and fresh["scope"] != saved.get("scope"):
        data = {"scope": fresh["scope"]}
    if fresh.get("usage"):
        usage = fresh["usage"]
        days = dict(data.get("usage", {}).get("days", {}))
        days.update(usage["days"])
        data["usage"] = dict(usage, days=days, checked=fresh["measured"])
    plan = fresh.get("plan")
    old = data.get("plan", {})
    if plan and plan["asof"] >= old.get("asof", 0):
        periods = {(p["minutes"], p["start"]): p for p in old.get("periods", [])}
        for p in plan["periods"]:
            periods[p["minutes"], p["start"]] = p
        data["plan"] = dict(plan, periods=sorted(periods.values(), key=lambda p:p["start"], reverse=True))
    return data
