import os
import unittest
from unittest.mock import patch
from workflow_agent import execute_workflow, interpret_question, local_tools


class WorkflowAgentTests(unittest.TestCase):
    def setUp(self):
        self.context = {'query': 'sleep', 'document_id': 'doc', 'compound': 'target',
                        'condition': 'condition', 'case_set_id': 'curated-v1', 'pmid': '123'}

    def test_valid_paths_execute_only_requested_tools_in_order(self):
        for path in (['A'], ['B'], ['C'], ['A','B'], ['B','C'], ['A','B','C']):
            calls = []
            tools = {name: (lambda context, results, stage=name: calls.append(stage) or {'status': 'success', 'pmids': ['123'], 'run_id': 1}) for name in 'ABC'}
            with self.subTest(path=path), patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}):
                result = execute_workflow(path, self.context, tools, available_case_sets=('curated-v1',))
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(calls, path)

    def test_invalid_missing_and_failure_stop_before_later_tools(self):
        calls = []
        tools = {'A': lambda c,r: calls.append('A') or {'status':'needs_input'},
                 'B': lambda c,r: calls.append('B') or {'status':'success'}}
        result = execute_workflow(['A','B'], self.context, tools)
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(calls, ['A'])
        calls.clear()
        self.assertEqual(execute_workflow(['B','A'], self.context, tools)['status'], 'clarification')
        self.assertEqual(calls, [])
        self.assertEqual(execute_workflow(['C'], self.context, tools)['status'], 'blocked')
        self.assertEqual(calls, [])

    def test_new_search_does_not_reuse_unmatched_selection(self):
        calls = []
        tools = {'A': lambda c,r: calls.append('A') or {'status': 'success', 'run_id': 3, 'pmids': ['999']},
                 'B': lambda c,r: calls.append('B') or {'status': 'success'}}
        result = execute_workflow(['A','B'], self.context, tools)
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(calls, ['A'])

    def test_empty_search_reason_is_distinct_from_failure(self):
        with patch('app.search', return_value=[]), patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}):
            result = execute_workflow(['A'], self.context, local_tools())
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['reason'], '检索无结果，请调整检索词。')

    def test_missing_later_material_preserves_completed_prefix(self):
        calls = []
        tools = {'A': lambda c,r: calls.append('A') or {'status': 'success', 'run_id': 3, 'pmids': ['123']},
                 'B': lambda c,r: calls.append('B') or {'status': 'success'},
                 'C': lambda c,r: calls.append('C') or {'status': 'success'}}
        result = execute_workflow(['A','B'], {**self.context, 'document_id': ''}, tools)
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['next_stage'], 'B')
        self.assertEqual(calls, ['A'])
        self.assertIn('A', result['results'])
        calls.clear()
        result = execute_workflow(['A','B','C'], self.context, tools)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['next_stage'], 'C')
        self.assertEqual(calls, ['A','B'])
        self.assertIn('B', result['results'])

    def test_session_change_stops_before_next_tool(self):
        calls = []
        current = [True]
        def first(c, r):
            calls.append('A')
            current[0] = False
            return {'status': 'success', 'run_id': 3, 'pmids': ['123']}
        result = execute_workflow(['A','B'], self.context,
                                  {'A': first, 'B': lambda c,r: calls.append('B') or {'status':'success'}},
                                  continue_check=lambda: current[0])
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(calls, ['A'])

    def test_synthetic_case_match_and_no_match_preserve_prior_report(self):
        dataset = {'id': 'curated-v1', 'title': 'Synthetic fixture', 'source_url': 'https://example.org/source',
                   'cases': [{'id': 'test', 'compound': 'target', 'compound_aliases': [], 'target': 'gene', 'applicability': 'test only', 'condition': 'condition', 'pmids': ['123'],
                              'description': 'Synthetic fixture only', 'source_url': 'https://example.org/case'}]}
        tools = local_tools({'curated-v1': dataset})
        tools['B'] = lambda context, results: {'status': 'success', 'reading_id': 'report'}
        with patch('app.resolve_saved_document', return_value={}), \
             patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}):
            matched = execute_workflow(['B', 'C'], self.context, tools, available_case_sets=('curated-v1',))
            self.assertEqual(matched['status'], 'completed')
            self.assertEqual(matched['results']['C']['match_status'], 'matched')
            unmatched = execute_workflow(['B', 'C'], {**self.context, 'compound': 'different'}, tools, available_case_sets=('curated-v1',))
        self.assertEqual(unmatched['status'], 'completed')
        self.assertEqual(unmatched['results']['B']['reading_id'], 'report')
        self.assertEqual(unmatched['results']['C']['match_status'], 'no_match')
        self.assertEqual(unmatched['results']['C']['matches'], [])
        self.assertIn('未执行实时预测', unmatched['results']['C']['notice'])

    def test_untrusted_errors_are_redacted_and_tracing_is_blocked(self):
        def fail(c, r): raise RuntimeError('private content')
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'false', 'LANGSMITH_TRACING': 'false'}):
            result = execute_workflow(['A'], self.context, {'A': fail})
        self.assertEqual(result['status'], 'failed')
        self.assertNotIn('private content', str(result))
        with patch.dict(os.environ, {'LANGCHAIN_TRACING_V2': 'true'}):
            self.assertEqual(execute_workflow(['A'], self.context, {'A': fail})['status'], 'blocked')

    def test_model_path_proposals_are_validated_before_execution(self):
        calls = []
        result = interpret_question('检索睡眠文献', self.context,
                                    lambda question: calls.append(question) or {'path': ['A'], 'extra': 'ignored'})
        self.assertEqual(result['status'], 'proposed')
        self.assertEqual(result['path'], ['A'])
        self.assertEqual(calls, ['检索睡眠文献'])
        for response in ({'path': ['B', 'A']}, {'path': ['D']}, {'path': 'ABC'}, {'clarification': True}, None):
            self.assertEqual(interpret_question('继续', self.context, lambda q: response)['status'], 'clarification')
        self.assertEqual(interpret_question('看第二篇', {**self.context, 'reference_ambiguous': True},
                                            lambda q: self.fail('must not call'))['status'], 'clarification')
        def fail(_): raise RuntimeError('private model data')
        result = interpret_question('检索', self.context, fail)
        self.assertEqual(result['status'], 'failed')
        self.assertNotIn('private model data', str(result))

    def test_query_suggestion_is_verbatim_and_sources_remain_unverified(self):
        question = '请检索咖啡因与睡眠的研究'
        result = interpret_question(question, {}, lambda q: {'path': ['A'], 'query': '咖啡因与睡眠'})
        self.assertEqual(result['suggested_query'], '咖啡因与睡眠')
        self.assertEqual(result['validation']['status'], 'ready')
        self.assertTrue(result['requires_source_validation'])
        invented = interpret_question(question, {}, lambda q: {'path': ['A'], 'query': 'invented query'})
        self.assertIsNone(invented['suggested_query'])
        self.assertEqual(invented['validation']['status'], 'needs_input')
        path_b = interpret_question('精读这篇', self.context, lambda q: {'path': ['B']})
        self.assertEqual(path_b['validation']['status'], 'needs_source_validation')
        self.assertTrue(path_b['requires_source_validation'])


if __name__ == '__main__': unittest.main()
