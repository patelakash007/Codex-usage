from datetime import datetime,timezone
import unittest

import check_usage
import forecasts
import insights


NOW=1_800_000_000


def call(ts,slug='model-a',model='model-a · high',fresh=1000,cache=0,out=100,cost=1.1,ctx=1000):
    return dict(ts=ts,cid='session',slug=slug,model=model,fresh_in=fresh,cache_read=cache,
        out=out,thinking=20,visible=80,total=fresh+cache+out,ctx_used=ctx,
        cost=cost,cost_uncached=cost+.1,cost_fresh=cost*.4,cost_cache=cost*.1,
        cost_thinking=cost*.1,cost_visible=cost*.4,known=True,rates=(1.0,.2,2.0),unpriced=0)


class InsightTests(unittest.TestCase):
    def test_weekly_cost_contributors_reconcile_exactly(self):
        old=check_usage.agg([call(NOW-10*86400,cost=2.0)])
        new=check_usage.agg([call(NOW-3*86400,cost=4.0),call(NOW-2*86400,cost=1.0)])
        parts=insights.drivers(old,new)
        self.assertAlmostEqual(sum(v for _,v in parts),new['cost']-old['cost'])

    def test_weekly_comparison_matches_equal_seven_day_windows(self):
        cs=[call(NOW-15*86400,cost=1),call(NOW-10*86400,cost=2),call(NOW-3*86400,cost=4)]
        result=insights.weekly_comparison(cs,NOW,check_usage.agg,complete=True)
        self.assertTrue(result['usable'])
        self.assertEqual(result['old']['calls'],1)
        self.assertEqual(result['new']['calls'],1)
        self.assertAlmostEqual(result['change'],2)

    def test_weekly_comparison_reports_anonymous_request_concentration(self):
        old=call(NOW-10*86400,cost=2)
        old.update(root_user_linked=True,root_interaction=1)
        a=call(NOW-3*86400,cost=3);a.update(root_user_linked=True,root_interaction=2)
        b=call(NOW-2*86400,cost=1);b.update(root_user_linked=True,root_interaction=3)
        result=insights.weekly_comparison([call(NOW-15*86400,cost=1),old,a,b],NOW,check_usage.agg)
        request=result['new_largest_request']
        self.assertEqual(request['priced_requests'],2)
        self.assertEqual(request['largest_api_value'],3)
        self.assertEqual(request['share_pct'],75)

    def test_weekly_comparison_marks_missing_or_unpriced_coverage(self):
        missing=insights.weekly_comparison([call(NOW-3*86400)],NOW,check_usage.agg,complete=True)
        self.assertFalse(missing['comparable'])
        unpriced=call(NOW-10*86400)
        unpriced['known']=False
        result=insights.weekly_comparison([unpriced,call(NOW-3*86400)],NOW,check_usage.agg,complete=True)
        self.assertFalse(result['usable'])
        self.assertFalse(result['priced'])

    def test_cache_upside_never_exceeds_size_bounded_fresh_input_value(self):
        prev=call(NOW-120,ctx=600)
        current=call(NOW,fresh=900,cache=100,ctx=1000)
        result=insights.cache_upside([prev,current])
        upper=900*(1-.2)/1e6
        self.assertLessEqual(result['upper_savings'],upper)
        self.assertEqual(result['eligible_tokens'],600)

    def test_same_mix_scenarios_are_hypothetical_and_use_saved_rates(self):
        cs=[call(NOW-60,fresh=100,cache=50,out=10)]
        result=insights.same_mix_model_scenarios(cs,{'model-a':(1,.2,2),'model-b':(2,.1,1)},NOW)
        self.assertEqual(result['token_mix'],{'fresh_in':100,'cache_read':50,'out':10})
        self.assertAlmostEqual(result['rows'][0]['same_mix_api_value'],130/1e6)
        self.assertAlmostEqual(result['rows'][1]['same_mix_api_value'],215/1e6)

    def test_meter_forecast_waits_for_comparable_span_and_handles_reset(self):
        now=NOW
        def row(ts,short,week):
            return dict(timestamp=datetime.fromtimestamp(ts,timezone.utc).isoformat(),live='True',quality='complete',
                        scope='account-A',plan='plus',short_reset=now+7200,week_reset=now+7*86400,
                        short=short,week=week)
        history=[row(now-3600,0,0),row(now-1800,5,5),row(now,10,10)]
        q=dict(plan='plus',short=10,short_reset=now+7200,week=10,week_reset=now+7*86400)
        data=forecasts.analyze(history,q,now,scope='account-A')
        self.assertEqual(data['short']['state'],'after_reset')
        self.assertEqual(data['week']['state'],'before_reset')
        self.assertEqual(data['short']['reading_count'],3)
        self.assertFalse(forecasts.analyze(history,q,now,scope='account-A',live=False)['short']['available'])

    def test_meter_forecast_requires_scope(self):
        now=NOW
        history=[dict(timestamp=datetime.fromtimestamp(now-i*1800,timezone.utc).isoformat(),
                      live='True',quality='complete',scope='account-A',plan='plus',
                      short_reset=now+7200,week_reset=now+7*86400,short=10-i*5,week=10-i*5)
                 for i in (2,1,0)]
        q=dict(plan='plus',short=10,short_reset=now+7200,week=10,week_reset=now+7*86400)
        for missing in (None,''):
            data=forecasts.analyze(history,q,now,scope=missing)
            self.assertFalse(data['short']['available'])
            self.assertFalse(data['week']['available'])
            self.assertEqual(data['short']['reason'],'Account identity unavailable')


if __name__=='__main__':
    unittest.main()
