import {useEffect, useState} from 'react';
import {Alert, Button} from 'antd';
import './lite.css';

export function Demo(){
 const [message,setMessage]=useState('正在检查演示状态…');
 const [busy,setBusy]=useState(false);
 useEffect(()=>{void fetch('/demo/api/status').then(r=>r.json()).then(data=>setMessage(data.message)).catch(()=>setMessage('演示服务暂时不可用。'))},[]);
 const start=async()=>{if(busy)return;setBusy(true);try{const response=await fetch('/demo/api/start',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});const data=await response.json();setMessage(data.message||data.error||'执行未完成。')}catch{setMessage('演示服务暂时不可用。')}finally{setBusy(false)}};
 const replay=async()=>{try{const response=await fetch('/demo/api/replay');const data=await response.json();setMessage(data.message||'回放不可用。')}catch{setMessage('回放暂时不可用。')}};
 return <main className="lite"><header className="lite-header"><div><h1>科研 Agent 演示</h1><p>预设案例与证据链</p></div></header><section className="lite-compose"><h2>固定案例演示</h2><p>案例需要先完成独立预测和原文证据核验。</p><Button type="primary" loading={busy} onClick={()=>void start()}>开始分析</Button> <Button disabled={busy} onClick={()=>void replay()}>历史回放</Button></section><Alert className="lite-message" type="info" showIcon message={message}/></main>
}
