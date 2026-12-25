import contextlib
from html.parser import HTMLParser
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_usage as usage
from test_allowance import NOW, period


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids=[]
        self.scripts=0
        self.sections=0

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if 'id' in attrs:self.ids.append(attrs['id'])
        self.scripts+=tag=='script'
        self.sections+=tag=='section'


class AllowanceReportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.calls=[]
        for i in range(10):
            c=usage.record(NOW-800+i*10,'PRIVATE_CONVERSATION','Terminal',
                           'gpt-6.1-sol','high',(1000,900,50,20,1050),{},interaction=i+1)
            c.update(turn_complete=True,interaction_has_user_message=True)
            self.calls.append(c)
        self.raw=dict(plan_type='plus',
                      primary=dict(used_percent=20,resets_at=NOW+5000,window_minutes=300),
                      secondary=dict(used_percent=50,resets_at=NOW+3*86400,window_minutes=10080),
                      _analytics=dict(scope='workspace',measured=NOW,
                                      plan=dict(asof=NOW,coverage=True,approximate=True,
                                                periods=[period(shares={'gpt-6.1-sol':20}),
                                                         period(10080,{'gpt-6.1-sol':5})])))
        self.enterContext(patch.object(usage,'ROOT',self.root))
        self.enterContext(patch.object(usage,'HOME',self.root))
        self.enterContext(patch.object(usage,'scan',return_value=(self.calls,1,{})))
        self.enterContext(patch.object(usage,'live',return_value=self.raw))
        self.enterContext(patch.object(usage.time,'time',return_value=NOW))
        self.enterContext(patch.object(usage.subprocess,'check_output',return_value='codex-cli 1.0'))

    def run_report(self,*args):
        with patch('sys.argv',['check_usage.py',*args]),contextlib.redirect_stdout(io.StringIO()):
            usage.main()

    def test_no_log_updates_practical_html_without_changing_history_or_notes(self):
        history=self.root/'history.csv'
        history.write_text('timestamp\n')
        findings=self.root/'FINDINGS.md'
        findings.write_text('MY EXISTING NOTES')
        self.run_report('--no-log')
        html=(self.root/'report.html').read_text()
        self.assertIn('How much work fits in each limit?',html)
        self.assertIn('How much more can I do right now?',html)
        self.assertIn('~50 <span>AI requests',html)
        self.assertIn('~40 messages',html)
        self.assertNotIn('PRIVATE_CONVERSATION',html)
        doc=Document();doc.feed(html)
        self.assertEqual((doc.sections,doc.scripts),(7,0))
        self.assertEqual(len(doc.ids),len(set(doc.ids)))
        self.assertTrue({'capacity-short','capacity-week','theme-toggle'}<=set(doc.ids))
        self.assertEqual(history.read_text(),'timestamp\n')
        self.assertEqual(findings.read_text(),'MY EXISTING NOTES')
        self.assertFalse((self.root/'allowance_estimates.csv').exists())

    def test_refresh_exports_numeric_estimates_and_preserves_personal_notes(self):
        findings=self.root/'FINDINGS.md'
        findings.write_text('Old summary\n<!-- end automatic summary -->\nPERSONAL NOTE\n')
        self.run_report()
        md=findings.read_text()
        self.assertIn('## How far does one allowance go?',md)
        self.assertTrue(md.endswith('\nPERSONAL NOTE\n'))
        export=(self.root/'allowance_estimates.csv').read_text()
        self.assertIn('full_calls',export)
        self.assertIn('reference_through',export)
        self.assertNotIn('PRIVATE_CONVERSATION',export)
        self.assertNotIn('interaction',export)
        rows=usage.load_csv('allowance_estimates.csv')
        self.assertEqual(len(rows),2)
        self.assertAlmostEqual(float(rows[0]['full_calls']),50)
        self.assertAlmostEqual(float(rows[1]['full_calls']),200)
        self.assertAlmostEqual(float(rows[0]['tighter_remaining_calls']),40)

    def test_all_view_panels_have_css_rules_and_sections_are_not_duplicated(self):
        import re
        import dashboard
        self.run_report('--no-log','--plan-usd','45')
        html=(self.root/'report.html').read_text()
        css=(Path(__file__).resolve().parent/'style.css').read_text()
        panels=set(re.findall(r'class="view-panel (view-[^"]+)"',html))
        self.assertIn('view-updates',panels)
        for panel in panels:
            view=panel.removeprefix('view-')
            self.assertIn(f'.view-switch:has(#view-{view}:checked) .{panel}',css)
        self.assertEqual(html.count('<h3>Reply speed</h3>'),1)
        self.assertEqual(html.count('<h3>Actions and completion</h3>'),1)
        self.assertEqual(html.count('<h3>Helper work</h3>'),1)
        self.assertEqual(html.count('Cache savings impact'),1)
        chart=dashboard.cumulative_value_chart([('2026-12-01',10),('2026-12-02',20)],plan_cost=45)
        self.assertIn('$45/mo plan',chart)
        self.assertIn('$45 PLAN',chart)


if __name__=='__main__':
    unittest.main()
