"use client";
import { useCallback, useEffect, useState } from "react";
import type { ReactNode, FormEvent } from "react";
import {api} from "./types";
import CloudStorage from "./CloudStorage";
import {AnswerEvidence,KnowledgePage} from "./Knowledge";

export type Session={hosted:boolean;workspace_url:string|null;workspace_ready:boolean;ready:boolean;signed_in:boolean;username:string|null;can_create:boolean;mobile_host:string|null};
type AI={configured:boolean;models:string[];model:string;enabled:boolean;daily:number;monthly:number;today:number;this_month:number;requests:number};
type RecordItem={id:number;created:number;role:string;body:string;has_evidence?:boolean};
type Shared={entries:RecordItem[];ai:AI};

export function Brand(){
  return <div className="brand"><i className="layerMark" aria-hidden="true"><i/><i/><i/></i><b>PrintPulse<span> AI</span></b></div>;
}
export function SessionGate({children}:{children:(session:Session,exit:()=>void)=>ReactNode}){
  const [s,setS]=useState<Session|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [name,setName]=useState(""),[password,setPassword]=useState("");
  const load=useCallback(async()=>{try{const next=await api<Session>("/api/account/status");if(next.workspace_ready && next.workspace_url && location.hash!=="#collector"){location.replace(next.workspace_url+location.hash);return;}setS(next);setError("");}catch{setError("The workspace is unavailable. Check your connection and try again.");}},[]);
  useEffect(()=>{void load();const t=setInterval(load,15000);window.addEventListener("pp:signin",load);
    return ()=>{clearInterval(t);window.removeEventListener("pp:signin",load);};},[load]);
  async function submit(e:FormEvent){e.preventDefault();setBusy(true);setError("");
    try{await api("/api/account/"+(s?.can_create?"create":"login"),{username:name,password});setPassword("");await load();}
    catch(err){setError((err as Error).message);}finally{setBusy(false);}}
  async function exit(){try{await api("/api/account/logout",{});setPassword("");setS(null);await load();}
    catch(err){setError((err as Error).message);}}
  if(s?.signed_in && s.workspace_url && !s.workspace_ready && location.hash!=="#collector")return <main className="entryMain"><section className="panel"><h2>Connecting your account</h2><p>The collector will open your online workspace once your account is ready.</p></section></main>;
  if(s?.signed_in)return <>{children(s,exit)}</>;
  return <div className="entryPage"><header className="shell"><Brand/><span className="hubLabel">Personal printer workspace</span></header>
    <main className="entryMain"><div className="entryInfo"><p className="eyeline">PrintPulse workspace</p><h1>Printer workbench</h1>
      <p>Printer readings, field notes and diagnostic conversations in one place.</p>
      <div className="hubDiagram"><div><i className="machineSymbol" aria-hidden="true">▤</i><strong>Windows collector</strong><span>Reads your printer</span></div><div className="hubWire"/><div><i className="phoneSymbol" aria-hidden="true">▯</i><strong>Android</strong><span>{s?.hosted?"Signs in from anywhere":"Opens your workspace"}</span></div></div>
    </div><section className="entryForm"><h2>{!s?"Connecting to your hub":s.can_create?"Create your account":s.ready?"Sign in":"Finish setup on your PC"}</h2>
      {s && (s.ready||s.can_create)?<form onSubmit={submit}><p>{s.can_create?"Choose the login you’ll use on both your PC and phone.":"Use your PrintPulse workspace account."}</p>
        <label>Username<input autoComplete="username" autoCapitalize="none" spellCheck={false} required maxLength={64} value={name} onChange={e=>setName(e.target.value)}/></label>
        <label>Passphrase<input required minLength={s.can_create?12:1} maxLength={256} type="password" autoComplete={s.can_create?"new-password":"current-password"} value={password} onChange={e=>setPassword(e.target.value)}/></label>
        {s.can_create&&<small>Use at least 12 characters.</small>}<button className="primary" disabled={busy}>{busy?"Connecting…":s.can_create?"Create workspace account":"Sign in"}</button></form>:
        <p>{s?"Open PrintPulse on your PC and create the workspace account. This screen will update automatically.":"Checking the workspace…"}</p>}
      {error&&<p className="notice" role="alert">{error}</p>}</section></main></div>;
}

function useShared(){
  const [value,setValue]=useState<Shared|null>(null),[error,setError]=useState("");
  const refresh=useCallback(async()=>{try{setValue(await api<Shared>("/api/workspace"));setError("");}
    catch(e){setError((e as Error).message);}},[]);
  useEffect(()=>{void refresh();const t=setInterval(refresh,3500);return ()=>clearInterval(t);},[refresh]);
  return {value,error,refresh};
}

export function Journal({device,ask=false}:{device:string;ask?:boolean}){
  const {value,error,refresh}=useShared();
  const [mode,setMode]=useState<"note"|"ask">(ask?"ask":"note"),[body,setBody]=useState(""),[busy,setBusy]=useState(false),[note,setNote]=useState("");
  const [previous,setPrevious]=useState<RecordItem[]>([]),[atStart,setAtStart]=useState(false);
  const all=Array.from(new Map([...previous,...(value?.entries||[])].map(r=>[r.id,r])).values()).sort((a,b)=>b.id-a.id);
  async function older(){setBusy(true);try{const page=await api<RecordItem[]>("/api/workspace/journal?before="+all[all.length-1].id);
    setPrevious(old=>[...page,...old,...(value?.entries||[])]);setAtStart(page.length<200);}catch(e){setNote((e as Error).message);}finally{setBusy(false);}}
  async function submit(e:FormEvent){e.preventDefault();setBusy(true);setNote("");
    try{await api(mode==="note"?"/api/workspace/notes":"/api/assistant",{text:body,device:device||null});setBody("");await refresh();}
    catch(err){setNote((err as Error).message);}finally{setBusy(false);}}
  return <div className={"journalGrid"+(ask?" askFirst":"")}><section className="panel"><div className="panelHead"><h2>Workspace journal</h2></div>
    {all.length?<><ol className="journalList">{all.map(r=><li key={r.id}><div><strong>{r.role==="note"?"Field note":r.role==="question"?"Your question":"DeepSeek"}</strong><time>{new Date(r.created*1000).toLocaleString("en-GB")}</time></div><p>{r.body}</p>{!!r.has_evidence&&<AnswerEvidence entry={r.id}/>}</li>)}</ol>
    {!atStart && value?.entries.length===200 && <button disabled={busy} onClick={older}>Load earlier entries</button>}</>:
    <p>{value?"Your first observation or diagnostic conversation will appear here on both devices.":"Loading entries…"}</p>}</section>
    <section className="panel"><h2>{mode==="ask"?"Ask DeepSeek":"Add an entry"}</h2><div className="tabs choice"><button aria-pressed={mode==="note"} onClick={()=>setMode("note")}>Field note</button><button aria-pressed={mode==="ask"} onClick={()=>setMode("ask")}>Ask DeepSeek</button></div>
    <form className="verticalForm" onSubmit={submit}><label>{mode==="note"?"Observation":"Diagnostic question"}<textarea required rows={6} maxLength={3200} value={body} onChange={e=>setBody(e.target.value)}/></label>
    {mode==="ask"&&<p>{value?.ai.enabled?"Sends your question, recent conversation and a selection of relevant guides, notes, printer evidence and storage readings to DeepSeek.":"Enable text diagnostics in Account to ask a question."}</p>}
    <button className="primary" disabled={busy||!body.trim()||(mode==="ask"&&!value?.ai.enabled)}>{busy?"Working…":mode==="note"?"Save note":"Send question"}</button></form>
    {(note||error)&&<p role="status" className="notice">{note||error}</p>}</section></div>;
}

type AccountProps={session:Session;exit:()=>void};
function selectedTab(){
  return location.hash==="#storage"?"storage":location.hash==="#knowledge"?"knowledge":"account";
}
export function Account(props:AccountProps){
  const [tab,setTab]=useState(selectedTab);
  useEffect(()=>{const update=()=>setTab(selectedTab());window.addEventListener("hashchange",update);return ()=>window.removeEventListener("hashchange",update);},[]);
  return <><div className="settingsTabs" aria-label="Settings pages">{[["account","Account & AI"],["storage","Cloud storage"],["knowledge","AI knowledge"]].map(([key,label])=>
    <a key={key} href={"#"+key} aria-current={tab===key?"page":undefined}>{label}</a>)}</div>
    {tab==="storage"?<CloudStorage/>:tab==="knowledge"?<KnowledgePage/>:<AccountPreferences {...props}/>}</>;
}
function AccountPreferences({session,exit}:AccountProps){
  const {value,error,refresh}=useShared();
  const [key,setKey]=useState(""),[busy,setBusy]=useState(""),[notice,setNotice]=useState("");
  const [edit,setEdit]=useState<{model:string;enabled:boolean;daily:number;monthly:number}|null>(null);
  const a=value?.ai, form=edit||a;
  async function action(label:string,path:string,body:object,success:string){setBusy(label);setNotice("");
    try{await api(path,body);setKey("");setEdit(null);await refresh();setNotice(success);}
    catch(e){setNotice((e as Error).message);}finally{setBusy("");}}
  function change(changes:Partial<NonNullable<typeof edit>>){if(form)setEdit({model:form.model,enabled:form.enabled,daily:form.daily,monthly:form.monthly,...changes});}
  return <div className="connectionGrid"><section className="panel"><h2>DeepSeek configuration</h2>
    <p>{a?.configured?"Your workspace has a validated key. Both devices can use it.":"Enter your API key once. Your workspace encrypts the saved credential for both devices."}</p>
    <form className="verticalForm" onSubmit={e=>{e.preventDefault();void action("key","/api/ai/key",{key},"DeepSeek key validated and saved.");}}>
    <label>{a?.configured?"Replacement API key":"API key"}<input type="password" autoComplete="off" spellCheck={false} value={key} minLength={8} maxLength={500} onChange={e=>setKey(e.target.value)} placeholder={a?.configured?"•••••••• (saved)":"Enter DeepSeek API key"}/></label>
    <div className="formRow"><button className="primary" disabled={!!busy||key.trim().length<8}>{busy==="key"?"Validating…":"Validate and save"}</button>
    {a?.configured&&<button type="button" disabled={!!busy} onClick={()=>action("test","/api/ai/test",{},"Connection verified.")}>Test connection</button>}</div></form>
    {form&&a&&<form className="verticalForm separated" onSubmit={e=>{e.preventDefault();void action("settings","/api/ai/settings",{model:form.model,enabled:form.enabled,daily:form.daily,monthly:form.monthly},"Workspace settings saved.");}}>
    <label>Diagnostic model<select value={form.model} disabled={!a.models.length} onChange={e=>change({model:e.target.value})}>
    {!a.models.length&&<option value="">Validate a key to list models</option>}{a.models.map(m=><option key={m}>{m}</option>)}</select></label>
    <div className="budgetPair">{(["daily","monthly"] as const).map(k=><label key={k}>{k==="daily"?"Daily":"Monthly"} limit (USD)<input type="number" step=".01" min={0} max={k==="daily"?100:500} value={form[k]} onChange={e=>change({[k]:Number(e.target.value)})}/></label>)}</div>
    <label className="checkbox"><input type="checkbox" checked={form.enabled} disabled={!a.configured} onChange={e=>change({enabled:e.target.checked})}/>Allow manual text diagnostics</label>
    <button disabled={!!busy||!edit}>Save preferences</button></form>}
    {(notice||error)&&<p role="status" className="notice">{notice||error}</p>}
    </section><div className="stack"><section className="panel"><h2>Workspace account</h2><dl className="facts"><div><dt>Signed in as</dt><dd>{session.username}</dd></div><div><dt>Phone hub</dt><dd>{session.hosted?location.hostname:session.mobile_host?session.mobile_host+":8787":"PC only"}</dd></div></dl>
    <div className="formRow"><a className="download" href="/api/android/download">Download Android APK</a><button onClick={exit}>Sign out</button></div></section>
    {a&&<section className="panel"><h2>AI usage</h2><dl className="facts"><div><dt>Requests</dt><dd>{a.requests}</dd></div><div><dt>Estimated today</dt><dd>${a.today.toFixed(4)}</dd></div><div><dt>Estimated this month</dt><dd>${a.this_month.toFixed(4)}</dd></div></dl><p>USD estimates use peak rates and include pending reservations.</p></section>}
    {a?.configured&&<section className="panel"><h2>Remove saved key</h2><p>This disables paid diagnostics across the workspace.</p><button disabled={!!busy} onClick={()=>{if(confirm("Remove the saved DeepSeek key for both devices?"))void action("remove","/api/ai/remove",{},"Key removed.");}}>Remove key</button></section>}</div></div>;
}
