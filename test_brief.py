import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import brief
import check_usage as usage
import telemetry


class BriefTests(unittest.TestCase):
    def test_no_meter_does_not_claim_a_saved_reading(self):
        self.assertIn("No quota reading", usage.summary_status([], [], {}, {}, False, 100))

    def call(self, ts, size=100, writes=0):
        return usage.record(ts, 'example', 'Terminal', 'gpt-6.1-sol', 'high',
                            (size, 20, 10, 3, size+10), {}, writes)

    def test_price_boundary_is_per_call(self):
        self.assertEqual(self.call(1, 272000)['rates'], [2, .1, 10])
        self.assertEqual(self.call(1, 272001)['rates'], [4, .2, 15])
        self.assertFalse(self.call(1, 272001, 1)['known'])

    def test_local_midnight_and_expired_meter(self):
        now = datetime(2026, 1, 2).timestamp()
        calls = [self.call(now+t) for t in (-1, 0, 1)]
        ranges = brief.periods(calls, now, dict(short_reset=now, week_reset=now+3600), usage.agg)
        self.assertNotIn('5 hours', ranges)
        self.assertEqual(ranges['Today'][1]['calls'], 1)
        self.assertEqual(ranges['Week'][1]['calls'], 2)
        self.assertEqual(ranges['Lifetime'][1]['calls'], 2)

    def test_only_pure_reads_leave_terminal_group(self):
        item = dict(type='CommandExecution', parsed_cmd=[dict(type='search'), dict(type='read')])
        self.assertEqual(telemetry.action_category(item), 'read/search')
        item['parsed_cmd'].append(dict(type='unknown'))
        self.assertEqual(telemetry.action_category(item), 'terminal')

    def test_inherited_header_and_duplicate_usage(self):
        source = Path(__file__).parent/'fixtures'/'rollout-0.179.jsonl'
        rows = [json.loads(line) for line in source.read_text().splitlines()]
        rows[1]['ordinal'] = 2
        rows.insert(1, dict(rows[0], ordinal=1, payload=dict(id='parent', originator='codex-tui')))
        counts = rows[4]['payload']['info']['last_token_usage']
        rows.insert(4, dict(rows[3], type='token_usage_record',
                           payload=dict(rows[3]['payload'], usage=counts)))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'sessions'/source.name
            path.parent.mkdir()
            path.write_text('\n'.join(map(json.dumps, rows)))
            calls, _, _ = usage.scan(Path(folder))
        self.assertEqual([(c['cid'], c['total'], c['model_match']) for c in calls],
                         [('fixture-child', 11, True)])
