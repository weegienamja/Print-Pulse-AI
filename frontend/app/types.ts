export type Device = {id: string; name: string; host: string | null; source: string; connection: string; poll: number; retention: number; lan_ready:number};
export type Metric = {device: string; ts: number | null; value: string | number | boolean | null; unit: string; quality: string; source: string; metric: string};
export type Evidence = {id: number; ts: number; kind: string; detail?: string; raw?: object};
export type Overview = {printer: Device; metrics: Record<string,Metric>; reports: Evidence[]; events: Evidence[]};
export type Found = {host: string; name: string; mode: string; latency_ms: number};
export const time = (s: number | null) => s ? new Date(s*1000).toLocaleTimeString("en-GB") : "—";
export function age(s: number | null) {
  if (!s) return "Unreported";
  const secs = Math.max(0, Math.floor(Date.now()/1000-s));
  if (secs < 60) return secs+"s ago";
  if (secs < 3600) return Math.floor(secs/60)+"m ago";
  return new Date(s*1000).toLocaleString("en-GB");
}
export async function api<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {method: body ? "POST" : "GET", signal, cache: "no-store",
    ...(body ? {headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)} : {})});
  if (!response.ok) {
    if(response.status===401 && !path.startsWith("/api/account/"))window.dispatchEvent(new Event("pp:signin"));
    const data = await response.json().catch(()=>({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "Check the address and form values, then try again.");
  }
  return response.json();
}
