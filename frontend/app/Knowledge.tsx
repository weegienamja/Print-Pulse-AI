"use client";
import {useEffect,useState} from "react";
import {api} from "./types";
type Source={title:string;url:string};
type Knowledge={guides:number;vectors:number;notes:number;semantic:boolean;prompt:string;sources:Source[]};
type Evidence={id:string;title:string;data:Record<string,unknown>;url?:string};

export function KnowledgePage(){
  const [data,setData]=useState<Knowledge|null>(null),[error,setError]=useState(""),[installing,setInstalling]=useState(false);
  useEffect(()=>{api<Knowledge>("/api/knowledge").then(setData).catch(e=>setError(e.message));},[]);
  if(!data)return <p role="status">{error||"Reading the knowledge index…"}</p>;
  return <div className="connectionGrid"><section className="panel"><h2>Diagnostic knowledge</h2>
    <p>Questions are matched against local reference summaries, journal notes and the selected printer’s records before DeepSeek receives the evidence.</p>
    <dl className="facts"><div><dt>Reference summaries</dt><dd>{data.guides}</dd></div><div><dt>Local semantic index</dt><dd>{data.semantic?data.vectors+" embeddings":"Keyword search available"}</dd></div>
    <div><dt>Searchable field notes</dt><dd>{data.notes}</dd></div></dl>
    {!data.semantic&&<button disabled={installing} onClick={async()=>{setInstalling(true);setError("");try{setData(await api<Knowledge>("/api/knowledge/install",{}));}catch(e){setError((e as Error).message);}finally{setInstalling(false);}}}>{installing?"Installing local model…":"Install local search model (23 MB)"}</button>}
    {error&&<p role="alert">{error}</p>}<h3>Reference library</h3><ul>{data.sources.map(s=><li key={s.url}><a href={s.url} rel="noreferrer">{s.title}</a></li>)}</ul></section>
    <section className="panel"><h2>Assistant instructions</h2><p>This is the system prompt the hub sends with each manual diagnostic question.</p>
    <details><summary>Read the diagnostic prompt</summary><div className="systemPrompt">{data.prompt}</div></details></section></div>;
}

export function AnswerEvidence({entry}:{entry:number}){
  const [items,setItems]=useState<Evidence[]|null>(null),[error,setError]=useState("");
  return <details onToggle={e=>{if(e.currentTarget.open&&!items){api<Evidence[]>("/api/workspace/evidence/"+entry).then(r=>{setItems(r);setError("");}).catch(ex=>setError(ex.message));}}}>
    <summary>Evidence supplied for this answer</summary>{error&&<p role="status">{error}</p>}
    {items?<ul className="evidenceList">{items.map(r=><li key={r.id}><b>[{r.id}] {r.title}</b>
      <dl className="facts">{Object.entries(r.data).map(([key,val])=><div key={key}><dt>{key.replaceAll("_"," ")}</dt><dd>{typeof val==="object"?<pre>{JSON.stringify(val,null,2)}</pre>:String(val)}</dd></div>)}</dl>
      {r.url&&<a href={r.url} rel="noreferrer">Open source guide</a>}</li>)}</ul>:!error&&<p>Loading evidence…</p>}</details>;
}
