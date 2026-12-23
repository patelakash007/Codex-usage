"""Turn linkage stays in memory and never retains user message content."""
import json
import tempfile
import unittest
from pathlib import Path

import check_usage as usage


class InteractionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "sessions").mkdir()

    @staticmethod
    def meta():
        return {"type": "session_meta", "payload": {"id": "private-thread-id", "originator": "codex-tui"}}

    @staticmethod
    def event(kind, turn_id=None, **extra):
        payload = {"type": kind}
        if turn_id is not None:
            payload["turn_id"] = turn_id
        payload.update(extra)
        return {"type": "event_msg", "payload": payload}

    @staticmethod
    def context(model="gpt-6.3-astra", effort="medium", turn_id=None):
        payload = {"model": model, "effort": effort}
        if turn_id is not None:
            payload["turn_id"] = turn_id
        return {"type": "turn_context", "payload": payload}

    @staticmethod
    def user_message(text="PRIVATE_USER_TEXT", turn_id=None):
        payload = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        if turn_id is not None:
            payload["turn_id"] = turn_id
        return {"type": "response_item", "payload": payload}

    @staticmethod
    def token(cumulative, delta, timestamp):
        def usage_counts(rows):
            inputs, output = rows, max(1, rows // 10)
            reasoning = output // 5
            return dict(input_tokens=inputs, cached_input_tokens=0, output_tokens=output,
                        reasoning_output_tokens=reasoning, total_tokens=inputs + output)
        return {"type": "event_msg", "timestamp": f"2026-12-21T00:00:{timestamp:02d}Z",
                "payload": {"type": "token_count", "info": {
                    "total_token_usage": usage_counts(cumulative),
                    "last_token_usage": usage_counts(delta),
                }, "rate_limits": {}}}

    def scan_lines(self, lines, name="rollout-test.jsonl", directory="sessions"):
        target = self.home / directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return usage.scan(self.home)[0]

    def test_two_events_link_to_one_completed_user_turn(self):
        lines = [self.meta(), self.event("task_started", "turn-a"), self.context(turn_id="turn-a"),
                 self.user_message(), self.token(1000, 1000, 1), self.token(2000, 1000, 2),
                 self.event("task_complete", "turn-a")]
        calls = self.scan_lines(lines)
        self.assertEqual(len(calls), 2)
        self.assertIsNotNone(calls[0]["interaction"])
        self.assertEqual(calls[0]["interaction"], calls[1]["interaction"])
        self.assertTrue(all(c["interaction_has_user_message"] for c in calls))
        self.assertTrue(all(c["turn_complete"] for c in calls))
        self.assertNotIn("PRIVATE_USER_TEXT", repr(calls))

    def test_distinct_user_turns_have_distinct_interactions(self):
        lines = [self.meta()]
        for turn, base, second in (("turn-a", 1000, 1), ("turn-b", 2000, 2)):
            lines += [self.event("task_started", turn), self.context(turn_id=turn),
                      self.user_message(f"private {turn}"), self.token(base, 1000, second),
                      self.event("task_complete", turn)]
        calls = self.scan_lines(lines)
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0]["interaction"], calls[1]["interaction"])
        self.assertTrue(all(c["interaction_has_user_message"] and c["turn_complete"] for c in calls))
        self.assertNotIn("private turn-a", repr(calls))
        self.assertNotIn("private turn-b", repr(calls))

    def test_legacy_events_without_turn_id_claim_no_message(self):
        lines = [self.meta(), self.context(), self.user_message(), self.token(1000, 1000, 1)]
        calls = self.scan_lines(lines)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["interaction"])
        self.assertFalse(calls[0]["interaction_has_user_message"])
        self.assertFalse(calls[0]["turn_complete"])

    def test_incomplete_or_aborted_turns_are_not_complete_samples(self):
        lines = [self.meta(),
                 self.event("task_started", "unfinished"), self.context(turn_id="unfinished"),
                 self.user_message("unanswered"), self.token(1000, 1000, 1),
                 self.event("task_started", "aborted"), self.context(turn_id="aborted"),
                 self.user_message("interrupted"), self.token(2000, 1000, 2),
                 self.event("turn_aborted", "aborted", reason="interrupted")]
        calls = self.scan_lines(lines)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(c["interaction_has_user_message"] for c in calls))
        self.assertFalse(any(c["turn_complete"] for c in calls))
        typical = {c["interaction"] for c in calls
                   if c["interaction_has_user_message"] and c["turn_complete"]}
        self.assertEqual(typical, set())

    def test_model_switch_inside_turn_keeps_each_event_model(self):
        lines = [self.meta(), self.event("task_started", "turn-switch"),
                 self.context("gpt-6-luna", "high", "turn-switch"), self.user_message(),
                 self.token(1000, 1000, 1), self.context("gpt-6.3-astra", "medium", "turn-switch"),
                 self.token(2000, 1000, 2), self.event("task_complete", "turn-switch")]
        calls = self.scan_lines(lines)
        self.assertEqual([c["slug"] for c in calls], ["gpt-6-luna", "gpt-6.3-astra"])
        self.assertEqual(calls[0]["interaction"], calls[1]["interaction"])
        self.assertTrue(all(c["turn_complete"] for c in calls))

    def test_archived_and_current_duplicate_events_do_not_double_count(self):
        lines = [self.meta(), self.event("task_started", "turn-duplicate"),
                 self.context(turn_id="turn-duplicate"), self.user_message(),
                 self.token(1000, 1000, 1), self.event("task_complete", "turn-duplicate")]
        self.scan_lines(lines, directory="sessions")
        (self.home / "archived_sessions").mkdir()
        self.scan_lines(lines, directory="archived_sessions")
        calls, n, diagnostics = usage.scan(self.home)
        self.assertEqual((len(calls), n, dict(diagnostics)), (1, 1, {}))
        self.assertTrue(calls[0]["interaction_has_user_message"])
        self.assertTrue(calls[0]["turn_complete"])


if __name__ == "__main__":
    unittest.main()
