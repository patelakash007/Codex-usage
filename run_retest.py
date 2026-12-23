#!/usr/bin/env python3
"""Small sequential Codex quota retest; never saves prompts or model replies."""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import account
import check_usage as usage

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'retests'


def prompt(tag,rows=600):
    lines=[]
    for i in range(rows):
        lines.append(f'batch={tag} row={i:04d} service=svc{i%7} region=r{i%4} requests={100+i%89} errors={i%11} latency_ms={12+i%987}')
    return ('Analyze only these synthetic service metrics. Do not use tools, read files, delegate work, or execute code. '
            'Give three useful checks for error-rate and latency anomalies, then a concise standard-library Python aggregation function. '
            'Keep the visible reply below 250 words.\n\n'+'\n'.join(lines))


def save(state):
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/('retest-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(state,indent=2))
    temp.replace(path)
    return path


def quota_snapshot(rpc,label):
    raw=rpc('account/rateLimits/read')
    meter=(raw.get('rateLimitsByLimitId') or {}).get('codex') or raw['rateLimits']
    q=usage.quota(meter)
    if not all(k in q for k in ('short','week','short_reset','week_reset')):
        raise RuntimeError('incomplete_meter')
    return dict(label=label,ts=time.time(),short=q['short'],week=q['week'],
                short_reset=q['short_reset'],week_reset=q['week_reset'],plan=q['plan'])


def one_call(model,round_no,effort,rpc,baseline,state,deadline,max_points,max_week_points,max_api_usd,known_threads):
    before=quota_snapshot(rpc,f'{model}/round-{round_no}/before')
    state['snapshots'].append(before);save(state)
    if time.time()>deadline:raise RuntimeError('time_budget_reached')
    if (abs(before['short_reset']-baseline['short_reset'])>30
            or abs(before['week_reset']-baseline['week_reset'])>30):
        raise RuntimeError('quota_reset_changed')
    if before['short']-baseline['short']>=max_points or before['short']>=80:
        raise RuntimeError('five_hour_quota_budget_reached')
    if before['week']-baseline['week']>=max_week_points or before['week']>=80:
        raise RuntimeError('weekly_quota_budget_reached')
    with tempfile.TemporaryDirectory(prefix='codex-usage-retest-') as work:
        cmd=['codex','exec','--ignore-user-config','--no-subagents','--skip-git-repo-check','--json',
             '-C',work,'-m',model,'-c',f'model_reasoning_effort="{effort}"',
             '-c','features.multi_agent=false','-']
        started=time.time()
        proc=subprocess.run(cmd,input=prompt(uuid.uuid4().hex[:12]),text=True,
                            capture_output=True,timeout=max(1,min(180,deadline-started)))
        ended=time.time()
    thread_id=None;tool_calls=0
    for line in proc.stdout.splitlines():
        try:event=json.loads(line)
        except ValueError:continue
        if event.get('type')=='thread.started':thread_id=event.get('thread_id')
        item=event.get('item') or {}
        if item.get('type') in ('command_execution','mcp_tool_call','web_search','collab_tool_call'):
            tool_calls+=event.get('type')=='item.started'
    calls,_,diag=usage.scan(usage.HOME)
    matched=[c for c in calls if c['cid']==thread_id and started-1<=c['ts']<=ended+1]
    unrelated=[c for c in calls if c['cid']!=thread_id and started-1<=c['ts']<=ended+1]
    new_unrelated=[c for c in calls if c['ts']>=state['started'] and c['cid'] not in known_threads and c['cid']!=thread_id]
    priced=all(c['known'] for c in matched)
    usage_row=usage.agg(matched)
    row=dict(model=model,round=round_no,reasoning=effort,started=started,ended=ended,
             elapsed_seconds=ended-started,return_code=proc.returncode,tool_calls=tool_calls,
             local_records_complete=not usage.incomplete(diag),unrelated_local_calls=len(unrelated),
             usage=dict(calls=usage_row['calls'],tokens=usage_row['total'],fresh=usage_row['fresh_in'],
                        cached=usage_row['cache_read'],output=usage_row['out'],thinking=usage_row['thinking'],
                        api_value=usage_row['cost'] if priced and matched else None),
             before=before)
    state['calls'].append(row);save(state)
    if usage.incomplete(diag):
        raise RuntimeError('local_usage_records_incomplete')
    if proc.returncode or not matched:
        raise RuntimeError('execution_or_usage_verification_failed')
    if any(c['slug']!=model or not c['model'].endswith(' · '+effort) for c in matched):
        raise RuntimeError('requested_model_or_reasoning_not_verified')
    if unrelated or new_unrelated:
        raise RuntimeError('overlapping_local_activity')
    if tool_calls:
        raise RuntimeError('unexpected_tool_activity')
    interval=[c for c in calls if c['ts']>=state['started']]
    if any(not c['known'] for c in interval):raise RuntimeError('unpriced_local_usage')
    total=sum(c['cost'] for c in interval)
    if total>max_api_usd:
        raise RuntimeError('api_value_budget_reached')
    after=[]
    for delay in (0,5,10):
        if delay:time.sleep(min(delay,max(0,deadline-time.time())))
        snapshot=quota_snapshot(rpc,f'{model}/round-{round_no}/after-{delay}s')
        after.append(snapshot);state['snapshots'].append(snapshot);save(state)
        if abs(snapshot['short_reset']-baseline['short_reset'])>30 or abs(snapshot['week_reset']-baseline['week_reset'])>30:
            raise RuntimeError('quota_reset_changed')
        if snapshot['short']-baseline['short']>=max_points or snapshot['short']>=80:
            raise RuntimeError('five_hour_quota_budget_reached')
        if snapshot['week']-baseline['week']>=max_week_points or snapshot['week']>=80:
            raise RuntimeError('weekly_quota_budget_reached')
    row['after']=after;save(state)
    known_threads.add(thread_id)
    return thread_id


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--models',required=True,help='Comma-separated model IDs; use two or more for a comparison')
    parser.add_argument('--reasoning',choices=('low','medium','high','xhigh','max'),default='high')
    parser.add_argument('--rounds',type=int,default=1)
    parser.add_argument('--max-calls',type=int,default=4)
    parser.add_argument('--max-five-hour-points',type=float,default=6)
    parser.add_argument('--max-weekly-points',type=float,default=6)
    parser.add_argument('--max-api-usd',type=float,default=2.0)
    parser.add_argument('--max-minutes',type=float,default=20)
    args=parser.parse_args()
    models=list(dict.fromkeys(part.strip() for part in args.models.split(',') if part.strip()))
    if len(models)<2:parser.error('Choose at least two models for a comparison')
    if args.rounds<1 or args.rounds>2 or len(models)*args.rounds>args.max_calls or args.max_calls>4:
        parser.error('Use 1–2 rounds and no more than four total calls')
    limits=(args.max_five_hour_points,args.max_weekly_points,args.max_api_usd,args.max_minutes)
    if any(not math.isfinite(value) for value in limits):
        parser.error('Retest limits must be finite numbers')
    if (args.max_five_hour_points<=0 or args.max_five_hour_points>6
            or args.max_weekly_points<=0 or args.max_weekly_points>6
            or args.max_api_usd<=0 or args.max_api_usd>2
            or args.max_minutes<=0 or args.max_minutes>20):
        parser.error('Retest bounds are at most 6 five-hour points, $2 API value, and 20 minutes')
    state=dict(schema_version=1,started=time.time(),reasoning=args.reasoning,models=models,rounds=args.rounds,
               limits=dict(max_calls=args.max_calls,max_five_hour_points=args.max_five_hour_points,
                           max_weekly_points=args.max_weekly_points,
                           max_api_usd=args.max_api_usd,max_minutes=args.max_minutes),snapshots=[],calls=[],status='running',
               method='Sequential isolated headless calls with before, immediate, and delayed account-meter readings. '
                      'Saved output contains usage metadata only; this CLI does not provide a verified speed-mode setting.')
    deadline=state['started']+args.max_minutes*60
    try:
        known_threads=set()
        with account.server() as rpc:
            baseline=quota_snapshot(rpc,'baseline');state['snapshots'].append(baseline);save(state)
            for round_no in range(1,args.rounds+1):
                for model in models:
                    thread_id=one_call(model,round_no,args.reasoning,rpc,baseline,state,deadline,
                                       args.max_five_hour_points,args.max_weekly_points,args.max_api_usd,known_threads)
                    known_threads.add(thread_id)
            state['status']='complete'
    except Exception as exc:
        state['status']='stopped'
        state['stop_reason']=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
    finally:
        state['finished']=time.time();path=save(state)
        print(f'{state["status"]}: saved aggregate retest record to {path}')


if __name__=='__main__':
    main()
