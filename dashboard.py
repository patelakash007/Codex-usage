"""Self-contained, offline HTML for the usage report."""
from html import escape
from pathlib import Path
from datetime import datetime

HERE = Path(__file__).resolve().parent
ICONS = {
    "Quota": "M3 18a10 10 0 1 1 18 0H3ZM12 14l5-6M12 14h.01",
    "Changes": "M2 12h5l3-9 4 18 3-9h5",
    "Models": "M2 7l10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5",
    "Value": "M12 2v20M17 6H9a3 3 0 0 0 0 6h6a3 3 0 0 1 0 6H6",
    "History": "M3 5v5h5M3 10a9 9 0 1 1 1 7M12 7v6l4 2",
    "5 hours": "M12 2a10 10 0 1 1 0 20 10 10 0 1 1 0-20ZM12 6v6l4 2",
    "Weekly": "M3 5h18v16H3ZM7 3v4M17 3v4M3 10h18M8 15h2M14 15h2"
}


def icon(name):
    return f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[name]}"/></svg>'


def header(plan, updated, metadata):
    art = (HERE / "mascot.svg").read_text()
    tabs=(('overview','Overview'),('usage','Usage'),('models','Models'),
          ('performance','Speed & tools'),('value_limits','Prices & limits'),
          ('updates','Changes'),('advanced','Details'),('all','All'))
    nav=''.join(f'<input type="radio" name="report-view" id="view-{key}"'+(' checked' if key=='overview' else '')+
                f'><label for="view-{key}">{label}</label>' for key,label in tabs)
    return f"""<style>{(HERE / 'style.css').read_text()}</style></head><body><main>
<header><div><div class="brand"><span class="eyebrow">&gt;_ Usage report</span>
<span class="plan">{escape(plan)}</span></div>
<h1>{PRODUCT}</h1><div class="meta"><span class="stamp">Updated {escape(updated)}</span>
{escape(metadata)}</div><label class="theme-toggle"><input type="checkbox" id="theme-toggle"> Switch theme</label></div>{art}</header>
<div class="view-switch"><nav class="view-tabs" aria-label="Report views">{nav}</nav>"""


def heading(anchor, title):
    number = ANCHORS.index(anchor) + 1
    return f'<section id="{anchor}"><h2><span class="index">{number:02d}</span>{escape(title)}</h2>'


def track(width):
    return f'<div class="track" aria-hidden="true"><i style="width:{width}"></i></div>'


PRODUCT = 'Codex'
ANCHORS = ('now', 'changes', 'models', 'performance', 'value', 'updates', 'history')


def quota_card(label, reading, remaining):
    value, _, reset = reading.partition(' · reset ')
    if reset:
        display = escape(value.removesuffix(' left'))
        clock = datetime.fromisoformat(reset).strftime('%b %d, %H:%M')
        detail = track(f'{max(0, min(100, remaining)):g}%') + f'<div class="reset">Resets <time datetime="{escape(reset)}">{clock}</time></div>'
    else:
        display = f'<small>{escape(value)}</small>'
        detail = ''
    return (f'<article class="meter"><div class="meter-head"><span class="period">{label}</span>{icon(label)}</div>'
            f'<strong class="readout">{display}</strong>{detail}</article>')


def overview(meters, status, checked, delta, totals, comparison, stats, extra=''):
    cells = ''.join(f'<div><div class="kpi-lbl">{escape(label)}</div><div class="kpi-val">{escape(value)}</div></div>'
                    for label, value in stats)
    return (heading('now', 'Allowance left') + f'<div class="meters">{meters}</div>'
            '<p class="kpi-sub overview-explainer">These are your account limits. Activity totals come from this phone. The price is an estimate at standard usage rates, not your plan bill.</p>'
            '<div class="banner banner-info"><span class="signal" aria-hidden="true">i</span><div>'
            f'<div class="banner-title">{escape(status)}</div><div class="kpi-sub">{escape(checked)}</div></div></div>'
            f'<div class="recap"><div class="stats" aria-label="{escape(totals)}">{cells}</div>'
            f'<div class="footnote"><div>{escape(delta)}</div><div>{escape(comparison)}</div></div></div>{extra}</section>')


SWATCHES = ('var(--primary)', 'var(--blue)', 'var(--lav)', 'var(--sun)', 'var(--pink)')


def _fmt_tok(n):
    if n >= 1e9:
        return f'{n/1e9:.2f}B'
    if n >= 1e6:
        return f'{n/1e6:.1f}M'
    if n >= 1e3:
        return f'{n/1e3:.0f}k'
    return str(int(n))


def hourly_rhythm(hours_counts, unit='events'):
    """24-hour local activity bar chart + day vs late-night split."""
    total = sum(hours_counts)
    if total <= 0:
        return ''
    peak_h = max(range(24), key=lambda h: hours_counts[h])
    peak_v = hours_counts[peak_h]
    peak_pct = peak_v / total * 100.0
    day_v = sum(hours_counts[6:22])
    night_v = total - day_v
    day_pct = day_v / total * 100.0
    night_pct = 100.0 - day_pct
    bars = []
    for h in range(24):
        v = hours_counts[h]
        pct = 0.0 if v == 0 else max(7.0, v / max(1, peak_v) * 100.0)
        cls = 'hbar-fill hbar-peak' if h == peak_h else ('hbar-fill' if v > 0 else 'hbar-fill hbar-zero')
        lbl = f'{h:02d}' if h % 3 == 0 else ''
        bars.append(
            f'<div class="hbar-col" title="{h:02d}:00–{(h+1)%24:02d}:00 · {v:,} {escape(unit)} ({v/total*100:.1f}%)">'
            f'<div class="hbar-track"><div class="{cls}" style="height:{pct:.1f}%"></div></div>'
            f'<div class="hbar-lbl">{lbl}</div></div>'
        )
    return (
        '<div class="viz-box">'
        '<div class="row-between"><strong>When you use it (24-hour rhythm)</strong>'
        f'<span class="pill pill-primary">Peak {peak_h:02d}:00 ({peak_pct:.0f}%)</span></div>'
        f'<div class="kpi-sub">Local clock · {total:,} {escape(unit)} · '
        f'Daytime (06–21): <strong>{day_pct:.0f}%</strong> · Late night (22–05): <strong>{night_pct:.0f}%</strong></div>'
        f'<div class="hbar-chart" role="img" aria-label="Hourly activity across 24 hours">{"".join(bars)}</div>'
        '<div class="split-row">'
        f'<div class="split-bar"><div class="split-day" style="width:{day_pct:.1f}%"></div>'
        f'<div class="split-night" style="width:{night_pct:.1f}%"></div></div>'
        f'<div class="legend"><span><span class="dot" style="background:var(--sun)"></span>Daytime {day_pct:.0f}% ({day_v:,})</span>'
        f'<span><span class="dot" style="background:var(--lav)"></span>Late night {night_pct:.0f}% ({night_v:,})</span></div>'
        '</div></div>'
    )


def model_mix_visual(items, total_cost, total_calls):
    """Model-neutral spend share bar + thinking vs visible output ratio bars."""
    priced = sorted((x for x in items if x[1] > 0), key=lambda x: (-x[1], -x[2]))
    if not priced or total_cost <= 0:
        return ''
    top = list(priced[:4])
    rest_cost = sum(x[1] for x in priced[4:])
    rest_calls = sum(x[2] for x in priced[4:])
    slices = [(n, c, k) for n, c, k, _, _ in top]
    if rest_cost > 0:
        slices.append((f'Other ({len(priced)-4})', rest_cost, rest_calls))
    segs = []
    leg = []
    for idx, (name, cost, calls) in enumerate(slices):
        pct = cost / max(1e-9, total_cost) * 100.0
        col = SWATCHES[idx % len(SWATCHES)]
        segs.append(f'<div style="width:{pct:.2f}%;background:{col}" title="{escape(name)}: ${cost:.2f} ({pct:.1f}%)"></div>')
        leg.append(
            f'<span><span class="dot" style="background:{col}"></span>'
            f'<strong>{escape(name)}</strong> · {pct:.1f}% (${cost:.2f} · {calls:,})</span>'
        )
    think_rows = []
    for name, _, _, th, vis in top:
        tot_out = th + vis
        if tot_out <= 0:
            continue
        th_pct = th / tot_out * 100.0
        vis_pct = 100.0 - th_pct
        think_rows.append(
            f'<div class="tbar-item"><div class="row-between kpi-sub">'
            f'<strong>{escape(name)}</strong>'
            f'<span>{th_pct:.0f}% thinking · {vis_pct:.0f}% other output</span></div>'
            f'<div class="stack-bar stack-sm">'
            f'<div style="width:{th_pct:.1f}%;background:var(--purple)"></div>'
            f'<div style="width:{vis_pct:.1f}%;background:var(--amber)"></div>'
            f'</div></div>'
        )
    think_block = ''
    if think_rows:
        think_block = (
            '<div class="viz-sub">'
            '<div class="row-between"><strong>Thinking vs. other output (top models)</strong>'
            '<span class="kpi-sub">Reasoning vs reply &amp; tool tokens</span></div>'
            f'{"".join(think_rows)}'
            '<div class="legend"><span><span class="dot" style="background:var(--purple)"></span>Thinking</span>'
            '<span><span class="dot" style="background:var(--amber)"></span>Other output</span></div></div>'
        )
    return (
        '<div class="viz-box">'
        '<div class="row-between"><strong>Local API value by model</strong>'
        f'<span class="pill pill-lav">{len(priced)} priced models · {total_calls:,} events</span></div>'
        f'<div class="stack-bar stack-lg">{"".join(segs)}</div>'
        f'<div class="legend">{"".join(leg)}</div>'
        f'{think_block}</div>'
    )


def cache_gauge(hit_pct, cost_paid, cost_uncached, saved):
    """Neobrutalist SVG cache hit donut + uncached vs paid cost comparison bars."""
    if cost_uncached <= 0 and hit_pct <= 0:
        return ''
    pct = max(0.0, min(100.0, hit_pct))
    r = 41
    circ = 2 * 3.14159265 * r
    dash = circ * pct / 100.0
    saved_pct = (saved / cost_uncached * 100.0) if cost_uncached > 0 else 0.0
    stretch = (cost_uncached / cost_paid) if cost_paid > 0 else 1.0
    paid_w = max(3.0, min(100.0, (cost_paid / cost_uncached * 100.0))) if cost_uncached > 0 else 100.0
    return (
        '<div class="cache-hero">'
        '<div class="donut-wrap" role="img" aria-label="Cache hit rate gauge">'
        '<svg viewBox="0 0 112 112" width="112" height="112">'
        '<circle cx="56" cy="56" r="41" fill="none" stroke="var(--wash)" stroke-width="14"/>'
        f'<circle cx="56" cy="56" r="41" fill="none" stroke="var(--mint)" stroke-width="14" '
        f'stroke-dasharray="{dash:.2f} {circ:.2f}" transform="rotate(-90 56 56)"/>'
        '<circle cx="56" cy="56" r="48" fill="none" stroke="var(--line)" stroke-width="2.5"/>'
        '<circle cx="56" cy="56" r="34" fill="none" stroke="var(--line)" stroke-width="2.5"/>'
        f'<text x="56" y="54" text-anchor="middle" font-size="15.5" font-weight="900" fill="var(--ink)">{pct:.1f}%</text>'
        '<text x="56" y="67" text-anchor="middle" font-size="8" font-weight="800" fill="var(--muted)">CACHE HIT</text>'
        '</svg></div>'
        '<div class="cache-bars">'
        f'<div class="row-between"><strong>Cache savings impact</strong>'
        f'<span class="pill pill-sun">Saved {saved_pct:.0f}% · {stretch:.1f}× stretch</span></div>'
        f'<div class="row-between kpi-sub" style="margin-top:8px"><span>Without cache (100%)</span><strong>${cost_uncached:,.2f}</strong></div>'
        '<div class="stack-bar stack-sm"><div style="width:100%;background:var(--pink)"></div></div>'
        f'<div class="row-between kpi-sub"><span>Actual API value ({paid_w:.0f}%)</span><strong>${cost_paid:,.2f}</strong></div>'
        f'<div class="stack-bar stack-sm"><div style="width:{paid_w:.1f}%;background:var(--mint)"></div></div>'
        f'<div class="kpi-sub">Prompt caching avoided <strong>${saved:,.2f}</strong> in list API cost.</div>'
        '</div></div>'
    )


def daily_bars(day_items):
    """Neobrutalist vertical bar chart of daily API value, tokens, and cache hit %."""
    items = list(day_items)[-14:]
    if not items:
        return ''
    max_tok = max((v.get('total', 0) for _, v in items), default=0) or 1
    cols = []
    for day, d in items:
        tot = d.get('total', 0)
        h_pct = 0.0 if tot == 0 else max(5.0, tot / max_tok * 100.0)
        cost = d.get('cost', 0.0)
        hit = d.get('cache_hit_pct', 0.0)
        cost_lbl = f'${cost:.1f}' if cost >= 0.05 else '$0'
        cols.append(
            f'<div class="dbar-col" title="{escape(day)}: {tot:,} tok · {d.get("calls",0)} events · {hit:.1f}% cache · ${cost:.2f}">'
            f'<div class="dbar-val">{_fmt_tok(tot)}</div>'
            f'<div class="dbar-cost">{cost_lbl}</div>'
            f'<div class="dbar-hit">{hit:.0f}%c</div>'
            f'<div class="dbar-track"><div class="dbar-fill" style="height:{h_pct:.1f}%"></div></div>'
            f'<div class="dbar-lbl">{escape(day[5:])}</div></div>'
        )
    return (
        '<div class="viz-box">'
        f'<div class="row-between"><strong>Daily pace (last {len(items)} days)</strong>'
        '<span class="kpi-sub">Tokens · API $ · cache %</span></div>'
        f'<div class="dbar-chart">{"".join(cols)}</div></div>'
    )


def cumulative_value_chart(day_costs, plan_cost=20.0):
    """Neobrutalist SVG cumulative API value curve vs subscription break-even line."""
    if len(day_costs) < 2:
        return ''
    cum = []
    running = 0.0
    break_day = None
    for day, cost in day_costs:
        running += max(0.0, float(cost))
        cum.append((day, running))
        if break_day is None and running >= plan_cost:
            break_day = day[5:]
    max_v = max(running * 1.12, plan_cost * 1.25, 1.0)
    w, h = 360, 165
    pl, pr, pt, pb = 46, 22, 16, 26
    pw, ph = w - pl - pr, h - pt - pb
    pts = []
    for i, (day, val) in enumerate(cum):
        x = pl + pw * i / max(1, len(cum) - 1)
        y = pt + ph * (1.0 - val / max_v)
        pts.append((x, y, day, val))
    poly_pts = ' '.join(f'{x:.1f},{y:.1f}' for x, y, _, _ in pts)
    area_pts = f'{pl:.1f},{pt+ph:.1f} ' + poly_pts + f' {pts[-1][0]:.1f},{pt+ph:.1f}'
    plan_y = pt + ph * (1.0 - plan_cost / max_v)
    grid_svg = []
    for tv in (0.0, max_v / 2.0, max_v):
        ty = pt + ph * (1.0 - tv / max_v)
        grid_svg.append(
            f'<line x1="{pl}" y1="{ty:.1f}" x2="{w-pr}" y2="{ty:.1f}" stroke="var(--muted)" stroke-opacity=".35" stroke-dasharray="3 3"/>'
            f'<text x="{pl-6}" y="{ty+3:.1f}" text-anchor="end" font-size="9.5" font-weight="700" fill="var(--muted)">${tv:.0f}</text>'
        )
    x_idxs = sorted({0, len(pts) // 2, len(pts) - 1})
    x_svg = [
        f'<text x="{pts[i][0]:.1f}" y="{h-7}" text-anchor="middle" font-size="9.5" font-weight="700" fill="var(--muted)">{escape(pts[i][2][5:])}</text>'
        for i in x_idxs
    ]
    dots_svg = [
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="var(--paper)" stroke="var(--ink)" stroke-width="2">'
        f'<title>{escape(day)}: ${val:.2f} cumulative</title></circle>'
        for x, y, day, val in pts
    ]
    mult = running / plan_cost
    badge = f'{mult:.1f}× ${plan_cost:g} plan' + (f' · broke even {break_day}' if break_day else f' · {mult*100:.0f}% of plan')
    return (
        '<div class="viz-box">'
        '<div class="row-between"><strong>Cumulative API value vs. $20/mo plan</strong>'
        f'<span class="pill pill-mint">{escape(badge)}</span></div>'
        f'<div class="kpi-sub">Total climbed to <strong>${running:,.2f}</strong> across {len(cum)} days on this phone.</div>'
        f'<svg class="neo-svg" viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Cumulative API value over time">'
        f'{"".join(grid_svg)}'
        f'<polygon points="{area_pts}" fill="var(--primary)" fill-opacity=".32"/>'
        f'<line x1="{pl}" y1="{plan_y:.1f}" x2="{w-pr}" y2="{plan_y:.1f}" stroke="var(--ink)" stroke-width="1.8" stroke-dasharray="5 4"/>'
        f'<rect x="{pl+5}" y="{max(pt+2, plan_y-14):.1f}" width="60" height="14" rx="2" fill="var(--sun)" stroke="#141412" stroke-width="1.4"/>'
        f'<text x="{pl+35}" y="{max(pt+12, plan_y-4):.1f}" text-anchor="middle" font-size="8.5" font-weight="900" fill="#141412">${plan_cost:g} PLAN</text>'
        f'<polyline points="{poly_pts}" fill="none" stroke="var(--ink)" stroke-width="2.6" stroke-linejoin="round"/>'
        f'{"".join(dots_svg)}{"".join(x_svg)}</svg></div>'
    )


def quota_timeline_chart(history):
    """Neobrutalist SVG chart of recorded 5h and weekly % remaining across checks."""
    pts = []
    for r in history[-24:]:
        if str(r.get('live')) != 'True':
            continue
        try:
            s_left = max(0.0, min(100.0, 100.0 - float(r['short'])))
            w_left = max(0.0, min(100.0, 100.0 - float(r['week'])))
            ts = str(r.get('timestamp', ''))[5:16]
            pts.append((ts, s_left, w_left))
        except (KeyError, TypeError, ValueError):
            continue
    if len(pts) < 2:
        return ''
    w, h = 360, 155
    pl, pr, pt, pb = 38, 22, 14, 24
    pw, ph = w - pl - pr, h - pt - pb
    s_coords, w_coords = [], []
    for i, (ts, sl, wl) in enumerate(pts):
        x = pl + pw * i / max(1, len(pts) - 1)
        s_coords.append((x, pt + ph * (1.0 - sl / 100.0), ts, sl))
        w_coords.append((x, pt + ph * (1.0 - wl / 100.0), ts, wl))
    grid = []
    for pct in (0, 50, 100):
        y = pt + ph * (1.0 - pct / 100.0)
        grid.append(
            f'<line x1="{pl}" y1="{y:.1f}" x2="{w-pr}" y2="{y:.1f}" stroke="var(--muted)" stroke-opacity=".35" stroke-dasharray="3 3"/>'
            f'<text x="{pl-6}" y="{y+3:.1f}" text-anchor="end" font-size="9.5" font-weight="700" fill="var(--muted)">{pct}%</text>'
        )
    x_idxs = sorted({0, len(pts) // 2, len(pts) - 1})
    x_lbls = [
        f'<text x="{s_coords[i][0]:.1f}" y="{h-6}" text-anchor="middle" font-size="9" font-weight="700" fill="var(--muted)">{escape(s_coords[i][2])}</text>'
        for i in x_idxs
    ]
    s_line = ' '.join(f'{x:.1f},{y:.1f}' for x, y, _, _ in s_coords)
    w_line = ' '.join(f'{x:.1f},{y:.1f}' for x, y, _, _ in w_coords)
    dots = (
        ''.join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="var(--primary)" stroke="#141412" stroke-width="1.5"><title>{escape(ts)} · 5h {v:.0f}% left</title></circle>' for x, y, ts, v in s_coords)
        + ''.join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="var(--secondary)" stroke="#141412" stroke-width="1.5"><title>{escape(ts)} · Weekly {v:.0f}% left</title></circle>' for x, y, ts, v in w_coords)
    )
    return (
        '<div class="viz-box">'
        f'<div class="row-between"><strong>Recorded quota left over time</strong>'
        f'<span class="pill pill-lav">{len(pts)} live checks</span></div>'
        f'<svg class="neo-svg" viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Recorded 5-hour and weekly quota remaining">'
        f'{"".join(grid)}'
        f'<polyline points="{w_line}" fill="none" stroke="var(--purple)" stroke-width="2.5" stroke-linejoin="round"/>'
        f'<polyline points="{s_line}" fill="none" stroke="var(--green)" stroke-width="2.5" stroke-linejoin="round"/>'
        f'{dots}{"".join(x_lbls)}</svg>'
        '<div class="legend" style="margin-top:8px">'
        '<span><span class="dot" style="background:var(--primary)"></span>5-hour % left</span>'
        '<span><span class="dot" style="background:var(--secondary)"></span>Weekly % left</span></div></div>'
    )
