"use client";
import {useCallback,useEffect,useRef,useState} from "react";
import {api} from "./types";
import CheckHistory from "./CheckHistory";
import {bufferCamera} from "./cameraPlayback";

type Transfer = {id:string;name:string;size:number;received:number;state:string};
type MediaState = {online:boolean;files:Transfer[]};
const statuses:Record<string,string> = {uploading:"Uploading to workspace",queued:"Queued for collector",sending:"Sending to printer",delivered:"Saved on printer",rejected:"File rejected",unconfirmed:"Delivery unconfirmed · check printer files",expired:"Expired"};
const limit=128*1024*1024;
const chunkSize=512*1024;

function Camera({device,online}:{device:string;online:boolean}){
  const video=useRef<HTMLVideoElement>(null);
  const details=useRef<HTMLDetailsElement>(null);
  const [quality,setQuality]=useState("");
  const [watch,setWatch]=useState(false),[message,setMessage]=useState("");
  useEffect(()=>{
    if(!watch || !video.current)return;
    let alive=true;
    let player:ReturnType<typeof import("flv.js").default.createPlayer>|undefined;
    const hidden=()=>{if(document.hidden)setWatch(false);};
    const fail=()=>{if(alive){setMessage("Video stopped. Check the collector and try again.");setWatch(false);}};
    const stopBuffer=bufferCamera(video.current,(ahead,warming)=>{
      const v=video.current;
      if(!alive||!v)return;
      setMessage(warming?"Buffering live video…":v.videoWidth+" × "+v.videoHeight+" · "+Math.round(ahead)+" s buffered");
      if(details.current?.open && v.getVideoPlaybackQuality){
        const q=v.getVideoPlaybackQuality();
        setQuality((q.totalVideoFrames-q.droppedVideoFrames)+" frames shown · "+q.droppedVideoFrames+" dropped · "+v.playbackRate.toFixed(2)+"× playback");
      }
    },fail);
    document.addEventListener("visibilitychange",hidden);
    void (async()=>{
      try{
        const flv=(await import("flv.js")).default;
        if(!alive || !video.current)return;
        if(!flv.isSupported()){setMessage("This browser needs H.264 Media Source playback. Update Android System WebView or use Chrome.");setWatch(false);return;}
        const scheme=location.protocol==="https:"?"wss:":"ws:";
        player=flv.createPlayer({type:"flv",isLive:true,hasAudio:false,url:scheme+"//"+location.host+"/ws/camera/"+device},{isLive:true,enableStashBuffer:true,stashInitialSize:64*1024,enableWorker:false,lazyLoad:false,autoCleanupSourceBuffer:true});
        player.on(flv.Events.ERROR,fail);
        player.on(flv.Events.LOADING_COMPLETE,fail);
        player.attachMediaElement(video.current);
        player.load();
      }catch{fail();}
    })();
    return ()=>{alive=false;stopBuffer();document.removeEventListener("visibilitychange",hidden);player?.destroy();};
  },[watch,device]);
  return <section className="panel"><div className="panelHead"><h2>Live camera</h2>
    <button className={watch?"":"primary"} disabled={!watch&&!online} onClick={()=>{setMessage("");setQuality("");setWatch(!watch);}}>{watch?"Stop viewing":"Watch live"}</button></div>
    {watch?<video ref={video} className="printerVideo" preload="auto" muted playsInline controls/>:<p>{online?"Open the feed from your printer.":"Waiting for the home collector."}</p>}
    {message&&<p aria-live={watch?"off":"polite"}>{message}</p>}
    {watch&&<details ref={details}><summary>Playback details</summary><small>{quality||"Waiting for frames…"}</small></details>}</section>;
}

export default function Media({device,supported}:{device:string;supported:boolean}){
  const [status,setStatus]=useState<MediaState|null>(null),[notice,setNotice]=useState(""),[file,setFile]=useState<File|null>(null);
  const [percent,setPercent]=useState<number|null>(null);
  const input=useRef<HTMLInputElement>(null),stop=useRef<AbortController|null>(null);
  const refresh=useCallback(async(signal?:AbortSignal)=>{const state=await api<MediaState>("/api/media/"+device,undefined,signal);if(!signal?.aborted)setStatus(state);},[device]);
  useEffect(()=>{
    if(!supported)return;
    const ac=new AbortController();
    const check=()=>{void refresh(ac.signal).catch(()=>{if(!ac.signal.aborted)setStatus(null);});};
    check();const t=setInterval(check,3000);
    return ()=>{ac.abort();clearInterval(t);stop.current?.abort();};
  },[refresh,supported]);
  async function send(){
    if(!file || percent!==null)return;
    const ac=new AbortController();stop.current=ac;setNotice("");setPercent(0);
    try{
      const ticket=await api<{id:string;name:string}>("/api/media/"+device+"/files",{name:file.name,size:file.size},ac.signal);
      for(let offset=0;offset<file.size;offset+=chunkSize){
        const body=file.slice(offset,offset+chunkSize);
        const r=await fetch("/api/media/uploads/"+ticket.id+"?offset="+offset,{method:"PUT",headers:{"Content-Type":"application/octet-stream"},body,signal:ac.signal});
        if(!r.ok)throw new Error("Upload interrupted. Check the transfer list before sending again.");
        const result=await r.json();
        if(result.state==="rejected")throw new Error("File rejected. Export a sliced plate containing G-code.");
        setPercent(Math.round(100*result.received/file.size));
      }
      setNotice("Uploaded. Follow the delivery status below.");setFile(null);if(input.current)input.current.value="";
      await refresh(ac.signal);
    }catch(e){if(!ac.signal.aborted)setNotice((e as Error).message);}
    finally{if(!ac.signal.aborted)setPercent(null);}
  }
  if(!supported)return <section className="panel"><p>Select a connected Kobra S1 in LAN mode.</p></section>;
  return <div className="mediaGrid"><Camera device={device} online={!!status?.online}/>
    <section className="panel"><h2>Send a sliced file</h2><p>Choose a .gcode or sliced .3mf up to 128 MiB. The collector saves a uniquely named copy on the printer. Start the print from its screen.</p>
      <div className="verticalForm"><label>Sliced plate<input ref={input} type="file" accept=".gcode,.3mf" disabled={percent!==null} onChange={e=>{setFile(e.target.files?.[0]||null);setNotice("");}}/></label>
      {file&&file.size>limit&&<p role="alert">This file exceeds 128 MiB.</p>}
      <button className="primary" disabled={!file||!file.size||file.size>limit||percent!==null||!status} onClick={send}>{percent!==null?"Uploading "+percent+"%":"Send to printer"}</button></div>
      {notice&&<p role="status">{notice}</p>}</section>
    <section className="panel"><h2>File transfers</h2>{status?.files.length?<ul className="transferList">{status.files.map(f=><li key={f.id}><b>{f.name}</b><span>{statuses[f.state]||f.state}</span></li>)}</ul>:<p>{status?"No files sent yet.":"Connecting to the workspace…"}</p>}</section>
    <CheckHistory device={device}/></div>;
}
