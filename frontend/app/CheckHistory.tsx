"use client";
import {useEffect,useState} from "react";
import {api} from "./types";

type Check = {
  id:number; captured:number; follow_up:number; category:string|null; observation:string|null;
  billing_status:string; estimated_usd:number|null; input_tokens:number|null; output_tokens:number|null;
  has_image:number;
};
type Page = {items:Check[]; before:number|null};
const labels:Record<string,string> = {
  clear:"No visible fault", unclear:"Inconclusive", spaghetti:"Spaghetti",
  detached_part:"Detached part", nozzle_blob:"Nozzle blob", severe_layer_shift:"Severe layer shift",
  unavailable:"Result unavailable"
};
const dollars = new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",minimumFractionDigits:6,maximumFractionDigits:8});

function CheckRow({check,device}:{check:Check;device:string}){
  const [expanded,setExpanded]=useState(false),[imageError,setImageError]=useState(false);
  const date=new Date(check.captured*1000);
  const pending=check.billing_status==="reserved" && Date.now()-date.getTime()<120000;
  const label=labels[check.category||""] || (pending?"Checking…":check.billing_status==="failed"?"Request failed":"Result unavailable");
  return <li className={expanded?"checkRow expanded":"checkRow"}>
    {check.has_image && !imageError?<button className="checkPhoto" aria-expanded={expanded}
      aria-label={(expanded?"Reduce":"Enlarge")+" camera image from "+date.toLocaleTimeString()}
      onClick={()=>setExpanded(!expanded)}>
      <img src={"/api/watch/checks/"+encodeURIComponent(device)+"/"+check.id+"/image"} loading="lazy"
        alt={"Frame sent to Flash at "+date.toLocaleTimeString()} onError={()=>setImageError(true)}/>
    </button>:<span className="noCheckPhoto">Image unavailable</span>}
    <div className="checkText"><time dateTime={date.toISOString()}>{date.toLocaleString()}</time>{!!check.follow_up && <span> · Follow-up</span>}
      <h4>{label}</h4>
      {check.observation?<p>{check.observation}</p>:<p>{pending?"Waiting for Flash.":"No observation was returned."}</p>}
      <small>{check.estimated_usd===null?"Cost unavailable":"Est. "+dollars.format(check.estimated_usd)}
        {check.input_tokens!=null && check.output_tokens!=null && " · "+check.input_tokens+" input / "+check.output_tokens+" output tokens"}</small>
    </div></li>;
}

export default function CheckHistory({device}:{device:string}){
  const [cursors,setCursors]=useState<(number|null)[]>([null]);
  const cursor=cursors[cursors.length-1];
  const [page,setPage]=useState<Page|null>(null),[error,setError]=useState(false);
  useEffect(()=>{
    let pending=false;
    const controller=new AbortController();
    async function refresh(){
      if(pending)return;
      pending=true;
      try{
        const next=await api<Page>("/api/watch/checks/"+encodeURIComponent(device)+(cursor===null?"":"?before="+cursor),undefined,controller.signal);
        if(!controller.signal.aborted){setPage(next);setError(false);}
      }catch{if(!controller.signal.aborted)setError(true);}
      finally{pending=false;}
    }
    void refresh();
    const timer=setInterval(refresh,15000);
    return ()=>{controller.abort();clearInterval(timer);};
  },[device,cursor]);
  function navigate(next:(number|null)[]){setPage(null);setError(false);setCursors(next);}
  return <section className="panel checkHistory" aria-labelledby="check-history-title">
    <div className="panelHead"><h2 id="check-history-title">Camera check history</h2></div>
    <p>Each entry shows the frame sent to Flash and its token-based cost estimate in USD. Images are kept for up to 30 days within a shared 32 MiB limit. Observations and costs stay available.</p>
    {error&&<p role="status">History unavailable. Retrying…</p>}
    {!page&&!error&&<p>Loading checks…</p>}
    {page&&(page.items.length?<ul className="checkList">{page.items.map(check=><CheckRow key={check.id} device={device} check={check}/>)}</ul>
      :<p>No recorded checks yet.</p>)}
    {(cursors.length>1||page?.before!=null)&&<div className="checkPages">
      {cursors.length>1&&<button onClick={()=>navigate(cursors.slice(0,-1))}>Newer checks</button>}
      {page?.before!=null&&<button onClick={()=>navigate([...cursors,page.before])}>Older checks</button>}
    </div>}
  </section>;
}
