"use client";
import {useEffect,useState} from "react";
import dynamic from "next/dynamic";
import Workshop from "./Workshop";
import Library from "./Library";
import Media from "./Media";
import {PrintWatch,useAlerts} from "./PrintWatch";
import Connections from "./Connections";
import {Account, Brand, Journal, SessionGate, type Session} from "./Account";
import {age,api,time,type Device,type Metric,type Overview} from "./types";
const Trace=dynamic(()=>import("./Trace"),{ssr:false});
type View="Library"|"Workshop"|"Overview"|"Telemetry"|"Evidence"|"Connections"|"Journal"|"Assistant"|"Media"|"Account";
const views:View[]=["Overview","Media","Workshop","Library","Assistant","Telemetry","Evidence","Connections","Journal","Account"];
const labels:Record<View,string>={Library:"Library",Workshop:"Workshop",Overview:"Workbench",Telemetry:"Signals",Evidence:"Evidence",Connections:"Printers",Journal:"Journal",Assistant:"Ask DeepSeek",Media:"Camera & files",Account:"Account"};
const display=(v:Metric|undefined)=>v?.value===null || v?.value===undefined?"—":String(v.value);
const pretty=(key:string)=>key.replaceAll("_"," ").replaceAll("."," / ");
function MetricTable({rows}:{rows:Metric[]}) {
  return <div className="tableWrap"><table><thead><tr><th>Metric</th><th>Value</th><th>Unit</th><th>Quality</th><th>Source</th><th>Received</th></tr></thead>
    <tbody>{rows.map(r=><tr key={r.metric}><td>{pretty(r.metric)}</td><td className="number">{display(r)}</td><td>{r.unit}</td><td>{r.quality}</td><td>{r.source}</td><td className="number">{time(r.ts)}</td></tr>)}</tbody></table></div>;
}
export default function App(){
  return <SessionGate>{(session,exit)=><Workbench session={session} exit={exit}/>}</SessionGate>;
}
function Workbench({session,exit}:{session:Session;exit:()=>void}){
  const {alerts,ack}=useAlerts(session.hosted);
  const unseen=alerts.find(a=>!a.acknowledged);
  const collector=!!session.workspace_url;
  const [view,setView]=useState<View>(()=>collector?"Connections":typeof window!=="undefined"&&["#account","#storage","#knowledge"].includes(window.location.hash)?"Account":"Overview"), [list,setList]=useState<Device[]>([]), [id,setId]=useState("");
  const [ready,setReady]=useState(false), [error,setError]=useState(""), [data,setData]=useState<Overview|null>(null);
  const [rows,setRows]=useState<Metric[]>([]), [minutes,setMinutes]=useState(60), [filter,setFilter]=useState("");
  const [revision,setRevision]=useState(0);
  const [plateQueue,openQueue]=useState(false);
  useEffect(()=>{const open=()=>{if(session.hosted && /^#library(?:\/[a-f0-9]{32})?$/.test(location.hash))setView("Library")};open();window.addEventListener("hashchange",open);return()=>window.removeEventListener("hashchange",open)},[session.hosted]);
  useEffect(()=>{const open=()=>{if(!collector && ["#account","#storage","#knowledge"].includes(location.hash))setView("Account");};window.addEventListener("hashchange",open);return ()=>window.removeEventListener("hashchange",open);},[collector]);
  useEffect(()=>{
    let alive=true;
    const load=async()=>{try{const ds=await api<Device[]>("/api/printers");if(!alive)return;
      setList(ds);setReady(true);setId(old=>old||ds.find(x=>x.source!=="demo")?.id||ds[0]?.id||"");if(!ds.length)setView(v=>v==="Overview"?"Connections":v);setError("");}
      catch{if(alive)setError("The workspace is unavailable. Retrying…");}};
    void load();const t=setInterval(load,15000);return ()=>{alive=false;clearInterval(t);};
  },[]);
  useEffect(()=>{
    if(!id)return;
    let alive=true, pending=false, again=false;
    const ac=new AbortController();
    const refresh=async()=>{
      if(pending){again=true;return;}pending=true;
      try{const [d,h]=await Promise.all([api<Overview>("/api/printers/"+id+"/overview",undefined,ac.signal),
          api<Metric[]>("/api/printers/"+id+"/history?metrics=nozzle,bed,nozzle_target,bed_target,network.rtt&minutes="+minutes+"&limit=20000",undefined,ac.signal)]);
        if(alive){setData(d);setRows(h);setError("");}}
      catch{if(alive)setError("The local service is unavailable. Displaying the last received data.");}
      finally{pending=false;if(alive&&again){again=false;void refresh();}}
    };
    void refresh();
    let ws:WebSocket|undefined;let retry:ReturnType<typeof setTimeout>;
    const connect=()=>{ws=new WebSocket((location.protocol==="https:"?"wss://":"ws://")+location.host+"/ws/"+id);ws.onmessage=()=>{void refresh();};
      ws.onclose=()=>{if(alive)retry=setTimeout(connect,4000);};};connect();
    const t=setInterval(refresh,10000);
    return ()=>{alive=false;ac.abort();clearInterval(t);clearTimeout(retry);ws?.close();};
  },[id,minutes,revision]);
  useEffect(()=>{
    function open(){
      const match=location.hash.match(/^#watch\/([a-zA-Z0-9-]+)$/);
      if(session.hosted && match && list.some(d=>d.id===match[1])){setView("Media");setId(match[1]);}
    }
    open();window.addEventListener("hashchange",open);return ()=>window.removeEventListener("hashchange",open);
  },[session.hosted,list.length]);
  useEffect(()=>{const open=()=>{const m=location.hash.match(/^#spool\/([a-zA-Z0-9-]+)\/(\d+)$/);if(session.hosted&&m&&list.some(d=>d.id===m[1])){setId(m[1]);setView("Workshop")}};open();window.addEventListener("hashchange",open);return()=>window.removeEventListener("hashchange",open)},[session.hosted,list.length]);
  const selected=list.find(x=>x.id===id);
  const active=data?.printer.id===id?data:null;
  const m=active?.metrics||{};
  const [chartType,setChartType]=useState<"auto"|"network"|"thermal">("auto");
  const plotNetwork=chartType==="network" || (chartType==="auto" && !!m["network.echo_reply"] && !m.nozzle?.ts);
  const plotted=rows.filter(r=>plotNetwork?r.metric==="network.rtt":r.metric!=="network.rtt");
  const echo=m["network.echo_reply"];
  const appFirmware=m["app.firmware"];
  function select(d:Device){if(d.id!==id){setData(null);setRows([]);setChartType("auto");}setId(d.id);setList(ds=>[...ds.filter(x=>x.id!==d.id),d]);setRevision(r=>r+1);setView("Overview");}
  const aces=Object.values(m).filter(r=>r.metric.startsWith("ace.")&&r.ts!==null);
  const state=error?"Service unavailable":active?.printer.connection||selected?.connection||"No connection";
  const exportUrl="/api/printers/"+id+"/export?minutes="+minutes+"&format=";
  return <div className="workbench"><header className="shell"><Brand/>
    <button className="ownerButton" onClick={()=>setView("Account")}><i>{session.username?.charAt(0).toUpperCase()}</i>{session.username}</button></header>
    <nav aria-label="Workspace" className={session.hosted?"mediaNav":undefined}>{views.filter(v=>(!collector || v==="Connections") && (!["Workshop","Media","Library"].includes(v) || session.hosted)).map(v=><button key={v} aria-current={v===view?"page":undefined} disabled={!id && ["Overview","Telemetry","Evidence","Media"].includes(v)} onClick={()=>{if(v==="Library"){location.hash="library"}else if(location.hash.startsWith("#library"))history.replaceState(null,"",location.pathname+location.search);openQueue(false);setView(v)}}>{labels[v]}</button>)}{collector&&<a href={session.workspace_url!}>Open online workspace</a>}</nav>
    <main><div className="heading"><div><p className="crumb">Workspace / {view==="Library"?"Model library":view==="Connections"?"Device setup":selected?.name||"Printer"}</p>
    <h1>{view==="Library"?"Model library":view==="Connections"?"Printer connections":view==="Telemetry"?"Live signals":view==="Evidence"?"Report evidence":view==="Journal"?"Field journal":view==="Workshop"?"Print workshop":view==="Media"?"Camera & files":view==="Assistant"?"Ask DeepSeek":view==="Account"?"Account & settings":"Printer workbench"}</h1></div>
    {selected && <label className="switcher">Printer<select value={id} onChange={e=>{const d=list.find(x=>x.id===e.target.value);if(d)select(d);}}>
      {list.map(d=><option key={d.id} value={d.id}>{d.name} {d.host?"· "+d.host:""}</option>)}</select></label>}</div>
    {unseen && (view!=="Media" || unseen.device!==id) && <div role="alert" className="notice"><strong>Print alert · {unseen.name}</strong> {unseen.observation} <button onClick={()=>{setId(unseen.device);setView("Media");}}>Review alert</button></div>}
    {session.hosted && view==="Media" && selected?.source==="anycubic-lan" && <PrintWatch key={`watch-${id}`} device={id} alerts={alerts} ack={ack}/>}
    {error && <p role="alert" className="notice">{error}</p>}
    {selected?.source==="demo" && <p className="demoBar">Demonstration mode · All measurements for this device are simulated.</p>}
    {view==="Library"?<Library device={selected?.source==="anycubic-lan"&&selected.lan_ready?id:null} onQueue={()=>{history.replaceState(null,"",location.pathname+location.search);openQueue(true);setView("Workshop")}}/>:view==="Account"?<Account session={session} exit={exit}/>:view==="Workshop"?<Workshop key={id} device={id} initialQueue={plateQueue} initialSpool={location.hash.match(/^#spool\/[^/]+\/(\d+)$/)?.[1]}/>:view==="Media"?<Media key={id} device={id} supported={selected?.source==="anycubic-lan" && !!selected.lan_ready}/>:view==="Assistant"||view==="Journal"?<Journal key={view} device={id} ask={view==="Assistant"}/>:view==="Connections"?(session.hosted?<section className="panel"><h2>Home collector</h2><p>Your Windows PC sends readings from these printers. Open the collector on your home PC to add a printer.</p>{list.map(d=><button key={d.id} onClick={()=>select(d)}>{d.name}</button>)}</section>:<Connections devices={list} onSelect={select}/>):!ready||!active?<p aria-live="polite">Loading readings…</p>:<>
      <div className="statusLine"><span className={"light "+(state==="receiving" || (echo?.value===true && echo.quality==="observed")?"on":"")}/><b>{echo?.quality==="observed"?(echo.value?"Printer reachable":"No echo reply"):state==="receiving"?"Receiving reports":state}</b><span>·</span><span>{selected?.source==="demo"?"Simulation":state==="receiving"?"Stock LAN / MQTT":state}</span>
      <span className="trailing">{active.reports[0]?.kind==="network.echo"?"Last network check":"Last report"} {age(active.reports[0]?.ts||null)}</span></div>
      {view==="Overview" && <><div className="metrics">{[["nozzle","Nozzle","°C"],["bed","Heated bed","°C"],["job.progress","Print progress","%"],...(m["network.echo_reply"]?[["network.rtt","Network latency","ms"]]:[["job.current_layer","Current layer",""]])].map(([k,label,unit])=>
        <section key={k}><h3>{label}</h3><strong>{m[k]?.quality==="upper bound"?"<":""}{display(m[k])}<small>{m[k]?.value!=null && unit}</small></strong><p>{m[k]?.quality||"unknown"} · {age(m[k]?.ts||null)}</p></section>)}</div>
        <div className="grid"><section className="panel wide"><div className="panelHead"><h2>{plotNetwork?"Network latency":"Thermal history"}</h2><div className="tabs" aria-label="Chart interval">{[15,60,360].map(n=><button key={n} aria-pressed={minutes===n} onClick={()=>setMinutes(n)}>{n===15?"15 min":n===60?"1 h":"6 h"}</button>)}</div></div>
        <div className="legend">{plotNetwork?<><span className="key nozzle"/> ICMP echo · ms</>:<><span className="key nozzle"/>Nozzle <span className="key bed"/>Bed <span className="key target"/>Target · °C</>}
        {m["network.echo_reply"] && <button className="textBtn trailing" onClick={()=>setChartType(plotNetwork?"thermal":"network")}>{plotNetwork?"Show temperatures":"Show network"}</button>}</div>
        <Trace rows={plotted} minutes={minutes} poll={active.printer.poll} network={plotNetwork}/></section>
        <section className="panel"><h2>Printer &amp; job</h2><dl className="facts">{[["Firmware","firmware"],["Printer state","state"],["Print file","job.filename"],["Job state","job.status"],["Time remaining","job.remain_time"],["Reported layers","job.total_layers"]].map(([l,k])=><div key={k}><dt>{l}</dt><dd>{display(m[k])}{k==="job.remain_time"&&m[k]?.value!=null?" min":""}</dd></div>)}</dl></section>
        {appFirmware && <section className="panel wide"><div className="panelHead"><h2>Anycubic app snapshot</h2><span className="crumb">Recorded {new Date((appFirmware.ts||0)*1000).toLocaleString("en-GB")}</span></div>
          <dl className="facts">{[["Firmware","app.firmware"],["Print count","app.print_count"],["Total time","app.print_time"],["Filament usage","app.filament_usage"]].map(([label,key])=><div key={key}><dt>{label}</dt><dd>{display(m[key])} {key==="app.firmware"?"":m[key]?.unit}</dd></div>)}</dl></section>}
        <section className="panel"><h2>Recent activity</h2>{active.events.length?<ul className="activity">{active.events.slice(0,5).map(e=><li key={e.id}><time>{time(e.ts)}</time><div><b>{e.detail}</b><small>{pretty(e.kind)}</small></div></li>)}</ul>:<p>Waiting for a connection or job transition.</p>}</section>
        <section className="panel wide"><div className="panelHead"><h2>ACE filament system</h2><button className="textBtn" onClick={()=>{setFilter("ace.");setView("Telemetry");}}>View readings</button></div>
          {aces.length?<MetricTable rows={aces.slice(0,5)}/>:<p>The printer has not reported any ACE measurements.</p>}</section></div></>}
      {view==="Telemetry" && <section className="panel"><div className="panelHead"><h2>Latest readings</h2><input aria-label="Filter metrics" value={filter} onChange={e=>setFilter(e.target.value)} placeholder="Filter metrics"/></div>
        <MetricTable rows={Object.values(m).filter(r=>r.metric.toLowerCase().includes(filter.toLowerCase()))}/>
        <div className="exports"><span>Most recent {minutes} min · up to 20,000 samples</span><a href={exportUrl+"csv"}>Export CSV</a><a href={exportUrl+"json"}>Export JSON</a></div></section>}
      {view==="Evidence" && <div className="grid"><section className="panel wide"><h2>Sanitised printer reports</h2><p>Latest 35 receipts · local time</p>
        {active.reports.map(r=><details key={r.id}><summary><time>{time(r.ts)}</time><b>{r.kind}</b><span>#{r.id}</span></summary><pre>{JSON.stringify(r.raw,null,2)}</pre></details>)}
        {!active.reports.length&&<p>Waiting for the first printer report.</p>}</section><section className="panel"><h2>Connection and job events</h2><ul className="activity">{active.events.map(e=><li key={e.id}><time>{time(e.ts)}</time><div><b>{e.detail}</b><small>{pretty(e.kind)}</small></div></li>)}</ul></section></div>}
    </>}</main><footer>PrintPulse AI <span>Printer workspace</span></footer></div>;
}
