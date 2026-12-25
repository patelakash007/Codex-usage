# Codex-usage

A phone-friendly dashboard for Codex CLI. Check remaining quota, see where tokens went, and compare speed, caching and estimated API value over time. Runs manually with Python 3.11+ and a signed-in Codex CLI. The HTML works offline without JavaScript.

## Live dashboard and public samples

The live GitHub Pages site is [Codex-usage](https://patelakash007.github.io/Codex-usage/). Open the [current dashboard](https://patelakash007.github.io/Codex-usage/report.html), or browse the public snapshot files in [`examples/`](examples/): the report, automatic findings summary, local history, daily totals, and account quota history.

Public samples contain aggregate usage and account-window data. They do not include prompts, replies, tool arguments, raw IDs, emails, credentials, raw session logs, account JSON, billing files, archives, or personal notes.

## Start in Termux

From the project directory, run these commands.

```sh
./codex-watch refresh
./codex-watch open
```

For a shortcut, run `mkdir -p ~/.local/bin` and `ln -s "$PWD/codex-watch" ~/.local/bin/codex-watch` with that directory on your PATH. Use `codex-watch status` for the last saved reading.

- **refresh** reads local logs and requests account usage. It sends no model prompts. Use **refresh --offline** for saved meters or add **--no-log** to preview without recording a check.
- **demo** builds a fictional local preview (`examples/fictional-report.html`, gitignored) without a login.
- **publish** tests the project, updates the public dashboard and copies approved aggregate history files into `examples/`, then commits only those public files and pushes `main`. It publishes the root findings summary only when no local notes follow its automatic-summary marker. It does not refresh account data or run a model prompt. Review the public snapshot before publishing; use `codex-watch refresh` first if you want a newer report.

Read [Data sources](DATA_SOURCES.md) for how the numbers work. The optional [retests](RETESTS.md) use quota and run separately.

## What to read first

Start with **Overview**. It shows how much of each account limit remains, when those limits reset, and how much use this phone recorded. The estimated price is a comparison at standard API prices, not your subscription bill. If a reading is saved instead of live, the date is shown beside it.

Use the CSS-only view selector to open:

- **Usage** for recent activity and the measured contributors to a comparable seven-day change.
- **Models** for a model-and-effort selector, full and remaining call/message/chat estimates, and workload fit.
- **Speed & tools** for reply timing, tool activity, interruptions, and linked helper work.
- **Prices & limits** for usage-price comparisons, account allowances, and cache-upside estimates.
- **Changes** for quota history, model shifts and what happened after context compaction.
- **Details** for source coverage, historical checks, detailed model comparisons, price references, and no-cache arithmetic.
- **All** to display every view together.

### Practical allowance estimates

The Models view asks **How much more can I do right now?** Select one model and effort at a time. Estimates use whichever of the live five-hour and weekly limits is tighter. Models share the same account limits. The pace card spreads requests over the time until reset; under 24 hours, it shows work left until reset instead of inventing a daily rate.

The Models section follows the same approach as the Antigravity dashboard:

- **How much work fits in each limit?** Switch between the five-hour and weekly limits. See estimated AI requests, messages, and chats for each model based on recent use.
- **Does my usual workload fit?** Project your busiest five-hour and seven-day call counts, and your last-seven-day count, onto one model at its own average call size. Below 85% is described as fitting; 85–100% is near; above 100% is over. These are scenarios, not actual per-model charges or quality rankings.
- **How many chats fit in one limit?** Compare typical (median), heavy (90th percentile), and biggest recorded single-model chats.
- **What do longer inputs cost?** Compare average call values and estimated quota use for ten calls at different input sizes.

Codex does not publish a fixed API-dollar allowance. For each model and each window, the report finds the latest usable account period and matches phone calls in exactly `[period start, min(period end, report date))`. Its observed API-value reference is:

```text
Full API-value reference = matching phone API value × 100 / model's account percentage points
Full calls = reference / average API value per call
Typical messages or chats = reference / median API value per linked message or chat
Remaining work = smaller of the five-hour and weekly remaining work estimates
```

The references are recalculated from observations rather than hardcoded. They are API-equivalent estimates of work, not credits, guaranteed caps, or provider billing rules. Account shares combine effort levels and may include other devices or Cloud Agents; phone calls cover this device. Each effort row uses its own observed call sizes with the model's shared reference. Workload changes, outside activity, and reporting delays can change the result. The Value section shows the exact basis dates, phone call count, local API value, and account share for each reference.

Capacity uses up to 30 days of retained phone calls and at least ten priced events per model-and-effort row. Missing prices, incomplete scanner records, missing account identity, or absent matching shares leave estimates unavailable instead of suggesting zero quota use. Exhausted account periods are excluded from reference calibration. Remaining-work estimates require valid live readings for both windows. Saved/offline views retain historical capacity but do not estimate current remaining work.

Message estimates require ten completed, single-model requests. They include linked helper costs only when ten fully linked, same-model requests are available; otherwise the card says **main-only**. Chat estimates require three completed, single-model chats with at least two linked turns. Uncertain links and mixed-model samples are excluded. The scanner uses raw IDs only in memory; reports and CSVs contain anonymous aggregates without turn IDs or conversation content.

The report is pure Python and offline HTML with no JavaScript. View tabs, model/effort selection, allowance period selection, and the theme switch use CSS. Run `codex-watch refresh` to update the report, findings, and dated aggregate journals.

### What if I use Cloud Agents or get a reset?

Keep using Codex normally. Cloud Agents, web sessions and other devices can use quota without writing phone logs. When the allowance falls with no new local tokens, the report mentions possible outside use or a delayed update and starts a new comparison.

The tracker also checks whether account usage rose by at least five percentage points while phone API value rose by less than five cents. This works across several checks, such as a two-point rise followed by another three. The tracker skips estimates that overlap the unexplained rise and starts fresh. All original readings stay saved. A rise in remaining quota can be a reset or adjustment.

A quick drop in the reported **percentage used** between different chats can recover. When it returns to the earlier level within two minutes of the previous high reading, the tracker marks a brief dip. It preserves the observations and skips a dollar estimate for that period. The two-minute rule describes the timing only. An unresolved drop or one within the same chat remains separate. Neither case proves the cause.

## Three numbers to keep separate

1. **Quota left** shows the remaining five-hour and weekly allowances when you checked. The live Codex meter uses whole percentages. Check the date if you are looking at a saved report.
2. **Account quota history** shows how much you used, in decimal percentages, through the date shown. Open a period for the models and apps that contributed. For example, if one model used 10% and the entire period used 25%, that model used 10 points of the full allowance. Each breakdown describes the same period. Adding the breakdowns together would count the same work more than once.
3. **Local usage** shows the token split and estimated API prices for the sessions recorded on this phone. The Codex account total can include work done elsewhere and can update later. Never add those two token totals together.

All dashboard dates are local unless marked UTC. On a phone, tap a section heading with an arrow to expand it. Swipe wide tables sideways. The HTML contains its own charts and styles and works offline.

### What a token means

- Fresh input is the part of the prompt or context read without cache reuse.
- Cached input is the part read from cache. The cache percentage is the fraction of all input reused.
- Reasoning is the part of output Codex identifies as thinking.
- Other output includes text and tool calls. Missing reasoning detail can put more tokens in this column.
- Add those four categories for total tokens. One request can involve many usage events.

### What the quota ratio means

The dashboard adds up the usage in reported five-hour windows and divides it by the weekly percentage used over the same time. If the five-hour windows add up to 64 points and the weekly meter moved 10 points, the observed ratio is 6.4. The five-hour meter resets repeatedly, so its points can add up to more than 100. This describes the two meters together. It does not tell you how many dollars or tokens the plan guarantees.

The comparison needs a common report date, matching plans, complete periods, at least 10 short-window points, no overlap or exhausted meters, and matching model shares within one percentage point. It keeps the last qualifying result for each week with its cutoff date. A shift above 8% from the previous comparable week on the same plan is a prompt to review. Missing periods can distort a ratio even when the model shares agree. The report also shows which ended periods came closest to the limit.

## Personal comparisons

For a purely local check, use `codex-watch refresh --offline`. Add `--no-log` to update just the HTML. The optional `--plan-usd`, `--paid-inr`, and `--inr-per-usd` flags retain the earlier 30-day assumption comparison. For an actual payment comparison, give one dated bill period: `--bill-start YYYY-MM-DD --bill-end YYYY-MM-DD --bill-amount 20 --bill-currency USD`. The start is included and the end is excluded. INR bills also require `--bill-inr-per-usd` with your chosen exchange rate. Saved bill periods appear in the dashboard alongside retained local calls, when those calls have known prices.

## Manual checks

Run `codex-watch` or `codex-watch status` for the last saved summary. Only `codex-watch refresh` runs a new check. It exits after updating the files. Nothing runs between checks. Custom bill settings apply only to the refresh where you supply them.

## How the data arrives

- The local checker reads usage metadata from active and archived Codex sessions under `CODEX_HOME` and checks the thread index. Your Termux wrapper marks sessions from the shared server as `codex_rc_termux`. Both the phone and a terminal attached to that server can contribute to this label. The separate account breakdown can show mobile triggers where Codex supplies them.
- The checker starts a temporary Codex app server over a private input/output connection to read account limits, reset counts when available, and token activity. It does not start, stop or pair your Remote Control server. It never spends a reset credit.
- For decimal history, it uses the same [seven-day plan history request](https://github.com/openai/codex/blob/main/codex-rs/backend-client/src/client/plan_history.rs) as the experimental Codex Plan screen. The signed-in CLI supplies authorization in memory. Only a read request goes to the fixed ChatGPT host, with no redirects. The tracker does not save your login token, raw account ID, email, prompts, replies, or thread IDs. A one-way workspace fingerprint separates saved account reports. Keep this folder private because the reports describe your usage.
- This experimental report may be delayed, incomplete or unavailable. The checker keeps previously downloaded history and labels the report date. A missing period is unknown. Refresh every few days to retain history beyond the server lookback. A later report can revise a period. Repeated downloads replace that period instead of adding the usage again.
- For a local-only check, run `codex-watch refresh --offline`. Add `--no-log` to regenerate only the dashboard. The browser may need a reload. If no sessions are readable, the checker leaves the existing reports in place.

## What gets counted

The headline includes the terminal, scripted Codex CLI sessions, Termux Remote Control and their locally recorded review agents. The source table separates them. The local totals come from the sessions and archived_sessions folders. Requests made elsewhere may affect the account meter without appearing here. For forks we skip inherited history and count new work after the explicit boundary. Without that boundary we skip the fork. Skipped forks and unsupported clients do not stop daily totals from updating. An unreadable record or a mismatch with the local index can still pause updates to daily totals and meter windows. The checker compares session totals with the local thread index when available.

One usage event may represent part of a user request. Cached tokens are a subset of input. Reasoning is a subset of output. Other output includes tool calls. The tracker stores aggregate figures, report times, usage categories and model names. It does not copy chat text, credentials or individual conversation costs into the reports.

## Reading the results

- **Usage and value** use retained records. The daily file keeps earlier, larger totals if logs disappear. When you come back after a gap, saved sessions can fill in days you missed. Zero means no observed activity. The current day and first day can be partial.
- **Thinking and cache** compare model and effort combinations. Cache reuse is observed within a session. Time gaps include model processing. Cache-upside estimates are bounded by fresh input and earlier context size in the same session; this is a size-based ceiling, not proof that text repeated or would be cached. The report keeps no-cache arithmetic in Advanced. Weekly comparisons use equal rolling seven-day windows, show the largest linked request beside the change as a scale check, and mark incomplete coverage.
- **Matched performance** appears in the Performance view when both rolling weeks have at least three completed turns in a shared model/effort, source, context, cache, helper, tool-load, and request-position band. It compares medians for first token, whole turn, thinking tokens, and priced request value. It holds recorded workload bands constant but cannot prove that tasks were equivalent or that a model caused a change.
- **Live quota** comes from the signed-in [Codex app server](https://developers.openai.com/codex/app-server/) through its read-only account limits method. No model prompt is submitted. If the connection fails the report labels the latest saved reading and checks its expiry.
- **Windows** use recorded meter events. The tracker tolerates 30 seconds of reset timestamp jitter. It skips estimates for reversed meters, depleted allowances, unpriced usage or movements under ten percentage points. One change of at least 25% in local API value per point compared with two earlier similar periods is described as too early to judge. Two comparable shifts in the same direction prompt a closer look. API rates and quota percentages measure different things. A change can reflect other devices, delayed updates or a different workload.
- **Manual checks** are most useful before and after substantial work within the same reset window. Small readings accumulate until ten points of movement. Comparisons between live checks require the same verified workspace at both ends and throughout. They stop at resets, missing workspace information, outside-only activity, offline or partial checks, pricing or plan changes, reversed counters and new unpriced usage. Older checks without a workspace fingerprint remain in history and are excluded from new dollar comparisons. Percentages are rounded. The checker cannot establish a universal dollar cap or guarantee that any model is unlimited.

## Prices and files

The reference file uses [OpenAI standard API text prices](https://developers.openai.com/api/docs/pricing/) and the model pages for [6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol), [6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra), [6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra), [6 Sol](https://developers.openai.com/api/docs/models/gpt-6-sol) and [5.6 Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna). See [Codex plan details](https://learn.chatgpt.com/docs/pricing) for the distinction between included usage and credits.

Dollar figures estimate the token component only. They exclude unpriced models, long inputs without a listed rate, explicit cache writes and separate tool charges. Requests above 272,000 input tokens use the listed long-input tier. Current reports reprice retained usage using rates.json. No automated price changes or scraping. Earlier rate files and check summaries are kept in archive. Cache savings compare against charging fresh input rates for all reads.

- `plan_history.csv` keeps decimal usage for each account window. `plan_breakdown.csv` separates models, apps, triggers and features.
- `quota_ratios.csv` records how the five-hour meter moved relative to the weekly meter.
- `account_daily.csv` stores account tokens by UTC date. `account_history.json` supports offline reports. `archive/plans/` holds distinct plan snapshots.
- `FINDINGS.md` preserves your notes below the automatic summary marker. `archive/days/` holds earlier versions of revised local daily totals.
- `history.csv` preserves the source of past checks and whether the meter was live. All new checks are manual.
- `performance_journal.csv` and `change_journal.csv` preserve dated aggregate timings and change observations. `model_reference_journal.csv` is written when a complete matched account reference is available. These journals contain no turn or thread IDs.
- `billing_history.csv` stores bill dates, amounts, currencies, and any explicitly supplied INR/USD rate. No card or account payment data is fetched.
- `DATA_SOURCES.md` defines supported source fields; `RETESTS.md` documents the bounded optional retest workflow.
- daily_history.csv stores date totals.
- quota_windows.csv summarizes windows recovered from sessions.
- allowance_estimates.csv exports the current per-model-and-effort full/remaining work estimates and their dated reference observations. It is replaced each refresh and contains no conversation or turn IDs.
- cap_history.csv is rebuilt from eligible live checks.
- The command shortcut is in ~/.local/bin/codex-watch. Run `python3 -B -m unittest` from this directory to test offline.
