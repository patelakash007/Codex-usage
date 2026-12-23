# Data sources and metric definitions

Checked locally on 2026-12-21. The scanner reads local stores read-only; only numeric counts, timestamps, status enums, and anonymous categories enter reports. Prompts, replies, tool arguments/results, paths, credentials, raw account IDs, and raw conversation/turn IDs are not exported.

## Sources

| Source | Fields used | Coverage and limits |
|---|---|---|
| `CODEX_HOME/sessions/rollout-*.jsonl` | `session_meta`, `turn_context`, `event_msg.token_count`, turn lifecycle, `item_completed`, and `compacted` event types | Phone-local CLI, scripted CLI, Remote Control, and child sessions that have supported origin metadata. Older records may omit timing, effort, turn linkage, or lifecycle status. |
| `CODEX_HOME/archived_sessions/rollout-*.jsonl` | Same fields as active sessions | May contain copied records. Token and activity events are de-duplicated in memory. |
| `CODEX_HOME/state_5.sqlite` | Read-only `threads.id`, `tokens_used`, and `originator` index fields | Used only to detect count mismatches. Titles, previews, first messages, and paths are not read. A missing or stale index is a coverage warning, not a token source. |
| Read-only Codex account limits and plan history | Plan, window limits/resets, account model-share percentages, account token totals, and report timestamps | Account-wide data can include other devices and delayed activity. It is kept separate from phone logs and saved API-price equivalents. |
| `rates.json` and dated copies under `archive/rates/` | Saved per-model fresh input, cached input, and output reference prices | Manual reference data. Ordinary refresh does not browse or rewrite prices. Missing prices remain unavailable. |
| `history.csv`, `plan_history.csv`, `plan_breakdown.csv`, daily files | Dated aggregate meter and usage observations | Reports retain history across checks. Account and phone activity can overlap; their token totals must not be added. |

The active CLI versions present at the inventory date were 0.174.0, 0.175.0, 0.177.1, 0.177.3, 0.178.0, and 0.179.0. The scanner treats fields as optional and normalizes supported numeric telemetry to internal schema version 1. Synthetic, content-free shape fixtures live in `fixtures/`.

## Metric definitions

| Metric | Source and calculation | Meaning and unavailable cases |
|---|---|---|
| Token event | Cumulative `event_msg.token_count` deltas, with the existing `last_token_usage` reconciliation | One recorded model usage event; unchanged token-accounting path. `token_usage_record` is not added because it can describe the same usage. |
| Request/message link | Explicit `turn_id` on user message and usage/lifecycle records, with `turn_context` fallback | Count and cost a linked turn only when the log supplies an explicit usable association. Ambiguous turns stay out of request estimates. |
| Turn duration | CLI `duration_ms`, bounded by the same event's `started_at` and `completed_at`; seconds-resolution boundary fallback only when duration is missing | Whole-turn elapsed time. It includes model work, tools, and waiting; it is not generation speed or thinking time. |
| First-token delay | `task_complete.time_to_first_token_ms`, accepted only when nonnegative and no longer than the valid turn duration | CLI-reported time from turn start to the first model token. It is not first visible text on screen. |
| Text-item rate | `AgentMessage.content_token_count` divided by its valid `item_completed` start/end interval | Completed text-item tokens per second, shown separately from streaming speed. Item boundaries may include client-side handling. Streaming tokens/second is unavailable. |
| Tool attempts/actions | `item_completed.item.type` for command, file change, extension, image, MCP, collaboration, and subagent actions | Attempts count observed action items; completed, failed, and declined statuses are separate. Broad categories use metadata in memory; tool names, commands, paths, arguments, and results are discarded. |
| Tool time | Valid `item_completed.started_at_ms` to `completed_at_ms` | Per-action duration samples only. Overlapping durations are not summed into a false total wait. |
| Interruptions/errors | Explicit `turn_aborted`/`task_aborted` events and presence of a `task_complete.error` value | Error text is never retained. Explicit retry markers are not present in the inspected logs, so retry count is unavailable. |
| Checkpoint/compaction | `ContextCompaction` completed items and `compacted` records | Explicit checkpoint count. No checkpoint content is read into reports. |
| Helper linkage | `parent_thread_id` plus `root_turn_id`/turn linkage, followed through known parent sessions | Combined request estimates include only calls linked to a user turn. Unlinked child usage remains in overall phone totals and is reported as incomplete coverage. |
| Fork usage | `subagent_history_start_ordinal` and each rollout line's `ordinal` | Inherited prefix events are skipped; only records at or after the explicit child boundary count. Forks without both a boundary and ordinals are excluded and shown in the coverage diagnostics; their new usage cannot be measured safely. |
| Thinking duration | No separate duration field found | Unavailable. Thinking tokens are measured; seconds are not derived from token counts or whole-turn duration. |
| Hidden experiment/routing assignment | No supported assignment marker found | Backend variant, routing, or hidden experiment is unknown. |

Official Codex rollout definitions describe `subagent_history_start_ordinal` as a boundary for the child's own projected history and the turn-complete timing event as a turn-level measurement: [thread store types](https://github.com/openai/codex/blob/main/codex-rs/thread-store/src/types.rs), [history projection boundary](https://github.com/openai/codex/blob/main/codex-rs/thread-store/src/local/thread_history_materialization.rs), and [turn completion timing](https://github.com/openai/codex/blob/main/codex-rs/core/src/tasks/mod.rs).

## Coverage notes

- Normal refresh remains offline HTML generation plus the existing read-only account request. It submits no model prompts and does not scrape prices.
- Local timing does not cover off-device work, Cloud Agents without local rollout files, browser-only sessions, or provider time spent outside the recorded fields.
- Only matching, complete account periods are used for model quota references. These references are observations, not fixed plan allowances.
- `time_to_first_token_ms` is recorded by the CLI. Visible rendering time and pure model generation time are not separately available.
- A child session can be linked by parent/root metadata while its own turn is incomplete. Such calls count in overall totals but do not enter completed-request comparisons.
- Tool waiting can overlap model and helper activity. Per-item medians are meaningful; summing them is not.
- Matched performance compares equal rolling seven-day windows only when at least three linked completed turns share a model/effort, source, mean context band, cache band, helper presence, tool-load band, and request position. It compares medians for first-token delay, whole-turn time, thinking tokens, and fully priced request API value; it cannot establish that the tasks were equivalent.
- A matching token_usage_record checks the model label against turn settings when turn and usage counters agree. Only token_count contributes tokens.
- A checkpoint and its paired timing event count as one compaction. Before and after figures compare observed request sizes.
- Commands classified entirely as reads, file listings or searches count as read/search. Mixed or unknown commands stay under terminal.
