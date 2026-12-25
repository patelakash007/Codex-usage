"""Versioned, in-memory summaries of numeric Codex rollout telemetry.

The scanner passes only timestamps, counts, status enums, and broad action
categories here. This module never accepts prompt text, command arguments,
tool results, or raw session/turn identifiers.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
import math
import statistics

SCHEMA_VERSION = 1
TOOL_TYPES = {
    "CommandExecution", "Extension", "FileChange", "ImageView",
    "McpToolCall", "CollabAgentToolCall", "SubAgentActivity",
}
KNOWN_STATUSES = {"completed", "failed", "declined", "cancelled", "canceled", "interrupted"}


def _text(value):
    return value.lower() if isinstance(value, str) else ""


def action_category(item):
    """Map safe tool metadata to a broad category; never return tool names."""
    kind = _text(item.get("type"))
    if kind == "commandexecution":
        commands = item.get("parsed_cmd")
        if isinstance(commands, list) and commands and all(
                isinstance(c, dict) and c.get("type") in ("read", "search", "list_files")
                for c in commands):
            return "read/search"
        return "terminal"
    if kind == "filechange":
        return "edit/write"
    if kind in ("collabagenttoolcall", "subagentactivity"):
        return "helper"
    if kind == "imageview":
        return "read/search"
    hints = " ".join(_text(item.get(key)) for key in ("actionName", "tool", "kind"))
    if any(word in hints for word in ("web", "browser", "http", "url")):
        return "web"
    if any(word in hints for word in ("search", "read", "find", "grep", "glob", "list", "fetch")):
        return "read/search"
    if any(word in hints for word in ("edit", "write", "patch", "create", "delete", "move")):
        return "edit/write"
    if any(word in hints for word in ("plan", "todo")):
        return "planning"
    if any(word in hints for word in ("agent", "delegate", "review", "helper")):
        return "helper"
    return "other"


def normalize_status(item):
    value = _text(item.get("status"))
    return value if value in KNOWN_STATUSES else ("completed" if not value else "other")


def valid_duration(start_ms, end_ms):
    """Return a duration only for finite, ordered numeric boundaries."""
    values = (start_ms, end_ms)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return None
    duration = end_ms - start_ms
    if duration < 0 or duration > 31 * 86400 * 1000:
        return None
    return int(duration)


@dataclass
class EventRecord:
    """Anonymous event shape; IDs are process-local integers only."""
    kind: str
    source: str
    interaction: int | None = None
    root_interaction: int | None = None
    model: str = "unknown"
    effort: str | None = None
    started_ms: int | None = None
    completed_ms: int | None = None
    duration_ms: int | None = None
    first_token_ms: int | None = None
    output_tokens: int | None = None
    category: str | None = None
    status: str | None = None
    error: bool = False
    schema_version: int = SCHEMA_VERSION

    def row(self):
        return asdict(self)


def _median(values):
    clean = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0]
    return statistics.median(clean) if clean else None


def _percentile(values, pct):
    clean = sorted(v for v in values if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0)
    if not clean:
        return None
    return clean[max(0, math.ceil(pct * len(clean)) - 1)]


def _sum(calls):
    return {
        "calls": len(calls),
        "tokens": sum(c["total"] for c in calls),
        "fresh": sum(c["fresh_in"] for c in calls),
        "cache": sum(c["cache_read"] for c in calls),
        "output": sum(c["out"] for c in calls),
        "api_value": sum(c["cost"] for c in calls) if calls and all(c["known"] for c in calls) else None,
        "priced_calls": sum(c["known"] for c in calls),
    }


def matched_performance(turns,calls,calls_by_interaction,calls_by_root,tools,linked_position,now,tools_by_root=None):
    """Compare only strata with the same model, context, cache and activity load."""
    day=86400;start_previous=now-14*day;start_current=now-7*day
    grouped={"previous":defaultdict(list),"current":defaultdict(list)}
    if tools_by_root is None:
        tools_by_root=Counter(item['root_interaction'] for item in tools if item.get('root_interaction') is not None)
    for turn in turns:
        if turn['kind']!='turn_complete' or turn['interaction'] is None:continue
        end=turn.get('completed_ms')
        if not isinstance(end,(int,float)) or not math.isfinite(end):continue
        timestamp=end/1000
        period=('previous' if start_previous<=timestamp<start_current else
                'current' if start_current<=timestamp<=now else None)
        if period is None:continue
        interaction_calls=calls_by_interaction.get(turn['interaction'],[])
        main_turn=[c for c in interaction_calls if not c.get('is_helper')]
        models={c['model'] for c in main_turn}
        if len(models)!=1 or not any(c.get('root_user_linked') for c in main_turn):continue
        model=next(iter(models));root=main_turn[0].get('root_interaction')
        if root is None:continue
        window_start=start_previous if period=='previous' else start_current
        window_end=start_current if period=='previous' else now
        request=[c for c in calls_by_root.get(root,[]) if window_start<=c['ts']<window_end
                 or period=='current' and c['ts']==now]
        if not request:continue
        input_total=sum(c['fresh_in']+c['cache_read'] for c in request)
        input_mean=input_total/max(1,len(request))
        context=('under 50k' if input_mean<50000 else '50k–100k' if input_mean<100000
                 else '100k–200k' if input_mean<200000 else '200k+')
        cache_total=sum(c['cache_read'] for c in request)
        cache_share=cache_total/max(1,input_total)
        cache=('no cache' if cache_share==0 else 'under 50%' if cache_share<.5
               else '50–90%' if cache_share<.9 else '90%+')
        helper='with helpers' if any(c.get('is_helper') for c in request) else 'without helpers'
        tool_count=tools_by_root.get(root,0)
        tool_load='0 tools' if tool_count==0 else '1–4 tools' if tool_count<5 else '5+ tools'
        position=linked_position.get(root,'position unknown')
        source=turn.get('source','unknown')
        key=(model,source,context,cache,helper,tool_load,position)
        request_value=(sum(c['cost'] for c in request) if all(c['known'] for c in request) else None)
        grouped[period][key].append(dict(ttft=turn.get('first_token_ms'),duration=turn.get('duration_ms'),
            thinking=sum(c['thinking'] for c in main_turn),request_value=request_value))
    rows=[]
    for key in sorted(set(grouped['previous'])&set(grouped['current'])):
        before=grouped['previous'][key];after=grouped['current'][key]
        if len(before)<3 or len(after)<3:continue
        priced_before=[v['request_value'] for v in before if v['request_value'] is not None]
        priced_after=[v['request_value'] for v in after if v['request_value'] is not None]
        rows.append(dict(model=key[0],source=key[1],context=key[2],cache=key[3],helper_load=key[4],
            tool_load=key[5],request_position=key[6],previous_turns=len(before),current_turns=len(after),
            previous_ttft_ms=_median([v['ttft'] for v in before if v['ttft'] is not None]),
            current_ttft_ms=_median([v['ttft'] for v in after if v['ttft'] is not None]),
            previous_duration_ms=_median([v['duration'] for v in before if v['duration'] is not None]),
            current_duration_ms=_median([v['duration'] for v in after if v['duration'] is not None]),
            previous_thinking_tokens=_median([v['thinking'] for v in before]),
            current_thinking_tokens=_median([v['thinking'] for v in after]),
            previous_api_value=_median(priced_before),current_api_value=_median(priced_after),
            priced_previous_requests=len(priced_before),priced_current_requests=len(priced_after)))
    return rows


def summarize(calls, records, user_roots=(), now=None, complete=True):
    """Return aggregate activity/performance and linked helper summaries."""
    user_roots = set(user_roots)
    turns = [r for r in records if r["kind"] in ("turn_complete", "turn_aborted")]
    tools = [r for r in records if r["kind"] == "tool"]
    calls_by_interaction = defaultdict(list)
    calls_by_root = defaultdict(list)
    for call in calls:
        if call.get("interaction") is not None:
            calls_by_interaction[call["interaction"]].append(call)
        if call.get("root_interaction") is not None:
            calls_by_root[call["root_interaction"]].append(call)
    grouped = defaultdict(list);thinking_turns=defaultdict(list)
    for row in turns:
        if row["kind"] == "turn_complete" and row["interaction"] is not None:
            group = calls_by_interaction.get(row["interaction"], [])
            keys = {c["model"] for c in group}
            if len(keys) == 1:
                model=next(iter(keys));grouped[model].append(row)
                thinking_turns[model].append(sum(c['thinking'] for c in group))
    text_rates = defaultdict(list)
    for row in records:
        if row["kind"] == "text_item" and row["duration_ms"] and row["output_tokens"] is not None:
            group = calls_by_interaction.get(row["interaction"], [])
            if len({c["model"] for c in group}) == 1:
                rate = row["output_tokens"] * 1000 / row["duration_ms"]
                if math.isfinite(rate) and 0 < rate < 100000:
                    text_rates[next(iter({c["model"] for c in group}))].append(rate)
    performance = []
    for name in sorted(set(grouped) | set(text_rates)):
        group = grouped.get(name, [])
        ttft = [r["first_token_ms"] for r in group if r["first_token_ms"] is not None]
        duration = [r["duration_ms"] for r in group if r["duration_ms"] is not None]
        performance.append({
            "model": name,
            "completed_turns": len(group),
            "ttft_samples": len(ttft),
            "median_first_token_ms": _median(ttft),
            "turn_duration_samples": len(duration),
            "median_turn_duration_ms": _median(duration),
            "thinking_samples": len(thinking_turns.get(name, [])),
            "median_thinking_tokens": _median(thinking_turns.get(name, [])),
            "text_item_samples": len(text_rates.get(name, [])),
            "median_text_item_tokens_per_second": _median(text_rates.get(name, [])),
        })
    linked_position={}
    chat_first={}
    for call in calls:
        if call.get('root_user_linked') and not call.get('is_helper'):
            key=call.get('root_thread');root=call.get('root_interaction')
            if key is not None and root is not None:
                if key not in chat_first or call['ts']<chat_first[key][0]:chat_first[key]=(call['ts'],root)
    for call in calls:
        if call.get('root_user_linked') and call.get('root_thread') in chat_first:
            root=call.get('root_interaction')
            linked_position[root]='first user turn' if root==chat_first[call['root_thread']][1] else 'later user turn'
    buckets=defaultdict(lambda:{'ttft':[],'duration':[]})
    for turn in turns:
        if turn['kind']!='turn_complete' or turn['interaction'] is None:continue
        group=calls_by_interaction.get(turn['interaction'],[])
        if not group or not any(c.get('root_user_linked') for c in group):continue
        models={c['model'] for c in group}
        if len(models)!=1:continue
        model=next(iter(models));root=group[0].get('root_interaction')
        categories=[]
        if root in linked_position:categories.append(('request position',linked_position[root]))
        input_total=sum(c['fresh_in']+c['cache_read'] for c in group)
        input_mean=input_total/max(1,len(group))
        context=('under 50k' if input_mean<50000 else '50k–100k' if input_mean<100000
                 else '100k–200k' if input_mean<200000 else '200k+')
        categories.append(('input context',context))
        cache_total=sum(c['cache_read'] for c in group)
        cache_share=cache_total/max(1,input_total)
        cache_level=('no cache' if cache_share==0 else 'under 50%' if cache_share<.5
                     else '50–90%' if cache_share<.9 else '90%+')
        categories.append(('cache level',cache_level))
        for dimension,label in categories:
            bucket=buckets[(model,dimension,label)]
            if turn['first_token_ms'] is not None:bucket['ttft'].append(turn['first_token_ms'])
            if turn['duration_ms'] is not None:bucket['duration'].append(turn['duration_ms'])
    tools_by_root = Counter(r["root_interaction"] for r in tools if r.get("root_interaction") is not None)
    matched=(matched_performance(turns,calls,calls_by_interaction,calls_by_root,tools,linked_position,now,tools_by_root)
             if now is not None and complete else [])
    performance_breakdowns=[]
    for (model,dimension,label),values in sorted(buckets.items()):
        n=max(len(values['ttft']),len(values['duration']))
        performance_breakdowns.append(dict(model=model,dimension=dimension,label=label,samples=n,
            ttft_samples=len(values['ttft']),median_first_token_ms=_median(values['ttft']),
            duration_samples=len(values['duration']),median_turn_duration_ms=_median(values['duration'])))
    by_category = defaultdict(list)
    for row in tools:
        by_category[row["category"]].append(row)

    linked = defaultdict(list)
    for root in user_roots:
        linked[root].extend(calls_by_root.get(root, []))
    linked_calls = [c for group in linked.values() for c in group]
    request_costs = []
    helper_roots = 0
    helper_fresh = helper_output = parent_followup_fresh = 0
    helper_api_known = True
    followup_api_known = True
    helper_api = parent_followup_api = 0.0
    linked_tools = 0
    for root, group in linked.items():
        main = [c for c in group if not c.get("is_helper")]
        helpers = [c for c in group if c.get("is_helper")]
        request_costs.append(sum(c["cost"] for c in group) if all(c["known"] for c in group) else None)
        linked_tools += tools_by_root[root]
        if not helpers:
            continue
        helper_roots += 1
        first_helper = min(c["ts"] for c in helpers)
        followups = [c for c in main if c["ts"] >= first_helper]
        helper_fresh += sum(c["fresh_in"] for c in helpers)
        helper_output += sum(c["out"] for c in helpers)
        parent_followup_fresh += sum(c["fresh_in"] for c in followups)
        if all(c["known"] for c in helpers):
            helper_api += sum(c["cost"] for c in helpers)
        else:
            helper_api_known = False
        if all(c["known"] for c in followups):
            parent_followup_api += sum(c["cost"] for c in followups)
        else:
            followup_api_known = False
    costs = [v for v in request_costs if v is not None]
    categories = [{"category": k, "attempts": len(v),
                   "completed": sum(r["status"] == "completed" for r in v),
                   "failed": sum(r["status"] == "failed" for r in v),
                   "cancelled_or_declined": sum(r["status"] in ("cancelled", "canceled", "declined", "interrupted") for r in v),
                   "duration_samples": sum(r["duration_ms"] is not None for r in v),
                   "median_duration_ms": _median([r["duration_ms"] for r in v])}
                  for k, v in sorted(by_category.items())]
    event_diagnostics = {
        "turns_completed": sum(r["kind"] == "turn_complete" for r in turns),
        "turns_interrupted": sum(r["kind"] == "turn_aborted" for r in turns),
        "turn_errors": sum(bool(r["error"]) for r in turns),
        "context_checkpoints": sum(r["kind"] == "checkpoint" for r in records),
    }
    combined = _sum(linked_calls)
    main_calls = [c for c in linked_calls if not c.get("is_helper")]
    helper_calls = [c for c in linked_calls if c.get("is_helper")]
    main = _sum(main_calls)
    helper = _sum(helper_calls)
    # Keep a missing price as unavailable, including for the combined amount.
    reconciliation = {
        "calls_match": main["calls"] + helper["calls"] == combined["calls"],
        "tokens_match": main["tokens"] + helper["tokens"] == combined["tokens"],
        "fresh_match": main["fresh"] + helper["fresh"] == combined["fresh"],
        "cache_match": main["cache"] + helper["cache"] == combined["cache"],
        "output_match": main["output"] + helper["output"] == combined["output"],
        "api_value_match": None if combined["api_value"] is None else
            abs((main["api_value"] or 0) + (helper["api_value"] or 0) - combined["api_value"]) < 1e-8,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "performance": performance,
        "performance_breakdowns": performance_breakdowns,
        "matched_performance": matched,
        "matched_performance_ready": now is not None and complete,
        "tools": categories,
        "activity": event_diagnostics,
        "requests": {
            "linked_requests": len(linked),
            "linked_calls": len(linked_calls),
            "call_coverage_pct": 100 * len(linked_calls) / max(1, len(calls)),
            "main": main,
            "helper": helper,
            "combined": combined,
            "reconciliation": reconciliation,
            "typical_api_value": _median(costs),
            "heavy_api_value_p90": _percentile(costs, .9),
            "largest_api_value": max(costs) if costs else None,
            "priced_requests": len(costs),
            "helper_requests": helper_roots,
            "helper_fresh_input": helper_fresh,
            "helper_output": helper_output,
            "parent_followup_fresh_input": parent_followup_fresh,
            "helper_api_value": helper_api if helper_api_known else None,
            "parent_followup_api_value": parent_followup_api if followup_api_known else None,
            "linked_tool_actions": linked_tools,
        },
    }
