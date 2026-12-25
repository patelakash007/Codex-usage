"""Codex usage report. No prompts, account identifiers or chat text in output."""
import argparse, csv, fcntl, hashlib, io, json, math, os, re
import sqlite3, statistics, subprocess, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from html import escape as esc
from collections import defaultdict, Counter
import brief
import insights
import dashboard
import account
import plan
import allowance
import allowance_views
import telemetry
import activity_views
import forecasts
import billing
from account import live
from insights import table, fold, per

ROOT = Path(__file__).resolve().parent
HOME = Path(os.getenv("CODEX_HOME") or Path.home()/".codex")
DAY=86400

RATE_FILE=ROOT/'rates.json'
CONFIG=json.loads(RATE_FILE.read_text())
RATES=CONFIG['models']
LONG_RATES=CONFIG['long_models']
RATE_ID=hashlib.sha256(json.dumps([RATES,LONG_RATES,CONFIG['long_threshold']],sort_keys=True).encode()).hexdigest()[:12]
FIELDS=('input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens','total_tokens')
SOURCES={'codex-tui':'Terminal','codex_exec':'Scripted CLI','codex_rc_termux':'Termux Remote Control'}
_SCAN_KEYS=re.compile(
    rb'"(?:token_count|token_usage_record|turn_context|session_meta|'
    rb'task_started|task_complete|task_aborted|turn_aborted|'
    rb'user_message|response_item|item_completed|compacted)"'
)

def stamp(ts):
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')

def quota(raw):
    if not isinstance(raw,dict) or raw.get('limit_id',raw.get('limitId')) not in ('codex',None):
        return {}
    result={'plan':raw.get('plan_type') or raw.get('planType') or 'unknown'}
    for src in ('primary','secondary'):
        w=raw.get(src)
        if not isinstance(w,dict):continue
        try:
            value = w.get('used_percent',w.get('usedPercent'))
            if isinstance(value,bool):continue
            used=float(value)
            reset=int(w.get('resets_at',w.get('resetsAt')))
            minutes=int(w.get('window_minutes',w.get('windowDurationMins')))
            if not (0<=used<=100 and 0<reset<32503680000 and minutes>0):continue
            key={300:'short',10080:'week'}.get(minutes)
            if not key:continue
            if key in result:return {}
            result.update({key:used,key+'_reset':reset,key+'_min':minutes})
        except (TypeError,ValueError,OverflowError):
            continue
    return result if len(result)>1 else {}

def parse_usage(raw):
    if not all(k in raw for k in ("input_tokens","output_tokens","total_tokens")):
        raise ValueError("incomplete token count")
    values=tuple(raw.get(k,0) for k in FIELDS)
    if any(type(v)!=int or v<0 for v in values):
        raise ValueError('invalid count')
    i,h,o,r,t=values
    if h>i or r>o or i+o!=t:raise ValueError('token breakdown mismatch')
    return values

def record(ts,cid,src,m,e,nums,limits,writes=0,interaction=None):
    i,h,o,r,t=nums
    rates=LONG_RATES if i>CONFIG['long_threshold'] else RATES
    rate=None if writes else rates.get(m)
    a,b,d=[x/1e6 for x in (rate or (0,0,0))]
    return dict(ts=ts,cid=cid,source=src,slug=m,model=m+' · '+(e or 'unspecified'),timed=True,
                fresh_in=i-h,cache_read=h,out=o,thinking=r,visible=o-r,total=t,ctx_used=i,
                cost_fresh=(i-h)*a,cost_cache=h*b,cost_thinking=r*d,cost_visible=(o-r)*d,
                cost=(i-h)*a+h*b+o*d,cost_uncached=i*a+o*d,
                known=bool(rate),rates=rate,limits=limits,interaction=interaction,
                interaction_has_user_message=False,turn_complete=False)

EXCLUSIONS = {
    "fork inherited history skipped at explicit boundary",
    "forks without explicit history boundary",
    "other client files excluded",
}


def incomplete(diag):
    return any(count and key not in EXCLUSIONS for key, count in diag.items())


def _epoch_ms(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        return None
    return int(value*1000)


def _event_once(cid,event_type,payload,event,seen):
    item=payload.get('item') if isinstance(payload.get('item'),dict) else {}
    key=(cid,event_type,event.get('ordinal'),payload.get('turn_id'),item.get('id'),
         payload.get('started_at_ms'),payload.get('completed_at_ms'))
    if event.get('ordinal') is None:
        key+=(event.get('timestamp'),)
    if key in seen:
        return False
    seen.add(key)
    return True


def scan(home,activity=None):
    calls=[];seen=set();sessions={};diag=Counter();excluded=set()
    interaction_ids={};user_interactions=set();completed_interactions=set();aborted_interactions=set()
    parents={};turn_roots={};call_root_refs=[];event_root_refs=[];activity_events=[];activity_seen=set()

    def interaction_id(cid,turn_id):
        if not cid or not isinstance(turn_id,str) or not turn_id:return None
        key=(cid,turn_id)
        if key not in interaction_ids:interaction_ids[key]=len(interaction_ids)+1
        return interaction_ids[key]

    def add_activity(row,cid,root_turn):
        activity_events.append(row)
        event_root_refs.append((row,cid,root_turn))

    for directory in ('sessions','archived_sessions'):
        for f in sorted((home/directory).rglob('rollout-*.jsonl')):
            cid=None;src=None;model='unknown';effort=None;prev=(0,)*5
            active_turn=None;active_root=None;fork_start=None;skip_fork=False
            pending=None;compacted=False
            try:
                with f.open('rb') as stream:
                    for line in stream:
                        if not _SCAN_KEYS.search(line):
                            continue
                        try:
                            x=json.loads(line);p=x['payload'];kind=x['type']
                            # A fork can include the parent's session header in its inherited prefix.
                            if fork_start is not None and kind=='session_meta':
                                continue
                            if kind=='session_meta':
                                cid=p['id'];active_turn=None;active_root=None
                                parent=p.get('parent_thread_id')
                                if isinstance(parent,str) and parent:parents[cid]=parent
                                marker=p.get('subagent_history_start_ordinal')
                                if p.get('forked_from_id'):
                                    if isinstance(marker,int) and not isinstance(marker,bool) and marker>=0:
                                        fork_start=marker
                                        excluded.add(cid)
                                        diag['fork inherited history skipped at explicit boundary']+=1
                                    else:
                                        excluded.add(cid);skip_fork=True
                                        diag['forks without explicit history boundary']+=1
                                        break
                                source_meta=p.get('source')
                                subagent=(isinstance(source_meta,dict) and 'subagent' in source_meta
                                          or p.get('thread_source')=='subagent' or bool(parent))
                                src='Subagent / review' if subagent else SOURCES.get(p.get('originator'))
                                if not src:
                                    src={'cli':'Terminal','exec':'Scripted CLI'}.get(source_meta if isinstance(source_meta,str) else '')
                                if not src:
                                    excluded.add(cid);diag['other client files excluded']+=1;break
                                sessions.setdefault(cid,0)
                            elif skip_fork:
                                continue
                            elif (fork_start is not None and kind!='session_meta'
                                  and (not isinstance(x.get('ordinal'),int)
                                       or isinstance(x.get('ordinal'),bool)
                                       or x.get('ordinal')<fork_start)):
                                continue
                            elif kind=='token_usage_record':
                                # Independent cross-check only. Never add this second representation.
                                pending=None
                                if active_turn and p.get('turn_id')==active_turn and p.get('model'):
                                    pending=(active_turn,p['model'],p.get('usage'))
                            elif kind=='turn_context':
                                pending=None
                                model=p.get('model') or 'unknown';effort=p.get('effort')
                                turn_id=p.get('turn_id')
                                if isinstance(turn_id,str) and turn_id:
                                    active_turn=turn_id
                                    root_turn=p.get('root_turn_id')
                                    active_root=root_turn if isinstance(root_turn,str) and root_turn else turn_id
                                    turn_roots[(cid,turn_id)]=active_root
                            elif kind=='response_item' and p.get('type')=='message' and p.get('role')=='user':
                                turn_id=p.get('turn_id')
                                metadata=x.get('metadata') or {}
                                if not (isinstance(turn_id,str) and turn_id) and isinstance(metadata,dict):
                                    turn_id=metadata.get('turn_id')
                                if not (isinstance(turn_id,str) and turn_id):turn_id=active_turn
                                linked=interaction_id(cid,turn_id)
                                if linked is not None:user_interactions.add(linked)
                            elif kind=='event_msg' and p.get('type') in (
                                    'task_started','task_complete','task_aborted','turn_aborted','user_message'):
                                event_type=p.get('type');turn_id=p.get('turn_id')
                                explicit=isinstance(turn_id,str) and bool(turn_id)
                                if event_type=='task_started':
                                    active_turn=turn_id if explicit else None
                                    root_turn=p.get('root_turn_id')
                                    active_root=root_turn if isinstance(root_turn,str) and root_turn else active_turn
                                    if active_turn:turn_roots[(cid,active_turn)]=active_root
                                elif event_type=='user_message':
                                    linked=interaction_id(cid,turn_id if explicit else active_turn)
                                    if linked is not None:user_interactions.add(linked)
                                else:
                                    linked=interaction_id(cid,turn_id) if explicit else None
                                    root_turn=p.get('root_turn_id')
                                    if not isinstance(root_turn,str) or not root_turn:
                                        root_turn=turn_roots.get((cid,turn_id)) if explicit else active_root
                                    if explicit and isinstance(root_turn,str) and root_turn:
                                        turn_roots[(cid,turn_id)]=root_turn
                                    if _event_once(cid,event_type,p,x,activity_seen):
                                        start=_epoch_ms(p.get('started_at'));end=_epoch_ms(p.get('completed_at'))
                                        duration=p.get('duration_ms')
                                        if (isinstance(duration,bool) or not isinstance(duration,(int,float))
                                                or not math.isfinite(duration) or duration<0):
                                            duration=telemetry.valid_duration(start,end) if start is not None and end is not None else None
                                        else:
                                            duration=int(duration)
                                            if start is None or end is None or end<start or duration>31*DAY*1000:
                                                duration=None
                                        first=p.get('time_to_first_token_ms')
                                        if (isinstance(first,bool) or not isinstance(first,(int,float))
                                                or not math.isfinite(first) or first<0 or duration is None or first>duration):
                                            first=None
                                        add_activity(telemetry.EventRecord(
                                            kind='turn_complete' if event_type=='task_complete' else 'turn_aborted',
                                            source=src or 'unknown',interaction=linked,
                                            model=model+' · '+(effort or 'unspecified'),effort=effort,
                                            started_ms=start,completed_ms=end,duration_ms=duration,
                                            first_token_ms=int(first) if first is not None else None,
                                            error=bool(p.get('error'))),cid,root_turn)
                                    if event_type=='task_complete' and linked is not None:completed_interactions.add(linked)
                                    elif event_type in ('task_aborted','turn_aborted') and linked is not None:aborted_interactions.add(linked)
                                    if not explicit or active_turn==turn_id:active_turn=None;active_root=None
                            elif kind=='event_msg' and p.get('type')=='item_completed' and isinstance(p.get('item'),dict):
                                item=p['item'];turn_id=p.get('turn_id') or active_turn
                                linked=interaction_id(cid,turn_id) if isinstance(turn_id,str) and turn_id else None
                                root_turn=p.get('root_turn_id') or turn_roots.get((cid,turn_id))
                                start=p.get('started_at_ms');end=p.get('completed_at_ms')
                                duration=telemetry.valid_duration(start,end)
                                item_type=item.get('type')
                                if item_type=='ContextCompaction':
                                    if _event_once(cid,'checkpoint',p,x,activity_seen):
                                        add_activity(telemetry.EventRecord(kind='checkpoint',source=src or 'unknown',
                                            interaction=linked,started_ms=start if isinstance(start,int) else None,
                                            completed_ms=end if isinstance(end,int) else None,duration_ms=duration),cid,root_turn)
                                elif item_type in telemetry.TOOL_TYPES:
                                    if _event_once(cid,'tool',p,x,activity_seen):
                                        add_activity(telemetry.EventRecord(kind='tool',source=src or 'unknown',
                                            interaction=linked,started_ms=start if isinstance(start,int) else None,
                                            completed_ms=end if isinstance(end,int) else None,duration_ms=duration,
                                            category=telemetry.action_category(item),status=telemetry.normalize_status(item)),cid,root_turn)
                                elif item_type=='AgentMessage' and _event_once(cid,'text_item',p,x,activity_seen):
                                    n=p.get('content_token_count')
                                    add_activity(telemetry.EventRecord(kind='text_item',source=src or 'unknown',
                                        interaction=linked,started_ms=start if isinstance(start,int) else None,
                                        completed_ms=end if isinstance(end,int) else None,duration_ms=duration,
                                        output_tokens=n if isinstance(n,int) and not isinstance(n,bool) and n>=0 else None),cid,root_turn)
                            elif kind=='compacted':
                                compacted=True
                                if _event_once(cid,'checkpoint',p,x,activity_seen):
                                    linked=interaction_id(cid,active_turn) if active_turn else None
                                    add_activity(telemetry.EventRecord(kind='checkpoint',source=src or 'unknown',
                                        interaction=linked),cid,active_root)
                            elif kind=='event_msg' and p.get('type')=='token_count' and p.get('info'):
                                if not cid:raise ValueError
                                info=p['info'];cur=parse_usage(info['total_token_usage'])
                                if cur==prev:continue
                                last=parse_usage(info['last_token_usage'])
                                if (fork_start is not None and prev==(0,)*5 and cur!=last
                                        and all(a>=b for a,b in zip(cur,last))):
                                    nums=last
                                    prev=cur
                                else:
                                    nums=tuple(a-b for a,b in zip(cur,prev));prev=cur
                                    if nums!=last:
                                        diag['nonmatching cumulative counters']+=1
                                        nums=last
                                if not nums[-1] or (cid,cur) in seen:continue
                                ts=datetime.fromisoformat(x['timestamp'].replace('Z','+00:00')).timestamp()
                                seen.add((cid,cur));linked=interaction_id(cid,active_turn)
                                call=record(ts,cid,src,model,effort,nums,quota(p.get('rate_limits')),
                                            info['last_token_usage'].get('cache_write_input_tokens',0),linked)
                                call['after_compaction']=compacted
                                compacted=False
                                if pending and pending[0]==active_turn and model!='unknown':
                                    try:
                                        if parse_usage(pending[2])==nums:
                                            call['model_match']=model==pending[1]
                                    except (ValueError,TypeError,AttributeError):
                                        pass
                                pending=None
                                call['split_known']='reasoning_output_tokens' in info['last_token_usage']
                                call['is_helper']=src=='Subagent / review' or cid in parents
                                calls.append(call);call_root_refs.append((call,cid,active_root or active_turn))
                                sessions[cid]+=nums[-1]
                        except (ValueError,KeyError,TypeError,AttributeError,OverflowError):
                            diag['invalid usage records']+=1
            except OSError:
                diag['unreadable files']+=1

    # Newer clients write both compacted and a timed completion for one checkpoint.
    paired = Counter((cid, row.interaction) for row, cid, _ in event_root_refs
                     if row.kind == 'checkpoint' and row.completed_ms is not None)
    for row, cid, _ in event_root_refs:
        key = cid, row.interaction
        if row.kind == 'checkpoint' and row.completed_ms is None and paired[key]:
            paired[key] -= 1
            row.kind = 'paired_checkpoint'
    activity_events = [row for row in activity_events if row.kind != 'paired_checkpoint']

    def root_owner(cid):
        seen_threads=set()
        while cid in parents and cid not in seen_threads:
            seen_threads.add(cid);cid=parents[cid]
        return cid

    for call,cid,root_turn in call_root_refs:
        call['root_thread']=root_owner(cid)
        call['root_interaction']=(interaction_id(call['root_thread'],root_turn)
                                  if isinstance(root_turn,str) and root_turn else call.get('interaction'))
    user_roots=set()
    for (cid,turn_id),linked in interaction_ids.items():
        if linked not in user_interactions:continue
        root_turn=turn_roots.get((cid,turn_id),turn_id)
        user_roots.add(interaction_id(root_owner(cid),root_turn))
    for row,cid,root_turn in event_root_refs:
        row.root_interaction=(interaction_id(root_owner(cid),root_turn)
                              if isinstance(root_turn,str) and root_turn else row.interaction)

    state=home/'state_5.sqlite'
    if state.exists():
        try:
            db=sqlite3.connect(state.as_uri()+'?mode=ro',uri=True)
            try:
                indexed=dict(db.execute("select id,tokens_used from threads where originator in ('codex-tui','codex_exec','codex_rc_termux')"))
                mismatch=sum(sessions.get(k)!=v for k,v in indexed.items() if k not in excluded)
                if mismatch:diag['thread totals different from local index']+=mismatch
            finally:db.close()
        except sqlite3.Error:diag['index check unavailable']+=1
    for call in calls:
        turn=call['interaction']
        if turn is not None:
            call['interaction_has_user_message']=turn in user_interactions
            call['turn_complete']=turn in completed_interactions and turn not in aborted_interactions
        call['root_user_linked']=call.get('root_interaction') in user_roots
    if activity is not None:
        activity.clear()
        activity.update(schema_version=telemetry.SCHEMA_VERSION,
                        events=[row.row() for row in activity_events],user_roots=user_roots,
                        explicit_parent_sessions=sum(bool(v) for v in parents.values()),
                        linked_parent_sessions=sum(parent in sessions for parent in parents.values()))
    return sorted(calls,key=lambda c:c['ts']),len(sessions),diag

def agg(calls):
    fresh_in=cache_read=out=thinking=visible=total=0
    cost=cost_uncached=cost_fresh=cost_cache=cost_thinking=cost_visible=0
    unpriced=0
    for c in calls:
        fresh_in+=c['fresh_in']
        cache_read+=c['cache_read']
        out+=c['out']
        thinking+=c['thinking']
        visible+=c['visible']
        total+=c['total']
        cost+=c['cost']
        cost_uncached+=c['cost_uncached']
        cost_fresh+=c['cost_fresh']
        cost_cache+=c['cost_cache']
        cost_thinking+=c['cost_thinking']
        cost_visible+=c['cost_visible']
        if not c['known']:
            unpriced+=1
    return dict(fresh_in=fresh_in,cache_read=cache_read,out=out,thinking=thinking,
                visible=visible,total=total,cost=cost,cost_uncached=cost_uncached,
                cost_fresh=cost_fresh,cost_cache=cost_cache,cost_thinking=cost_thinking,
                cost_visible=cost_visible,calls=len(calls),
                cache_saved=cost_uncached-cost,
                cache_hit_pct=100*cache_read/max(1,fresh_in+cache_read),
                thinking_pct=100*thinking/max(1,out),unpriced=unpriced)

def groups(calls,key):
    buckets=defaultdict(list)
    for c in calls:buckets[key(c)].append(c)
    return {k:agg(v) for k,v in buckets.items()}

def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False,encoding='utf8') as f:
        try:
            f.write(data);f.flush();os.fsync(f.fileno());os.replace(f.name,path)
        finally:Path(f.name).unlink(missing_ok=True)

def load_csv(name):
    path=ROOT/name
    if not path.exists():return []
    with path.open(newline='') as f:return list(csv.DictReader(f,strict=True))

def write_csv(name,rows):
    if not rows:
        path=ROOT/name
        if name in ('cap_history.csv','quota_windows.csv','allowance_estimates.csv') and path.exists():
            save(path,path.read_text().partition("\n")[0]+'\n')
        return
    fields=list(dict.fromkeys(k for r in rows for k in r))
    f=io.StringIO()
    w=csv.DictWriter(f,fields,lineterminator='\n');w.writeheader();w.writerows(rows)
    save(ROOT/name,f.getvalue())


def append_unique(name,rows,identity):
    """Append dated aggregate observations without replacing earlier baselines."""
    saved=load_csv(name);known={tuple(str(row.get(k,'')) for k in identity) for row in saved}
    for row in rows:
        key=tuple(str(row.get(k,'')) for k in identity)
        if key not in known:
            saved.append(row);known.add(key)
    if saved:write_csv(name,saved)

def days_for(calls,now):
    days=groups(calls,lambda c:datetime.fromtimestamp(c['ts']).date().isoformat())
    d=datetime.fromtimestamp(calls[0]['ts']).date()
    end=datetime.fromtimestamp(now).date()
    while d<=end:
        days.setdefault(d.isoformat(),agg([]));d+=timedelta(days=1)
    return dict(sorted(days.items()))

def update_days(days,rate):
    saved={r['day']:r for r in load_csv('daily_history.csv')}
    for day,s in days.items():
        a=saved.get(day)
        if a and (int(a['calls'])>s['calls'] or int(a['total'])>s['total']):continue
        if (a and int(a['total'])==s['total'] and int(a['calls'])==s['calls']
                and str(a.get('rate',''))==str(rate)):continue
        if a:
            save(ROOT/'archive'/'days'/day/(str(time.time_ns())+'.json'),json.dumps(a,indent=2))
        saved[day]=dict(day=day,rate=rate,**s)
    write_csv('daily_history.csv',[saved[k] for k in sorted(saved)])

def dip_count(block, key):
    """Keep endpoints only if a different chat briefly shows an older reading.
    Never replace a recorded value. An unresolved fall invalidates the comparison.
    """
    peak = block[0]
    dips = 0
    pending = False
    for event in block[1:]:
        if event['limits'][key] < peak['limits'][key]:
            if peak['cid'] == event['cid'] or event['ts'] - peak['ts'] > 120:
                return None
            if not pending:
                dips += 1
            pending = True
        else:
            if pending and event['ts'] - peak['ts'] > 120:
                return None
            peak = event
            pending = False
    return None if pending else dips


def windows(calls,key):
    rows=[]; block=[]
    def close():
        if not block:return
        a,b=block[0],block[-1]
        values=[c['limits'][key] for c in block]
        drop=values[-1]-values[0]
        local=agg(block[1:])
        models=Counter(c['slug'] for c in block[1:])
        dominant,count=models.most_common(1)[0] if models else ('—',0)
        dips=dip_count(block,key)
        valid=dips==0 and drop>=10 and values[-1]<100 and not local['unpriced'] and local['cost']>0
        rows.append(dict(window=key,plan=a['limits']['plan'],minutes=a['limits'][key+'_min'],
                         first=stamp(a['ts']),last=stamp(b['ts']),reset=stamp(b['limits'][key+'_reset']),
                         start_used=values[0],end_used=values[-1],max_used=max(values),
                         points=round(drop,4),observations=len(block),usd=round(local['cost'],6),
                         per_point=round(local['cost']/drop,5) if valid else '',
                         model=dominant if count>=.8*len(block[1:]) else 'mixed',
                         brief_dips=dips if dips is not None else '',
                         status='comparable' if valid else 'quota increased' if dips is None else
                                'brief dip recovered' if dips else
                                'unpriced calls' if local['unpriced'] else 'insufficient or exhausted',
                         rate_id=RATE_ID))
    for c in calls:
        q=c['limits']
        if key not in q:
            close();block=[];continue
        if block:
            first=block[0]['limits']
            if (abs(first[key+'_reset']-q[key+'_reset'])>30 or first['plan']!=q['plan']
                or first[key+'_min']!=q[key+'_min'] or c['ts']>=first[key+'_reset']+30):
                close();block=[]
        block.append(c)
    close()
    return rows

def signals(rows):
    """Keep isolated differences separate from repeated changes."""
    notes = []
    for key, label in [('short','five-hour'),('week','weekly')]:
        subset = [r for r in rows if r['window']==key]
        if not subset:
            continue
        for prev, row in zip(subset, subset[1:]):
            if (row['first'] < prev['reset'] and row['reset'] != prev['reset']
                    and row['start_used'] < prev['end_used']):
                notes.append(f"The {label} allowance rose before the expected reset on {row['first'][:16]}. "
                             "This could be an early reset or an adjustment.")
        new = subset[-1]
        if not new['per_point'] or new['model']=='mixed':
            continue
        comparable = [r['per_point'] for r in subset if r['per_point'] and
                      all(r[k]==new[k] for k in ('model','plan','minutes','rate_id'))]
        if len(comparable) < 3:
            continue
        baseline = statistics.median(comparable[:-2]) if len(comparable)>=4 else None
        diffs = [v/baseline-1 for v in comparable[-2:]] if baseline else []
        if diffs and (min(diffs)>=.25 or max(diffs)<=-.25):
            notes.append(f"Two {label} periods showed a similar shift for {new['model']}. "
                         "Check other devices, workload and prices before assuming a limit change.")
        elif abs(comparable[-1]/statistics.median(comparable[:-1])-1)>=.25:
            notes.append(f"One {label} period differed for {new['model']}. Too early to tell why.")
    return notes


def changes(history,row):
    if not history:return []
    prev=history[-1];notes=[]
    if prev.get('scope') and row.get('scope') and prev['scope']!=row['scope']:
        return ["Account changed. Starting a separate quota comparison."]
    for field,label in [('plan','Plan'),('version','CLI version'),('short_min','Short period in minutes'),('week_min','Long period in minutes')]:
        if prev.get(field) and row.get(field) and str(row[field])!=str(prev[field]):
            notes.append(f"{label} changed from {prev[field]} to {row[field]}.")
    for field,name in [('models','Newly observed'),('catalog','New in model cache')]:
        if not prev.get(field) or not row.get(field):continue
        a=set(prev[field].split('|'));b=set(row[field].split('|'))
        if b-a:notes.append(name+' · '+', '.join(sorted(b-a)))
        if field=='catalog' and a-b:notes.append('No longer in model cache · '+', '.join(sorted(a-b)))
    if int(prev['total'])>row['total']:notes.append('Fewer tokens than the last check. Retained history may have changed.')
    if row['quality']=='complete' and prev.get('quality')=='complete':
        for field,label,threshold in [('cache_hit_pct','Local input reuse',3),('thinking_pct','Reasoning share of output',5)]:
            if prev.get(field):
                change=row[field]-float(prev[field])
                if abs(change)>=threshold:
                    notes.append(f"{label} changed by {change:+.1f} percentage points since the last check.")
        if prev.get('rate_id') and prev['rate_id']!=row['rate_id']:
            notes.append("Reference rates changed. Dollar comparisons restart here.")
    if not row['live'] or not row.get('scope') or row['quality']!='complete':return notes
    for key,label in [('short','5-hour'),('week','weekly')]:
        if key not in row:continue
        if (str(prev.get('live'))=='True' and prev.get('scope')==row['scope']
            and prev.get('plan')==row.get('plan') and prev.get(key+'_reset') and prev.get(key)!=''):
            if abs(int(prev[key+'_reset'])-row[key+'_reset'])>30:
                notes.append(f"The {label} reset time changed. Starting a fresh comparison.")
            elif float(prev[key])>row[key]:
                notes.append(f"More {label} quota is available. A reset or adjustment is possible.")
        for first,last,issue in _live_intervals([*history,row],key):
            if last!=len(history):continue
            start=history[first]
            movement=row[key]-float(start[key])
            spend=row['cost']-float(start['cost'])
            if issue=='no_tokens':
                notes.append(f"{label} usage rose without new phone tokens. Cloud Agents, another device or delayed reporting could explain it.")
            elif issue=='low_activity':
                notes.append(f"{label} usage rose by {movement:g} points with little recorded phone activity. Cloud Agents, delayed reporting or different model prices could explain it.")
            elif movement==0 and spend>=2:
                notes.append(f"Local value increased by ${spend:.2f} with a flat {label} meter. Check again for rounding or delayed updates.")

    return notes


def _live_intervals(history,key):
    """Yield the start and end indices and any reason to skip the estimate."""
    start=recent=None
    for i,row in enumerate(history):
        if (str(row.get("live"))!="True" or row.get("quality")!="complete"
            or not row.get("scope") or not row.get(key+"_reset")):
            start=recent=None
            continue
        if start is None:
            start=recent=i
            continue
        previous=history[i-1]
        used=float(row[key])
        if (previous.get('scope')!=row.get('scope')
            or any(str(history[start].get(k))!=str(row.get(k)) for k in ("plan",key+"_min","rate_id"))
            or abs(int(history[start][key+"_reset"])-int(row[key+"_reset"]))>30
            or used<float(previous[key]) or int(row["total"])<int(previous["total"])
            or int(row["unpriced"])!=int(previous["unpriced"])
            or float(row["cost"])<float(previous["cost"])):
            start=recent=i
            continue

        # Track the last five cents independently of ten-point estimate boundaries.
        cost=float(row['cost'])
        while recent<i and round(cost-float(history[recent]['cost']),9)>=.05:
            recent+=1
        base,issue=start,None
        if round(used-float(history[recent][key]),9)>=5:
            # Prefer the shortest span that explains the warning.
            while recent+1<i and round(used-float(history[recent+1][key]),9)>=5:
                recent+=1
            base,issue=recent,'low_activity'
        if (used>float(previous[key]) and int(row["total"])==int(previous["total"])
                and (not issue or base==i-1)):
            base,issue=i-1,'no_tokens'
        yield base,i,issue
        if issue:
            start=recent=i
        elif used-float(history[start][key])>=10:
            start=i


def live_comparisons(history):
    # A live sample is useful even when session logs have no meter events.
    points=[]
    for key in ("short","week"):
        last_saved=-1
        for first,last,issue in _live_intervals(history,key):
            if issue:
                # A split jump may have started just before the last estimate ended.
                if first<last_saved:
                    points.pop()
                    last_saved=-1
                continue
            start,row=history[first],history[last]
            used=float(row[key])
            drop=used-float(start[key])
            if drop<10 or used>=100:continue
            value=float(row["cost"])-float(start["cost"])
            if value>0:
                points.append(dict(window=key,start=start["timestamp"],end=row["timestamp"],points=drop,
                                   usd_per_point=round(value/drop,5),rate_id=row["rate_id"]))
                last_saved=last
    return points

def meter(q,key,now):
    if key not in q:return 'No reading'
    if q[key+'_reset']<=now:return 'Reading expired'
    return f"{100-q[key]:g}% left · reset {stamp(q[key+'_reset'])[:16]}"

def money(s):
    if s['calls'] and s['unpriced']==s['calls']:return '—'
    return f"${s['cost']:,.2f}"+(' *' if s['unpriced'] else '')

def bar(label,value,share,color='mint'):
    return (f'<div class="line"><span>{esc(label)}</span><b>{esc(value)}</b></div>'
            f'<div class="rail"><div class="{color}" style="width:{max(0,min(share,100)):.2f}%"></div></div>')

def summary_table(buckets):
    return table(['Period or source','Calls','Tokens','Fresh','Cached','Cache hit','Reasoning','Other output','API value'],
        [[name,f"{s['calls']:,}",f"{s['total']:,}",f"{s['fresh_in']:,}",f"{s['cache_read']:,}",
          f"{s['cache_hit_pct']:.1f}%",f"{s['thinking']:,}",f"{s['visible']:,}",money(s)] for name,s in buckets.items()])

def peak_usage(calls, seconds):
    left = 0
    value = 0
    best = (-1,0,0)
    for i,c in enumerate(calls):
        value += c['cost']
        while calls[left]['ts'] <= c['ts']-seconds:
            value -= calls[left]['cost']
            left += 1
        if value > best[0]:
            best = (value,left,i+1)
    return agg(calls[best[1]:best[2]])


def since_check(history):
    if len(history)<2:
        return 'No previous reading to compare yet.'
    a,b=history[-2:]
    if a.get("scope") and b.get("scope") and a["scope"]!=b["scope"]:
        return "Different account. Starting a new comparison."
    if a.get('quality')!='complete' and b.get('quality')=='complete':
        return 'Phone records now match. The previous check was incomplete.'
    if a.get('quality')!='complete' or b.get('quality')!='complete':
        return 'Some phone usage records are out of sync. Usage comparisons are paused.'
    tokens=int(b['total'])-int(a['total'])
    count=int(b['calls'])-int(a['calls'])
    if min(tokens,count)<0:
        return 'Fewer records on the phone. Earlier totals are kept.'
    if not tokens:
        return 'No new phone usage since the previous check.'
    change=f"Since {a['timestamp'][11:16] if a['timestamp'][:10]==b['timestamp'][:10] else a['timestamp'][5:16]} · {tokens:,} new phone tokens in {count:,} events"
    if b.get('rate_id')==a.get('rate_id') and int(b['unpriced'])==int(a['unpriced']):
        cost=float(b['cost'])-float(a['cost'])
        if cost>=0:
            change+=f" · about ${cost:.2f} at API prices" if cost>=.005 else " · under $0.01 at API prices"
    return change+'.'


def usage_outlook(data, account_plan, q):
    near=[label for k,label in (('short','five-hour'),('week','weekly')) if q.get(k,0)>=90]
    if near:
        return 'Little room left in the '+' and '.join(near)+' allowance.'
    done=[p for p in data.get('plan',{}).get('periods',[])
          if p['complete'] and p['plan']==account_plan and p['end']<=p['asof']
          and p['used'] is not None and p['used']>=0]
    if not done:
        return 'No complete past periods yet. Your usual pace is not available.'
    high=max(p['used'] for p in done)
    if high>=100:
        return 'At least one recorded period reached the limit.'
    if high>=85:
        return 'Your busiest recorded periods came close to the limit.'
    if len({p['minutes'] for p in done})<2:
        return 'Your recorded use stayed below the limit in the completed periods.'
    return f'Your recorded use stayed below both limits. Highest completed-period use was {high:.0f}%.'


def summary_status(history, alerts, analytics, q, is_live, now):
    if not any(k in q for k in ('short','week')):
        return 'No quota reading yet. Refresh online to check your limits.'
    if not is_live or any(q.get(k+'_reset',0)<=now for k in ('short','week')):
        return 'Using the last saved quota reading. Refresh for current limits.'
    if not history[-1].get('scope'):
        return 'Account not identified. Account comparisons are paused.'
    if history[-1]['quality']!='complete':
        return 'Some phone usage records are out of sync. Comparisons are paused.'
    if any(q.get(k,0)>=90 for k in ('short','week')):
        return usage_outlook(analytics,q.get('plan'),q)
    for phrase in ('Account changed','Cloud Agents','reset time changed','quota is available',
                   'flat ','Two ','One '):
        match=next((a for a in alerts if a.startswith(phrase) or (' '+phrase in a)),None)
        if match:
            return match
    return usage_outlook(analytics,q.get('plan'),q)


def model_peaks(calls, analytics, account_plan):
    """One row per model. Account quota is shared across effort levels."""
    observed = defaultdict(lambda: {300: [], 10080: []})
    for p in analytics.get('plan', {}).get('periods', []):
        if (p['plan'] != account_plan or not p['complete'] or p['used'] is None
                or p['used'] < 0 or p['minutes'] not in (300, 10080)):
            continue
        for model, value in p['groups'].get('model', {}).items():
            if 0 <= value <= p['used'] + .01:
                observed[model][p['minutes']].append(value)

    def peak(values):
        return f"{plan.pct(max(values))} ({len(values)})" if values else '—'

    models = set(observed) | {c['slug'] for c in calls}
    return [[model, peak(observed[model][300]), peak(observed[model][10080])]
            for model in sorted(models)]


def render(calls,days,now,n,diag,q,is_live,asof,version,history,rows,alerts,args,analytics,
           allowance_data=None,activity_data=None,forecast_data=None,bill_results=None):
    if activity_data is None:
        activity_data=telemetry.summarize(calls,[],())
        activity_data['all_calls']=len(calls)
    if forecast_data is None:
        forecast_data=forecasts.analyze(history,q,now,scope=analytics.get('scope'),live=is_live)
    s=agg(calls)
    priced=[c for c in calls if c['known']]
    ps=agg(priced)
    sources=groups(calls,lambda c:c['source'])
    bymodel=sorted(groups(calls,lambda c:c['model']).items())
    weekly=insights.weekly_comparison(calls,now,agg,complete=not incomplete(diag))
    week=[c for c in calls if c['ts']>now-7*DAY]
    old=[c for c in calls if now-14*DAY<c['ts']<=now-7*DAY]
    month=[c for c in calls if c['ts']>now-30*DAY]
    periods={'Last 5 hours':agg([c for c in calls if c['ts']>now-18000]),'Last 7 days':agg(week),
             'Last 30 days':agg(month),'All retained':s}
    span=max(1,(now-calls[0]['ts'])/DAY)
    pace=periods['Last 30 days']['cost']*30/min(30,span)
    completed=list(days.values())[:-1]
    active=[v['cost'] for v in completed if v['calls']]
    peak=max(days,key=lambda k:days[k]['cost'])
    peaks={"Busiest 5 hours":peak_usage(calls,18000),"Busiest 7 days":peak_usage(calls,7*DAY)}
    model_html,shifts=insights.model_tables(calls,now,agg,old,week,span>=14 and not incomplete(diag),bymodel)
    _,reuse=insights.cache_panel(priced,ps,agg)
    account_plan=q.get('plan','unknown')
    headroom=plan.headroom(analytics,account_plan)
    if allowance_data is None:
        allowance_data=allowance.analyze(calls,analytics,q,now,quality=not incomplete(diag),live=is_live)
    peak_rows=model_peaks(calls,analytics,account_plan)
    peak_intro=("Highest share of each allowance used by each model, across all effort levels. "
                "Numbers in parentheses count reported periods, including partial dates. "
                "A dash means the account supplied no usable breakdown.")
    change_rows=[]
    model_change_rows=[]
    observations=[]
    if weekly['usable']:
        before,after=weekly['old'],weekly['new']
        observations.append(f"Last seven days · {money(after)} in API value, previously {money(before)}. "
                            f"Activity went from {before['calls']:,} to {after['calls']:,} events. "
                            f"Cache reuse went from {before['cache_hit_pct']:.1f}% to {after['cache_hit_pct']:.1f}%.")
        if not before['unpriced'] and not after['unpriced'] and after['calls']:
            change_rows=weekly['drivers']
            week_old_calls=[c for c in calls if weekly['old_start']<=c['ts']<weekly['old_end']]
            week_new_calls=[c for c in calls if weekly['new_start']<=c['ts']<=weekly['new_end']]
            model_change_rows=insights.model_contributors(week_old_calls,week_new_calls,agg)
            old_helper=sum(bool(c.get('is_helper')) for c in week_old_calls)
            new_helper=sum(bool(c.get('is_helper')) for c in week_new_calls)
            observations.append(f"Per call: fresh input {before['fresh_in']/max(1,before['calls']):,.0f} → "
                                f"{after['fresh_in']/max(1,after['calls']):,.0f} tokens; cache reuse "
                                f"{before['cache_hit_pct']:.1f}% → {after['cache_hit_pct']:.1f}%; thinking "
                                f"{before['thinking']/max(1,before['calls']):,.0f} → {after['thinking']/max(1,after['calls']):,.0f} tokens; "
                                f"other output {before['visible']/max(1,before['calls']):,.0f} → "
                                f"{after['visible']/max(1,after['calls']):,.0f} tokens. Helper calls {old_helper} → {new_helper}.")
            if change_rows:
                observations.append(f"Value change reconciles to {weekly['change']:+.2f} USD. Average API value per call went from "
                                    f"${per(before,'cost'):.4f} to ${per(after,'cost'):.4f}; the largest measured contributor was "
                                    f"{change_rows[0][0]} ({change_rows[0][1]:+.2f} USD).")
                robust=weekly['change_without_largest_day']
                if robust is not None:
                    state='remains' if robust==0 or (robust>0)==(weekly['change']>0) else 'does not remain'
                    observations.append(f"After removing the largest-cost day in each window, the direction {state} "
                                        f"({robust:+.2f} USD). The busiest day was {weekly['new_largest_day_share']:.0%} of the current week's API value.")
                request=weekly['new_largest_request']
                if request['largest_api_value'] is not None:
                    relation=('at least as large as' if request['largest_api_value']>=max(0,weekly['change'])
                              else 'smaller than')
                    observations.append(f"The largest linked request was ${request['largest_api_value']:.2f} "
                                        f"({request['share_pct']:.1f}% of current-week local API value; "
                                        f"{request['priced_requests']:,} priced requests linked). Its value was {relation} "
                                        f"the ${max(0,weekly['change']):.2f} net increase. This is a size comparison, "
                                        "not proof that the request caused the change or matched prior work.")
    elif not weekly['comparable']:
        observations.append("A matched seven-day comparison needs complete coverage of both full windows.")
    else:
        observations.append("Weekly API-value comparison is unavailable because one window contains unpriced calls.")
    previous=history[-2] if len(history)>1 else {}
    historical=signals(rows)
    if (history[-1].get("quality")=="complete" and previous.get('total')!=str(s['total'])
            and history[-1].get('scope') and previous.get('scope')==history[-1]['scope']):
        alerts.extend(v for v in historical if v.startswith(('One ','Two ')) and not any(v in (r.get('alerts') or '') for r in history[-6:-1]))
    unknown=sorted({c['slug'] for c in calls if not c['known']})
    coverage=[]
    if unknown:
        coverage.append(f"* API estimates exclude {s['unpriced']} unpriced events · "+', '.join(unknown)+'. All tokens are counted.')
        if previous and int(previous.get('unpriced') or 0)<s['unpriced']:
            alerts.append('Some new activity has no API price. Token totals still include it.')
    coverage.extend(f"{v} {k}" for k,v in diag.items() if v)
    if incomplete(diag):
        alerts.append("Some phone usage records are out of sync. Usage comparisons are paused.")
    if ps['cost']:
        output_share=(ps['cost_visible']+ps['cost_thinking'])/ps['cost']
        observations.append(f"Output was {ps['out']/ps['total']:.2%} of priced tokens and {output_share:.1%} of estimated value.")
    delta=since_check(history)
    status=summary_status(history,alerts,analytics,q,is_live,now)
    mode="Checked" if is_live else "Saved reading"
    intro=f"Codex · {account_plan.title()} · {mode} {asof} local"
    if asof=="unavailable": intro=f"Codex · {account_plan.title()} · Quota unavailable"
    limits=[f"{label} {meter(q,k,now)}" for k,label in [('short','5h'),('week','Weekly')]]
    comparison=(f"At the recent pace, 30 days of logged use would cost about ${pace:.2f} at standard usage rates · based on {min(30,span):.1f} days")
    if s['unpriced']:
        comparison+=f" · {s['unpriced']} requests have no reference price"
    if args.paid_inr:
        comparison+=f" · {pace*args.inr_per_usd/args.paid_inr:.2f}× ₹{args.paid_inr:g} at ₹{args.inr_per_usd:g}/USD"
    if periods['Last 30 days']['unpriced']==periods['Last 30 days']['calls']:
        comparison="No priced usage in the last 30 days, so a monthly comparison is unavailable."
    totals=f"{s['calls']:,} AI requests · {s['cache_hit_pct']:.1f}% input reused · {money(s).replace(' *','')} API price"
    if s['unpriced']:
        totals+=' (priced events only)'
    summary=[' · '.join(limits),status,delta,totals,comparison]
    labels={'fresh_in':'Uncached input','cache_read':'Cached input','thinking':'Reasoning','visible':'Other output'}
    breakdown=[(label,s[k],s['cost_'+ck],color) for (k,label),ck,color in zip(labels.items(),
               ('fresh','cache','thinking','visible'),('mint','blue','pink','amber'))]
    notes=list(dict.fromkeys(a for a in alerts if a!=status))
    about=f"Updated {stamp(now)} local · CLI {version} · {n} sessions · {len(calls):,} events"
    caveat="API value estimates what the priced tokens would cost at reference rates. Your bill and quota can differ."
    cache_note=(f"Without caching, the priced work would cost about ${ps['cost_uncached']:,.2f} instead of "
                f"${ps['cost']:,.2f}. That saves an estimated ${ps['cache_saved']:,.2f} at API prices "
                f"({ps['cost_uncached']/ps['cost']:.2f}× as much work per dollar).") if ps['cost'] else "No priced work to compare."
    reset_note=f"Extra quota resets available · {q['reset_credits']}" if 'reset_credits' in q else ''
    md=['# '+intro,*['- '+line for line in summary],'','## Usage by period',about,'',*coverage,'',
        '| Period | Events | Fresh | Cached | Thinking | Other output | Tokens | Cache | API value |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|',
        *[f"| {label} | {v['calls']:,} | {v['fresh_in']:,} | {v['cache_read']:,} | {v['thinking']:,} | {v['visible']:,} | {v['total']:,} | {v['cache_hit_pct']:.1f}% | {money(v)} |" for label,v in {**periods,**peaks}.items()],
        '', '## What changed',*['- '+v for v in notes+observations],
        '', '## Will my usual work fit?',*['- '+v for v in headroom],
        '', 'The models share your allowance. Past use cannot guarantee how many more tasks will fit.',
        '',peak_intro,'','| Model | Peak 5h share | Peak weekly share |','|---|---:|---:|',
        *['| '+' | '.join(row)+' |' for row in peak_rows],
        '', '## Value and cache',cache_note,caveat,'',
        *[f"- {label} · {count:,} tokens (${cost:.2f})" for label,count,cost,_ in breakdown],
        f"- Thinking · {s['thinking_pct']:.1f}% of {s['out']:,} output tokens",
        *['- '+r for r in reuse[1:]],'','## Account history',reset_note,
        *['- '+v for v in plan.highlights(analytics)+historical if v not in alerts]]
    lifetime=analytics.get('usage',{}).get('summary',{}).get('lifetimeTokens')
    if lifetime is not None:
        md.append(f"- {lifetime:,} lifetime account tokens. Phone totals can overlap.")
    for heading,group in [('Sources on this phone',sources.items()),('Model and effort',bymodel)]:
        md+=['','## '+heading,'','| Name | Events | Tokens | Cache | Thinking | API value |','|---|---:|---:|---:|---:|---:|']
        for label,v in group:
            md.append(f"| {label} | {v['calls']} | {v['total']:,} | {v['cache_hit_pct']:.1f}% | {v['thinking']:,} | {money(v)} |")
    for minutes in (300,10080):
        latest=plan.latest(analytics,minutes)
        if latest:
            md+=['',f"## {plan.WINDOW[minutes]} · account share by model",
                 f"From {plan.local(latest['start'])} to {plan.local(min(latest['end'],latest['asof']))} local · {plan.status(latest)}",
                 '',*[f"- {k} · {plan.pct(v)}" for k,v in sorted(latest['groups'].get('model',{}).items())]]
    md+=['','[Dashboard](report.html) · [Guide](README.md)','']
    capacity_md=allowance_views.markdown(allowance_data)
    # Practical estimates lead the model section; retain observed peak shares as
    # history rather than presenting them as model capacity.
    insert=md.index('## Will my usual work fit?')
    md[insert:insert]=capacity_md+['']

    def bullets(seq):
        return '<ul>'+''.join('<li>'+esc(item)+'</li>' for item in seq)+'</ul>' if seq else ''
    def card(title,body,anchor,view='advanced'):
        return (f'<div class="view-panel view-{view}">'+dashboard.heading(anchor,title)+
                '<div class="panel">'+body+'</div></section></div>')
    def paragraph(value):
        return '<p>'+esc(value)+'</p>' if value else ''

    doc=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Codex · Usage report</title>',
         dashboard.header(account_plan.title(), datetime.fromtimestamp(now).astimezone().strftime('%d %b %Y · %H:%M %Z'),
                          f'{len(calls):,} AI requests recorded')]
    meters=''
    for key,label in [('short','5 hours'),('week','Weekly')]:
        remaining=100-q[key] if key in q and q[key+'_reset']>now else 0
        meters+=dashboard.quota_card(label,meter(q,key,now),remaining)
    checked=('Live quota check · ' if is_live else 'Saved quota check · ')+asof+' local'+(' · '+reset_note if reset_note else '')
    if asof=="unavailable": checked="Quota unavailable"
    pace_value='—' if not periods['Last 30 days']['cost'] else f"${pace:,.2f}"
    stats=[('AI requests today',f"{allowance_data['today_calls']:,}"),
           ('AI requests · 7 days',f"{periods['Last 7 days']['calls']:,}"),
           ('Repeat input reused',f"{s['cache_hit_pct']:.1f}%"),
           ('Priced API value',money(s))]
    forecast_lines=forecasts.messages(forecast_data)
    forecast_html=('<div class="viz-sub"><strong>Until reset</strong>'+bullets(forecast_lines)+'</div>'
                   if any(row.get('available') for row in forecast_data.values()) else '')
    ranges=brief.periods(calls,now,q,agg)
    overview_extra=(brief.today(calls,now,ranges,agg,not incomplete(diag))+
                    allowance_views.overview_budget(allowance_data)+forecast_html)
    if s['unpriced']:
        overview_extra+='<p class="kpi-sub">'+esc(coverage[0])+'</p>'
    doc.append('<div class="view-panel view-overview">'+dashboard.overview(
        meters,status,checked,delta,totals,comparison,stats,extra=overview_extra)+'</div>')
    change_html=''
    if change_rows:
        change_html=fold('What drove the weekly change?',
            table(['Measured component','Contribution to API-value change'],[[k,f"{v:+.2f} USD"] for k,v in change_rows])+
            fold('Model and effort totals (mix plus workload)',
                 table(['Model and effort','Earlier calls','Recent calls','API-value change'],model_change_rows)+
                 paragraph('These totals reconcile by model/effort but combine call volume and task-size changes. They do not isolate model price or quality.'))+
            paragraph('The contribution components reconcile to the total API-value change.'))
    recent=[]
    if (len(history)>1 and history[-1]['quality']=='complete' and previous.get('quality')=='complete'
            and previous.get('scope')==history[-1].get('scope')):
        count=s['calls']-int(previous['calls'])
        if count>0 and count<=len(calls) and sum(c['total'] for c in calls[-count:])==s['total']-int(previous['total']):
            part=calls[-count:]
            subset=agg(part)
            recent.append(f"Since {previous['timestamp'][:16]}, cache covered {subset['cache_hit_pct']:.1f}% of new input. "
                          f"Thinking made up {subset['thinking_pct']:.1f}% of new output.")
    if recent:
        md.insert(md.index('## What changed')+1,'- '+recent[0])
    activity_intro=(f"Today: {allowance_data['today_calls']:,} AI requests. "
                    f"In the last 30 days, this phone recorded {allowance_data['linked_messages']:,} completed messages "
                    f"and {allowance_data['helper_calls']:,} helper/review requests.")
    if weekly['usable']:
        weekly_summary='A seven-day comparison is available below.'
    elif not weekly['comparable']:
        weekly_summary='Phone logs do not cover both full weeks, so the comparison is paused.'
    else:
        weekly_summary='A week-to-week price comparison needs saved prices for every request.'
    weekly_detail=fold('Week-to-week details',bullets(observations)+change_html) if observations or change_html else ''
    usage_notes=[item for item in notes if 'out of sync' not in item]
    doc.append(card('Recent usage',paragraph(activity_intro)+paragraph(weekly_summary)+bullets(recent+usage_notes)+weekly_detail+
                    paragraph('Cloud Agents and other devices use the account allowance but do not appear in this phone’s logs.'),'changes','usage'))
    peak5=insights.max_count(calls,18000)
    peak7=insights.max_count(calls,7*DAY)
    sims=[]
    for name,v in bymodel:
        if v['calls']<10 or v['unpriced']:
            sims.append([name, 'Missing price' if v['unpriced'] else 'Under 10 events', '—', '—', '—'])
            continue
        avg=per(v,'cost')
        sims.append([name,f"${avg:.4f}",f"${avg*len(week):.2f}",f"${avg*peak5:.2f}",f"${avg*peak7:.2f}"])
    simulation=fold('What if I used one model?',paragraph(f"Your peak was {peak5} events in five hours and {peak7} in seven days. "
        "The estimates use each model’s average API value at this volume, with at least ten priced events. "
        "Different models can need different numbers of calls to complete a task.")+
        table(['Model','Per event','Last 7 days','Peak 5h','Peak 7d'],sims))
    cost_table=table(["Model and effort","Fresh","Cached","Thinking","Other output","Savings"],
                [[name,*[f"${v[k]:.3f}" if not v['unpriced'] else "—" for k in
                     ("cost_fresh","cost_cache","cost_thinking","cost_visible","cache_saved")]] for name,v in bymodel])
    history_note='Reported periods have gaps. ' if analytics.get('plan',{}).get('coverage') is False else ''
    model_mix_items=[(name, v['cost'], v['calls'], v['thinking'], v['visible']) for name, v in bymodel]
    model_mix_html=dashboard.model_mix_visual(model_mix_items, s['cost'], s['calls'])
    observed_account=fold('Observed account use',bullets(headroom)+paragraph(history_note)+plan.model_usage(analytics)+
                          paragraph(peak_intro)+table(['Model','Peak 5h share','Peak weekly share'],peak_rows))
    local_model_usage=fold('Local usage by model',summary_table(dict(bymodel))+cost_table)
    model_detail=fold('Model use and price details',model_mix_html+observed_account+simulation+local_model_usage)
    model_main=activity_data.get('profiles_html','')+allowance_views.remaining(allowance_data)
    if allowance_data.get('quality'):
        model_main+=(allowance_views.pace(allowance_data)+allowance_views.capacity(allowance_data)+
                     allowance_views.workload(allowance_data)+allowance_views.chat_fit(allowance_data)+
                     allowance_views.context_costs(allowance_data))
    doc.append(card('Models and limits',model_main,'models','models'))
    bars=''.join(bar(label,f"{count:,} · ${cost:.2f}",100*count/max(1,s['total']),color)
                 for label,count,cost,color in breakdown)
    cache_gauge_html=dashboard.cache_gauge(s['cache_hit_pct'], s['cost'], s['cost_uncached'], s['cache_saved'])
    daily_bars_html=dashboard.daily_bars(sorted(days.items()))
    cum_chart_html=dashboard.cumulative_value_chart([(d, v['cost']) for d, v in sorted(days.items())], plan_cost=args.plan_usd)
    same_mix=insights.same_mix_model_scenarios(calls,RATES,now,long_rates=LONG_RATES,threshold=CONFIG['long_threshold'])
    same_mix_html=fold('Same seven-day token mix at saved model prices',
        table(['Model','Observed calls','Observed API value','Same token mix API value'],
              [[r['model'],r['observed_calls'],money({'calls':1,'unpriced':0,'cost':r['observed_api_value'] or 0})
                if r['observed_api_value'] is not None else '—',f"${r['same_mix_api_value']:.2f}" if r["same_mix_api_value"] is not None else "—"] for r in same_mix['rows']])+
        paragraph('Hypothetical price arithmetic using the last seven days of token categories, held fixed. It does not move account quota, '
                  'task quality, or actual observed work to that model. Observed API value uses that model’s own recorded calls.'))
    bill_html=''.join(billing.html(row) for row in (bill_results or []))
    value_detail=fold('Price and input reuse details',bars+
                      paragraph('Reasoning is part of output. Other output includes tool calls.')+
                      bullets(reuse[1:])+cache_gauge_html)
    value_main=allowance_views.value(s,span,args.plan_usd)+bill_html+value_detail
    doc.append(card('Estimated price of logged use',value_main,'value','value_limits'))
    month_buckets=defaultdict(list);week_buckets=defaultdict(list)
    for c in calls:
        d=datetime.fromtimestamp(c['ts']).date()
        month_buckets[f"{d.year:04d}-{d.month:02d}"].append(c)
        week_buckets[(d-timedelta(days=d.weekday())).isoformat()].append(c)
    months={k:agg(v) for k,v in month_buckets.items()}
    weeks={k:agg(v) for k,v in week_buckets.items()}
    av=statistics.mean(v['cost'] for v in completed) if completed else 0
    stats=(f"Before today · {len(active)} active dates, {len(completed)-len(active)} without calls. "
           f"Daily mean ${av:.2f} · median active day ${statistics.median(active) if active else 0:.2f}. First day may be partial.")
    daybars=''.join(bar(d,f"{v['calls']} events · {money(v)}",100*v['cost']/max(.00001,days[peak]['cost']),'blue')
                    for d,v in list(days.items())[-14:])
    daily=fold('Daily, weekly and monthly activity',paragraph(stats)+daybars+
               summary_table(days)+'<h3>Weeks from Monday</h3>'+summary_table(weeks)+'<h3>Months</h3>'+summary_table(months))
    recent_checks=fold('Recent checks',table(['Checked','Trigger','Meter','5h used','Weekly used','Tokens','API USD','Prices'],
        [[r['timestamp'], (r.get('trigger') or 'manual').title(), 'Live' if str(r['live'])=='True' else 'Saved',
          r.get('short','—'),r.get('week','—'),f"{int(r['total']):,}",f"{float(r['cost']):.2f}",r['rate_id'][:7]]
          for r in reversed(history[-15:])]))
    comparisons=live_comparisons(history)
    windows_detail=paragraph("A brief dip means usage fell between chats and quickly recovered. The readings stay visible. "
        "We skip dollar estimates across dips, resets, exhausted allowances and incomplete readings.")+bullets(historical)
    for k,title in [('short','Five-hour periods'),('week','Weekly periods')]:
        windows_detail+='<h3>'+title+'</h3>'+table(['First reading','Reset','Used','Highest','Local USD after first','USD per point','Status'],
            [[r['first'][:16],r['reset'][:16],f"{r['start_used']:g} → {r['end_used']:g}%",f"{r['max_used']:g}%",
              f"${r['usd']:.2f}",r['per_point'] or '—',r['status']] for r in reversed(rows) if r['window']==k])
    windows_detail+='<h3>Between manual checks</h3>'+paragraph("Estimates need ten percentage points within the same period and verified account. "
        "Cloud usage can affect them. They do not establish a fixed dollar limit.")+table(
        ["Meter","Start","End","Points used","USD per point","Price set"],
        [[v["window"],v["start"],v["end"],v["points"],v["usd_per_point"],v["rate_id"][:7]] for v in comparisons[-30:]])
    quota_chart_html=dashboard.quota_timeline_chart(history)
    advanced=(allowance_views.basis(allowance_data)+insights.no_cache_reference(priced,ps)+
              model_detail+model_html+same_mix_html+daily_bars_html+cum_chart_html+plan.dashboard(analytics,calls)+daily+recent_checks+
              fold("Readings on this phone",windows_detail)+
              fold('Source coverage and definitions',paragraph('See DATA_SOURCES.md for event fields, timing definitions, fork boundaries, and unavailable metrics.')+
                   bullets(coverage)+table(['Action group','Attempts','Completed','Failed'],
                   [[r['category'],r['attempts'],r['completed'],r['failed']] for r in activity_data['tools']]))+
              fold('Long input prices above 272k per request',table(['Model','Fresh','Cached','Output'],[[m,*v] for m,v in sorted(LONG_RATES.items())]))+
              fold('Reference prices per million tokens',table(['Model','Fresh','Cached','Output'],[[m,*v] for m,v in sorted(RATES.items())])) )
    doc.append(card('Response and tools',activity_views.html(activity_data),'performance','performance'))
    changes = (bullets(notes+shifts) if notes or shifts else paragraph('No new alerts or large weekly shifts to highlight.'))
    doc.append(card('What changed?',changes+brief.checks(calls)+quota_chart_html,'updates','updates'))
    doc.append(card('Details and history',advanced,'history','advanced'))
    doc.append('<footer>Update with <code>codex-watch refresh</code> · <a href="https://developers.openai.com/api/docs/pricing">API prices</a></footer></div></main></body></html>')
    return '\n'.join(doc),'\n'.join(md),[intro,*summary,'View the dashboard with codex-watch open']


def read_account_cache():
    path = ROOT/'account_history.json'
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError):
        raise SystemExit("Cannot read account_history.json. Saved data left untouched.")


def save_account(data, fresh):
    if not fresh.get('scope'):
        return
    # The underlying plan updates less often than the live quota.
    # Archive revisions once, even if the same report is downloaded many times.
    path = ROOT/'account_history.json'
    old = read_account_cache()
    if old and old.get('scope') != data['scope']:
        archive_id = str(time.time_ns())
        archive_dir = ROOT/'archive'/'accounts'
        save(archive_dir/f"{archive_id}.json",json.dumps(old))
        for name in ('plan_history.csv', 'plan_breakdown.csv',
                     'quota_ratios.csv', 'account_daily.csv'):
            source = ROOT/name
            if source.exists():
                save(archive_dir/f"{archive_id}-{name}",source.read_text())
    if fresh.get('plan'):
        text = json.dumps(fresh['plan'], sort_keys=True)
        key = hashlib.sha256(text.encode()).hexdigest()[:16]
        target = ROOT/'archive'/'plans'/(key+'.json')
        if not target.exists():
            save(target,text)
    save(path,json.dumps(data,indent=2))
    for name, records in plan.export(data).items():
        if records:
            write_csv(name,records)
        elif (ROOT/name).exists():
            lines=(ROOT/name).read_text().splitlines()
            if lines:
                save(ROOT/name,lines[0]+"\n")


def main():
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--offline',action='store_true')
    parser.add_argument('--no-log',action='store_true')
    parser.add_argument('--plan-usd',type=float,default=20)
    parser.add_argument('--paid-inr',type=float)
    parser.add_argument('--inr-per-usd',type=float,default=85)
    parser.add_argument('--bill-start',help='Manual bill period start date, inclusive (YYYY-MM-DD)')
    parser.add_argument('--bill-end',help='Manual bill period end date, exclusive (YYYY-MM-DD)')
    parser.add_argument('--bill-amount',type=float)
    parser.add_argument('--bill-currency',choices=('USD','INR'))
    parser.add_argument('--bill-inr-per-usd',type=float)
    args=parser.parse_args()
    if any(v is not None and (not math.isfinite(v) or v<=0) for v in (args.plan_usd,args.paid_inr,args.inr_per_usd)):
        parser.error('Prices must be positive and finite')
    bill_fields=(args.bill_start,args.bill_end,args.bill_amount,args.bill_currency)
    if any(v is not None for v in bill_fields) and not all(v is not None for v in bill_fields):
        parser.error('--bill-start, --bill-end, --bill-amount and --bill-currency must be supplied together')
    try:
        bill_row=(billing.parse_period(args.bill_start,args.bill_end,args.bill_amount,args.bill_currency,args.bill_inr_per_usd)
                  if all(v is not None for v in bill_fields) else None)
    except ValueError as exc:
        parser.error(str(exc))
    scan_activity={}
    calls,n,diag=scan(HOME,scan_activity)
    if not calls:raise SystemExit('No readable local Codex usage. Existing history preserved.')
    alerts=[]
    try:version=subprocess.check_output(['codex','--version'],timeout=5,stderr=subprocess.DEVNULL,text=True).strip().split()[-1]
    except (OSError,subprocess.SubprocessError,IndexError):version='unknown'
    raw = {}
    if not args.offline:
        try:
            raw = live()
        except account.FAILURES:
            pass
    now=time.time()
    extra = raw.get('_analytics',{}) if isinstance(raw,dict) else {}
    saved = read_account_cache()
    # An unidentified live account must not inherit another workspace's history.
    unidentified = bool(quota(raw)) and not extra.get('scope')
    analytics = account.merge({} if unidentified else saved, extra)
    if unidentified:
        alerts.append('Account identity unavailable. Saved account history is hidden for this check.')
    analytics['ratios'] = plan.meter_history(analytics)
    if not extra.get('plan') or extra['plan']['asof'] < analytics['plan']['asof']:
        if analytics.get('plan'):
            alerts.append("Showing saved plan history. See its report date.")
        elif not args.offline:
            alerts.append("No plan history returned. Local tracking still works.")
    if not args.offline and not extra.get("usage") and analytics.get("usage"):
        alerts.append("Account token activity is from a previous check.")
    q=quota(raw)
    measured=extra.get("measured",now)
    is_live=all(k in q and q[k+'_reset']>measured for k in ('short','week'))
    if is_live:
        asof=stamp(measured)
        if 'resets' in extra:
            q['reset_credits']=extra['resets']
    else:
        last=next((c for c in reversed(calls) if c['limits']),None)
        if not q:
            q=last['limits'] if last else {}
            asof=stamp(last['ts']) if last else 'unavailable'
        else:
            asof=stamp(measured)

    try:catalog='|'.join(sorted({m['slug'] for m in json.loads((HOME/'models_cache.json').read_text())['models']}))
    except (KeyError,TypeError,OSError,ValueError):catalog=''
    s=agg(calls);days=days_for(calls,now);history=load_csv('history.csv')
    if history and int(history[-1]['total'])>s['total']:
        diag["drop in retained token count"]+=1
    rows=windows(calls,'short')+windows(calls,'week')
    row=dict(timestamp=stamp(measured),trigger='manual',version=version,
             scope=extra.get('scope',''),plan_as_of=plan.local(analytics['plan']['asof']) if analytics.get('plan') else '',rate_id=RATE_ID,live=is_live,measured=asof,
             quality='partial' if incomplete(diag) else 'complete',sessions=n,models='|'.join(sorted(set(c['slug'] for c in calls))),
             catalog=catalog,**q,**s)
    alerts+=changes(history,row)
    for previous in history:
        previous.setdefault('trigger','manual')
    history.append(row)
    allowance_data=allowance.analyze(calls,analytics,q,now,quality=not incomplete(diag),live=is_live)
    activity_data=telemetry.summarize(calls,scan_activity.get('events',[]),scan_activity.get('user_roots',()),
                                      now=now,complete=not incomplete(diag))
    activity_data['profiles_html']=brief.profiles(calls,scan_activity.get('events',[]),now,not incomplete(diag))
    activity_data['all_calls']=len(calls)
    activity_data['parent_sessions']=scan_activity.get('explicit_parent_sessions',0)
    activity_data['linked_parent_sessions']=scan_activity.get('linked_parent_sessions',0)
    forecast_data=forecasts.analyze(history,q,now,scope=extra.get('scope'),live=is_live)
    saved_bills=load_csv('billing_history.csv')
    bill_rows={(r.get('start'),r.get('end'),r.get('currency')):r for r in saved_bills}
    if bill_row:bill_rows[(bill_row['start'],bill_row['end'],bill_row['currency'])]=bill_row
    bill_results=[billing.compare(calls,r) for r in sorted(bill_rows.values(),key=lambda x:(x['start'],x['end']))[-6:]]
    doc,md,lines=render(calls,days,now,n,diag,q,is_live,asof,version,history,rows,alerts,args,analytics,
                        allowance_data,activity_data,forecast_data,bill_results)
    if not args.no_log:
        row['alerts']=' | '.join(alerts)
        unknown_models='|'.join(sorted({c['slug'] for c in calls if not c['known']}))
        save_account(analytics,extra)
        if bill_row:billing.save(ROOT/'billing_history.csv',bill_row)
        save(ROOT/'archive'/'rates'/(RATE_ID+'.json'),RATE_FILE.read_text())
        save(ROOT/'archive'/'checks'/(str(time.time_ns())+'.json'),json.dumps(dict(summary=row,windows=rows,diagnostics=diag),indent=2))
        if not incomplete(diag):update_days(days,RATE_ID)
        write_csv('history.csv',history)
        if not incomplete(diag):write_csv('quota_windows.csv',rows)
        write_csv('cap_history.csv',live_comparisons(history))
        write_csv('allowance_estimates.csv',
                  [dict(record,rate_id=RATE_ID) for record in allowance.export(allowance_data)])
        append_unique('model_reference_journal.csv',
            [dict(timestamp=stamp(measured),rate_id=RATE_ID,**item) for item in allowance.export(allowance_data)],
            ('timestamp','model','window','reference_start','reference_through','rate_id'))
        append_unique('performance_journal.csv',
            [dict(timestamp=stamp(measured),**item) for item in activity_data['performance']],
            ('timestamp','model'))
        append_unique('change_journal.csv',[dict(timestamp=stamp(measured),plan=row['plan'],
            cli_version=version,rate_id=RATE_ID,models=row['models'],catalog=row['catalog'],
            live=is_live,quality=row['quality'],phone_calls=len(calls),turns=activity_data['activity']['turns_completed'],
            interrupted=activity_data['activity']['turns_interrupted'],tool_actions=sum(v['attempts'] for v in activity_data['tools']),
            linked_requests=activity_data['requests']['linked_requests'],
            unknown_price_models=unknown_models,alerts=' | '.join(alerts))],('timestamp',))
        findings=ROOT/'FINDINGS.md'
        marker='<!-- end automatic summary -->'
        before=findings.read_text() if findings.exists() else ''
        tail=before.split(marker,1)[1] if marker in before else '\n'+before
        save(findings,md+'\n'+marker+tail)
    save(ROOT/'report.html',doc)
    print('\n'.join(lines))

if __name__=='__main__':
    with (ROOT/'.refresh.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        main()
