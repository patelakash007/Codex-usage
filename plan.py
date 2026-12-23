"""Codex history in local time. Keep the live meter separate."""
from datetime import datetime, timezone
from html import escape
from bisect import bisect_left
from collections import defaultdict
from account import DIMENSIONS
from insights import fold, table

WINDOW = {300: "5 hours", 10080: "Weekly"}


def local(t):
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def pct(x):
    if x is None:
        return "Unknown"
    if 0 < abs(x) < .005:
        return "<0.005%" if x > 0 else "−<0.005%"
    return f"{x:.2f}%"


def status(p):
    if p["used"] is None:
        return "Unknown"
    if not p["complete"]:
        return "Incomplete"
    return "Through report date" if p["end"] > p["asof"] else "Ended"


def ratios(periods):
    """Compare account meters from one report, independently of token prices."""
    shorts = sorted((p for p in periods if p["minutes"] == 300), key=lambda p:p["start"])
    for week in sorted((p for p in periods if p["minutes"] == 10080), key=lambda p:p["start"]):
        if not week["complete"] or not week["used"] or not 0 < week["used"] < 100:
            continue
        cutoff = min(week["asof"], week["end"])
        group = [p for p in shorts if p["end"] > week["start"] and p["start"] < cutoff]
        if not group or any(p["asof"] != week["asof"] or p["plan"] != week["plan"]
                            or not p["complete"] or p["used"] is None or not 0 <= p["used"] < 100
                            or p["start"] < week["start"] or min(p["end"], p["asof"]) > cutoff
                            for p in group):
            continue
        if any(a["end"] > b["start"] for a,b in zip(group,group[1:])):
            continue
        # Missing periods may distort the ratio. Cross-check the model mix.
        by_model = defaultdict(float)
        for p in group:
            for model, value in p["groups"].get("model", {}).items():
                by_model[model] += value
        models = week["groups"].get("model", {})
        total = sum(p["used"] for p in group)
        if total < 10 or not models or set(by_model) != set(models):
            continue
        if (abs(sum(by_model.values())-total) > .05 or abs(sum(models.values())-week["used"]) > .05
                or any(abs(by_model[k]/total - v/week["used"]) > .01 for k,v in models.items())):
            continue
        yield dict(week_start=local(week["start"]), through=local(cutoff), plan=week["plan"],
                   windows=len(group), short_points=round(total, 6), week_points=week["used"],
                   ratio=round(total/week["used"], 6))


def meter_history(data):
    # Preserve the last qualifying comparison when older five-hour periods
    # fall outside the server lookback. Never combine different snapshots.
    rows = {r['week_start']:r for r in data.get('ratios',[])}
    for r in ratios(data.get('plan',{}).get('periods',[])):
        rows[r['week_start']] = r
    return [rows[key] for key in sorted(rows)]


def export(data):
    plan = data.get("plan", {})
    periods, details = [], []
    for p in plan.get("periods", []):
        base = dict(window=WINDOW[p["minutes"]], plan=p["plan"], start=local(p["start"]),
                    end=local(p["end"]), as_of=local(p["asof"]), start_utc=utc(p["start"]),
                    end_utc=utc(p["end"]), as_of_utc=utc(p["asof"]), status=status(p))
        periods.append(dict(base, used_pct=p["used"], accounting_complete=p["complete"]))
        for dim,values in p["groups"].items():
            for key, value in values.items():
                details.append(dict(base, dimension=dim, category=key, points=value))
    usage = data.get("usage", {})
    return {"plan_history.csv": periods, "plan_breakdown.csv": details,
            "quota_ratios.csv": meter_history(data),
            "account_daily.csv": [dict(day_utc=d, tokens=n) for d,n in sorted(usage.get("days", {}).items())]}


def highlights(data):
    plan = data.get("plan")
    if not plan:
        return ["Decimal history unavailable. Live quota and local usage are separate."]
    periods = plan["periods"]
    notes = [f"Last update from Codex · {local(plan['asof'])} local. These percentages are approximate and delayed."]
    for minutes, name in [(300, "Five-hour window"), (10080, "Week")]:
        p = max((p for p in periods if p["minutes"] == minutes), key=lambda p:p["start"], default=None)
        if not p:
            continue
        when = datetime.fromtimestamp(p["start"]).strftime("%b %d at %H:%M")
        used = pct(p["used"]) + " used" if p["used"] is not None else "usage unknown"
        note = f"{name} starting {when} · {used}."
        if not p['complete']:
            note += " Incomplete reading."
        notes.append(note)
    pairs = meter_history(data)
    if pairs:
        last = pairs[-1]
        notes.append(f"Through {last['through']} five-hour usage added up to "
                     f"{last['ratio']:.2f} points per weekly point across resets.")
        if len(pairs) > 1 and pairs[-2]['plan'] == last['plan'] and abs(last['ratio']/pairs[-2]['ratio']-1) > .08:
            notes.append("The balance between the two allowances shifted. One comparison cannot establish a change in limits.")
    if not plan["coverage"]:
        notes.append("Codex reports gaps in account history. Recent activity can arrive later.")
    return notes


def latest(data, minutes):
    periods = data.get('plan', {}).get('periods', [])
    return max((p for p in periods if p['minutes'] == minutes),
               key=lambda p: p['start'], default=None)


def headroom(data, current_plan):
    """Describe observed account demand without projecting a cap from API prices."""
    periods = data.get('plan', {}).get('periods', [])
    lines = []
    for minutes, name in ((300, 'five-hour stretch'), (10080, 'week')):
        done = [p for p in periods if p['minutes'] == minutes and p['complete']
                and p['plan'] == current_plan and p['used'] is not None
                and p['used'] >= 0 and p['end'] <= p['asof']]
        if not done:
            continue
        high = max(p['used'] for p in done)
        lines.append(f"Busiest recorded {name} used {pct(high)}"
                     f" ({len(done)} completed {'period' if len(done)==1 else 'periods'}).")
    return lines


def model_usage(data):
    """Use real account shares, retaining each period's own cutoff."""
    parts = []
    for minutes, label in ((300, 'Five hours'), (10080, 'Weekly')):
        p = latest(data, minutes)
        if not p:
            continue
        values = p['groups'].get('model', {})
        if not values:
            continue
        through = local(min(p['end'], p['asof']))
        note = ' · incomplete' if not p['complete'] else ''
        parts.append(f'<div><h3>{label} · {escape(pct(p["used"]))} used{note}</h3>'
                     f'<p>{local(p["start"])} to {through}</p>')
        for model, v in sorted(values.items()):
            parts.append(f'<div class="line"><span>{escape(model)}</span><b>{escape(pct(v))}</b></div>'
                         f'<div class="rail"><div class="blue" style="width:{max(0,min(100,v)):.4f}%"></div></div>')
        parts.append('</div>')
    if not parts:
        return '<p>No account breakdown by model is available yet.</p>'
    return ('<div class="pair">'+''.join(parts)+'</div>'
            '<p>Latest account breakdown, including other devices. Each model uses a share of the full '
            'allowance. Effort levels are combined. These delayed figures can differ from the latest check.</p>')


def dashboard(data, calls):
    parts = []
    plan = data.get('plan')
    if plan:
        parts.append(f'<p>Account history through {local(plan["asof"])} local. '
                     'Percentages are approximate and may arrive late.</p>')
        if not plan['coverage']:
            parts.append('<p>Codex reports gaps. Missing periods have unknown usage.</p>')
        times = [c['ts'] for c in calls]
        rows, details = [], []
        for p in sorted(plan['periods'], key=lambda p:-p['start']):
            a = bisect_left(times, p['start'])
            b = bisect_left(times, min(p['end'], p['asof']))
            subset = calls[a:b]
            cost = sum(c['cost'] for c in subset)
            priced = subset and all(c['known'] for c in subset)
            label = [local(p['start']), WINDOW[p['minutes']]]
            rows.append([*label, pct(p['used']), status(p), local(p['end']), local(p['asof']), p['plan'],
                         len(subset), f'{sum(c["total"] for c in subset):,}', f'${cost:.2f}' if priced else '—'])
            for dim, title in DIMENSIONS.items():
                for key, value in sorted(p['groups'].get(dim,{}).items()):
                    details.append([*label, title, key, pct(value)])
        parts.append(fold("Account usage and phone activity", table(
            ["Start","Window","Account used","Status","End","Reported through","Plan","Phone events","Phone tokens","API value"], rows)
            + '<p>Phone activity covers the same time up to each report date. A dash means missing or unpriced work. '
              'The account may also include Cloud Agents or work on another device.</p>'))
        if details:
            parts.append(fold("Models, apps and features", '<p>These are different views of the same usage. '
                              'Adding them together would count it more than once.</p>'+table(
                ["Start","Window","View","Category","Share of limit"], details)))
        pairs = meter_history(data)
        if pairs:
            parts.append(fold("How the two allowances compare", table(
                ["Week starting","Through","5h windows","5h points","Weekly points","Ratio"],
                [[p["week_start"],p["through"],p["windows"],f'{p["short_points"]:.2f}',f'{p["week_points"]:.2f}',
                  f'{p["ratio"]:.2f}×'] for p in reversed(pairs)])+
                '<p>Five-hour usage can add up to more than 100% across resets. The ratio compares each '
                'weekly percentage point used with the five-hour points used over the same time. '
                'Gaps can affect it. This cannot establish a dollar limit.</p>'))
    else:
        parts.append('<p>No decimal account history is available for this check.</p>')
    usage = data.get('usage')
    if usage:
        totals = usage['summary']
        parts.append(fold("Account tokens by UTC date",
            '<p>Fetched '+local(usage['checked'])+' local. Account totals can include phone usage. Keep them separate.</p>'
            +table(["Measure","Account"], [[name,f'{totals[k]:,}'] for k,name in
                [("lifetimeTokens","Lifetime tokens"),("peakDailyTokens","Peak tokens in a day"),
                 ("currentStreakDays","Current streak in days"),("longestStreakDays","Longest streak in days"),
                 ("longestRunningTurnSec","Longest turn in seconds")] if k in totals])
            +table(["Date (UTC)","Tokens"],[[d,f"{v:,}"] for d,v in sorted(usage["days"].items(),reverse=True)])))
    return "".join(parts)
