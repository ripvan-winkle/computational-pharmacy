"""Configured model answer, with no tool access or claimed retrieval."""
import json
import os
import urllib.parse
import urllib.request


def answer(question):
    key=os.getenv('NB_API_KEY') or os.getenv('OPENAI_API_KEY')
    if not key:raise RuntimeError('model unavailable')
    base=os.getenv('NB_API_BASE','https://api.openai.com/v1').rstrip('/')
    model=os.getenv('NB_MODEL','gpt-4o-mini')
    body={'model':model,'temperature':0,'messages':[
        {'role':'system','content':'你是通用助手。直接回答用户问题。你没有执行文献检索、访问数据库或调用工具；不要声称做过，也不要编造来源。对不确定的信息明确说明。'},
        {'role':'user','content':question}]}
    if model.lower().startswith('qwen3') and (urllib.parse.urlsplit(base).hostname or '').endswith('.aliyuncs.com'):body['enable_thinking']=False
    request=urllib.request.Request(base+'/chat/completions',json.dumps(body,ensure_ascii=False).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+key})
    with urllib.request.urlopen(request,timeout=120) as response:raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError('response too large')
    result=json.loads(raw)['choices'][0]['message']['content']
    if not isinstance(result,str) or not result.strip() or len(result)>20000:raise ValueError('invalid answer')
    return result.strip()
