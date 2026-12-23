import unittest
from demo_planner import plan

class PlannerTests(unittest.TestCase):
    def test_all_seven_paths(self):
        question='检索 gefitinib 论文 123 并精读预测'
        for tools in (['A'],['B'],['C'],['A','B'],['A','C'],['B','C'],['A','B','C']):
            with self.subTest(tools=tools):
                result=plan(question,lambda _:{'tools':tools,'query':'gefitinib','drug':'gefitinib','pmid':'123','reason':'按请求执行'})
                self.assertEqual(result['status'],'ready')
                self.assertEqual(result['tools'],tools)
    def test_read_without_pmid_can_request_upload(self):
        result=plan('请精读我上传的论文',lambda _:{'tools':['B'],'query':'','drug':'','pmid':'','reason':'精读全文'})
        self.assertEqual(result['status'],'ready')
        self.assertTrue(result['requires_document'])

    def test_unsafe_ambiguous_or_unrelated_input_needs_clarification(self):
        question='检索 caffeine 文献'
        values=[None,{'tools':['C'],'drug':'invented'}, {'tools':['A'],'query':'https://evil/'},
                {'tools':['A'],'query':'ok','pmid':'123'}, {'tools':['B','A']}, {'tools':['A'],'query':'ok','url':'evil'},
                {'clarification':'请明确需求'}]
        for value in values:
            with self.subTest(value=value):self.assertEqual(plan(question,lambda _:value)['status'],'needs_input')
        self.assertEqual(plan(question,lambda _:(_ for _ in ()).throw(RuntimeError('secret')))['status'],'failed')
