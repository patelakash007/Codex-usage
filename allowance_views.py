"""Plain-language, offline allowance cards. No scripts or model preferences."""
from html import escape as esc
import math
import allowance


def count(value):
    if value is None or not math.isfinite(value):
        return '—'
    if value <= 0:
        return '0'
    if value < 1:
        return '<1'
    if value < 10:
        return f'{value:.1f}'.rstrip('0').rstrip('.')
    return f'{value:,.0f}'


def tokens(value):
    for unit,scale in (('B',1e9),('M',1e6),('k',1e3)):
        if value>=scale:
            return f'{value/scale:.2f}{unit}'
    return count(value)


def note(text):
    return '<p class="kpi-sub">'+esc(text)+'</p>'


def _title(title,tag='Estimate'):
    return '<div class="row-between"><h3>'+esc(title)+'</h3><span class="pill pill-sun">'+esc(tag)+'</span></div>'


def remaining(data):
    models=[m for m in data['models'] if 'remaining_calls' in m]
    if not models:
        if not data.get('quality'):
            reason='Some phone usage records are out of sync. Work estimates are paused.'
        elif not data.get('live'):
            reason='Refresh to see your current limits and work estimate.'
        else:
            reason='There is not enough account history to estimate requests, messages, or chats yet.'
        return ('<div class="card allowance-intro">'+_title('How much more can I do right now?')+
                note(reason)+'</div>')
    controls=[]
    for i,m in enumerate(models):
        ident=f'remaining-model-{i}'
        control=(f'<input type="radio" name="remaining-model" id="{ident}"'+(' checked' if i==0 else '')+'>'+
                 f'<label for="{ident}">{esc(m["name"])}</label>')
        tighter='Five-hour' if m['tighter']=='short' else 'Weekly'
        messages=m.get('remaining_messages')
        main=(f'~{count(messages)} messages' if messages is not None else f'~{count(m["remaining_calls"])} AI requests')
        details=[f'{tighter} limit is tighter',f'~{count(m["remaining_calls"])} AI requests']
        details.append('includes helper requests' if m.get('message_mode')=='helper-inclusive'
                       else 'main model requests only')
        if m.get('remaining_chats') is not None:details.append(f'~{count(m["remaining_chats"])} typical chats')
        controls.append(control+f'<div class="remaining-panel"><div class="allowance-number">{esc(main)}</div>'+
                        note(' · '.join(details))+'</div>')
    return ('<div class="card allowance-intro">'+_title('How much more can I do right now?')+
            note('Choose a model and effort to estimate how many requests, messages, or chats fit. The tighter of the two current limits sets the estimate.')+
            '<div class="remaining-selector">'+''.join(controls)+'</div>'+
            note('Every model uses the same account limits. One message can trigger several AI requests.')+'</div>')


def overview_budget(data):
    available=[(key,data['remaining'].get(key)) for key in ('short','week')]
    if any(value is None for _,value in available):
        if not data.get('quality'):
            reason='Some phone usage records are out of sync. Usage still shows the activity we could read.'
        elif not data.get('live'):
            reason='Refresh to update your account limits and work estimates.'
        else:
            reason='There is not enough account history yet to estimate requests or messages.'
        return ('<div class="card allowance-intro">'+_title('Work remaining')+
                note(reason)+
                '</div>')
    key,value=min(available,key=lambda item:item[1])
    label='Five-hour' if key=='short' else 'Weekly'
    other='weekly' if key=='short' else 'five-hour'
    other_value=data['remaining']['week' if key=='short' else 'short']
    return ('<div class="card overview-budget">'+_title('Work remaining')+
            f'<div class="allowance-number">{value:.0%} <span>in the tighter {label.lower()} window</span></div>'+
            note(f'The other window has {other_value:.0%} left. Open Models for request, message, and chat estimates.')+
            '</div>')


def pace(data):
    p=data['pace']
    if not p:
        return ''
    days=p['days_left']
    period=(f'{days:.1f} days' if days>=1 else f'{days*24:.1f} hours')
    items=[]
    for m in data['models']:
        w=m['windows'].get('week')
        if not w or 'remaining_calls' not in w:
            continue
        number=w['remaining_calls']/max(1,days)
        unit='requests/day' if days>=1 else 'requests until reset'
        items.append('<div class="line"><span>'+esc(m['name'])+'</span><b>'+esc('~'+count(number)+' '+unit)+'</b></div>')
    return ('<div class="card allowance-intro">'+_title('A pace that lasts until the weekly reset')+
            note(f'About {p["remaining_points"]:.0f}% of the week remains, with {period} until reset. '
                 'Spread that work across the time left; the five-hour limit also applies.')+
            '<div class="allowance-pace">'+''.join(items)+'</div>'+note('Pick one row as an alternative pace; the rows do not add up to separate allowances.')+'</div>')


def _capacity_row(m,key):
    w=m['windows'].get(key)
    if not w:
        return ('<article class="allowance-tile unavailable"><h4>'+esc(m['name'])+'</h4>'+
                note(m['reason'] or 'No matching account reading for this window yet.')+
                note(f'{m["count"]:,} recorded requests')+'</article>')
    ref=w['reference']
    parts=[f'<article class="allowance-tile"><h4>{esc(m["name"])}</h4>',
           '<div class="allowance-number">~'+esc(count(w['calls']))+' <span>AI requests</span></div>']
    if w['messages'] is not None:
        mode='helpers included' if m.get('message_mode')=='helper-inclusive' else 'main model only'
        parts.append('<div class="line"><span>Typical messages · '+esc(mode)+'</span><b>~'+esc(count(w['messages']))+'</b></div>')
    if w['chats'] is not None:
        parts.append('<div class="line"><span>Typical chats</span><b>~'+esc(count(w['chats']))+'</b></div>')
    parts.append(note(f'{tokens(w["tokens"])} tokens at your usual mix · ${ref["api_budget"]:.2f} API-value reference'))
    parts.append(note(f'Based on {m["count"]:,} requests · ${m["average"]:.4f}/request at saved API prices · {m["cache_pct"]:.1f}% input reused'))
    parts.append(note(f'Reference matched through {allowance.local(ref["through"])} · {ref["calls"]:,} local requests'))
    parts.append('</article>')
    return ''.join(parts)


def capacity(data):
    if not data.get('quality'):
        return ('<div class="capacity-card">'+_title('How much work fits in each limit?')+
                note('Some phone usage records are out of sync. Usage still shows the activity we could read.')+
                '</div>')
    windows=[]
    for key,label in (('short','Five-hour allowance'),('week','Weekly allowance')):
        mix=data['mix'].get(key)
        summary=''
        if mix:
            summary=('<div class="capacity-mix"><strong>'+esc(label)+'</strong>'
                     '<div class="allowance-number">~'+esc(count(mix['calls']))+' <span>requests at your usual model mix</span></div>'+
                     note(f'{tokens(mix["tokens"])} tokens · {mix["supported"]:,} requests included · {mix["excluded"]:,} without usable estimates')+'</div>')
        rows=''.join(_capacity_row(m,key) for m in data['models'] if m['windows'])
        if not rows:
            rows=(note('Your requests are recorded, but there is not enough account history for this estimate.')
                  if data.get('models') else note('No AI requests in the last 30 days.'))
        windows.append(f'<div class="capacity-window capacity-{key}">{summary}<div class="allowance-grid">{rows}</div></div>')
    missing=[m for m in data['models'] if not m['windows']]
    unavailable=(''.join(note(m['name']+f' · {m["count"]:,} requests · '+(m['reason'] or 'No matching account reading')) for m in missing))
    if unavailable:
        unavailable='<div class="viz-sub"><h4>Models waiting for enough history</h4>'+unavailable+'</div>'
    return ('<div class="capacity-card">'+_title('How much work fits in each limit?')+
            note('Each model estimate uses its usual request size from the last 30 days. '
                 'All models share the same account limit.')+
            '<div class="capacity-selector" role="group" aria-label="Allowance period">'
            '<input type="radio" name="capacity-period" id="capacity-short"><label for="capacity-short">Five hours</label>'
            '<input type="radio" name="capacity-period" id="capacity-week" checked><label for="capacity-week">Weekly</label>'+
            ''.join(windows)+'</div>'+unavailable+
            note('Uses up to 30 days of phone records. Message estimates need 10 examples; chat estimates need 3. '
                 'Helper requests are included when enough examples are linked. Reused input still counts toward the limit.')+'</div>')


def workload(data):
    cards=[]
    for m in data['models']:
        if not m.get('fit'):
            continue
        short,week=m['windows']['short'],m['windows']['week']
        level='over' if m['fit']=='Over allowance' else ('near' if m['fit']=='Near allowance' else 'fits')
        cards.append(f'<article class="allowance-tile fit-{level}"><h4>{esc(m["name"])}</h4>'
                     f'<span class="fit-label">{esc(m["fit"])}</span>'
                     f'<div class="line"><span>Busiest five hours</span><b>~{short["peak_points"]:.0f}%</b></div>'
                     f'<div class="line"><span>Busiest seven days</span><b>~{week["peak_points"]:.0f}%</b></div>'
                     f'<div class="line"><span>All last-week calls on this model</span><b>~{week["last_week_points"]:.0f}%</b></div></article>')
    if not cards:
        return '<div class="viz-box">'+_title('Does my usual workload fit?')+note(data['headline'])+'</div>'
    return ('<div class="viz-box">'+_title('Does my usual workload fit?')+
            note(f'You recorded up to {data["volumes"]["short"]:,} calls in five hours and {data["volumes"]["week"]:,} in seven days. '
                 'Each row estimates that whole call count on one model at its own usual call size. '
                 '100% means one full allowance.')+
            '<div class="allowance-grid">'+''.join(cards)+'</div>'+
            note('Fits = below 85%; near = 85–100%; over = above 100%. '
                 'Models can need different numbers of calls to finish the same task.')+'</div>')


def chat_fit(data):
    parts=[]
    for m in data['models']:
        tiers=m.get('chat_tiers',[])
        if not tiers or not m['windows']:
            continue
        tiles=[]
        for tier in tiers:
            fits=''.join('<div class="line"><span>'+label+'</span><b>~'+esc(count(tier.get(key)))+'</b></div>'
                         for key,label in (('short','Per five hours'),('week','Per week')) if key in tier)
            tiles.append('<article class="allowance-tile"><h4>'+esc(tier['label'])+'</h4>'+
                         note(f'${tier["cost"]:.3f} API value')+fits+'</article>')
        parts.append('<div class="viz-sub"><h4>'+esc(m['name'])+'</h4>'+note(f'{m["chat_samples"]:,} recorded multi-turn chats')+
                     '<div class="allowance-grid chat-fit-grid">'+''.join(tiles)+'</div></div>')
    if not parts:
        return ''
    return '<div class="viz-box">'+_title('How many chats fit in one limit?')+''.join(parts)+note('Typical uses the median chat cost; heavy uses the 90th percentile; biggest uses the largest recorded chat. Mixed-model and unfinished chats are excluded.')+'</div>'


def context_costs(data):
    parts=[]
    for m in data['models']:
        if not m['windows'] or not m['contexts']:
            continue
        lines=[]
        for row in m['contexts']:
            if row['count']<10:
                continue
            points=' · '.join(f'10 calls ≈ {row[key]:.1f}% of '+label
                            for key,label in (('short','five hours'),('week','week')) if key in row)
            lines.append('<div class="context-row"><div class="line"><strong>'+esc(row['label'])+'</strong><b>'+esc(f'${row["average"]:.4f}/call')+'</b></div>'+
                         note(f'{row["count"]:,} calls · {points}')+'</div>')
        if lines:
            parts.append('<div class="viz-sub"><h4>'+esc(m['name'])+'</h4>'+''.join(lines)+'</div>')
    if not parts:
        return ''
    return '<div class="viz-box">'+_title('What do longer inputs cost?')+note('At your recorded cache and output mix. At least 10 calls per input-size group.')+''.join(parts)+'</div>'


def basis(data):
    parts=[]
    for slug,windows in sorted(data['references'].items()):
        lines=[]
        for minutes,label in ((300,'Five hours'),(10080,'Weekly')):
            ref=windows.get(minutes)
            if ref:
                lines.append('<div class="line"><span>'+label+'</span><b>'+esc(f'${ref["api_budget"]:.2f} API-value reference')+'</b></div>'+
                             note(f'{allowance.local(ref["start"])} to {allowance.local(ref["through"])} · '
                                  f'{ref["calls"]:,} local calls worth ${ref["api_value"]:.4f} · '
                                  f'{ref["points"]:.4f} account percentage points'))
        parts.append('<article class="allowance-tile"><h4>'+esc(slug)+'</h4>'+''.join(lines)+'</article>')
    return ('<div class="viz-box">'+_title('What the limits are worth at my recorded mix')+
            note('Each model has its own observed API-value reference, calculated as matching phone API value ÷ its account quota share × 100. '
                 'This is an estimate of equivalent work, not API credit or a promised dollar limit.')+
            '<div class="allowance-grid">'+''.join(parts)+'</div>'+
            note('Account shares combine effort levels and can include other devices. Phone logs cover this device. '
                 'Effort rows reuse the model reference with their own recorded call sizes; separate effort billing rates are not measured. '
                 'Outside activity, changed workloads and delayed reports can change these estimates. '
                 'References are refreshed from matching periods; no model multiplier is hardcoded.')+'</div>')


def value(stats,span,plan_usd):
    priced_note=(f'{stats["unpriced"]:,} requests have no reference price and are excluded.'
                 if stats['unpriced'] else 'All recorded requests have a reference price.')
    return ('<div class="viz-box">'+_title('What logged usage would cost','Estimate')+
            '<div class="allowance-grid"><article class="allowance-tile"><h4>Monthly plan fee for comparison</h4>'
            f'<div class="allowance-number">${plan_usd:g}</div></article>'
            '<article class="allowance-tile"><h4>Estimated price</h4>'
            f'<div class="allowance-number">${stats["cost"]:,.2f}</div>'+note(f'About {span:.1f} days of retained records')+'</article></div>'+
            note('Based on standard usage rates. This is a comparison, not your subscription bill.')+
            note(priced_note)+'</div>')


def markdown(data):
    lines=['## How far does one allowance go?',
           'Estimated full allowances at your recorded average call sizes, by model and effort. Calls are model response steps, not user messages.',
           '', '| Model and effort | Calls / 5h | Calls / week | Calls left now | Typical messages left |',
           '|---|---:|---:|---:|---:|']
    for m in data['models']:
        values=[count(m['windows'].get(key,{}).get('calls')) for key in ('short','week')]
        lines.append('| '+' | '.join([m['name'],*values,count(m.get('remaining_calls')),count(m.get('remaining_messages'))])+' |')
    lines+=['', 'Models share one allowance. Estimates pair phone API value with account model shares in matching periods. '
            'Account shares combine effort levels and may include other devices. Different tasks can require different call counts.',
            '', '## Does my usual workload fit?',
            f'Busiest recorded volume: {data["volumes"]["short"]:,} calls in five hours; {data["volumes"]["week"]:,} in seven days.',
            '', '| Model and effort | Peak 5h volume | Peak 7d volume | Estimated fit |',
            '|---|---:|---:|---|']
    for m in data['models']:
        if m.get('fit'):
            lines.append(f'| {m["name"]} | {m["windows"]["short"]["peak_points"]:.0f}% | {m["windows"]["week"]["peak_points"]:.0f}% | {m["fit"]} |')
    lines+=['', 'Each row projects the whole recorded call count onto one model at its own average call size. These are alternatives, not separate quotas.', '']
    return lines
