import {useEffect, useRef, useState} from 'react';
import {Button} from 'antd';
import * as pdfjs from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

type Props = {documentId:string; page:number; rects:number[][]; width:number; height:number; precision?:string; focusKey:number; documentUrl?:string; accessToken?:string};

export function PdfViewer({documentId,page,rects,width,height,precision,focusKey,documentUrl,accessToken}:Props){
 const canvas=useRef<HTMLCanvasElement|null>(null);
 const container=useRef<HTMLDivElement|null>(null);const focused=useRef('');
 const [scale,setScale]=useState(1.25);
 const [size,setSize]=useState<{key:string;width:number;height:number}|null>(null);
 const [error,setError]=useState('');
 const renderKey=`${documentId}:${page}:${scale}`;
 const currentSize=size?.key===renderKey?size:null;
 useEffect(()=>{
  let cancelled=false;let renderTask:{cancel:()=>void}|null=null;
  setSize(null);setError('');
  const task=pdfjs.getDocument({url:documentUrl||'/document/'+documentId,httpHeaders:accessToken?{'X-Run-Token':accessToken}:undefined,cMapUrl:'/pdfjs/cmaps/',cMapPacked:true,standardFontDataUrl:'/pdfjs/standard_fonts/'});
  void (async()=>{try{
   const doc=await task.promise;const pdfPage=await doc.getPage(page);
   const viewport=pdfPage.getViewport({scale});const element=canvas.current;
   if(cancelled||!element)return;
   element.width=Math.ceil(viewport.width);element.height=Math.ceil(viewport.height);
   element.style.width=viewport.width+'px';element.style.height=viewport.height+'px';
   const context=element.getContext('2d');if(!context)throw Error('无法打开 PDF 页面');
   renderTask=pdfPage.render({canvasContext:context,viewport});await (renderTask as ReturnType<typeof pdfPage.render>).promise;
   if(!cancelled)setSize({key:renderKey,width:viewport.width,height:viewport.height});
  }catch(e){if(!cancelled)setError('无法打开本地 PDF 页面，请检查附件是否存在。')}})();
  return()=>{cancelled=true;renderTask?.cancel();void task.destroy()};
 },[documentId,page,scale,documentUrl,accessToken]);
 const rectsValid=width>0&&height>0&&rects.length>0&&rects.every(r=>r.length===4&&r.every(Number.isFinite)&&r[0]>=0&&r[1]>=0&&r[2]>r[0]&&r[3]>r[1]&&r[2]<=width&&r[3]<=height);
 const geometryMatches=!!currentSize&&Math.abs(currentSize.width/currentSize.height-width/height)<0.015;
 useEffect(()=>{const key=`${documentId}:${focusKey}`;if(currentSize&&rectsValid&&geometryMatches&&focused.current!==key){const mark=container.current?.querySelector('.mark');if(mark){mark.scrollIntoView({block:'center',inline:'nearest'});focused.current=key}}},[documentId,focusKey,currentSize,rectsValid,geometryMatches]);
 return <div ref={container}><p>PDF 第 {page} 页{precision==='block'?' · 文本块定位，需核对':''}</p><Button onClick={()=>setScale(s=>Math.max(.75,s-.25))} disabled={scale<=.75}>缩小</Button><Button onClick={()=>setScale(s=>Math.min(2,s+.25))} disabled={scale>=2}>放大</Button><span> {Math.round(scale*100)}%</span>
 {error&&<p role="alert">{error}</p>}{currentSize&&(!rectsValid||!geometryMatches)&&<p role="alert">引用位置无法可靠映射到页面，请人工核对。</p>}
 <div className="pdf-scroll"><div className="page" style={currentSize?{width:currentSize.width,height:currentSize.height}:undefined}><canvas key={renderKey} ref={canvas} data-ready={!!currentSize} style={{visibility:currentSize?'visible':'hidden'}}/>{currentSize&&rectsValid&&geometryMatches&&rects.map((r,i)=><div key={i} className="mark" style={{left:r[0]/width*100+'%',top:r[1]/height*100+'%',width:(r[2]-r[0])/width*100+'%',height:(r[3]-r[1])/height*100+'%'}}/>)}</div></div>
 </div>;
}
