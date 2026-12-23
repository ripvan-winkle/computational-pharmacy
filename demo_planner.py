"""Bounded model planner: never accepts model-provided URLs, paths or arbitrary tools."""
import json
import os
import re
import urllib.parse
import urllib.request

VALID={('A',),('B',),('C',),('A','B'),('A','C'),('B','C'),('A','B','C')}


def propose(question):
    key=os.getenv('NB_API_KEY') or os.getenv('OPENAI_API_KEY')
    if not key:raise RuntimeError('模型未配置')
    base=os.getenv('NB_API_BASE','https://api.openai.com/v1').rstrip('/')
    model=os.getenv('NB_MODEL','gpt-4o-mini')
    system=('你是科研任务规划器。A=PubMed文献检索，B=论文全文精读，C=小分子靶点预测。'
            '用户明确要求检索并精读时必须选择 A 和 B；先检索并选择论文，不要求事先提供 PMID。'
            '普通非科研工具问题返回 {"kind":"general"}，不要选择工具；科研任务仍使用工具。'
            '科研任务只返回JSON：{"tools":["A","B"],"query":"检索词","drug":"问题原文中的一种化合物或空字符串",'
            '"pmid":"问题原文中的PMID或空字符串","reason":"简短理由","clarification":"需要补充的问题或空字符串"}。'
            '只选择实际需要的工具；药名不清或需要多药对比时要求澄清。不得生成URL、文件名或工具参数路径。')
    payload={'model':model,'messages':[{'role':'system','content':system},{'role':'user','content':question}],'temperature':0}
    if model.lower().startswith('qwen3') and (urllib.parse.urlsplit(base).hostname or '').endswith('.aliyuncs.com'):payload['enable_thinking']=False
    req=urllib.request.Request(base+'/chat/completions',json.dumps(payload,ensure_ascii=False).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+key})
    with urllib.request.urlopen(req,timeout=45) as response:raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError('响应过长')
    content=json.loads(raw)['choices'][0]['message']['content'].strip()
    if content.startswith('```'):content=content.split('\n',1)[1].rsplit('```',1)[0]
    return json.loads(content)


def plan(question,proposer=propose):
    if not isinstance(question,str) or not question.strip() or len(question)>2000:return {'status':'needs_input','reason':'请输入不超过 2000 字的科研问题。'}
    try:out=proposer(question.strip())
    except Exception:return {'status':'failed','reason':'无法解析问题，请检查模型服务后重试。'}
    if out=={'kind':'general'}:
        if re.search(r'精读|细读|阅读全文|全文分析|检索|查找.{0,12}(?:文献|论文)|靶点预测|pubmed|pmid|target\s+prediction|search.{0,20}(?:papers?|literature)|read.{0,20}full\s+text',question,re.I):
            return {'status':'needs_input','reason':'无法确认科研任务路径，请明确检索、精读或靶点预测需求。'}
        return {'status':'general','reason':'普通问答，不调用科研工具。'}
    if not isinstance(out,dict) or set(out)-{'tools','query','drug','pmid','reason','clarification'}:
        return {'status':'needs_input','reason':'规划结果无效，请明确任务。'}
    clarification=out.get('clarification','')
    if not isinstance(clarification,str) or len(clarification)>200:return {'status':'needs_input','reason':'规划结果无效，请明确任务。'}
    if clarification.strip():return {'status':'needs_input','reason':clarification.strip()}
    tools=out.get('tools');query=out.get('query','');drug=out.get('drug','');pmid=out.get('pmid','');reason=out.get('reason','')
    if not isinstance(tools,list) or not all(isinstance(x,str) for x in tools) or tuple(tools) not in VALID:
        return {'status':'needs_input','reason':'无法确认工具组合，请明确检索、精读或预测需求。'}
    if not all(isinstance(x,str) and len(x)<=200 for x in (query,drug,pmid,reason)):
        return {'status':'needs_input','reason':'规划参数无效，请重新描述。'}
    query=query.strip();drug=drug.strip();pmid=pmid.strip();reason=reason.strip()
    # A planner omission must never turn an explicit reading request into a
    # completed search-only task. Exclude explicitly negated requests first.
    negated_reading=r'(?:不(?:需要|必须|需|用|要|必)|无需|不用|不要)(?:进行|做)?\s*(?:精读|细读|阅读全文|全文分析)'
    if re.search(negated_reading,question,re.I) and 'B' in tools:
        return {'status':'needs_input','reason':'问题中包含不精读的要求，请确认是否需要精读。'}
    reading_text=re.sub(negated_reading,'',question,flags=re.I)
    wants_reading=bool(re.search(r'精读|细读|阅读全文|全文分析|read\s+(?:the\s+)?full\s+text',reading_text,re.I))
    if wants_reading and 'B' not in tools:
        tools=[stage for stage in ('A','B','C') if stage in tools or stage=='B']
        reason=(reason+'；' if isinstance(reason,str) and reason.strip() else '')+'用户明确要求精读。'
    if any(re.search(r'https?://|[\x00-\x1f]|file:|\.{2}/',x,re.I) for x in (query,drug,pmid,reason)):
        return {'status':'needs_input','reason':'规划参数无效，请重新描述。'}
    if 'A' in tools and not query:return {'status':'needs_input','reason':'请明确检索主题。'}
    if 'C' in tools and (not drug or drug.casefold() not in question.casefold()):return {'status':'needs_input','reason':'请明确一种小分子药物名称。'}
    if pmid and (not pmid.isascii() or not pmid.isdigit() or not re.search(r'(?<!\d)'+re.escape(pmid)+r'(?!\d)',question)):
        return {'status':'needs_input','reason':'请明确要精读的 PMID。'}
    return {'status':'ready','tools':tools,'query':query,'drug':drug,'pmid':pmid,'reason':reason,'requires_document': 'B' in tools and 'A' not in tools and not pmid}
