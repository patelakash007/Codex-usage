"""Aggregate-only estimates of how much recorded Codex work fits in an allowance.

References pair a model's phone API value with its decimal account quota share
over the same dates. They describe observations, not provider billing rules.
"""
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
import math
import statistics

DAY = 86400
WINDOWS = ((300, 'short'), (10080, 'week'))


def positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def local(ts):
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M')


def peak_count(calls, seconds):
    left = peak = 0
    for right, call in enumerate(calls):
        while left <= right and calls[left]['ts'] <= call['ts'] - seconds:
            left += 1
        peak = max(peak, right - left + 1)
    return peak


def references(calls, data, account_plan, now, quality=True):
    """Latest usable reference for each model/window; never mix models or dates."""
    if not quality or not data.get('scope') or account_plan in ('unknown', None):
        return {}
    ordered = sorted(calls, key=lambda c:c['ts'])
    times = [c['ts'] for c in ordered]
    periods = sorted(data.get('plan', {}).get('periods', []),
                     key=lambda p:(min(p['end'],p['asof']),p['start']), reverse=True)
    result = defaultdict(dict)
    for p in periods:
        cutoff = min(p['end'],p['asof'],now)
        if (p['minutes'] not in (300,10080) or p['plan'] != account_plan or not p['complete']
                or not positive(p.get('used')) or p['used'] >= 100 or cutoff <= p['start']
                or cutoff < now - 30*DAY or p['asof'] > now + 30):
            continue
        shares = p.get('groups',{}).get('model',{})
        if not shares or any(not isinstance(v,(int,float)) or not math.isfinite(v) or v < 0 for v in shares.values()):
            continue
        if abs(sum(shares.values())-p['used']) > .05:
            continue
        matching = defaultdict(list)
        for c in ordered[bisect_left(times,p['start']):bisect_left(times,cutoff)]:
            matching[c['slug']].append(c)
        for slug, points in shares.items():
            # Decimal account shares do not have the integer live meter's
            # ten-point comparison requirement. Ignore only negligible shares.
            if not positive(points) or points < .01 or p['minutes'] in result[slug]:
                continue
            group = matching[slug]
            if not group or any(not c['known'] or not positive(c['cost']) for c in group):
                continue
            cost = sum(c['cost'] for c in group)
            result[slug][p['minutes']] = dict(
                api_budget=100*cost/points, points_per_usd=points/cost,
                points=points, api_value=cost, calls=len(group),
                start=p['start'], through=cutoff, asof=p['asof'],
                plan=account_plan, periods=1,
                basis='Phone API value / account model quota share')
    return {slug:windows for slug,windows in result.items() if windows}


def _typical_units(calls, now):
    """Only completed, explicitly linked single-model turns and multi-turn chats."""
    turns, chats, linked_requests = defaultdict(list), defaultdict(list), defaultdict(list)
    for c in calls:
        if c.get('source') == 'Subagent / review':
            if c.get('root_interaction') is not None and c.get('root_user_linked'):
                linked_requests[c['root_interaction']].append(c)
                chats[c.get('root_thread',c['cid'])].append(c)
            continue
        chats[c.get('root_thread',c['cid'])].append(c)
        if c.get('interaction') and c.get('turn_complete') and c.get('interaction_has_user_message'):
            turns[(c['cid'],c['interaction'])].append(c)
        if c.get('root_interaction') is not None and c.get('root_user_linked'):
            linked_requests[c['root_interaction']].append(c)
    message_costs, chat_costs = defaultdict(list), defaultdict(list)
    helper_message_costs=defaultdict(list);helper_request_count=defaultdict(int)
    for group in turns.values():
        if (len({c['model'] for c in group}) == 1 and all(c['known'] for c in group)
                and now-30*DAY < max(c['ts'] for c in group) <= now):
            message_costs[group[0]['model']].append(sum(c['cost'] for c in group))
    for group in linked_requests.values():
        models={c['model'] for c in group}
        if (len(models)==1 and all(c['known'] and c.get('turn_complete') for c in group)
                and now-30*DAY < max(c['ts'] for c in group) <= now):
            model=next(iter(models))
            helper_message_costs[model].append(sum(c['cost'] for c in group))
            if any(c.get('is_helper') for c in group):helper_request_count[model]+=1
    for group in chats.values():
        if (len({c['model'] for c in group}) == 1 and all(c['known'] for c in group)
                and all(c.get('turn_complete') for c in group)
                and now-30*DAY < min(c['ts'] for c in group) <= max(c['ts'] for c in group) <= now
                and len({c.get('root_interaction',c.get('interaction')) for c in group
                         if (c.get('root_interaction') and c.get('root_user_linked')) or
                         (c.get('interaction') and c.get('interaction_has_user_message'))}) >= 2):
            chat_costs[group[0]['model']].append(sum(c['cost'] for c in group))
    modes={}
    chosen=defaultdict(list)
    for model in set(message_costs)|set(helper_message_costs):
        helpers=helper_message_costs.get(model,[])
        main=message_costs.get(model,[])
        if len(helpers)>=10 and helper_request_count.get(model,0):
            chosen[model]=helpers;modes[model]='helper-inclusive'
        else:
            chosen[model]=main
            modes[model]='main-only' if main else 'unavailable'
    return chosen, chat_costs, modes


def _live_remaining(q, key, now, live):
    value = q.get(key)
    reset = q.get(key+'_reset')
    if (not live or not isinstance(value,(int,float)) or not math.isfinite(value)
            or not 0 <= value <= 100 or not isinstance(reset,(int,float)) or reset <= now):
        return None
    return (100-value)/100


def analyze(calls, data, q, now, quality=True, live=False):
    refs = references(calls,data,q.get('plan','unknown'),now,quality)
    ordered = sorted((c for c in calls if now-30*DAY < c['ts'] <= now),key=lambda c:c['ts'])
    remaining = {key:_live_remaining(q,key,now,live) for _,key in WINDOWS}
    volumes = {'short':peak_count(ordered,18000), 'week':peak_count(ordered,7*DAY)}
    week_calls = sum(c['ts'] > now-7*DAY for c in ordered)
    grouped = defaultdict(list)
    for c in ordered:
        grouped[c['model']].append(c)
    message_samples, chat_samples, message_modes = _typical_units(calls, now)
    rows = []
    for name, group in sorted(grouped.items(),key=lambda item:(-len(item[1]),item[0])):
        slug = group[0]['slug']
        count = len(group)
        total = {k:sum(c[k] for c in group) for k in ('cost','total','fresh_in','cache_read','thinking','visible','out')}
        known = all(c['known'] for c in group)
        average = total['cost']/count if known else None
        messages, chats = message_samples[name], chat_samples[name]
        row = dict(name=name,slug=slug,count=count,known=known,average=average,
                   cost=total['cost'],tokens=total['total'],windows={},
                   cache_pct=100*total['cache_read']/max(1,total['fresh_in']+total['cache_read']),
                   thinking_pct=100*total['thinking']/max(1,total['out']),
                   recent_calls=sum(c['ts']>now-7*DAY for c in group),
                   message_samples=len(messages),chat_samples=len(chats),
                   median_message=statistics.median(messages) if len(messages)>=10 else None,
                   median_chat=statistics.median(chats) if len(chats)>=3 else None,
                   message_mode=message_modes.get(name,'unavailable'),reason=None)
        if not quality:
            row['reason']='Some phone records are missing'
        elif not known:
            row['reason']='No saved API price for some calls'
        elif count < 10:
            row['reason']='Fewer than 10 recorded calls'
        elif not positive(average):
            row['reason']='No priced usage to compare'
        else:
            for minutes,key in WINDOWS:
                ref = refs.get(slug,{}).get(minutes)
                if not ref:
                    continue
                budget = ref['api_budget']
                scale = budget/total['cost']
                full = dict(reference=ref, calls=count*scale,tokens=total['total']*scale,
                            fresh=total['fresh_in']*scale,cache=total['cache_read']*scale,
                            thinking=total['thinking']*scale,visible=total['visible']*scale,
                            messages=budget/row['median_message'] if row['median_message'] else None,
                            chats=budget/row['median_chat'] if row['median_chat'] else None,
                            peak_points=100*volumes[key]*average/budget,
                            last_week_points=100*week_calls*average/budget if key=='week' else None)
                if remaining[key] is not None:
                    full['remaining_api']=budget*remaining[key]
                    full['remaining_calls']=full['calls']*remaining[key]
                    full['remaining_messages']=full['messages']*remaining[key] if full['messages'] is not None else None
                    full['remaining_chats']=full['chats']*remaining[key] if full['chats'] is not None else None
                row['windows'][key]=full
            if not row['windows']:
                row['reason']='No matching account and phone usage yet'
        if all(key in row['windows'] and remaining[key] is not None for _,key in WINDOWS):
            key=min(('short','week'),key=lambda k:row['windows'][k]['remaining_calls'])
            row['tighter']=key
            row['remaining_calls']=row['windows'][key]['remaining_calls']
            row['remaining_messages']=row['windows'][key]['remaining_messages']
            row['remaining_chats']=row['windows'][key]['remaining_chats']
        row['chat_tiers']=[]
        if len(chats)>=3 and known:
            costs=sorted(chats)
            for label,cost in (('Typical chat',statistics.median(costs)),
                               ('Heavy chat',costs[max(0,math.ceil(.9*len(costs))-1)]),
                               ('Biggest recorded chat',costs[-1])):
                row['chat_tiers'].append(dict(label=label,cost=cost,
                    **{key:w['reference']['api_budget']/cost for key,w in row['windows'].items()}))
        row['contexts']=[]
        for low,high,label in ((0,50000,'Under 50k input'),(50000,100000,'50k–100k input'),
                               (100000,200000,'100k–200k input'),(200000,float('inf'),'200k+ input')):
            subset=[c for c in group if low<=c.get('ctx_used',c['fresh_in']+c['cache_read'])<high]
            if subset and known:
                avg=sum(c['cost'] for c in subset)/len(subset)
                row['contexts'].append(dict(label=label,count=len(subset),average=avg,
                    **{key:10*avg*w['reference']['points_per_usd'] for key,w in row['windows'].items()}))
        rows.append(row)

    # A mixed-model allowance has no one fixed API dollar cap: add model-specific
    # quota points first, then scale the observed mix to one full allowance.
    mix={}
    for minutes,key in WINDOWS:
        subset=[c for c in ordered if c['known'] and refs.get(c['slug'],{}).get(minutes)]
        points=sum(c['cost']*refs[c['slug']][minutes]['points_per_usd'] for c in subset)
        if quality and len(subset)>=10 and positive(points):
            mix[key]=dict(calls=100*len(subset)/points,
                          tokens=100*sum(c['total'] for c in subset)/points,
                          api_value=100*sum(c['cost'] for c in subset)/points,
                          supported=len(subset),excluded=len(ordered)-len(subset))
            if remaining[key] is not None:
                mix[key]['remaining_calls']=mix[key]['calls']*remaining[key]
    pace={}
    if remaining['week'] is not None:
        seconds=q['week_reset']-now
        pace=dict(days_left=seconds/DAY,remaining_points=100*remaining['week'],
                  points_per_day=100*remaining['week']/max(1,seconds/DAY),
                  label='per day' if seconds>=DAY else 'until reset')
    fit=[]
    for row in rows:
        if all(k in row['windows'] for _,k in WINDOWS):
            high=max(row['windows'][k]['peak_points'] for _,k in WINDOWS)
            label='Over allowance' if high>100 else ('Near allowance' if high>=85 else 'Fits recorded volume')
            row['fit']=label
            fit.append(row)
    return dict(models=rows,mix=mix,references=refs,remaining=remaining,pace=pace,
                volumes=volumes,week_calls=week_calls,call_count=len(ordered),
                period_days=30,quality=quality,live=live,
                today_calls=sum(datetime.fromtimestamp(c['ts']).date()==datetime.fromtimestamp(now).date() for c in ordered),
                helper_calls=sum(c.get('source')=='Subagent / review' for c in ordered),
                linked_messages=sum(len(v) for v in message_samples.values()),
                headline=('Some phone usage records are out of sync. Usage estimates are paused.' if not quality else
                          'Counts use your recorded call sizes. All models share the same allowance.'))


def export(data):
    rows=[]
    for m in data['models']:
        for minutes,key in WINDOWS:
            w=m['windows'].get(key)
            if not w:
                continue
            ref=w['reference']
            rows.append(dict(model=m['name'],window=key,sample_calls=m['count'],
                             mean_api_value=m['average'],full_calls=w['calls'],
                             full_tokens=w['tokens'],full_messages=w['messages'],full_chats=w['chats'],
                             message_sample_mode=m['message_mode'],
                             window_remaining_calls=w.get('remaining_calls'),
                             tighter_remaining_calls=m.get('remaining_calls'),
                             api_value_reference=ref['api_budget'],reference_calls=ref['calls'],
                             reference_points=ref['points'],reference_start=local(ref['start']),
                             reference_through=local(ref['through'])))
    return rows
