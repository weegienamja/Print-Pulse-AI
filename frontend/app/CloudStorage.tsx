"use client";
import {useCallback,useEffect,useState} from "react";
import {api} from "./types";

type Preferences = {enabled:boolean; warn_percent:number; min_gib:number};
type Sample = {checked:number; total:number; used:number; available:number; reserve:number; percent:number; low:boolean; stale:boolean};
type Storage = {hosted:boolean;paired:boolean; preferences:Preferences; server:Sample|null; failed:boolean; interval_minutes:number;
  local:{total:number; available:number; database:number}};

function size(bytes:number) {
  const units=["B","KiB","MiB","GiB","TiB"];
  let unit=0, value=bytes;
  while(value>=1024 && unit<units.length-1){value/=1024;unit++;}
  return value.toLocaleString("en-GB",{maximumFractionDigits:value>=100?0:1})+" "+units[unit];
}

export default function CloudStorage(){
  const [data,setData]=useState<Storage|null>(null), [draft,setDraft]=useState<Preferences|null>(null);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false),[saved,setSaved]=useState("");
  const fetchState=useCallback(async()=>{
    try{setData(await api<Storage>("/api/storage"));setError("");}catch(e){setError((e as Error).message);}
  },[]);
  useEffect(()=>{void fetchState();const timer=setInterval(fetchState,30000);return ()=>clearInterval(timer);},[fetchState]);
  async function action(path:string, body:object){
    setBusy(true);setError("");setSaved("");
    try{setData(await api<Storage>(path,body));if(path.endsWith("preferences")){setDraft(null);setSaved("Storage preferences saved for both devices.");}}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  const s=data?.server, pref=draft||data?.preferences;
  if(!data||!pref)return <p role="status">{error||"Reading storage settings…"}</p>;
  const enabled=data.preferences.enabled && data.paired;
  const old=!!s&&(s.stale||data.failed||!enabled);
  const status=!enabled?"Monitoring off":!s?"Awaiting a reading":old?"Last known reading":s.low?"Plan more storage":"Within your limits";
  return <div className="connectionGrid storageGrid"><div className="stack">
    <section className="panel capacityPanel"><div className="panelHead"><h2>Hetzner disk</h2>
      <button disabled={busy||!enabled} onClick={()=>action("/api/storage/refresh",{})}>Refresh</button></div>
      <p>{data.hosted?"Filesystem holding your live workspace":"Filesystem holding the PrintPulse migration directory"}</p>
      <div className={"capacityState "+(enabled&&s?.low&&!old?"nearLimit":"")}>{status}</div>
      {s?<><p className="capacityValue"><strong>{size(s.available)}</strong> available</p>
        <progress max={100} value={s.percent} aria-label="Server disk in use"/><div className="capacityScale"><span>{s.percent}% in use</span><span>{size(s.total)} total</span></div>
        <dl className="facts"><div><dt>Server disk used</dt><dd>{size(s.used)}</dd></div>
        <div><dt>Held for PrintPulse migration</dt><dd>{size(s.reserve)}</dd></div><div><dt>Measured</dt><dd>{new Date(s.checked*1000).toLocaleString("en-GB")}</dd></div></dl>
        <p>The migration reserve is included in used space. Linux also keeps some free blocks for system use.</p>
        {enabled&&s.low&&!old&&<p className="notice">This disk has crossed your warning threshold. Make room or add capacity to keep incoming readings flowing.</p>}
      </>:<p>{data.paired?"The first successful server measurement will appear here.":"Pair the read-only Hetzner capacity reader on the Windows hub."}</p>}
      {data.failed&&enabled&&<p role="status" className="notice">The server check failed. {s?"The figures above are from the last successful check.":"Capacity is currently unknown."}</p>}
    </section>
    <section className="panel"><h2>Storage locations</h2><dl className="facts"><div><dt>Active workspace</dt><dd>{data.hosted?"Hetzner":"Windows PC"}</dd></div>
      <div><dt>Workspace database and write log</dt><dd>{size(data.local.database)}</dd></div><div><dt>Workspace disk available</dt><dd>{size(data.local.available)}</dd></div>
      <div><dt>Hetzner</dt><dd>{data.hosted?"Live":data.paired?"Prepared for migration":"Unpaired"}</dd></div></dl>
      <p>{data.hosted?"Your PC collects printer readings. History, journal entries and AI preferences are shared through this server.":"Printer history and the shared journal are on the PC until migration."}</p>
      <a href="https://docs.hetzner.com/cloud/volumes/overview/" rel="noreferrer">Hetzner volume options</a></section>
    </div><section className="panel"><h2>Monitoring preferences</h2><form className="verticalForm" onSubmit={e=>{e.preventDefault();void action("/api/storage/preferences",pref);}}>
      <label>Storage to monitor<select value={pref.enabled&&data.paired?"both":"local"} onChange={e=>{setDraft({...pref,enabled:e.target.value==="both"});setSaved("");}}>
        <option value="local">{data.hosted?"Monitoring off":"Windows PC only"}</option><option value="both" disabled={!data.paired}>{data.hosted?"Monitor Hetzner":"Windows PC and Hetzner"}</option></select></label>
      <p>The hub checks Hetzner every {data.interval_minutes} minutes while monitoring is enabled.</p>
      <label>Warn at disk usage (%)<input type="number" required min="1" max="99" step="1" value={pref.warn_percent}
        onChange={e=>{setDraft({...pref,warn_percent:Number(e.target.value)});setSaved("");}}/></label>
      <label>Warn below available space (GiB)<input type="number" required min="0" max="10000" step="0.1" value={pref.min_gib}
        onChange={e=>{setDraft({...pref,min_gib:Number(e.target.value)});setSaved("");}}/></label>
      <p>Either threshold triggers the warning.</p>
      <button className="primary" disabled={!draft||busy}>Save storage preferences</button>
      {(error||saved)&&<p role="status" className="notice">{error||saved}</p>}</form></section></div>;
}
