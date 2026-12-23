"""Deterministic example. Never scan sessions, load account caches or read bills."""
import os
import time
from datetime import datetime
from types import SimpleNamespace

import check_usage as usage
import brief
import telemetry


def example():
    now = datetime(2026, 12, 15, 18).timestamp()
    q = dict(plan='sample',short=32,week=66,short_reset=now+7200,week_reset=now+172800,
             short_min=300,week_min=10080)
    calls, events = [], []
    for i in range(360):
        model = ('gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6-luna')[i%3]
        ts = now - (360-i)*3600
        count = 10000 + i%11*4000
        out = 350+i%5*140
        c = usage.record(ts, str(i//6), 'Terminal', model, 'medium',
                         (count,int(count*(.60+i%4*.09)),out,100+i%3*80,count+out),{},interaction=i+1)
        c.update(interaction_has_user_message=True,turn_complete=True,root_interaction=i+1,
                 root_user_linked=True,root_thread=c['cid'],is_helper=False,split_known=True)
        calls.append(c)
        for kind in ('tool','turn_complete'):
            events.append(telemetry.EventRecord(kind=kind, source='Terminal', interaction=i+1,
                root_interaction=i+1, model=c['model'], effort='medium', completed_ms=int(ts*1000),
                started_ms=int(ts*1000)-(12000+i%7*900 if kind=='turn_complete' else 210), duration_ms=12000+i%7*900 if kind=='turn_complete' else 210,
                first_token_ms=1100+i%9*100 if kind=='turn_complete' else None,
                category=('read/search','terminal','edit/write','web')[i%4] if kind=='tool' else None,
                status='completed').row())
    activity = telemetry.summarize(calls,events,set(range(1,361)),now=now)
    activity.update(all_calls=len(calls),profiles_html=brief.profiles(calls,events,now,True))
    periods=[]
    for mins, start in [(300, now-10800), (10080, now-432000)]:
        shares = {m:v for m,v in zip(('gpt-6.3-astra','gpt-6.2-sol','gpt-6-luna'),(12,6,2))}
        periods.append(dict(plan='sample',minutes=mins,start=start-mins*60,end=start,asof=now,
                            complete=True,used=20,groups={'model':shares}))
    analytics=dict(scope='sample',plan=dict(asof=now,coverage=True,periods=periods))
    history=[dict(timestamp=usage.stamp(now),quality='complete',rate_id=usage.RATE_ID,
                  version='demo',scope='sample',live=False,trigger='example',**q,**usage.agg(calls))]
    doc,_,_=usage.render(calls,usage.days_for(calls,now),now,60,{},q,False,usage.stamp(now),'demo',
                         history,[],[],SimpleNamespace(plan_usd=20,paid_inr=None),analytics,activity_data=activity)
    return doc.replace('<main>', '<main><p class="take">Fictional example · No personal usage or live account data</p>')


if __name__=='__main__':
    os.environ['TZ']='UTC'
    time.tzset()
    usage.save(usage.ROOT/'examples'/'fictional-report.html', example())
