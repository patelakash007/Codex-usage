"""Aggregate-only analysis for the local CLI report."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape

DAY = 86400
WEEK = 7 * DAY
CATEGORIES = ("fresh", "cache", "thinking", "visible")


def table(head, rows):
    items = []
    for row in rows:
        pairs = "".join(f'<div class="reading"><span>{escape(label)}</span><b>{escape(str(val))}</b></div>'
                        for label, val in zip(head[1:], row[1:]))
        items.append(f'<div class="ledger-item"><h4>{escape(head[0])} · {escape(str(row[0]))}</h4>{pairs}</div>')
    if not items:
        return '<p class="kpi-sub">No observations yet.</p>'
    return '<div class="ledger">' + "".join(items) + '</div>'


def fold(title, content, opened=False):
    return '<div class="insight"><h3>'+escape(title)+'</h3>'+content+'</div>'


def per(s, field):
    return s[field] / s["calls"] if s["calls"] else 0


def change(a, b):
    if not a:
        return "—"
    return f"{(b / a - 1):+.1%}"


def drivers(old, new):
    """Reconcile the entire cost change with volume and category costs per call."""
    factor = new["calls"] / old["calls"]
    parts = {"call volume": (factor - 1) * old["cost"]}
    for label, key in zip(("fresh input", "cached input", "thinking", "visible output"), CATEGORIES):
        parts[label + " per call"] = new["cost_" + key] - old["cost_" + key] * factor
    return sorted(parts.items(), key=lambda x: -abs(x[1]))


def model_contributors(old_calls,new_calls,agg):
    """Model/effort dollar changes; these include both mix and workload changes."""
    old=defaultdict(list);new=defaultdict(list)
    for call in old_calls:old[call['model']].append(call)
    for call in new_calls:new[call['model']].append(call)
    rows=[]
    for name in sorted(set(old)|set(new)):
        a,b=agg(old[name]),agg(new[name])
        if a['unpriced'] or b['unpriced']:
            delta=None
        else:delta=b['cost']-a['cost']
        rows.append([name,a['calls'],b['calls'],
                     '—' if delta is None else f'{delta:+.2f}'])
    return rows


def largest_linked_request(calls):
    """Measure request concentration without retaining/exporting request IDs."""
    grouped=defaultdict(list)
    for call in calls:
        root=call.get('root_interaction')
        if call.get('root_user_linked') and root is not None:
            grouped[root].append(call)
    priced=[]
    for group in grouped.values():
        if all(c.get('known') for c in group):
            priced.append(sum(c['cost'] for c in group))
    local_value=sum(c['cost'] for c in calls if c.get('known'))
    largest=max(priced,default=None)
    return dict(linked_requests=len(grouped),priced_requests=len(priced),
                largest_api_value=largest,
                share_pct=100*largest/local_value if largest is not None and local_value else None)


def max_count(calls, seconds):
    left = peak = 0
    for right, call in enumerate(calls):
        while calls[left]["ts"] <= call["ts"] - seconds:
            left += 1
        peak = max(peak, right - left + 1)
    return peak


def model_tables(calls, now, agg, prior, recent, complete, by_model):
    def buckets(group):
        grouped = defaultdict(list)
        for c in group:
            grouped[c["model"]].append(c)
        return {k:agg(v) for k,v in grouped.items()}
    old, new = buckets(prior), buckets(recent)
    shift, highlights = [], []
    for name, _ in by_model:
        a,b = old.get(name), new.get(name)
        if not complete or not a or not b:
            continue
        dt = change(per(a,"thinking"), per(b,"thinking"))
        priced = not (a["unpriced"] or b["unpriced"])
        dc = change(per(a,"cost"), per(b,"cost")) if priced else "—"
        shift.append([name, f'{a["calls"]} → {b["calls"]}', dt, dc,
                      f'{b["cache_hit_pct"]-a["cache_hit_pct"]:+.1f} pts',
                      change(per(a,"total"),per(b,"total"))])
        if min(a["calls"],b["calls"]) >= 20:
            for field,label in (("thinking","thinking tokens"), ("cost","estimated cost")):
                if field=="cost" and not priced:
                    continue
                x,y = per(a,field),per(b,field)
                if x and abs(y/x-1) >= .25:
                    highlights.append(f'{name} averaged {change(x,y)} '
                                       f'{label} per call versus the previous week '
                                       f'({a["calls"]} and {b["calls"]} calls).')
    content = fold("Changes by model since last week", table(
        ["Model","Calls","Thinking / call","Cost / call","Cache hit","Tokens / call"],shift)
        + '<p class="kpi-sub">Only models seen in both weeks. Tasks and prompt lengths can vary.</p>') if shift else ''
    if highlights:
        content += fold("Changes of at least 25% per call",
                        '<p>At least 20 events in each week. Cost comparisons require prices for all events.</p>'
                        +'<ul>'+''.join('<li>'+escape(item)+'</li>' for item in highlights)+'</ul>')
    for title,group in [("Last 7 days",new),("Last 30 days",buckets(
            c for c in calls if now-30*DAY < c["ts"] <= now)),("All retained calls",dict(by_model))]:
        rows = []
        for name,_ in by_model:
            if name not in group:
                continue
            s = group[name]
            rows.append([name,f'{s["calls"]:,}',f'{per(s,"thinking"):,.0f}',f'{per(s,"visible"):,.0f}',
                         f'{s["thinking_pct"]:.1f}%', f'{per(s,"total"):,.0f}', f'{s["cache_hit_pct"]:.1f}%',
                         '—' if s['unpriced'] else f'${per(s,"cost"):.4f}','—' if s['unpriced'] else f'${s["cost"]:.2f}'])
        if not rows or (title=="Last 30 days" and calls and calls[0]["ts"]>now-30*DAY):
            continue
        content += fold(title+" · averages per call",table(["Model","Calls","Thinking / call","Other output / call","Thinking share of output",
                                     "Tokens / call","Cache hit","Cost / call","Total"],rows))
    weekly_rows = defaultdict(list)
    for c in calls:
        d = datetime.fromtimestamp(c["ts"]).date()
        weekly_rows[((d-timedelta(days=d.weekday())).isoformat(),c["model"])].append(c)
    history = []
    for (start,name), group in sorted(weekly_rows.items(),key=lambda item:(-date.fromisoformat(item[0][0]).toordinal(),item[0][1])):
        s = agg(group)
        history.append([name,start,len(group), f'{per(s,"thinking"):,.0f}',f'{per(s,"visible"):,.0f}',
                        f'{s["cache_hit_pct"]:.1f}%','—' if s['unpriced'] else f'${per(s,"cost"):.4f}'])
    content += fold("Weekly history by model", table(["Model","Monday","Calls","Thinking / call","Other output / call",
                                                       "Cache hit","Cost / call"],history))
    content += ('<p class="kpi-sub">Thinking counts reflect the split recorded by the CLI. When no split is '
                'recorded, output is grouped with other output. A zero can mean the split was unavailable. Dollar totals only include priced calls.</p>')
    return content, highlights


def cache_scenarios(calls):
    fresh = sum(c["cost_uncached"] - c["cost_visible"] - c["cost_thinking"] for c in calls)
    cached = sum((c["cache_read"]+c["fresh_in"])*c["rates"][1]/1e6 for c in calls)
    output = sum(c["cost_visible"]+c["cost_thinking"] for c in calls)
    return [(pct, output+fresh*(1-pct/100)+cached*pct/100) for pct in (0,50,90,95,100)]


def cache_upside(calls):
    """Bound extra cache value by a prior logged context's maximum size.

    Size overlap is only an upper bound. It does not prove that the text was
    repeated or that the provider could cache every eligible token.
    """
    ordered=sorted(calls,key=lambda c:(c['cid'],c['ts']))
    previous={};eligible_tokens=0;eligible_value=0.0;eligible_calls=0
    for call in ordered:
        prev=previous.get(call['cid'])
        previous[call['cid']]=call
        if (not prev or not call.get('known') or not prev.get('known')
                or (call['slug'],call['model'])!=(prev['slug'],prev['model'])
                or not call.get('fresh_in') or not prev.get('ctx_used')):
            continue
        bound=min(call['fresh_in'],prev['ctx_used'])
        fresh_rate,cached_rate,_=call['rates']
        saving=max(0.0,bound*(fresh_rate-cached_rate)/1e6)
        if bound and saving:
            eligible_tokens+=bound;eligible_value+=saving;eligible_calls+=1
    scenarios=[dict(share=share,extra_savings=eligible_value*share,eligible_tokens=round(eligible_tokens*share))
               for share in (.25,.5,1.0)]
    return dict(eligible_calls=eligible_calls,eligible_tokens=eligible_tokens,
                upper_savings=eligible_value,scenarios=scenarios)


def weekly_comparison(calls,now,agg,complete=True):
    """Compare equal seven-day windows and keep incomplete coverage visible."""
    start_a,end_a=now-14*DAY,now-7*DAY
    start_b,end_b=end_a,now
    old=[c for c in calls if start_a<=c['ts']<end_a]
    new=[c for c in calls if start_b<=c['ts']<=end_b]
    covered=bool(calls) and calls[0]['ts']<=start_a
    comparable=covered and complete and bool(old) and bool(new)
    a,b=agg(old),agg(new)
    priced=not a['unpriced'] and not b['unpriced'] and a['cost']>0 and b['cost']>=0
    usable=comparable and priced and a['calls'] and b['calls']
    parts=drivers(a,b) if usable else []
    old_days=defaultdict(float);new_days=defaultdict(float)
    for call in old:old_days[datetime.fromtimestamp(call['ts']).date().isoformat()]+=call['cost']
    for call in new:new_days[datetime.fromtimestamp(call['ts']).date().isoformat()]+=call['cost']
    old_peak=max(old_days.values(),default=0);new_peak=max(new_days.values(),default=0)
    robust_delta=(b['cost']-new_peak)-(a['cost']-old_peak) if usable else None
    return dict(old=a,new=b,usable=usable,comparable=comparable,priced=priced,complete=complete,covered=covered,
                old_start=start_a,old_end=end_a,new_start=start_b,new_end=end_b,
                drivers=parts,change=b['cost']-a['cost'] if usable else None,
                change_without_largest_day=robust_delta,
                old_largest_day_share=old_peak/max(a['cost'],1e-12),
                new_largest_day_share=new_peak/max(b['cost'],1e-12),
                old_largest_request=largest_linked_request(old),
                new_largest_request=largest_linked_request(new))


def reuse_groups(calls):
    groups = defaultdict(list)
    last = {}
    for c in calls:
        if c["ctx_used"]:
            groups["Context ≥100k" if c["ctx_used"] >= 100000 else "Context below 100k"].append(c)
        prev = last.get(c["cid"])
        last[c["cid"]] = c
        if not prev or not c["timed"] or not prev["timed"]:
            continue
        minutes = (c["ts"]-prev["ts"])/60
        if minutes <= 0:
            continue
        if (c["model"],c["slug"]) != (prev["model"],prev["slug"]):
            groups["After a model or effort switch"].append(c)
            continue
        groups["Unchanged model and effort"].append(c)
        for end, label in ((5,"Under 5 min"),(15,"5–15 min"),(30,"15–30 min"),
                           (60,"30–60 min"),(float("inf"),"60+ min")):
            if minutes < end:
                groups[label].append(c)
                break
    return groups


def cache_panel(calls, stats, agg):
    groups = reuse_groups(calls)
    rows, facts = [], []
    for name in ["Under 5 min","5–15 min","15–30 min","30–60 min","60+ min",
                 "Unchanged model and effort","After a model or effort switch",
                 "Context below 100k","Context ≥100k"]:
        subset = groups[name]
        if not subset:
            rows.append([name,0,"—","—","—"])
            continue
        s = agg(subset)
        reused = sum(c["cache_read"]>0 for c in subset)
        rows.append([name,f'{len(subset):,}',f"{reused/len(subset):.1%}",
                     f'{s["cache_hit_pct"]:.1f}%',f'{per(s,"fresh_in"):,.0f}'])
        if len(subset)>=10 and name in ("15–30 min","30–60 min","After a model or effort switch"):
            facts.append(f"{name} · {reused} of {len(subset)} follow-ups reused some input.")
    detail = table(["Follow-ups or context","Calls","Any reuse","Input reused","Fresh / call"],rows)
    detail += ('<p class="kpi-sub">Gaps compare successive recorded calls in the same chat with the same model '
               'and effort. They include processing time. A switch can coincide with a longer break. '
               'Context rows include first calls with recorded context size. These observations cannot '
               'establish an exact cache expiry time.</p>')
    upside=cache_upside(calls)
    detail = fold("Cache reuse after breaks and switches", detail)
    options=[[f"{row['share']:.0%} of size-bounded overlap",f"up to ${row['extra_savings']:,.2f}",
              f"{row['eligible_tokens']:,.0f} additional cached tokens"] for row in upside['scenarios']]
    detail += fold("Bounded cache-upside scenarios",table(
        ["Assumption","Estimated extra API-value saving","Extra cached input"],options)
        + f'<p class="kpi-sub">At most {upside["eligible_calls"]:,} follow-up calls have enough preceding logged context to bound possible overlap '
          f'({upside["eligible_tokens"]:,.0f} input tokens before the scenario share). Length overlap does not prove repeated text, '
          'and the provider may not cache all eligible tokens. These are upper-bound scenarios at saved token prices.</p>')
    if stats["cost"]:
        facts.insert(0,f'At your observed cache mix, the same budget covers about '
                     f'{stats["cost_uncached"]/stats["cost"]:.2f}× as much work as with no reuse. '
                     f'Estimated cost fell from ${stats["cost_uncached"]:,.2f} to ${stats["cost"]:,.2f}.')
    same = groups["Unchanged model and effort"]
    switched = groups["After a model or effort switch"]
    if min(len(same),len(switched)) >= 10:
        facts.append(f'In follow-ups, {agg(same)["cache_hit_pct"]:.1f}% of input was cached with unchanged '
                     f'settings versus {agg(switched)["cache_hit_pct"]:.1f}% after switches. Break length and '
                     'task differences may also matter.')
    return detail, facts


def no_cache_reference(calls,stats):
    """Advanced-only arithmetic comparing observed reads with all-fresh input."""
    scenarios=cache_scenarios(calls)
    rows=[[f'{pct}%',f'${cost:,.2f}',f'{cost-stats["cost"]:+,.2f}'] for pct,cost in scenarios]
    return fold('Reference arithmetic: if cached input were charged fresh',table(
        ['Assumed cached share','API value','Difference from observed'],rows)
        +'<p class="kpi-sub">Actual no-cache reference arithmetic only. It is not an attainable-savings forecast. '
          'Priced events and saved rates only.</p>')


def same_mix_model_scenarios(calls,rates,now,days=7,long_rates=None,threshold=272000):
    """Price one observed token-category mix at each saved model's rates."""
    group=[c for c in calls if now-days*DAY<c['ts']<=now]
    totals={k:sum(c[k] for c in group) for k in ('fresh_in','cache_read','out')}
    by_model=defaultdict(list)
    for call in group:by_model[call['slug']].append(call)
    rows=[]
    for slug,price in sorted(rates.items()):
        scenario=0.
        for c in group:
            tier=price if c['fresh_in']+c['cache_read']<=threshold else (long_rates or {}).get(slug)
            if tier is None:
                scenario=None
                break
            fresh,cached,output=tier
            scenario+=(c['fresh_in']*fresh+c['cache_read']*cached+c['out']*output)/1e6
        observed=by_model.get(slug,[])
        observed_value=(sum(c['cost'] for c in observed) if observed and all(c['known'] for c in observed) else None)
        rows.append(dict(model=slug,observed_calls=len(observed),observed_api_value=observed_value,
                         same_mix_api_value=scenario))
    return dict(days=days,token_mix=totals,rows=rows)
