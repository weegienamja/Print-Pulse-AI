"use client";
import {useState} from "react";
import {api, type Device, type Found} from "./types";

export default function Connections({devices,onSelect}: {devices: Device[];onSelect:(d:Device)=>void}) {
  const [host,setHost]=useState(""), [poll,setPoll]=useState(10), [days,setDays]=useState(30);
  const [tested,setTested]=useState<Found|null>(null), [found,setFound]=useState<Found[]>([]);
  const [busy,setBusy]=useState(""), [note,setNote]=useState("");
  const run=async(label:string, fn:()=>Promise<void>)=>{
    setBusy(label);setNote("");
    try{await fn();}catch(e){setNote((e as Error).message);}finally{setBusy("");}
  };
  function changeHost(value:string){setHost(value);setTested(null);setNote("");}
  return <div className="connectionGrid"><section className="panel formPanel"><h2>Connect a printer</h2>
    <p>Use the IPv4 address shown under Network on the printer.</p>
    <form onSubmit={e=>{e.preventDefault();void run("test",async()=>{setTested(null);setTested(await api<Found>("/api/probe",{host:host.trim()}));});}}>
      <label htmlFor="host">Printer IP address</label><div className="formRow"><input id="host" value={host} onChange={e=>changeHost(e.target.value)} placeholder="192.168.0.100" required maxLength={15} inputMode="decimal" disabled={!!busy}/>
      <button className="primary" disabled={!!busy}>{busy==="test"?"Testing…":"Test connection"}</button></div>
    </form>
    {tested && <div className="tested"><strong>{tested.name}</strong><p>{tested.host} · {tested.mode.toUpperCase()} mode · {tested.latency_ms} ms HTTP response</p>
      <div className="formRow options"><label>Poll interval (s)<input type="number" value={poll} min={5} max={300} onChange={e=>setPoll(Number(e.target.value))}/></label>
      <label>Retention (days)<input type="number" value={days} min={1} max={365} onChange={e=>setDays(Number(e.target.value))}/></label></div>
      <button className="primary" disabled={!!busy || poll<5 || poll>300 || days<1 || days>365} onClick={()=>run("register",async()=>{
        onSelect(await api<Device>("/api/printers",{host:tested.host,poll,retention:days}));})}>Register printer</button></div>}
    <div className="divider"/><h3>Local discovery</h3><p>Search this LAN for printers that respond to discovery.</p>
    <button disabled={!!busy} onClick={()=>run("discovery",async()=>{setFound([]);const matches=await api<Found[]>("/api/discover",{});
      setFound(matches);setNote(matches.length?"Select a printer to test its connection.":"No printer answered discovery. You can still test its IP address directly.");})}>{busy==="discovery"?"Searching…":"Discover printers"}</button>
    {found.map(d=><button className="found" key={d.host} onClick={()=>changeHost(d.host)}>{d.name} · {d.host}</button>)}
    {note && <p role="status" className="notice">{note}</p>}
    </section><div className="stack"><section className="panel"><h2>Connection mode</h2>
    <dl className="definitions"><dt>Stock LAN</dt><dd>Reads local MQTT reports for temperatures, the active job and available ACE sensors.</dd>
      <dt>Anycubic cloud</dt><dd>Enabling LAN Mode on the printer disconnects the mobile cloud app. Cloud collection is unavailable in this build.</dd></dl></section>
    <section className="panel"><h2>Registered printers</h2>{devices.length?devices.map(d=><div key={d.id}><button className="deviceRow" onClick={()=>onSelect(d)}><b>{d.name}</b><span>{d.source==="demo"?"Simulated data":d.host}</span></button>
      {d.source==="anycubic-lan"&&!d.lan_ready&&<><p>When LAN mode is on at the printer, connect to start collecting readings.</p>
      <button disabled={!!busy} onClick={()=>run("resume",async()=>onSelect(await api<Device>("/api/printers/"+d.id+"/connect",{})))}>{busy==="resume"?"Checking printer…":"Connect after enabling LAN mode"}</button></>}</div>):<p>No printers registered on this PC.</p>}</section>
    <section className="panel"><h2>Demonstration</h2><p>Explore thermal traces and ACE reports using an isolated simulated printer.</p>
      <button disabled={!!busy} onClick={()=>run("demo",async()=>onSelect(await api<Device>("/api/demo",{})))}>Open demonstration</button></section>
    </div></div>;
}
