"""Validate proposed workflow paths before any tool is invoked.

This module does not execute tools or claim to be an Agent. It is a safety
boundary for the later LangGraph workflow.
"""
from typing import Any

ALLOWED_PATHS = {('A',), ('B',), ('C',), ('A', 'B'), ('B', 'C'), ('A', 'B', 'C')}


def plan_workflow(proposed: Any, context: Any, available_case_sets=()) -> dict:
    if not isinstance(proposed, list) or not all(isinstance(stage, str) for stage in proposed):
        return {'status': 'clarification', 'reason': '请明确需要检索、精读或案例对照的顺序。'}
    path = tuple(proposed)
    if path not in ALLOWED_PATHS:
        return {'status': 'clarification', 'reason': '请求的阶段顺序不明确或不受支持，请确认。'}
    if not isinstance(context, dict):
        return {'status': 'clarification', 'reason': '请提供当前任务所需材料。'}
    if context.get('reference_ambiguous') is True:
        return {'status': 'clarification', 'reason': '请明确要操作哪篇论文。'}
    # Selection is bound to its list version. Never silently reuse an older list.
    selected_run = context.get('selected_run_id')
    active_run = context.get('active_run_id')
    if ('B' in path or 'C' in path) and active_run is not None and selected_run is None:
        return {'status': 'clarification', 'reason': '请在当前检索列表中重新选择论文。'}
    if ('B' in path or 'C' in path) and selected_run is not None and (active_run is None or selected_run != active_run):
        return {'status': 'clarification', 'reason': '选文不属于当前检索列表，请重新选择。'}
    required = {'A': ('query',), 'B': ('document_id',),
                'C': ('compound', 'condition', 'case_set_id')}
    for stage in path:
        required_keys = required[stage] + (('pmid',) if stage == 'B' and ('A' in path or 'C' in path) else ())
        missing = [key for key in required_keys if not isinstance(context.get(key), str) or not context[key].strip()]
        if missing:
            return {'status': 'needs_input', 'next_stage': stage, 'missing': missing, 'path': list(path)}
    if 'C' in path and context['case_set_id'] not in available_case_sets:
        return {'status': 'blocked', 'next_stage': 'C', 'path': list(path),
                'reason': '未找到可用的预存案例来源，不能执行对照。',
                'case_notice': '预存案例，未执行实时预测'}
    if 'C' in path and isinstance(available_case_sets, dict):
        current = available_case_sets[context['case_set_id']].get('version_sha256')
        if not current or context.get('case_set_version') != current:
            return {'status': 'needs_input', 'next_stage': 'C', 'path': list(path),
                    'missing': ['case_set_version'], 'reason': '案例资料版本已变化，请重新选择。'}
    return {'status': 'ready', 'path': list(path), 'case_notice': '预存案例，未执行实时预测' if 'C' in path else None}
