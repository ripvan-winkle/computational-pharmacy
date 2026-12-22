import unittest
from workflow_router import plan_workflow


class WorkflowRouterTests(unittest.TestCase):
    def setUp(self):
        self.context = {'query': 'sleep', 'document_id': 'doc', 'compound': 'target',
                        'condition': 'condition', 'case_set_id': 'curated-v1',
                        'active_run_id': 10, 'selected_run_id': 10, 'pmid': '123'}

    def test_supported_paths_are_exact_and_ordered(self):
        for path in (['A'], ['B'], ['C'], ['A','B'], ['B','C'], ['A','B','C']):
            with self.subTest(path=path):
                result = plan_workflow(path, self.context, available_case_sets=('curated-v1',))
                self.assertEqual(result['status'], 'ready')
                self.assertEqual(result['path'], path)
                self.assertEqual(result['case_notice'], '预存案例，未执行实时预测' if 'C' in path else None)

    def test_invalid_or_ambiguous_routes_never_execute(self):
        for path in ([], ['A','C'], ['C','B'], ['B','A'], ['A','A'], ['D'], 'ABC', [None]):
            with self.subTest(path=path):
                self.assertEqual(plan_workflow(path, self.context)['status'], 'clarification')
        self.assertEqual(plan_workflow(['B'], {**self.context, 'reference_ambiguous': True})['status'], 'clarification')
        self.assertEqual(plan_workflow(['B'], {**self.context, 'active_run_id': 11})['status'], 'clarification')
        self.assertEqual(plan_workflow(['B'], {**self.context, 'active_run_id': None})['status'], 'clarification')

    def test_missing_materials_return_first_required_stage(self):
        result = plan_workflow(['A','B','C'], {**self.context, 'document_id': '', 'compound': ''})
        self.assertEqual(result['status'], 'needs_input')
        self.assertEqual(result['next_stage'], 'B')
        self.assertEqual(result['missing'], ['document_id'])
        result = plan_workflow(['C'], {**self.context, 'condition': '', 'compound': ''})
        self.assertEqual(result['missing'], ['compound', 'condition'])

    def test_missing_curated_case_source_is_blocked(self):
        result = plan_workflow(['B', 'C'], self.context)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['next_stage'], 'C')
        self.assertIn('未执行实时预测', result['case_notice'])

    def test_standalone_case_does_not_require_a_document_but_bc_does(self):
        context = {'compound': 'gefitinib', 'condition': 'condition', 'case_set_id': 'curated-v1'}
        self.assertEqual(plan_workflow(['C'], context, ('curated-v1',))['status'], 'ready')
        self.assertEqual(plan_workflow(['B', 'C'], context, ('curated-v1',))['missing'], ['document_id', 'pmid'])


if __name__ == '__main__': unittest.main()
