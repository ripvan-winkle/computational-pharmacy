"""Experimental controlled LangGraph executor; no autonomous model routing yet."""
import json
import os
import re
import urllib.request
import time
from typing import Any, Callable, TypedDict

from langgraph.graph import END, StateGraph

import app as core
from workflow_router import plan_workflow
from case_repository import compare_case


class WorkflowState(TypedDict):
    path: list
    context: dict
    cursor: int
    results: dict
    status: str
    reason: str


def propose_path(question: str):
    """Ask the configured model for a path only; never send PDF contents."""
    key = os.getenv('NB_API_KEY') or os.getenv('OPENAI_API_KEY')
    if not key:
        raise ValueError('未配置模型，无法解析请求')
    base = os.getenv('NB_API_BASE', 'https://api.openai.com/v1').rstrip('/')
    model = os.getenv('NB_MODEL', 'gpt-4o-mini')
    prompt = ('只判断用户请求需要的阶段：A=文献检索，B=论文精读，C=预存案例对照。'
              '只允许 A、B、C、AB、BC、ABC 且按该顺序；含糊、跨序或指代不清时需要澄清。'
              '如果需要 A，可在 query 中逐字摘录用户问题中的检索主题，不得编造。'
              '返回 JSON：{"path":["A","B"],"query":"用户原文中的主题"} 或 {"clarification":true}。不要执行工具，不要推断缺失材料。')
    params = {'model': model, 'messages': [{'role': 'system', 'content': prompt},
                                          {'role': 'user', 'content': question}], 'temperature': 0}
    host = core.urllib.parse.urlsplit(base).hostname or ''
    if model.lower().startswith('qwen3') and host.endswith('.aliyuncs.com'):
        params['enable_thinking'] = False
    req = urllib.request.Request(base + '/chat/completions', data=json.dumps(params, ensure_ascii=False).encode(),
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        content = result['choices'][0]['message']['content'].strip()
        if content.startswith('```'):
            content = content.split('\n', 1)[1].rsplit('```', 1)[0]
        return json.loads(content)
    except Exception as exc:
        raise RuntimeError('无法解析请求，请检查模型服务后重试') from exc


def interpret_question(question: Any, context: Any, proposer: Callable = propose_path, available_case_sets=()):
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        return {'status': 'clarification', 'reason': '请输入不超过 2000 字的明确请求。'}
    if not isinstance(context, dict) or context.get('reference_ambiguous') is True:
        return {'status': 'clarification', 'reason': '请明确要操作哪篇论文。'}
    try:
        proposed = proposer(question.strip())
    except Exception:
        return {'status': 'failed', 'reason': '模型请求或响应失败，请检查配置与网络。'}
    if not isinstance(proposed, dict) or proposed.get('clarification') is True:
        return {'status': 'clarification', 'reason': '请明确需要的阶段和论文。'}
    candidate = dict(context)
    suggested_query = proposed.get('query')
    if (isinstance(proposed.get('path'), list) and 'A' in proposed['path']
            and isinstance(suggested_query, str) and suggested_query.strip()
            and len(suggested_query) <= 200 and suggested_query.strip() in question):
        candidate['query'] = suggested_query.strip()
    else:
        suggested_query = None
    result = plan_workflow(proposed.get('path'), candidate, available_case_sets)
    if result['status'] == 'clarification':
        return result
    if result['status'] == 'ready' and any(stage in proposed['path'] for stage in ('B', 'C')):
        result = {**result, 'status': 'needs_source_validation'}
    change_requested = bool(re.search(r'换.{0,6}(?:主题|话题|题目)|(?:更换|改变|切换|另选).{0,6}(?:主题|话题|题目)|change\s+(?:the\s+)?topic', question, re.I))
    return {'status': 'proposed', 'path': proposed.get('path'), 'suggested_query': suggested_query,
            'query_confirmation_required': 'A' in proposed['path'], 'topic_change_requested': change_requested,
            'validation_scope': 'path_and_declared_materials_only', 'requires_source_validation': True,
            'validation': result}


def local_tools(case_sets=None) -> dict[str, Callable]:
    case_sets = case_sets or {}
    def search(context, _results):
        papers = core.search(context['query'])
        if not papers:
            return {'status': 'needs_input', 'reason': '检索无结果，请调整检索词。'}
        with core.connect() as db:
            cursor = db.execute('INSERT INTO runs(query,result) VALUES (?,?)',
                                (context['query'], json.dumps(papers, ensure_ascii=False)))
        return {'status': 'success', 'run_id': cursor.lastrowid, 'count': len(papers),
                'pmids': [paper.get('pmid') for paper in papers]}

    def read(context, _results):
        latest_run = (_results.get('A') or {}).get('run_id')
        try:
            source = core.resolve_saved_document(context, latest_run_id=latest_run)
        except core.DocumentContextError:
            return {'status': 'needs_input', 'reason': '所选文献与全文来源不一致或附件缺失。'}
        report = core.read_pdf(source['path'].read_bytes(), source['filename'], source['selected'], source['confirmed'])
        return {'status': 'success', 'reading_id': report['id']}

    tools = {'A': search, 'B': read}
    if case_sets:
        def compare(context, results):
            case_set = case_sets.get(context['case_set_id'])
            if not case_set:
                return {'status': 'blocked', 'reason': '预存案例来源不可用。'}
            latest_run = (results.get('A') or {}).get('run_id')
            # Combined workflows must compare against the source used by B.
            if 'B' in results:
                core.resolve_saved_document(context, latest_run_id=latest_run)
            return compare_case(case_set, context['compound'], context['condition'],
                                context.get('pmid'), context.get('target') or None)
        tools['C'] = compare
    return tools


def execute_workflow(path: Any, context: Any, tools: dict[str, Callable], available_case_sets=(), source_validator=None, continue_check=None, on_event=None) -> dict:
    plan = plan_workflow(path, context, available_case_sets)
    if (source_validator is not None and isinstance(path, list) and ('B' in path or 'C' in path)
            and isinstance(context, dict) and context.get('document_id')
            and plan['status'] not in ('clarification',)):
        try:
            source_validator(context)
        except core.DocumentContextError as exc:
            return {'status': 'needs_input' if exc.missing else 'clarification', 'reason': str(exc)}
    deferred = None
    planned_path = plan.get('path', [])
    if (plan['status'] in ('needs_input', 'blocked') and plan.get('next_stage') in planned_path
            and 'case_set_version' not in plan.get('missing', [])):
        position = planned_path.index(plan['next_stage'])
        if position:
            deferred = plan
            plan = {'status': 'ready', 'path': planned_path[:position], 'case_notice': None}
    if plan['status'] != 'ready':
        return plan
    if any(os.getenv(name, '').lower() in ('1', 'true', 'yes') for name in ('LANGCHAIN_TRACING_V2', 'LANGSMITH_TRACING')):
        return {'status': 'blocked', 'reason': '请先关闭外部追踪，再处理本地论文。'}
    if any(stage not in tools for stage in plan['path']):
        return {'status': 'blocked', 'reason': '所需工具未配置。'}

    def node(state: WorkflowState):
        stage = state['path'][state['cursor']]
        if continue_check is not None and not continue_check():
            return {'status': 'needs_input', 'reason': '会话已切换，请重新选择后继续。'}
        if stage == 'B' and 'A' in state['results']:
            found = state['results']['A']
            if not state['context'].get('pmid') or state['context']['pmid'] not in found.get('pmids', []):
                return {'status': 'needs_input', 'reason': '请从本次检索中选择与全文一致的论文。'}
        if on_event is not None:
            on_event(stage, 'running', None)
        started = time.monotonic()
        try:
            output = tools[stage](state['context'], state['results'])
            if not isinstance(output, dict) or output.get('status') not in ('success', 'needs_input', 'blocked'):
                update = {'status': 'failed', 'reason': '工具返回格式无效。'}
            elif output['status'] != 'success':
                safe_reasons = {'检索无结果，请调整检索词。', '历史全文不存在或附件缺失。',
                                '所选文献与全文来源不一致或附件缺失。', '预存案例来源不可用。',
                                '匹配多个预存案例，请指定 PMID。'}
                reason = output.get('reason') if output.get('reason') in safe_reasons else '当前阶段需要补充材料或不可用。'
                update = {'status': output['status'], 'reason': reason}
            else:
                update = {'cursor': state['cursor'] + 1, 'results': {**state['results'], stage: output}}
        except Exception:
            update = {'status': 'failed', 'reason': '当前阶段执行失败，请检查材料或服务。'}
        if on_event is not None:
            on_event(stage, update.get('status', 'completed'), int((time.monotonic() - started) * 1000))
        return update

    def next_node(state: WorkflowState):
        return 'run' if state['status'] == 'running' and state['cursor'] < len(state['path']) else END

    graph = StateGraph(WorkflowState)
    graph.add_node('run', node)
    graph.set_entry_point('run')
    graph.add_conditional_edges('run', next_node, {'run': 'run', END: END})
    result = graph.compile().invoke({'path': plan['path'], 'context': context, 'cursor': 0,
                                     'results': {}, 'status': 'running', 'reason': ''},
                                    config={'recursion_limit': 10})
    if result['status'] == 'running':
        result['status'] = 'completed'
    if result['status'] == 'completed' and deferred:
        return {**deferred, 'results': result['results']}
    return {'status': result['status'], 'reason': result['reason'], 'path': plan['path'],
            'results': result['results'], 'case_notice': plan['case_notice']}
