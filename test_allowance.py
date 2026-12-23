import json
import unittest

import allowance as a
import allowance_views as views


NOW=1800000000


def call(i=0, slug='model-a', effort='high', **changes):
    c=dict(ts=NOW-800+i*10,cid=f'chat-{i}',interaction=i+1,
           interaction_has_user_message=True,turn_complete=True,
           source='Terminal',slug=slug,model=f'{slug} · {effort}',known=True,
           cost=.1,total=1050,fresh_in=100,cache_read=900,out=50,thinking=20,
           visible=30,ctx_used=1000)
    c.update(changes)
    return c


def period(minutes=300, shares=None, **changes):
    shares=shares or {'model-a':20.}
    p=dict(minutes=minutes,plan='plus',start=NOW-1000,end=NOW-100,
           asof=NOW,complete=True,used=sum(shares.values()),groups={'model':shares})
    p.update(changes)
    return p


def data(*periods):
    return dict(scope='workspace',plan=dict(periods=list(periods),asof=NOW))


def quota(**changes):
    q=dict(plan='plus',short=20,short_reset=NOW+5000,week=50,week_reset=NOW+3*a.DAY)
    q.update(changes)
    return q


class AllowanceTests(unittest.TestCase):
    def setUp(self):
        self.calls=[call(i) for i in range(10)]
        self.data=data(period(),period(10080,{'model-a':5.}))

    def analyze(self,calls=None,analytics=None,q=None,**kwargs):
        return a.analyze(self.calls if calls is None else calls,
                         self.data if analytics is None else analytics,
                         quota() if q is None else q,NOW,live=True,**kwargs)

    def test_capacity_and_tighter_window_use_independent_references(self):
        d=self.analyze();m,=d['models']
        self.assertAlmostEqual(m['windows']['short']['reference']['api_budget'],5)
        self.assertAlmostEqual(m['windows']['week']['reference']['api_budget'],20)
        self.assertAlmostEqual(m['windows']['short']['calls'],50)
        self.assertAlmostEqual(m['windows']['week']['calls'],200)
        self.assertAlmostEqual(m['remaining_calls'],40)
        self.assertEqual(m['tighter'],'short')
        m,=self.analyze(q=quota(week=99))['models']
        self.assertEqual(m['tighter'],'week')
        self.assertAlmostEqual(m['remaining_calls'],2)

    def test_reference_uses_all_efforts_but_projects_each_recorded_mix(self):
        calls=[*self.calls,*[call(i+10,effort='medium',cost=.2) for i in range(10)]]
        d=self.analyze(calls=calls)
        rows={m['name']:m for m in d['models']}
        hi,med=rows['model-a · high'],rows['model-a · medium']
        self.assertEqual(hi['windows']['short']['reference'],med['windows']['short']['reference'])
        self.assertAlmostEqual(hi['windows']['short']['calls']/med['windows']['short']['calls'],2)

    def test_reference_matches_start_inclusive_cutoff_exclusive(self):
        cs=[call(ts=NOW-1000,cost=.2),call(1,ts=NOW-100,cost=100)]
        refs=a.references(cs,data(period()),'plus',NOW)
        self.assertAlmostEqual(refs['model-a'][300]['api_budget'],1)
        self.assertEqual(refs['model-a'][300]['calls'],1)

    def test_latest_matching_period_wins_and_missing_phone_data_is_skipped(self):
        old=period(start=NOW-2000,end=NOW-1500,asof=NOW,groups={'model':{'model-a':10}},used=10)
        cs=[call(ts=NOW-1600,cost=5),*self.calls]
        ref=a.references(cs,data(old,period()),'plus',NOW)['model-a'][300]
        self.assertEqual(ref['start'],NOW-1000)
        self.assertAlmostEqual(ref['api_budget'],5)
        new_without_calls=period(start=NOW-90,end=NOW-10,groups={'model':{'model-a':5}},used=5)
        self.assertEqual(a.references(cs,data(old,period(),new_without_calls),'plus',NOW)['model-a'][300],ref)

    def test_invalid_or_exhausted_periods_never_calibrate(self):
        invalid=[dict(complete=False),dict(plan='other'),dict(used=None),dict(used=100),
                 dict(used=101),dict(used=0),dict(asof=NOW+100),
                 dict(groups={'model':{'model-a':float('nan')}}),
                 dict(groups={'model':{'model-a':10}},used=20),
                 dict(groups={}),dict(start=NOW-40*a.DAY,end=NOW-31*a.DAY,asof=NOW-31*a.DAY)]
        for changes in invalid:
            with self.subTest(changes=changes):
                self.assertFalse(a.references(self.calls,data(period(**changes)),'plus',NOW))

    def test_small_decimal_weekly_share_is_usable_not_treated_as_integer_meter(self):
        refs=a.references(self.calls,data(period(10080,{'model-a':.125})),'plus',NOW)
        self.assertAlmostEqual(refs['model-a'][10080]['api_budget'],800)

    def test_no_scope_or_incomplete_scan_does_not_guess_capacity(self):
        self.assertFalse(a.references(self.calls,{'plan':self.data['plan']},'plus',NOW))
        d=self.analyze(quality=False)
        self.assertFalse(d['references'])
        self.assertFalse(d['mix'])
        self.assertEqual(d['models'][0]['reason'],'Some phone records are missing')

    def test_unknown_price_and_unknown_model_share_do_not_become_zero_usage(self):
        cs=[*self.calls,call(11,known=False)]
        m,=self.analyze(calls=cs)['models']
        self.assertFalse(m['windows'])
        self.assertFalse(a.references(cs,self.data,'plus',NOW))
        m,=self.analyze(analytics=data(period(shares={'different':20})))['models']
        self.assertFalse(m['windows'])
        self.assertNotIn('unlimited',views.capacity(self.analyze(analytics={})).lower())

    def test_both_live_windows_required_for_remaining_work(self):
        for q in (quota(short_reset=NOW),quota(week_reset=NOW),quota(week=float('nan')),quota(short=101)):
            with self.subTest(q=q):
                m,=self.analyze(q=q)['models']
                self.assertNotIn('remaining_calls',m)
        m,=a.analyze(self.calls,self.data,quota(),NOW,live=False)['models']
        self.assertTrue(m['windows'])
        self.assertNotIn('remaining_calls',m)

    def test_exhausted_live_meter_returns_zero_not_infinite_work(self):
        m,=self.analyze(q=quota(short=100))['models']
        self.assertEqual(m['remaining_calls'],0)
        self.assertEqual(views.count(m['remaining_calls']),'0')

    def test_tokens_include_cached_input_exactly_once(self):
        m,=self.analyze()['models']
        w=m['windows']['short']
        self.assertAlmostEqual(w['tokens'],50*1050)
        self.assertAlmostEqual(w['fresh']+w['cache']+w['thinking']+w['visible'],w['tokens'])

    def test_mixed_model_allowance_sums_quota_points_not_api_dollars(self):
        cs=[*self.calls,*[call(i+10,slug='model-b') for i in range(10)]]
        d=self.analyze(calls=cs,analytics=data(period(shares={'model-a':20,'model-b':10})))
        self.assertAlmostEqual(d['mix']['short']['calls'],100*20/30)
        self.assertEqual(d['mix']['short']['excluded'],0)

    def test_messages_require_verified_user_link_and_completed_turn(self):
        m,=self.analyze()['models']
        self.assertEqual(m['message_samples'],10)
        self.assertAlmostEqual(m['windows']['short']['messages'],50)
        for change in (dict(interaction=None),dict(turn_complete=False),dict(interaction_has_user_message=False),dict(source='Subagent / review')):
            cs=[dict(c,**change) for c in self.calls]
            m,=self.analyze(calls=cs)['models']
            self.assertEqual(m['message_samples'],0)

    def test_multi_call_message_is_one_sample(self):
        cs=[dict(c,cid='one-chat',interaction=1) for c in self.calls]
        m,=self.analyze(calls=cs)['models']
        self.assertEqual(m['message_samples'],1)
        self.assertIsNone(m['median_message'])

    def test_mixed_model_or_effort_turns_and_chats_do_not_become_single_model_samples(self):
        cs=[dict(c,cid='mixed',interaction=1) for c in self.calls]
        cs.extend(call(i+20,cid='mixed',interaction=1,effort='low') for i in range(10))
        for m in self.analyze(calls=cs)['models']:
            self.assertEqual(m['message_samples'],0)
            self.assertEqual(m['chat_samples'],0)

    def test_chat_tiers_need_three_complete_multiturn_single_model_chats(self):
        cs=[call(i,cid=f'chat-{i//4}') for i in range(12)]
        m,=self.analyze(calls=cs)['models']
        self.assertEqual(m['chat_samples'],3)
        self.assertEqual(len(m['chat_tiers']),3)
        self.assertAlmostEqual(m['median_chat'],.4)
        cs[-1]['turn_complete']=False
        m,=self.analyze(calls=cs)['models']
        self.assertEqual(m['chat_samples'],2)
        self.assertFalse(m['chat_tiers'])

    def test_chat_started_before_sample_period_is_not_a_partial_typical_chat(self):
        cs=[call(i,cid=f'chat-{i//4}') for i in range(12)]
        cs[0]['ts']=NOW-31*a.DAY
        m,=self.analyze(calls=cs)['models']
        self.assertEqual(m['chat_samples'],2)
        self.assertIsNone(m['median_chat'])

    def test_peak_volume_projects_all_models_calls_as_alternatives(self):
        cs=[*self.calls,*[call(i+20,slug='model-b') for i in range(10)]]
        d=self.analyze(calls=cs)
        m=next(m for m in d['models'] if m['slug']=='model-a')
        self.assertEqual(d['volumes']['short'],20)
        self.assertAlmostEqual(m['windows']['short']['peak_points'],40)

    def test_pace_does_not_extrapolate_subday_remaining_into_daily_budget(self):
        d=self.analyze(q=quota(week_reset=NOW+3600))
        self.assertEqual(d['pace']['label'],'until reset')
        self.assertEqual(d['pace']['points_per_day'],50)
        self.assertIn('requests until reset',views.pace(d))

    def test_exports_and_html_keep_ids_private_and_escape_model_labels(self):
        cs=[dict(c,cid='PRIVATE_CHAT',interaction='PRIVATE_TURN') for c in self.calls]
        d=self.analyze(calls=cs)
        text=json.dumps(a.export(d))+'\n'.join(views.markdown(d))+views.capacity(d)+views.basis(d)
        self.assertNotIn('PRIVATE_CHAT',text)
        self.assertNotIn('PRIVATE_TURN',text)
        d['models'][0]['name']='<img src=x onerror=alert(1)>'
        html=views.capacity(d)+views.remaining(d)
        self.assertNotIn('<img src=',html)
        self.assertIn('&lt;img',html)

    def test_insufficient_samples_stay_visible_without_inventing_capacity(self):
        d=self.analyze(calls=self.calls[:9])
        self.assertFalse(d['models'][0]['windows'])
        self.assertIn('Fewer than 10 recorded calls',views.capacity(d))
        self.assertFalse(a.export(d))


if __name__=='__main__':
    unittest.main()
