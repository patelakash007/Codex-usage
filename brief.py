"""Question-first views built only from counts and safe, in-memory event labels."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from html import escape
from statistics import median


def line(label, value):
    return f'<div class="reading"><span>{escape(label)}</span><b>{escape(value)}</b></div>'


def box(title, body):
    return f'<article class="brief"><h3>{escape(title)}</h3>{body}</article>'


def value(s):
    if s["calls"] and s["unpriced"] == s["calls"]:
        return "No price"
    return f'${s["cost"]:,.2f}' + (" priced only" if s["unpriced"] else "")


def periods(calls, now, quota, agg):
    clock = datetime.fromtimestamp(now)
    start = clock.replace(hour=0, minute=0, second=0, microsecond=0)
    ranges = {"Today": start.timestamp()}
    for k, label, duration in (("short", "5 hours", 18000), ("week", "Week", 604800)):
        end = quota.get(k + "_reset")
        if end and end-duration <= now < end:
            ranges[label] = end-duration
    ranges.update(Month=start.replace(day=1).timestamp(), Lifetime=0)
    result = {}
    for label, ts in ranges.items():
        group = [c for c in calls if ts <= c['ts'] <= now]
        stats = agg(group)
        stats["helpers"] = sum(bool(c.get('is_helper')) for c in group)
        stats["messages"] = len({c.get('root_interaction') for c in group
                                 if c.get('root_user_linked') and c.get('root_interaction') is not None})
        result[label] = (ts, stats)
    return result


def tabs(name, panels):
    body = []
    for i, (label, content) in enumerate(panels):
        key = f'{name}-{i}'
        checked = ' checked' if not i else ''
        body.append(f'<input type="radio" name="{name}" id="{key}"{checked}><label for="{key}">{escape(label)}</label>'
                    f'<div class="sheet"><h4>{escape(label)}</h4>{content}</div>')
    return '<div class="choices">' + ''.join(body) + '</div>'


def usage(ranges, days, now):
    panels = []
    for label, (ts, s) in ranges.items():
        when = datetime.fromtimestamp(ts).strftime('%d %b, %H:%M') if ts else "first retained request"
        body = f'<p>Since {when} · {s["calls"]:,} requests</p>'
        body += line("Tokens", f'{s["total"]:,}') + line("API value", value(s))
        for title, key, price in (("Fresh input", "fresh_in", "fresh"), ("Cached input", "cache_read", "cache"),
                                  ("Reasoning", "thinking", "thinking"), ("Other output", "visible", "visible")):
            body += line(title, f'{s[key]:,} · ${s["cost_"+price]:,.2f}')
        body += line("Linked user turns", f'{s["messages"]:,}') + line("Helper calls", f'{s["helpers"]:,}')
        if s['unpriced']:
            body += f'<p>Dollar amounts exclude {s["unpriced"]:,} requests without prices.</p>'
        body += '<p>Other output includes tool calls. Reasoning is part of output.</p>'
        panels.append((label, body))
    result = box("Where did my tokens go?", tabs("span", panels) +
                 '<p>Phone records only. Quota periods use reported resets. Month starts on the first.</p>')
    today = datetime.fromtimestamp(now).date().isoformat()
    active = [(d, s) for d, s in days.items() if d < today and s['calls']]
    if active:
        rows = ''
        for label, item in (("Highest priced work", max(active, key=lambda x:x[1]['cost'])),
                            ("Most requests", max(active, key=lambda x:x[1]['calls'])),
                            ("Quietest active day", min(active, key=lambda x:x[1]['calls']))):
            d, s = item
            rows += line(label, f'{d} · {s["calls"]:,} · {value(s)}')
        result += box("Which days stand out?", rows + '<p>Before today. The first date may be partial.</p>')
    return result


def today(calls, now, ranges, agg, complete):
    start, current = ranges['Today']
    body = line("Tokens today", f'{current["total"]:,}') + line("API value today", value(current))
    clock = datetime.fromtimestamp(now)
    y = (datetime.fromtimestamp(start)-timedelta(days=1)).timestamp()
    cutoff = (clock-timedelta(days=1)).timestamp()
    if complete and calls and calls[0]['ts'] <= y:
        old = agg([c for c in calls if y <= c['ts'] <= cutoff])
        diff = current["calls"]-old["calls"]
        body += line("Requests vs yesterday", f'{old["calls"]:,} → {current["calls"]:,}')
        if old['fresh_in']+old['cache_read'] and current['fresh_in']+current['cache_read']:
            body += line("Input reused", f'{old["cache_hit_pct"]:.1f}% → {current["cache_hit_pct"]:.1f}%')
        if old["calls"] and current["calls"] and not old["unpriced"] and not current["unpriced"] and old["cost"]:
            prev_unit = old["cost"]/old["calls"]
            unit = current["cost"]/current["calls"]
            count = f'{abs(diff):,} {"more" if diff > 0 else "fewer"} requests' if diff else "the same number of requests"
            body += f'<p>By {clock:%H:%M} you made {count}. Average API value per request went from ${prev_unit:.4f} to ${unit:.4f}.</p>'
    return box("How busy am I today?", body)


def typical(batch, events):
    def middle(values):
        values = [v for v in values if v is not None]
        return median(values) if values else None
    turns = [e for e in events if e['kind']=='turn_complete']
    texts = [e for e in events if e['kind']=='text_item' and e.get('output_tokens') is not None]
    return {
        "First token": middle(e['first_token_ms']/1000 for e in turns if e['first_token_ms'] is not None),
        "Whole turn": middle(e['duration_ms']/1000 for e in turns if e['duration_ms'] is not None),
        "Reasoning / call": middle(c['thinking'] for c in batch if c.get('split_known', True)),
        "Text tokens / item": middle(e['output_tokens'] for e in texts),
        "Text tokens / second": middle(e['output_tokens']*1000/e['duration_ms'] for e in texts if e['duration_ms']),
        "Input / call": middle(c['ctx_used'] for c in batch),
        "Input reused": middle(100*c['cache_read']/c['ctx_used'] for c in batch if c['ctx_used']),
    }


def story(old, new):
    facts = []
    for k, label in (("Whole turn", "Typical turn time"), ("First token", "First-token wait"),
                     ("Text tokens / second", "Text speed"), ("Reasoning / call", "Reasoning per call"),
                     ("Text tokens / item", "Text length"), ("Input / call", "Input size")):
        if not old[k] or new[k] is None:
            continue
        delta = new[k]/old[k]-1
        if abs(delta) >= .05:
            facts.append(f'{label} {"rose" if delta > 0 else "fell"} {abs(delta):.1%}.')
        elif k == "Whole turn":
            facts.append("Typical turn time was about the same.")
    return ' '.join(facts[:3]) or "No large shift in comparable measurements."


def profiles(calls, events, now, complete):
    by_turn = defaultdict(set)
    for c in calls:
        if c.get("interaction") is not None:
            by_turn[c["interaction"]].add(c['model'])
    linked = defaultdict(list)
    for e in events:
        keys = by_turn.get(e.get("interaction"), set())
        if len(keys)==1:
            linked[next(iter(keys))].append(e)
    clock = datetime.fromtimestamp(now)
    start = clock.replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = start-timedelta(days=1)
    start_ts = start.timestamp()
    yesterday_ts = yesterday.timestamp()
    cutoff = (clock-timedelta(days=1)).timestamp()
    by_model = defaultdict(list)
    for c in calls:
        by_model[c['model']].append(c)
    names = Counter(c['model'] for c in calls if now-604800 < c['ts'] <= now)
    if not names:
        return ''
    panels = []
    for name, n in names.most_common(3):
        group = by_model[name]
        records = linked[name]
        def sample(lo, hi):
            batch = [c for c in group if lo <= c['ts'] <= hi]
            rows = [e for e in records if e.get('completed_ms') is not None and lo <= e['completed_ms']/1000 <= hi]
            return len(batch), typical(batch, rows)
        a, old = sample(yesterday_ts, cutoff)
        b, new = sample(start_ts, now)
        body = f'<p><b>{n:,} calls in seven days</b> · {len(group):,} lifetime</p>'
        if a and b and complete and calls[0]['ts'] <= yesterday_ts:
            body += f'<p class="take">{story(old,new)}</p><p>Yesterday → today by {clock:%H:%M} · {a} → {b} calls</p>'
        else:
            body += '<p>No daily comparison yet. Showing typical values from retained records.</p>'
            old, new = {}, typical(group, records)
        for k, v in new.items():
            if v is None and old.get(k) is None:
                continue
            def fmt(x):
                if x is None:return "—"
                if k in ("First token","Whole turn"):return f'{x:.2f}s'
                return f'{x:,.1f}%' if k=="Input reused" else f'{x:,.1f}'
            body += line(k, (fmt(old[k])+" → " if old else "")+fmt(v))
        actions = Counter(e['category'] for e in records if e['kind']=='tool')
        count = sum(actions.values())
        if count:
            body += f'<h4>Lifetime · {count:,} tool actions</h4>'
            other = count
            for key, label in (('read/search','Read or search'),('terminal','Terminal'),('edit/write','Write or edit')):
                other -= actions[key]
                body += line(label, f'{actions[key]:,} · {actions[key]/count:.1%}')
            body += line("Other", f'{other:,} · {other/count:.1%}')
        if complete:
            body += trends(group,records,clock)
        panels.append((name,body))
    return box("How are my top models behaving?", tabs("profile",panels) +
               '<p>Ranked by calls over seven days. Medians include only measured items. Turn time includes tools. Only single-model turns contribute timing and tools.</p>')


def checks(calls):
    matches = [c['model_match'] for c in calls if 'model_match' in c]
    result = ""
    if matches:
        body = line("Same model label", f"{sum(matches):,} of {len(matches):,}")
        body += line("Different labels", f"{matches.count(False):,}")
        body += '<p>Turn settings vs usage records with the same turn and token counts. Hidden routing is not visible.</p>'
        result = box("Did the recorded model change?", body)
    last = {}
    pairs = []
    for c in calls:
        previous = last.get(c["cid"])
        if c.get("after_compaction") and previous and previous["model"]==c["model"] and previous['ts'] < c['ts']:
            pairs.append((previous,c))
        last[c["cid"]] = c
    if pairs:
        body = f'<p>Typical request before → after shortening context, across {len(pairs)} same-model pairs.</p>'
        for k, label in (("ctx_used","Input tokens"),("fresh_in","Fresh input"),("cache_read","Reused input")):
            body += line(label, " → ".join(f"{median(c[k] for c in sample):,.0f}" for sample in zip(*pairs)))
        priced = [(a,b) for a,b in pairs if a['known'] and b['known']]
        if priced:
            body += line("Median API value", " → ".join(f"${median(c['cost'] for c in sample):.4f}" for sample in zip(*priced)))
        result += box("What changed after compaction?", body)
    return result


def trends(group, records, clock):
    days = defaultdict(list)
    events = defaultdict(list)
    for c in group:
        days[datetime.fromtimestamp(c['ts']).date()].append(c)
    for e in records:
        if e.get('completed_ms') is not None:
            events[datetime.fromtimestamp(e['completed_ms']/1000).date()].append(e)
    dates = [clock.date()-timedelta(days=i) for i in range(13,-1,-1)]
    summaries = [typical(days[d], events[d]) for d in dates]
    charts = []
    for label, suffix in (('Whole turn','s'), ('First token','s'), ('Reasoning / call',''),
                          ('Text tokens / item',''), ('Input reused','%')):
        vals = [row[label] for row in summaries]
        present = [v for v in vals if v is not None]
        if len(present)<2:continue
        peak = max(present) or 1
        bars = []
        for i, v in enumerate(vals):
            height = 2 if v is None else max(3,36*v/peak)
            fill = 'var(--dots)' if v is None else 'var(--primary)' if i==13 else 'var(--accent)'
            desc = 'No reading' if v is None else f'{v:,.1f}{suffix}'
            bars.append(f'<rect x="{i*20+1}" y="{38-height:.2f}" width="16" height="{height:.2f}" rx="2" fill="{fill}">'
                        f'<title>{dates[i]} · {desc}</title></rect>')
        charts.append(line(label, f'{min(present):,.1f}–{max(present):,.1f}{suffix}') +
                      '<svg role="img" aria-label="Daily medians" viewBox="0 0 280 40">' + ''.join(bars) + '</svg>')
    if not charts:return ''
    return (f'<h4>Daily medians · {dates[0]:%d %b} – {dates[-1]:%d %b}</h4>'
            '<p>Daily range and trend. Faint marks mean no measurement. Today is partial.</p>'
            '<div class="mini-trends">' + ''.join(charts) + '</div>')
