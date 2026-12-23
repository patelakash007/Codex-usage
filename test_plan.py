"""Offline tests for the account reports, history and the local dashboard."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import account
import check_usage as c
import plan


def period(minutes=300, amount=5491.445282):
    return dict(window_minutes=minutes, plan_type="plus", starts_at="2026-12-12T18:49:19Z",
                ends_at="2026-12-12T23:49:19Z" if minutes == 300 else "2026-12-19T18:49:19Z",
                used_basis_points=amount, accounting_complete=True,
                breakdowns=[dict(dimension="model",rows=[dict(key="gpt-6-luna",basis_points=amount)]),
                            dict(dimension="surface",rows=[dict(key="cli",basis_points=amount)])])


def report(*periods):
    return account.clean_plan(dict(data_as_of="2026-12-13T00:00:00Z", coverage_complete=False,
                                   approximate=True, periods=list(periods)))


class AccountTests(unittest.TestCase):
    def test_percent_and_independent_breakdowns(self):
        p = report(period())
        data = {"plan":p}
        export = plan.export(data)
        self.assertEqual(plan.pct(p["periods"][0]["used"]), "54.91%")
        self.assertAlmostEqual(export["plan_history.csv"][0]["used_pct"], 54.91445282)
        self.assertEqual(len(export["plan_breakdown.csv"]), 2)
        self.assertIn("54.91%",plan.dashboard(data,[]))

    def test_unknown_and_zero(self):
        p = period()
        p.update(used_basis_points=None,breakdowns=None)
        row=report(p)["periods"][0]
        self.assertEqual(plan.status(row),"Unknown")
        self.assertEqual(plan.pct(row["used"]),"Unknown")
        self.assertEqual(plan.pct(account.percent(0)),"0.00%")
        self.assertEqual(account.percent(10200),102)
        self.assertEqual(account.percent(-20),-.2)

    def test_malformed_data(self):
        for invalid in [True,float("inf"),float("nan"),"8"]:
            with self.assertRaises(ValueError):
                report(period(amount=invalid))
        for change in [dict(ends_at="2020-01-01T00:00:00Z"),dict(starts_at="2020-01-01"),dict(plan_type="<script>")]:
            with self.assertRaises(ValueError):
                report(dict(period(),**change))
        with self.assertRaises(ValueError):
            report(period(),period())

    def test_ratios(self):
        p=report(period(300,3200),period(10080,500))['periods']
        self.assertEqual(list(plan.ratios(p))[0]['ratio'],6.4)
        for change in [dict(complete=False),dict(asof=0),dict(used=None),dict(plan='other'),
                       dict(groups={}),dict(used=100),dict(used=9)]:
            self.assertFalse(list(plan.ratios([dict(p[0],**change),p[1]])))
        self.assertFalse(list(plan.ratios([p[0],p[0],p[1]])))

    def test_revisions_and_workspace(self):
        old={'scope':'x','plan':report(period())}
        updated=account.merge(old,dict(scope='x',plan=report(period(amount=1234))))
        self.assertEqual(len(updated["plan"]["periods"]),1)
        self.assertEqual(updated["plan"]["periods"][0]["used"],12.34)
        self.assertEqual(account.merge(updated,{}),updated)
        self.assertEqual(account.merge(updated,dict(scope="y")),dict(scope="y"))
        stale=dict(report(period()),asof=1)
        self.assertEqual(account.merge(updated,dict(scope='x',plan=stale)),updated)

    def test_ratio_saved_after_lookback(self):
        data = {"plan":report(period(300,3200),period(10080,500))}
        data["ratios"]=plan.meter_history(data)
        # A newer, incomplete snapshot must not create a mixed comparison.
        data['plan']['periods'][1]['asof'] += 86400
        self.assertEqual(list(plan.ratios(data['plan']['periods'])),[])
        self.assertEqual(plan.meter_history(data)[0]['ratio'],6.4)

    def test_period_cutoff(self):
        p = report(period(10080,500))
        calls=[c.record(p['asof']+1, 'future','Terminal','gpt-6-luna','high',(80,0,100,5,180),{})]
        doc=plan.dashboard({"plan":p},calls)
        self.assertNotIn("<td>180</td>",doc)
        self.assertIn('Through report date',doc)

    def test_usage_allowlist(self):
        result=account.clean_usage(dict(summary=dict(lifetimeTokens=99,email="hidden"),
                  dailyUsageBuckets=[dict(startDate="2026-12-10",tokens=21)],threadUsage="hidden"))
        self.assertEqual(result,dict(summary=dict(lifetimeTokens=99),days={"2026-12-10":21}))
        with self.assertRaises(ValueError):
            account.clean_usage(dict(summary=dict(lifetimeTokens=-1)))

    def test_redirect_rejected(self):
        with patch.object(account.http.client,'HTTPSConnection') as https:
            conn=https.return_value
            conn.getresponse.return_value.status=302
            with self.assertRaises(ValueError):
                account.plan_history(lambda *a:dict(authMethod="chatgpt",authToken="mock"),"example")
            self.assertEqual(https.call_args.args[0],"chatgpt.com")
            self.assertEqual(conn.request.call_count,1)
            conn.close.assert_called_once()

    def test_live_survives_failure(self):
        with patch.object(account,'server') as server:
            rpc=server.return_value.__enter__.return_value
            rpc.side_effect=[dict(accountId="mock",rateLimits=dict(planType="plus")),OSError(),ValueError()]
            result=account.live()
            self.assertEqual(result['planType'],'plus')
            self.assertNotIn('mock',json.dumps(result))
            self.assertNotIn('plan',result['_analytics'])

    def test_slot_order(self):
        short=dict(usedPercent=7,windowDurationMins=300,resetsAt=100)
        week=dict(short,usedPercent=30,windowDurationMins=10080)
        self.assertEqual(c.quota(dict(primary=week,secondary=short))["short"],7)
        self.assertFalse(c.quota(dict(primary=dict(week,windowDurationMins=43200))))
        self.assertFalse(c.quota(dict(primary=dict(short,usedPercent=True))))

    def test_peaks(self):
        def record(t):
            return c.record(t,"a","Terminal","gpt-6-luna","high",(100,90,30,20,130),{})
        self.assertEqual(c.peak_usage([record(t) for t in (0,5,6,18000)],18000)["calls"],3)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root=Path(tmp)
            (root/'style.css').write_text('')
            call=c.record(1797103000,"not-public","Termux Remote Control","gpt-6-luna","high",(100,20,60,40,160),{})
            live=dict(planType='plus',primary=dict(usedPercent=3,windowDurationMins=300,resetsAt=30000000000),
                      secondary=dict(usedPercent=12,windowDurationMins=10080,resetsAt=30000000100),
                      _analytics=dict(scope='test',measured=1797200000,plan=report(period()),resets=0))
            with patch.object(c,'ROOT',root),patch.object(c,'HOME',root),patch.object(c,'live',return_value=live) as read, \
                    patch.object(c,'scan',return_value=([call],1,{})),patch.object(c.subprocess,'check_output',return_value="codex test"):
                def run(*flags):
                    with patch.object(sys,"argv",["check_usage.py",*flags]):
                        c.main()
                run()
                findings=root/'FINDINGS.md'
                findings.write_text(findings.read_text()+'My saved note')
                run()
                self.assertEqual(len(c.load_csv('plan_history.csv')),1)
                self.assertEqual(len(list((root/'archive/plans').glob('*'))),1)
                def saved():
                    return {f:f.read_bytes() for f in root.rglob('*') if f.is_file() and f.name!='report.html'}
                before=saved()
                run('--offline','--no-log')
                self.assertEqual(saved(),before)
                self.assertEqual(read.call_count,2)
                self.assertIn('54.91%',(root/'report.html').read_text())
                self.assertIn('My saved note',findings.read_text())
                self.assertNotIn('not-public',str(saved()))
                self.assertIn('97% left',findings.read_text())
