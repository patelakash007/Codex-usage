"""Short HTML and Markdown views for performance, tool, and helper aggregates."""
from html import escape
import math
import telemetry
from insights import table


def _value(value, digits=0, suffix=''):
    if value is None or not isinstance(value,(int,float)) or not math.isfinite(value):return '—'
    return f'{value:,.{digits}f}{suffix}'


def _money(value):
    return '—' if value is None else f'${value:,.2f}'


def _duration(value):
    if value is None:return '—'
    return f'{value/1000:.2f} s' if value>=1000 else f'{value:.0f} ms'


def performance(data):
    rows=[]
    for row in data['performance']:
        rows.append([row['model'],row['completed_turns'],
                     f'{_duration(row["median_first_token_ms"])} ({row["ttft_samples"]})',
                     f'{_duration(row["median_turn_duration_ms"])} ({row["turn_duration_samples"]})',
                     f'{_value(row["median_thinking_tokens"])} ({row["thinking_samples"]})',
                     f'{_value(row["median_text_item_tokens_per_second"],1)} ({row["text_item_samples"]})'])
    breakdown=[]
    for row in data.get('performance_breakdowns',[]):
        breakdown.append([row['model'],row['dimension'],row['label'],row['samples'],
                          f'{_duration(row["median_first_token_ms"])} ({row["ttft_samples"]})',
                          f'{_duration(row["median_turn_duration_ms"])} ({row["duration_samples"]})'])
    split=(table(['Model and effort','Group','Band','Replies','Reply start (n)','Full reply (n)'],breakdown)
           if breakdown else '<p class="kpi-sub">No similar reply groups with enough recorded timings.</p>')
    matched=[]
    for row in data.get('matched_performance',[]):
        value=lambda key:_duration(row[key])
        api=(f'{chr(36)}{row["previous_api_value"]:.4f} → {chr(36)}{row["current_api_value"]:.4f}'
             if row['previous_api_value'] is not None and row['current_api_value'] is not None else '—')
        matched.append([row['model'],row['source'],row['context']+' · '+row['cache'],
                        row['helper_load']+' · '+row['tool_load'],row['request_position'],
                        f'{row["previous_turns"]} → {row["current_turns"]}',
                        value('previous_ttft_ms')+' → '+value('current_ttft_ms'),
                        value('previous_duration_ms')+' → '+value('current_duration_ms'),
                        _value(row['previous_thinking_tokens'])+' → '+_value(row['current_thinking_tokens']),
                        api])
    matched_html=(table(['Model and effort','Source','Context · cache','Helper · tool load','Request position',
                         'Turns prev → now','First token','Whole turn','Thinking tokens','Request API value'],
                        matched) if matched else
        '<p class="kpi-sub">Comparison paused because some phone records do not match. See Details for why.</p>'
        if not data.get('matched_performance_ready') else
        '<p class="kpi-sub">No seven-day strata have at least three completed turns in both windows with the same model/effort, source, context, cache, helper, tool-load, and request-position bands.</p>')
    return ('<div class="viz-box"><div class="row-between"><h3>Reply speed</h3><span class="pill pill-lav">Measured</span></div>'+
            table(['Model and effort','Completed replies','Time until answer starts (samples)','Time to finish answer (samples)','Reasoning tokens (samples)','Text speed (tokens/second)'],rows)+
            '<div class="insight"><h4>Compare similar replies</h4>'+split+'</div>'+
            '<div class="insight"><h4>Matched performance across equal seven-day windows</h4>'+matched_html+
            '<p class="kpi-sub">Compares the same model and recorded request conditions across both weeks. At least three replies per week are required. This measures speed and price, not answer quality.</p></div>'+
            '<p class="kpi-sub">Times are typical medians; sample counts appear in parentheses. Finish time includes tools and waiting. Text speed measures model text output.</p></div>')


def tools(data):
    rows=[]
    for row in data['tools']:
        rows.append([row['category'],row['attempts'],row['completed'],row['failed'],
                     row['cancelled_or_declined'],f'{_duration(row["median_duration_ms"])} ({row["duration_samples"]})'])
    a=data['activity']
    reliability=(f'<p class="kpi-sub">{a["turns_completed"]:,} replies completed · '
                 f'{a["turns_interrupted"]:,} stopped early · {a["turn_errors"]:,} errors · '
                 f'{a["context_checkpoints"]:,} context summaries.</p>')
    return ('<div class="viz-box"><div class="row-between"><h3>Actions and completion</h3><span class="pill pill-sun">Observed actions</span></div>'+
            table(['Action type','Tried','Done','Failed','Stopped','Usual time (samples)'],rows)+reliability+
            '<p class="kpi-sub">Tool times overlap with reply time, so they are shown separately.</p></div>')


def helpers(data):
    r=data['requests'];m=r['main'];h=r['helper'];c=r['combined']
    if not r['linked_requests']:
        intro='No helper comparison yet. The local logs do not link enough calls to user messages.'
    else:
        intro=(f'{r["linked_requests"]:,} messages linked to model calls · '
               f'{r["call_coverage_pct"]:.1f}% of phone calls included.')
    tiles=[]
    for label,value in (('Main replies',m),('Helper replies',h),('Together',c)):
        tiles.append('<article class="allowance-tile"><h4>'+escape(label)+'</h4>'+
                     f'<div class="allowance-number">{_value(value["calls"])} <span>calls</span></div>'+
                     f'<p class="kpi-sub">{_value(value["tokens"])} tokens · {_money(value["api_value"])} at API prices</p></article>')
    overhead=(f'<p class="kpi-sub">In {r["helper_requests"]:,} requests with helpers, helpers read '
              f'{r["helper_fresh_input"]:,} new input tokens and produced {r["helper_output"]:,} output tokens. '
              f'Later main replies read {r["parent_followup_fresh_input"]:,} new input tokens. '
              f'Helper API price {_money(r["helper_api_value"])}; later main-reply API price {_money(r["parent_followup_api_value"])}.</p>')
    samples=(f'<p class="kpi-sub">{r["priced_requests"]:,} requests have prices · typical {_money(r["typical_api_value"])} · '
             f'large (90th percentile) {_money(r["heavy_api_value_p90"])} · largest {_money(r["largest_api_value"])}.</p>')
    return ('<div class="viz-box"><div class="row-between"><h3>Helper work</h3><span class="pill pill-primary">What the logs connect</span></div>'+
            f'<p>{escape(intro)}</p><div class="allowance-grid">{"".join(tiles)}</div>'+
            '<div class="insight"><h4>More about helper use</h4>'+overhead+samples+'</div>'+
            '<p class="kpi-sub">Main and helper totals add up to the combined total. API prices are blank when any call has no saved price.</p></div>')


def html(data):
    return '<div class="activity-grid">'+performance(data)+tools(data)+helpers(data)+'</div>'


def markdown(data):
    r=data['requests'];m=r['main'];h=r['helper'];c=r['combined'];a=data['activity']
    lines=['## Performance and activity',
           f'Completed turns: {a["turns_completed"]}; interrupted: {a["turns_interrupted"]}; turn errors: {a["turn_errors"]}; explicit checkpoints: {a["context_checkpoints"]}.',
           'Retry count unavailable: no explicit retry marker was found.',
           '', '| Model and effort | Turns | Median first token | Median whole turn | Median thinking tokens | Text item tokens/s |',
           '|---|---:|---:|---:|---:|---:|']
    for row in data['performance']:
        lines.append('| '+' | '.join([row['model'],str(row['completed_turns']),
            _duration(row['median_first_token_ms'])+f' (n={row["ttft_samples"]})',
            _duration(row['median_turn_duration_ms'])+f' (n={row["turn_duration_samples"]})',
            _value(row['median_thinking_tokens'])+f' (n={row["thinking_samples"]})',
            _value(row['median_text_item_tokens_per_second'],1)+f' (n={row["text_item_samples"]})'])+' |')
    lines+=['','First-token delay is CLI-recorded time to the first model token. Whole-turn duration includes tools and waiting. '
            'Thinking values are token counts, not seconds. Text-item throughput is not streaming speed; first visible text and thinking seconds are unavailable.','',
            '## Linked helper work',
            f'Linked requests: {r["linked_requests"]}; linked calls: {r["linked_calls"]}/{data["all_calls"]} '
            f'({r["call_coverage_pct"]:.1f}%).',
            f'Main: {m["calls"]} calls, {m["tokens"]} tokens, {_money(m["api_value"])} API value.',
            f'Helpers: {h["calls"]} calls, {h["tokens"]} tokens, {_money(h["api_value"])} API value.',
            f'Combined: {c["calls"]} calls, {c["tokens"]} tokens, {_money(c["api_value"])} API value.',
            f'Linked helper requests: {r["helper_requests"]}; helper fresh input {r["helper_fresh_input"]:,}; '
            f'helper output {r["helper_output"]:,}; parent follow-up fresh input {r["parent_followup_fresh_input"]:,}.',
            'Combined estimates exclude uncertain links. Main and helper call/token splits reconcile to combined totals.','']
    return lines
