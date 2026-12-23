import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import check_usage as c


class Checks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.enterContext(patch.object(c,'ROOT',self.home))

    def sample(self,i=0,model='gpt-6.3-astra'):
        return c.record(1000+i,'test','Terminal',model,'medium',(1000,900,100,40,1100),
                        dict(short=i,short_reset=5000,short_min=300,plan='plus'))

    def test_token_subsets(self):
        a=self.sample()
        self.assertEqual((a['fresh_in'],a['cache_read'],a['visible'],a['thinking']),(100,900,60,40))
        self.assertAlmostEqual(a['cost'],.00516)
        self.assertAlmostEqual(a['cost_uncached'],.012)

    def test_unknown(self):
        a=self.sample(model="future")
        self.assertEqual(c.money(c.agg([a])),"—")
        self.assertEqual(c.agg([a])['total'],1100)

    def test_duplicate_archived_and_current(self):
        nums=dict(zip(c.FIELDS,(1000,900,100,40,1100)))
        events=[('session_meta',dict(id='a',originator='codex-tui')),
                ('turn_context',dict(model='gpt-6.3-astra',effort='medium')),
                ('event_msg',dict(type='token_count',info=dict(last_token_usage=nums,total_token_usage=nums)))]
        for name in ('sessions','archived_sessions'):
            d=self.home/name
            d.mkdir()
            (d/'rollout-test.jsonl').write_text(''.join(json.dumps(dict(timestamp='2026-12-01T03:00:00Z',
                type=k,payload=p))+'\n' for k,p in events+[events[-1]]))
        calls,n,diag=c.scan(self.home)
        self.assertEqual((len(calls),n,dict(diag)),(1,1,{}))

    def test_bad_counts(self):
        for counts in ({},dict(zip(c.FIELDS,(1,2,1,0,2))),dict(zip(c.FIELDS,(1,0,2,3,3)))):
            with self.assertRaises(ValueError):c.parse_usage(counts)

    def test_rolling_windows(self):
        a,b=self.sample(),self.sample(10)
        b['limits']['short_reset']+=5
        self.assertTrue(c.windows([a,b],'short')[0]['per_point'])
        b['limits']['short_reset']+=3000
        self.assertEqual(len(c.windows([a,b],'short')),2)

    def test_incomplete_window(self):
        for seq in [[0,9],[0,100],[0,18,16]]:
            self.assertEqual(c.windows([self.sample(i) for i in seq],'short')[0]['per_point'],'')

    def test_daily_catchup(self):
        d=c.days_for([self.sample()],1000+10*c.DAY)
        self.assertEqual(len(d),11)
        c.update_days(d,'a')
        c.update_days({k:c.agg([]) for k in d},'b')
        self.assertEqual(c.load_csv('daily_history.csv')[0]['total'],'1100')

    def test_daily_history_reprices_when_rate_changes(self):
        day='1970-01-01'
        original=c.agg([self.sample()])
        c.update_days({day:original},'old-rate')
        repriced=dict(original, cost=9.0)
        c.update_days({day:repriced},'new-rate')
        row=c.load_csv('daily_history.csv')[0]
        self.assertEqual(row['rate'],'new-rate')
        self.assertEqual(float(row['cost']),9.0)

    def test_meter(self):
        a=c.quota(dict(primary=dict(usedPercent=2,windowDurationMins=300,resetsAt=100)))
        self.assertIn('98%',c.meter(a,'short',0))
        self.assertIn('expired',c.meter(a,'short',100))
        self.assertFalse(c.quota(dict(primary=dict(usedPercent=110,windowDurationMins=300,resetsAt=100))))

    def test_manual_comparisons(self):
        rows=[dict(timestamp=str(i),short=i,short_reset=100,short_min=300,quality='complete',
                   live=True,scope='test',total=100*i,cost=.1*i,plan='plus',rate_id='abc',unpriced=0) for i in range(11)]
        self.assertEqual(c.live_comparisons(rows)[0]['usd_per_point'],.1)
        for change in [dict(quality='partial'),dict(live=False),dict(rate_id='new'),dict(short_reset=800),
                       dict(unpriced=1),dict(plan='pro'),dict(scope='other'),dict(scope='')]:
            changed=rows.copy()
            changed[5]=dict(rows[5],**change)
            self.assertEqual(c.live_comparisons(changed),[])

    def test_markup(self):
        self.assertNotIn('<script>',c.table(['Model'],[['<script>']]))

    def test_fork_does_not_freeze_tracking(self):
        import contextlib, io, sqlite3, sys
        events=self.home/'sessions'
        events.mkdir()
        nums=dict(zip(c.FIELDS,(1000,900,100,40,1100)))
        for thread in ('main','fork','other'):
            meta=dict(id=thread,originator='codex-tui')
            if thread=='fork':meta['forked_from_id']='main'
            if thread=='other':meta['originator']='other'
            payloads=[('session_meta',meta),('turn_context',dict(model='gpt-6-luna',effort='max')),
                      ('event_msg',dict(type='token_count',info=dict(last_token_usage=nums,total_token_usage=nums),
                       rate_limits=dict(primary=dict(usedPercent=20,windowDurationMins=300,resetsAt=5000))))]
            (events/f'rollout-{thread}.jsonl').write_text(''.join(json.dumps(dict(
                timestamp='2026-12-12T00:00:00Z',type=k,payload=p))+'\n' for k,p in payloads))
        with contextlib.closing(sqlite3.connect(self.home/'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads (id,originator,tokens_used)')
            db.executemany("INSERT INTO threads VALUES(?,'codex-tui',1100)",[('main',),('fork',)])
            db.commit()
        (self.home/'style.css').write_text('')
        with patch.object(c,'HOME',self.home),patch.object(sys,'argv',['check_usage.py','--offline']), \
             patch.object(c.subprocess,'check_output',return_value='v1'),contextlib.redirect_stdout(io.StringIO()):
            c.main()
        self.assertEqual(c.load_csv('history.csv')[0]['quality'],'complete')
        self.assertEqual(c.load_csv('daily_history.csv')[0]['total'],'1100')
        self.assertEqual(len(c.load_csv('quota_windows.csv')),1)
        self.assertTrue(c.incomplete({'unreadable files':1}))
        self.assertTrue(c.incomplete({'invalid usage records':1}))

    def test_cross_chat_dip_keeps_raw_readings(self):
        seq=[self.sample(i) for i in (0,12,13,17)]
        seq[2]['cid']='other'
        seq[2]['limits']['short']=8
        row,=c.windows(seq,'short')
        self.assertEqual((row['brief_dips'],row['max_used'],row['end_used']),(1,17,17))
        self.assertEqual(row['status'],'brief dip recovered')
        self.assertFalse(row['per_point'])
        self.assertEqual(seq[2]['limits']['short'],8)
        self.assertEqual(c.windows(seq[:-1],'short')[0]['status'],'quota increased')
        seq[-1]['ts']+=121
        self.assertEqual(c.windows(seq,'short')[0]['status'],'quota increased')
        seq[-1]['ts']-=121
        seq[2]['cid']='test'
        self.assertEqual(c.windows(seq,'short')[0]['status'],'quota increased')

    def test_external_use_resets_and_reversals(self):
        a=dict(timestamp='a',short=10,short_reset=100,short_min=300,live=True,quality='complete',
               scope='me',plan='plus',rate_id='a',total=1000,cost=1,unpriced=0)
        b=dict(a,timestamp='b',short=20)
        old={k:str(v) for k,v in a.items()}
        self.assertIn('Cloud Agents',' '.join(c.changes([old],b)))
        self.assertIn('reset time changed',' '.join(c.changes([old],dict(b,short_reset=900))))
        self.assertIn('adjustment',' '.join(c.changes([old],dict(b,short=5))))
        third=dict(b,timestamp='c',short=26,total=1500,cost=2)
        self.assertFalse(c.live_comparisons([a,b,third]))
        self.assertFalse(c.live_comparisons([dict(a,scope=''),third]))
        self.assertFalse(c.live_comparisons([a,dict(third,scope='')]))
        self.assertFalse(c.live_comparisons([a,dict(third,scope='them')]))
        self.assertTrue(c.live_comparisons([a,third]))

    def test_small_phone_activity_after_normal_use(self):
        for key,minutes in [('short',300),('week',10080)]:
            with self.subTest(window=key):
                def reading(points,cost):
                    return dict(timestamp=str(points),live=True,quality='complete',scope='me',
                                plan='plus',rate_id='a',total=1000+points,cost=cost,unpriced=0,
                                **{key:points,key+'_min':minutes,key+'_reset':5000})
                a,b,curr,end=reading(0,0),reading(5,.90),reading(10,.91),reading(20,1.91)
                old=[{k:str(v) for k,v in r.items()} for r in (a,b)]
                notes=c.changes(old,curr)
                self.assertEqual(len(notes),1)
                self.assertIn('5 points',notes[0])
                self.assertIn('Cloud Agents',notes[0])
                self.assertFalse(c.live_comparisons([*old,curr]))
                point,=c.live_comparisons([*old,curr,end])
                self.assertEqual((point['start'],point['usd_per_point']),('10',.1))
                self.assertFalse(c.changes([*old,curr],end))

    def test_small_phone_activity_accumulates_then_restarts(self):
        a=dict(timestamp='a',short=0,short_reset=100,short_min=300,live=True,quality='complete',
               scope='me',plan='plus',rate_id='a',total=1000,cost=1,unpriced=0)
        b=dict(a,timestamp='b',short=3,total=1100,cost=1.01)
        curr=dict(a,timestamp='c',short=5,total=1200,cost=1.02)
        old=[{k:str(v) for k,v in r.items()} for r in (a,b)]
        self.assertIn('Cloud Agents',' '.join(c.changes(old,curr)))
        end=dict(curr,timestamp='d',short=6,total=1300,cost=1.03)
        self.assertFalse(c.changes([*old,{k:str(v) for k,v in curr.items()}],end))
        self.assertFalse(c.live_comparisons([*old,curr,dict(end,short=10,cost=2)]))

    def test_split_quota_drop_after_phone_work(self):
        for key,minutes in [('short',300),('week',10080)]:
            for normal in (5,8,10):
                with self.subTest(window=key,normal=normal):
                    def reading(points,cost):
                        return dict(timestamp=str(points),live=True,quality='complete',scope='me',
                                    plan='plus',rate_id='a',total=1000+points,cost=cost,unpriced=0,
                                    **{key:points,key+'_min':minutes,key+'_reset':5000})
                    a,b=reading(0,0),reading(normal,.90)
                    mid=reading(normal+2,.91)
                    curr=reading(normal+5,.92)
                    end=reading(normal+15,1.92)
                    old=[{k:str(v) for k,v in r.items()} for r in (a,b,mid)]
                    notes=c.changes(old,curr)
                    self.assertEqual(len(notes),1)
                    self.assertIn('5 points',notes[0])
                    self.assertIn('Cloud Agents',notes[0])
                    points=c.live_comparisons([*old,curr,end])
                    # Keep a completed clean comparison but discard one overlapping the drop.
                    self.assertEqual(len(points),2 if normal==10 else 1)
                    self.assertEqual(points[-1]['start'],curr['timestamp'])
                    self.assertEqual(points[-1]['usd_per_point'],.1)
                    self.assertFalse(c.changes([*old,curr],end))

    def test_split_drop_respects_price_threshold_and_reset(self):
        def reading(i,cost):
            return dict(timestamp=str(i),short=i,short_reset=5000,short_min=300,live=True,
                        quality='complete',scope='me',plan='plus',rate_id='a',total=1000+i,
                        cost=cost,unpriced=0)
        rows=[reading(0,0),reading(5,.90),reading(6,.91),reading(7,.92),reading(9,.93)]
        old=[{k:str(v) for k,v in r.items()} for r in rows]
        self.assertIn('Cloud Agents',' '.join(c.changes(old,reading(10,.94))))
        self.assertFalse(c.changes(old,reading(10,.95)))
        self.assertEqual(len(c.live_comparisons([*old,reading(10,.95)])),1)
        for row in old[-2:]:
            row['short_reset']='9000'
        curr=dict(reading(10,.94),short_reset=9000)
        self.assertFalse(c.changes(old,curr))
        self.assertFalse(c.live_comparisons([*old,curr]))

    def test_one_change_is_not_a_trend(self):
        rows=[dict(window='short',first='1',reset='1',model='a',minutes=300,plan='plus',
                   rate_id='x',per_point=x) for x in (1,1,1.6,1.7)]
        self.assertIn('Too early',c.signals(rows[:3])[0])
        self.assertIn('Two ',c.signals(rows)[0])
        self.assertFalse(c.signals([*rows,dict(rows[0],per_point='')]))

    def test_unknown_scope_does_not_show_saved_account(self):
        import contextlib,io,sys
        (self.home/'style.css').write_text('')
        cache=self.home/'account_history.json'
        cache.write_text(json.dumps(dict(scope='other',usage=dict(summary={'lifetimeTokens':9123456789},checked=1000,days={}))))
        raw=dict(planType='plus',primary=dict(usedPercent=3,windowDurationMins=300,resetsAt=30000000000),
                 secondary=dict(usedPercent=12,windowDurationMins=10080,resetsAt=30000000100))
        call=self.sample()
        call['ts']=c.time.time()-10
        with patch.object(c,'HOME',self.home),patch.object(sys,'argv',['check_usage.py']), \
             patch.object(c,'live',return_value=raw),patch.object(c,'scan',return_value=([call],1,{})), \
             patch.object(c.subprocess,'check_output',return_value='v1'),contextlib.redirect_stdout(io.StringIO()):
            c.main()
        html=(self.home/'report.html').read_text()
        self.assertNotIn('9,123,456,789',html)
        self.assertEqual(json.loads(cache.read_text())['scope'],'other')
        self.assertIn('Account not identified',html)
        self.assertEqual(html.count('<section '),7)
        self.assertEqual((self.home/'FINDINGS.md').read_text().split('## Usage by period')[0].count('\n- '),5)

    def test_account_switch_archives_derived_history_before_clearing_it(self):
        import check_usage as usage
        old = dict(scope='old', plan={'asof': 1, 'periods': []},
                   usage={'days': {'2026-12-23': 1}})
        (self.home/'account_history.json').write_text(json.dumps(old))
        for name in ('plan_history.csv', 'plan_breakdown.csv',
                     'quota_ratios.csv', 'account_daily.csv'):
            (self.home/name).write_text('private,aggregate\nold,row\n')
        with patch.object(usage, 'ROOT', self.home):
            usage.save_account({'scope': 'new'}, {'scope': 'new'})
        self.assertEqual((self.home/'plan_history.csv').read_text(),
                         'private,aggregate\n')
        archived = list((self.home/'archive/accounts').glob('*-plan_history.csv'))
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].read_text(), 'private,aggregate\nold,row\n')

    def test_high_current_use_overrides_history(self):
        self.assertIn('Little room',c.usage_outlook({},'plus',{'short':97}))
        self.assertIn('No complete',c.usage_outlook({},'plus',{}))

    def test_all_models_share_the_same_rules(self):
        shares={"z-new":2,"gpt-6.3-astra":2,"a-new":2,"gpt-6-luna":2}
        period=dict(plan="plus", minutes=10080, start=10, end=600000, asof=10000,
                    complete=True, used=8, groups={"model":shares})
        data={"plan":{"periods":[period,dict(period,plan="other"),dict(period,complete=False)]}}
        rows=c.model_peaks([self.sample(model='local-only')],data,'plus')
        self.assertEqual([r[0] for r in rows], sorted([*shares,'local-only']))
        for model,short,week in rows:
            self.assertEqual(short,'—')
            self.assertEqual(week,'—' if model=='local-only' else '2.00% (1)')
        doc=c.plan.model_usage(data)
        positions=[doc.index(name) for name in sorted(shares)]
        self.assertEqual(positions,sorted(positions))
        self.assertEqual(c.model_peaks([],data,'different'),[])

    def test_all_efforts_including_unpriced_appear(self):
        now=1700000000
        names=['future','gpt-6.3-astra','gpt-6-luna']
        calls=[c.record(now,'thread','Terminal',m,e,(100,50,10,5,110),{})
               for m in names for e in ('high','low','medium','max')]
        models=sorted(c.groups(calls,lambda row:row['model']).items())
        doc,_=c.insights.model_tables(calls,now,c.agg,[],calls,False,models)
        for name,_ in models:
            self.assertIn(name,doc)
        self.assertEqual(len(c.model_peaks(calls,{},'plus')),len(names))
