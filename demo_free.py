"""Bounded public-source tools for an isolated visitor task."""
import json
import re
import time
import urllib.parse
import urllib.request
import fitz
from app import normalize, search
from open_access import fetch_open_pdf, OpenAccessUnavailable


def public_json(url, payload=None, timeout=20):
    raw=None if payload is None else json.dumps(payload).encode()
    headers={'Accept':'application/json','User-Agent':'NBResearchDemo/1.1'}
    if raw is not None:headers['Content-Type']='application/json'
    with urllib.request.urlopen(urllib.request.Request(url,raw,headers),timeout=timeout) as response:
        content=response.read(4*1024*1024+1)
    if len(content)>4*1024*1024:raise ValueError('上游响应过大')
    return json.loads(content)


def enrich(papers):
    ids=[p.get('pmid') for p in papers if isinstance(p.get('pmid'),str) and p['pmid'].isdigit()][:10]
    if not ids:return papers
    try:
        params=urllib.parse.urlencode({'db':'pubmed','id':','.join(ids),'retmode':'json'})
        data=public_json('https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?'+params)['result']
        for paper in papers:
            row=data.get(paper.get('pmid'),{})
            if str(row.get('uid'))!=paper.get('pmid'):continue
            for item in row.get('articleids',[]):
                value=item.get('value','')
                if item.get('idtype')=='doi' and isinstance(value,str) and re.fullmatch(r'10\.\d{4,9}/[-._;()/:A-Za-z0-9]+',value):paper['doi']=value
                if item.get('idtype')=='pmc' and isinstance(value,str) and re.fullmatch(r'PMC[0-9]+',value):paper['pmcid']=value
    except Exception:pass
    return papers


def resolve_compound(name):
    if not isinstance(name,str) or not name.strip() or len(name)>200:raise ValueError('请明确一种小分子名称')
    prefix='https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/'
    encoded=urllib.parse.quote(name.strip(),safe='')
    ids=public_json(prefix+'name/'+encoded+'/cids/JSON')['IdentifierList']['CID']
    if not isinstance(ids,list) or len(ids)!=1 or type(ids[0]) is not int:raise ValueError('药物名称对应多个化合物，请明确名称或 CID')
    cid=ids[0]
    props=public_json(prefix+'cid/'+str(cid)+'/property/CanonicalSMILES,IsomericSMILES,IUPACName/JSON')['PropertyTable']['Properties']
    if len(props)!=1 or props[0].get('CID')!=cid or not props[0].get('SMILES'):raise ValueError('无法确认化合物结构')
    return {'input_name':name,'cid':cid,'smiles':props[0]['SMILES'],'name':props[0].get('IUPACName',''),
            'source':'https://pubchem.ncbi.nlm.nih.gov/compound/'+str(cid)}


def predict(smiles):
    rows=public_json('https://www.ebi.ac.uk/chembl/target-predictions',{'smiles':smiles},timeout=90)
    if not isinstance(rows,list) or not all(isinstance(r,dict) for r in rows):raise ValueError('预测服务返回格式无效')
    human=[r for r in rows if r.get('organism')=='Homo sapiens']
    return {'raw':rows,'human':human,'count':len(rows),'human_count':len(human),
            'source':'https://www.ebi.ac.uk/chembl/target-predictions',
            'notice':'分类并非活性概率；服务未提供可固定的模型版本。'}


def pdf_matches(raw,paper):
    doc=fitz.open(stream=raw,filetype='pdf')
    try:
        if doc.needs_pass or not 1<=len(doc)<=100:return False
        title=normalize(paper.get('title',''))
        text=normalize(' '.join(doc[i].get_text() for i in range(min(len(doc),2))))
        return bool(title and title in text)
    finally:doc.close()


def run(plan,publish,save_pdf,clock=time.monotonic):
    tools=plan['tools'];events=[];result={'status':'running','events':events,'plan':plan,'candidates':[]}
    def step(stage,title,inputs,fn):
        sources={'search':'https://pubmed.ncbi.nlm.nih.gov/','structure':'https://pubchem.ncbi.nlm.nih.gov/','prediction':'https://www.ebi.ac.uk/chembl/target-predictions'}
        start=clock();event={'stage':stage,'title':title,'input':inputs,'status':'running','source':sources.get(stage,''),'started_at':time.time()};events.append(event);publish(result)
        try:
            output=fn();event.update(status='completed',output=output,elapsed_ms=round((clock()-start)*1000));publish(result);return output
        except Exception as exc:
            safe={'药物名称对应多个化合物，请明确名称或 CID','请明确一种小分子名称','无法确认化合物结构'}
            error=str(exc) if isinstance(exc,ValueError) and str(exc) in safe else '该步骤暂不可用，请检查输入或服务。'
            event.update(status='failed',error=error,elapsed_ms=round((clock()-start)*1000));publish(result);return None
    papers=[];chosen=None
    if 'A' in tools or ('B' in tools and plan.get('pmid')):
        query=plan.get('pmid','')+'[pmid]' if plan.get('pmid') else plan['query']
        papers=step('search','PubMed 文献检索',{'query':query},lambda:enrich(search(query)))
        if papers is None:papers=[]
        if plan.get('pmid'):papers=[p for p in papers if p.get('pmid')==plan['pmid']]
        seen=set();papers=[p for p in papers if p.get('pmid') and not (p['pmid'] in seen or seen.add(p['pmid']))][:10]
        drug=plan.get('drug','').casefold()
        if drug and not plan.get('pmid'):papers.sort(key=lambda p:drug not in (p.get('title','')+' '+p.get('abstract','')).casefold())
        result['candidates']=[{'paper':p,'status':'not_attempted'} for p in papers];publish(result)
    if 'B' in tools and papers:
        start=clock()
        for item in result['candidates']:
            remaining=30-(clock()-start)
            if remaining<=0:item['status']='not_attempted';continue
            try:
                raw,version=fetch_open_pdf(item['paper']['pmid'],timeout=min(5,remaining/3))
                if not pdf_matches(raw,item['paper']):item['status']='identity_unconfirmed';continue
                save_pdf(raw);item.update(status='available',pmc_version=version);chosen=item['paper'];break
            except OpenAccessUnavailable:item['status']='unavailable'
            except Exception:item['status']='unavailable'
        result['selected']=chosen
        publish(result)
    if 'C' in tools:
        structure=step('structure','PubChem 化合物结构',{'drug':plan['drug']},lambda:resolve_compound(plan['drug']))
        if structure:
            result['structure']=structure
            prediction=step('prediction','ChEMBL 靶点预测',{'smiles':structure['smiles']},lambda:predict(structure['smiles']))
            if prediction is not None:result['prediction']=prediction
    if 'B' in tools:
        result['status']='partial' if chosen else 'waiting_input'
        result['message']='已找到并核验全文；精读将在后续版本接入。' if chosen else ('未能取得可核验全文，请选择论文并上传 PDF。' if papers else '请上传要精读的论文 PDF。' if plan.get('requires_document') else '没有可用论文，请补充或调整检索条件。')
    elif any(e['status']=='failed' for e in events):
        result['status']='partial' if any(e['status']=='completed' for e in events) else 'failed';result['message']='部分步骤未完成，请检查执行记录。'
    else:result['status']='completed';result['message']='检索无结果，请调整检索词。' if 'A' in tools and not papers else '所请求的步骤已完成。'
    publish(result)
    return result
