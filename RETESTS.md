# Small, bounded model retests

`run_retest.py` is a separate command. Normal refresh does not run a benchmark or submit model prompts.

Example with two currently available models:

```sh
python3 -B run_retest.py --models gpt-6.1-sol,gpt-6.1-terra --reasoning high
```

The model names above only illustrate the syntax. Choose any two models you want to compare. The default is one sequential call per model. The harness uses a fresh synthetic metric batch for each call, disables user config and subagents, and verifies the recorded model and reasoning setting. A reply is never saved.

The hard limits are four total calls, two rounds per model, six percentage points in either quota window, 80% meter use, $2 of locally recorded API value, and 20 minutes. You can lower these limits, but the command refuses higher bounds. Each call gets a live reading before execution, an immediate reading after, and readings roughly five and fifteen seconds after. It stops on a reset, missing or unpriced local usage, unexpected local model activity, a tool call, failed model/effort verification, or a budget limit.

Keep other Codex work paused during the bracket. The harness finds overlapping phone-local calls and stops if it sees them. Account activity from another device or delayed reporting can still move the shared meter; a meter change is not attributed wholly to the tested model. The saved file in `retests/` contains dates, models, settings, numeric usage, tool counts, and meter snapshots only.

The current CLI has no separate speed-mode setting verified by this harness. First-token delay and whole-turn duration can still be compared from rollout telemetry, but a speed setting is reported unavailable until Codex exposes one that can be set and verified.

Usage telemetry cannot score answer accuracy. For task quality, keep a separate small set of checkable outputs or tests and record that result separately from quota measurements. Do not infer cost per successful task from token totals alone.
