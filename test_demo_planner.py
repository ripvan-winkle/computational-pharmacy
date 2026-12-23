import unittest
from demo_planner import plan

class PlannerTests(unittest.TestCase):
    def test_all_seven_paths(self):
        for tools in (['A'],['B'],['C'],['A','B'],['A','C'],['B','C'],['A','B','C']):
            with self.subTest(tools=tools):
                question='检索 gefitinib 论文 123 并'+('精读' if 'B' in tools else '预测')
                result=plan(question,lambda _:{'tools':tools,'query':'gefitinib','drug':'gefitinib','pmid':'123','reason':'按请求执行'})
                self.assertEqual(result['status'],'ready')
                self.assertEqual(result['tools'],tools)
    def test_read_without_pmid_can_request_upload(self):
        result=plan('请精读我上传的论文',lambda _:{'tools':['B'],'query':'','drug':'','pmid':'','reason':'精读全文'})
        self.assertEqual(result['status'],'ready')
        self.assertTrue(result['requires_document'])

    def test_explicit_reading_is_not_silently_dropped(self):
        question='关于铜绿假单胞菌的文献并进行精读'
        result=plan(question,lambda _:{'tools':['A'],'query':'Pseudomonas aeruginosa','reason':'检索'})
        self.assertEqual(result['tools'],['A','B'])
        self.assertIn('用户明确要求精读',result['reason'])
        result=plan('检索 caffeine 并精读再预测 caffeine 靶点',lambda _:{'tools':['A','C'],'query':'caffeine','drug':'caffeine'})
        self.assertEqual(result['tools'],['A','B','C'])
        result=plan('检索 caffeine 文献，不需要精读',lambda _:{'tools':['A'],'query':'caffeine'})
        self.assertEqual(result['tools'],['A'])
        result=plan('检索 caffeine 文献，不需要精读',lambda _:{'tools':['A','B'],'query':'caffeine'})
        self.assertEqual(result['status'],'needs_input')

    def test_unsafe_ambiguous_or_unrelated_input_needs_clarification(self):
        question='检索 caffeine 文献'
        values=[None,{'tools':['C'],'drug':'invented'}, {'tools':['A'],'query':'https://evil/'},
                {'tools':['A'],'query':'ok','pmid':'123'}, {'tools':['B','A']}, {'tools':['A'],'query':'ok','url':'evil'},
                {'clarification':'请明确需求'}]
        for value in values:
            with self.subTest(value=value):self.assertEqual(plan(question,lambda _:value)['status'],'needs_input')
        self.assertEqual(plan(question,lambda _:(_ for _ in ()).throw(RuntimeError('secret')))['status'],'failed')
