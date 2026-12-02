"use client";
import {useEffect,useState} from "react";
import {api} from "./types";

type Reading={metric:string;unit:string;value?:number|string;ts?:number;low?:number;high?:number;n?:number};
type Alert={id:number;device:string;name:string;created:number;category:string;observation:string;diagnosis:string;acknowledged:number;evidence:Reading[]};
type Rule={enabled:boolean;minutes:number;printing:boolean;checked:number;note:string};
const when=(t:number)=>new Date(t*1000).toLocaleString();
export function useAlerts(hosted:boolean){
  const [alerts,setAlerts]=useState<Alert[]>([]);
  useEffect(()=>{
    if(!hosted)return;
    const ac=new AbortController();
    const load=async()=>{try{const data=await api<Alert[]>("/api/watch/alerts",undefined,ac.signal);if(!ac.signal.aborted)setAlerts(data);}catch{/* Reconnect on the next poll. */}};
    void load();const timer=setInterval(load,10000);
    return ()=>{ac.abort();clearInterval(timer);};
  },[hosted]);
  async function ack(id:number){
    await api("/api/watch/alerts/"+id+"/ack",{});
    setAlerts(rows=>rows.map(r=>r.id===id?{...r,acknowledged:1}:r));
  }
  return {alerts,ack};
}

export function PrintWatch({device,alerts,ack}:{device:string;alerts:Alert[];ack:(id:number)=>Promise<void>}){
  const [rule,setRule]=useState<Rule|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const path="/api/watch/rules/"+device;
  useEffect(()=>{
    const ac=new AbortController();
    const load=async()=>{try{const next=await api<Rule>(path,undefined,ac.signal);if(!ac.signal.aborted)setRule(next);}catch{if(!ac.signal.aborted)setError("Monitoring status unavailable.");}};
    void load();const timer=setInterval(load,10000);
    return ()=>{ac.abort();clearInterval(timer);};
  },[path]);
  async function update(enabled:boolean,minutes:number){
    setBusy(true);setError("");
    try{setRule(await api<Rule>(path,{enabled,minutes}));}catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  const history=alerts.filter(a=>a.device===device);
  return <section className="panel" id="watch-panel"><div className="panelHead"><h2>Automatic print monitoring</h2>
    {rule&&<button disabled={busy} aria-pressed={!!rule.enabled} onClick={()=>update(!rule.enabled,rule.minutes)}>{rule.enabled?"Turn off":"Turn on"}</button>}</div>
    <p>Flash checks one small camera image while printing. Two matching observations raise an alert. V4 Pro then reviews the printer readings. Both use your Account spending limits.</p>
    {rule&&<><label>Time between checks <select disabled={busy} value={rule.minutes} onChange={e=>update(!!rule.enabled,Number(e.target.value))}>{[2,5,10,15].map(n=><option key={n} value={n}>{n} minutes</option>)}</select></label>
      <p role="status"><b>{!rule.enabled?"Monitoring off":rule.printing?"Monitoring active":"Waiting for an active print"}</b>{rule.checked>0&&" · Last inspection "+when(rule.checked)}</p>
      {rule.note&&<p>{rule.note}</p>}</>}
    {error&&<p role="alert">{error}</p>}
    <h3>Print alerts</h3>{!history.length?<p>No alerts for this printer.</p>:history.map(a=><article key={a.id}>
      <h4>{a.category.replaceAll("_"," ")} · {when(a.created)}</h4><p>{a.observation}</p>
      {!["printer_event","local_detector"].includes(a.category)&&<p><b>Cause analysis</b> {a.diagnosis||(Date.now()/1000-a.created<120?"Reviewing readings…":"Cause analysis unavailable. Review the recorded readings below.")}</p>}
      <details><summary>Printer readings at alert</summary>{a.evidence.length?<ul>{a.evidence.map(r=><li key={r.metric}>{r.metric.replaceAll("_"," ")} · {r.ts?String(r.value):r.low+"–"+r.high} {r.unit}{r.ts?" · "+when(r.ts):" · "+r.n+" samples"}</li>)}</ul>:<p>No recent readings were available.</p>}</details>
      {!a.acknowledged&&<button onClick={()=>{void ack(a.id).catch(()=>setError("Could not acknowledge alert."));}}>Acknowledge</button>}
    </article>)}</section>;
}
