import json
from pathlib import Path
import tempfile
import unittest

import check_usage
import telemetry

ROOT=Path(__file__).resolve().parent


class TelemetryTests(unittest.TestCase):
    def scan_fixture(self,name):
        home=Path(tempfile.mkdtemp())
        target=home/'sessions'/'rollout-fixture.jsonl'
        target.parent.mkdir(parents=True)
        target.write_text((ROOT/'fixtures'/name).read_text())
        activity={}
        calls,sessions,diag=check_usage.scan(home,activity)
        return calls,sessions,diag,activity

    def test_old_shape_keeps_tokens_and_marks_missing_ttft_unavailable(self):
        calls,sessions,diag,activity=self.scan_fixture('rollout-0.174.jsonl')
        self.assertEqual(sessions,1)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['total'],15)
        self.assertFalse(diag)
        turn=next(r for r in activity['events'] if r['kind']=='turn_complete')
        self.assertEqual(turn['schema_version'],telemetry.SCHEMA_VERSION)
        self.assertEqual(turn['duration_ms'],2200)
        self.assertIsNone(turn['first_token_ms'])

    def test_fork_uses_only_events_at_explicit_ordinal_boundary(self):
        calls,sessions,diag,activity=self.scan_fixture('rollout-0.179.jsonl')
        self.assertEqual(sessions,1)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['total'],11)
        self.assertEqual(calls[0]['source'],'Subagent / review')
        self.assertFalse(check_usage.incomplete(diag))
        self.assertEqual(diag['fork inherited history skipped at explicit boundary'],1)
        tool=next(r for r in activity['events'] if r['kind']=='tool')
        self.assertEqual((tool['category'],tool['status'],tool['duration_ms']),('terminal','completed',1500))
        turn=next(r for r in activity['events'] if r['kind']=='turn_complete')
        self.assertEqual(turn['first_token_ms'],900)

    def test_missing_fork_boundary_is_not_counted(self):
        home=Path(tempfile.mkdtemp());target=home/'sessions'/'rollout-missing.jsonl'
        target.parent.mkdir(parents=True)
        target.write_text('\n'.join([
            json.dumps({'timestamp':'2026-02-01T00:00:00Z','type':'session_meta','payload':{
                'id':'fixture-unknown-fork','originator':'codex_exec','forked_from_id':'fixture-parent'}}),
            (ROOT/'fixtures'/'rollout-0.174.jsonl').read_text().splitlines()[3],
        ])+'\n')
        calls,sessions,diag=check_usage.scan(home)
        self.assertEqual(calls,[])
        self.assertEqual(sessions,0)
        self.assertFalse(check_usage.incomplete(diag))
        self.assertIn('forks without explicit history boundary',diag)

    def test_action_categories_do_not_retain_names(self):
        self.assertEqual(telemetry.action_category({'type':'CommandExecution','command':'private text'}),'terminal')
        self.assertEqual(telemetry.action_category({'type':'McpToolCall','actionName':'web_search'}),'web')
        self.assertEqual(telemetry.action_category({'type':'McpToolCall','actionName':'file_patch'}),'edit/write')

    def test_invalid_durations_are_unavailable(self):
        self.assertIsNone(telemetry.valid_duration(200,100))
        self.assertIsNone(telemetry.valid_duration(True,100))
        self.assertEqual(telemetry.valid_duration(100,250),150)

    def test_linked_helper_work_reconciles_and_keeps_overhead_separate(self):
        def usage(cid,interaction,helper,total):
            return dict(cid=cid,interaction=interaction,root_interaction=1,root_user_linked=True,
                        is_helper=helper,ts=100+interaction,model='fixture-model · high',
                        total=total,fresh_in=total-5,cache_read=5,out=5,cost=.2,known=True)
        calls=[usage('fixture-main',1,False,20),usage('fixture-helper',2,True,30)]
        records=[dict(kind='tool',root_interaction=1,category='terminal',status='completed',duration_ms=10)]
        result=telemetry.summarize(calls,records,{1})
        self.assertEqual(result['requests']['linked_requests'],1)
        self.assertEqual(result['requests']['main']['calls']+result['requests']['helper']['calls'],
                         result['requests']['combined']['calls'])
        self.assertEqual(result['requests']['combined']['tokens'],50)
        self.assertEqual(result['requests']['helper_fresh_input'],25)
        self.assertTrue(all(result['requests']['reconciliation'].values()))
        self.assertEqual(result['requests']['linked_tool_actions'],1)

    def test_matched_performance_holds_activity_bands_constant(self):
        now=1_800_000_000
        calls=[];events=[]
        for period,days,duration in (('previous',10,1000),('current',2,2000)):
            for index in range(3):
                ts=now-days*86400-index
                interaction=len(calls)+1
                calls.append(dict(ts=ts,cid=f'{period}-{index}',source='Terminal',slug='model-a',
                    model='model-a · high',fresh_in=1000,cache_read=0,out=100,thinking=20,
                    total=1100,cost=1.1,known=True,ctx_used=1000,is_helper=False,
                    root_user_linked=True,root_interaction=interaction,interaction=interaction))
                events.append(telemetry.EventRecord(kind='turn_complete',source='Terminal',interaction=interaction,
                    root_interaction=interaction,started_ms=(ts-3)*1000,completed_ms=ts*1000,
                    duration_ms=duration,first_token_ms=2000).row())
        result=telemetry.summarize(calls,events,now=now)
        self.assertEqual(len(result['matched_performance']),1)
        row=result['matched_performance'][0]
        self.assertEqual((row['previous_turns'],row['current_turns']),(3,3))
        self.assertEqual((row['previous_duration_ms'],row['current_duration_ms']),(1000,2000))
        self.assertEqual(row['previous_api_value'],1.1)
        self.assertTrue(result['matched_performance_ready'])

    def test_matched_performance_requires_three_turns_per_equal_stratum(self):
        now=1_800_000_000
        calls=[];events=[]
        for days in (10,2):
            for index in range(2):
                ts=now-days*86400-index;interaction=len(calls)+1
                calls.append(dict(ts=ts,source='Terminal',model='model-a · high',slug='model-a',
                    fresh_in=1000,cache_read=0,out=100,thinking=20,total=1100,cost=1.1,known=True,
                    ctx_used=1000,is_helper=False,root_user_linked=True,root_interaction=interaction,
                    interaction=interaction))
                events.append(telemetry.EventRecord(kind='turn_complete',source='Terminal',interaction=interaction,
                    root_interaction=interaction,completed_ms=ts*1000,duration_ms=1000,
                    first_token_ms=500).row())
        self.assertEqual(telemetry.summarize(calls,events,now=now)['matched_performance'],[])
        self.assertFalse(telemetry.summarize(calls,events,now=now,complete=False)['matched_performance_ready'])

    def test_fork_inherited_cumulative_counter_does_not_flag_mismatch(self):
        rows=[json.loads(line) for line in (ROOT/'fixtures'/'rollout-0.179.jsonl').read_text().splitlines()]
        for row in rows:
            if row.get('type')=='event_msg' and row.get('payload',{}).get('type')=='token_count':
                total=row['payload']['info']['total_token_usage']
                total['input_tokens']+=100
                total['total_tokens']+=100
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'sessions'/'rollout-0.179.jsonl'
            target.parent.mkdir(parents=True)
            target.write_text('\n'.join(json.dumps(r) for r in rows)+'\n')
            calls,sessions,diag=check_usage.scan(Path(tmp))
        self.assertEqual((sessions,len(calls),calls[0]['total']),(1,1,11))
        self.assertFalse(check_usage.incomplete(diag))
        self.assertNotIn('nonmatching cumulative counters',diag)


if __name__=='__main__':
    unittest.main()
