import React, {useEffect, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';

type Paper = {pmid:string;title:string;journal:string;date:string;url:string;abstract?:string;material_status?:string};
type Run = {id:number;query:string;created:string;result:Paper[]};
type Event = {seq?:number;stage:string;status?:string;summary?:string;detail?:string};
type Finding = {claim:string;quote:string;page:number;rect:number[];rects?:number[][];width:number;height:number;origin:string;location_precision?:string};
type Report = {id:string;execution_id?:string;filename:string;findings:Finding[];events:(Event|string)[];truncated:boolean;unreadable_pages?:number[];ocr_failed_pages?:number[];identity_status:string;coverage?:{total_blocks:number;sent_blocks:number;clipped_blocks:number;block_character_limit:number}};
type Reading = {id:string;filename:string;created:string;report:Report};
const activeKey='nb-active-execution';
async function json(url:string, options?:RequestInit){const response=await fetch(url,options);const body=await response.json();if(!response.ok)throw Error(body.error||'请求失败');return body}
function App(){
 const [query,setQuery]=useState(''); const [filter,setFilter]=useState(''); const [status,setStatus]=useState('输入主题开始检索。');
 const [papers,setPapers]=useState<Paper[]>([]); const [runId,setRunId]=useState<number|null>(null); const [history,setHistory]=useState<Run[]>([]);
 const [selection,setSelection]=useState<{runId:number;paper:Paper}|null>(null); const [file,setFile]=useState<File|null>(null);
 const [busy,setBusy]=useState(false);const [readStatus,setReadStatus]=useState('');const [events,setEvents]=useState<(Event|string)[]>([]);
 const [live,setLive]=useState<Report|null>(null);const [readings,setReadings]=useState<Reading[]>([]);const [replay,setReplay]=useState<{data:Report;step:number}|null>(null);
 const [finding,setFinding]=useState<Finding|null>(null);const stream=useRef<EventSource|null>(null); const leaving=useRef(false);
 const loadHistory=async()=>setHistory(await json('/runs')); const loadReadings=async()=>setReadings(await json('/readings'));
 const clearActive=(id:string)=>{if(localStorage.getItem(activeKey)===id)localStorage.removeItem(activeKey)};
 const follow=(id:string)=>new Promise<Report>((resolve,reject)=>{let last=0;const s=new EventSource('/executions/'+id+'/events');stream.current=s;
  s.onmessage=async message=>{if(leaving.current)return;const event:Event=JSON.parse(message.data);if((event.seq||0)<=last)return;last=event.seq||0;setEvents(old=>[...old,event]);
   if(event.stage!=='execution'||!['completed','failed'].includes(event.status||''))return;s.close();stream.current=null;
   if(event.status==='failed'){clearActive(id);reject(Error(event.summary));return}
   try{const rows:Reading[]=await json('/readings');const entry=rows.find(row=>row.report.execution_id===id);if(!entry)throw Error('未找到已保存的报告');if(leaving.current)return;clearActive(id);resolve(entry.report)}catch(error){reject(error)}};
  s.onerror=()=>{if(leaving.current)return;if(s.readyState===EventSource.CLOSED){clearActive(id);reject(Error('无法恢复该执行记录，请重新提交'));return}setReadStatus('连接中断，正在尝试恢复事件…')};
 });
 const finish=(data:Report)=>{setLive(data);setEvents(data.events||[]);setReadStatus('现场结果 · '+data.filename);void loadReadings()};
 useEffect(()=>{const hide=()=>{leaving.current=true};const show=()=>{leaving.current=false};window.addEventListener('pagehide',hide);window.addEventListener('pageshow',show);void loadHistory();void loadReadings();const id=localStorage.getItem(activeKey);if(id){setBusy(true);setReadStatus('正在恢复执行记录…');follow(id).then(finish).catch(e=>setReadStatus('精读未完成：'+e.message)).finally(()=>setBusy(false))}return()=>{leaving.current=true;stream.current?.close();window.removeEventListener('pagehide',hide);window.removeEventListener('pageshow',show)}},[]);
 const search=async(e:React.FormEvent)=>{e.preventDefault();setSelection(null);setFilter('');setPapers([]);setStatus('正在检索 PubMed…');try{const data=await json('/search',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query})});setPapers(data.result);setRunId(data.run_id);setStatus('检索完成，共 '+data.result.length+' 条。');await loadHistory()}catch(e){setStatus('检索失败：'+(e as Error).message)}};
 const upload=async(confirmed:boolean)=>{if(!file)throw Error('请先选择 PDF');const headers:Record<string,string>={'Content-Type':'application/pdf','X-Filename':encodeURIComponent(file.name)};if(selection){headers['X-Run-Id']=String(selection.runId);headers['X-Pmid']=selection.paper.pmid}if(confirmed)headers['X-Confirm-Mismatch']='yes';const data=await json('/executions',{method:'POST',headers,body:file});localStorage.setItem(activeKey,data.execution_id);setEvents([]);return follow(data.execution_id)};
 const read=async()=>{if(!file){setReadStatus('请先选择 PDF');return}setReplay(null);setLive(null);setFinding(null);setEvents([]);setBusy(true);setReadStatus('正在解析并请求云端模型，请稍候…');try{let report:Report;try{report=await upload(false)}catch(e){if((e as Error).message.includes('无法确认 PDF')&&confirm('无法自动确认 PDF 与选中的论文一致。请核对题名后确认继续。'))report=await upload(true);else throw e}finish(report)}catch(e){setReadStatus('精读未完成：'+(e as Error).message)}finally{setBusy(false)}};
 const display=replay?.data||live;const shown=replay?display?.events.slice(0,replay.step):display?.events;const reportReady=display&&(!busy||!!replay)&&(!replay||replay.step>=display.events.length);
 const visibleEvents=busy&&!replay?events:(display?shown:events);
 return <main><h1>NB 科研助手</h1><p>检索、精读与证据回放</p><section><h2>1 · 检索文献</h2><form onSubmit={search}><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="输入 PubMed 检索词" required/><button>检索文献</button></form><p aria-live="polite">{status}</p><label>筛选当前列表 <input value={filter} onChange={e=>setFilter(e.target.value)} placeholder="题名、期刊或 PMID"/></label><ol>{papers.filter(p=>[p.title,p.journal,p.date,p.pmid].some(value=>value?.toLowerCase().includes(filter.toLowerCase()))).map(p=><li key={p.pmid}><a href={p.url} target="_blank" rel="noreferrer">{p.title}</a><div>{p.journal} · {p.date} · PMID {p.pmid} · {p.material_status==='abstract'?'摘要':p.material_status==='metadata_only'?'仅题录':'历史题录（摘要状态未知）'}</div>{p.abstract&&<details><summary>查看摘要</summary><p>{p.abstract}</p></details>}<button onClick={()=>{if(runId!==null)setSelection({runId,paper:p})}}>选择此论文精读</button></li>)}</ol><details><summary>历史检索</summary>{history.map(row=><button className="history" key={row.id} onClick={()=>{setPapers(row.result);setRunId(row.id);setSelection(null);setFilter('');setStatus('历史检索 · '+row.created+' UTC')}}>{row.query} · {row.created} UTC</button>)}</details></section>
 <section><h2>2 · 上传全文并精读</h2><p className="selected">{selection?'已选论文：'+selection.paper.title+' · PMID '+selection.paper.pmid:'当前为独立精读。'}</p><button className="history" onClick={()=>setSelection(null)}>独立精读</button><p>PDF 在本机解析，提取的文本片段将发送给配置的云端模型。</p><input type="file" accept="application/pdf" disabled={busy} onChange={e=>{setFile(e.target.files?.[0]||null);setLive(null);setReplay(null);setFinding(null);setEvents([]);setReadStatus('')}}/><button onClick={read} disabled={busy}>上传并精读</button><p aria-live="polite">{replay?'历史回放 · '+replay.data.filename:readStatus}</p>
 {display?.identity_status==='user_confirmed'&&<p>论文身份由用户确认</p>}
 {!display?.coverage&&display?.truncated&&<p>仅分析前 100 个文本块</p>}
 {display?.coverage&&<p>已分析 {display.coverage.sent_blocks}/{display.coverage.total_blocks} 个提取文本块，{display.coverage.clipped_blocks} 块超长截断（每块最多 {display.coverage.block_character_limit} 字符）；不代表全文覆盖</p>}
 {!!display?.unreadable_pages?.length&&<p>未读取页：{display.unreadable_pages.join(', ')}</p>}{!!display?.ocr_failed_pages?.length&&<p>OCR 失败页：{display.ocr_failed_pages.join(', ')}，正文可能缺失</p>}
 {(visibleEvents||[]).map((event,i)=><p key={i}>{typeof event==='string'?event:event.stage+' · '+(event.summary===undefined?event.detail:event.status+' · '+event.summary)}</p>)}
 {reportReady&&display.findings.map((f,i)=><article key={i}><p>{f.claim}（模型解读，需人工核对）</p><blockquote>引文匹配提取文本：{f.quote}</blockquote><button onClick={()=>setFinding(f)}>查看原文 · PDF 第 {f.page} 页{f.origin==='ocr'||f.origin==='mixed'?' · 含 OCR':''}{f.location_precision==='block'?' · 文本块定位':''}</button></article>)}
 {reportReady&&display&&finding&&<div className="page"><img src={'/page/'+display.id+'/'+finding.page} alt={'论文第 '+finding.page+' 页'}/>{(finding.rects||[finding.rect]).map((rect,i)=><div key={i} className="mark" style={{left:rect[0]/finding.width*100+'%',top:rect[1]/finding.height*100+'%',width:(rect[2]-rect[0])/finding.width*100+'%',height:(rect[3]-rect[1])/finding.height*100+'%'}}/>)}</div>}</section>
 <section><h2>3 · 离线回放</h2><p>读取本机保存的检索、选文、精读与原文。</p>{readings.map(row=><button className="history" key={row.id} onClick={()=>{setReplay({data:row.report,step:0});setFinding(null)}}>{row.filename} · {row.created} UTC</button>)}{replay&&<div><button onClick={()=>{setFinding(null);setReplay({...replay,step:Math.max(0,replay.step-1)})}}>上一步</button><button onClick={()=>{setFinding(null);setReplay({...replay,step:Math.min(replay.data.events.length,replay.step+1)})}}>下一步</button><button onClick={()=>{setReplay(null);setFinding(null)}}>退出回放</button></div>}</section></main>
}

createRoot(document.getElementById('root')!).render(<App/>);
