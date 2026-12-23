"""Conservative text-level evidence comparison; never claim semantic verification."""
import re


def compare(report,structure,prediction):
    if not report or not structure or not prediction:
        return {'status':'unavailable','message':'精读或预测缺失，无法进行证据对照。','items':[]}
    if report.get('identity_status')!='matched':
        return {'status':'needs_review','message':'全文未绑定检索论文，无法确认来源，需人工核对。','items':[]}
    name=structure.get('input_name','').strip()
    if not name:
        return {'status':'needs_review','message':'化合物名称不明确，需人工核对。','items':[]}
    rows=prediction.get('raw',[])
    if not isinstance(rows,list):return {'status':'unavailable','message':'预测结果不可用。','items':[]}
    items=[]
    for finding in report.get('findings',[]):
        quote=finding.get('quote','')
        if not isinstance(quote,str) or not re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)',quote,re.I):continue
        ids=list(dict.fromkeys(re.findall(r'\bCHEMBL\d+\b',quote,re.I)))
        if not ids:continue
        human=bool(re.search(r'\b(?:human|homo sapiens)\b',quote,re.I))
        direct=bool(re.search(r'\b(?:binds?|binding|bound|inhibit\w*|antagonis\w*|agonis\w*)\b',quote,re.I))
        for target_id in ids:
            matching=[r for r in rows if isinstance(r,dict) and str(r.get('target_chemblid','')).upper()==target_id.upper()]
            human_rows=[r for r in matching if r.get('organism')=='Homo sapiens']
            item={'target_id':target_id.upper(),'page':finding.get('page'),'quote':quote,'status':'needs_review'}
            if not human or not direct:
                item['reason']='原文未同时明确人源与直接实验关系；不可视为命中。'
            elif len(human_rows)>1:
                item['reason']='预测条目映射不唯一，需人工核对。'
            elif not human_rows:
                item['status']='species_mismatch' if matching else 'not_covered'
                item['reason']='预测结果仅有其他物种，需核对。' if matching else '模型结果中未找到该靶点编号。'
            else:
                row=human_rows[0]
                item['prediction']={key:row.get(key) for key in ('target_chemblid','pref_name','organism','70%','80%','90%')}
                labels=[row.get(k) for k in ('70%','80%','90%')]
                negated=bool(re.search(r'\b(?:not|no|neither|failed to)\b',quote,re.I))
                if all(label=='inactive' for label in labels) and not negated:item['status']='possible_conflict';item['reason']='原文和预测分类可能存在方向冲突，需人工核对实验条件与阈值。'
                elif not any(label=='active' for label in labels):item['status']='uncertain';item['reason']='预测分类未给出明确活性类，需人工核对。'
                else:item['status']='needs_review';item['reason']='原文包含药物、人源和精确靶点编号；实验语义与分类仍需人工核对。'
            items.append(item)
    if not items:
        return {'status':'needs_review','message':'自动对照要求同一引文同时写明药物与精确 ChEMBL 靶点编号。许多论文只写靶点名称，因此无法自动对齐；无法判断模型覆盖或论文是否有证据，请人工核对。','items':[]}
    return {'status':'needs_review','message':'以下仅为同一引文的文本与编号线索，不能证明直接实验或结论可靠，需人工核对。','items':items}
