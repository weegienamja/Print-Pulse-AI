"use client";
import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type {Metric} from "./types";
echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer]);
const SERIES = [["nozzle","Nozzle","#00788d"],["nozzle_target","Nozzle target","#00788d"],["bed","Bed","#6e7884"],["bed_target","Bed target","#6e7884"]];
export default function Trace({rows, minutes, poll, network=false}: {rows: Metric[]; minutes: number; poll: number; network?: boolean}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.EChartsType | null>(null);
  useEffect(()=>{
    if (!el.current) return;
    const c = echarts.init(el.current); chart.current = c;
    const ro = new ResizeObserver(()=>c.resize()); ro.observe(el.current);
    return ()=>{ro.disconnect(); c.dispose();chart.current=null;};
  },[]);
  useEffect(()=>{
    const end=Date.now();
    const series = (network ? [["network.rtt","Echo response (ms)","#00788d"]] : SERIES).map(([key,name,color])=>{
      const points: [number,number|null][] = [];
      for(const r of rows){
        if(r.metric!==key || !r.ts || typeof r.value!=="number") continue;
        const ts=r.ts*1000;
        if(points.length && ts-points[points.length-1][0]>Math.max(30,3*poll)*1000) points.push([ts-1,null]);
        points.push([ts,r.value]);
      }
      return {name,type:"line",showSymbol:points.length===1,symbolSize:4,connectNulls:false,data:points,
        itemStyle:{color},lineStyle:{color,width:key.endsWith("target")?1:2,type:key.endsWith("target")?"dashed":"solid"}};
    });
    chart.current?.setOption({animation:false, textStyle:{fontFamily:"Public Sans",color:"#b2b2b6"},
      tooltip:{trigger:"axis",renderMode:"richText",backgroundColor:"#262629",textStyle:{color:"#fff"}},
      grid:{left:43,right:15,top:14,bottom:30},xAxis:{type:"time",min:end-minutes*60000,max:end,
        splitNumber:5,axisLine:{lineStyle:{color:"#c6d5dd"}},axisLabel:{color:"#526978",hideOverlap:true,formatter:"{HH}:{mm}"}},
      yAxis:{type:"value",min:0,splitNumber:4,...(!rows.length?{max:240}:{}),axisLabel:{color:"#526978"},
        splitLine:{lineStyle:{color:"#e0e9ed"}}},series},true);
  },[rows,minutes,poll,network]);
  return <div className="trace"><div className="canvas" ref={el} role="img" aria-label={network?"Printer network latency in milliseconds":"Nozzle and bed temperature history in degrees Celsius"}/>
    {!rows.length && <p className="chartEmpty">No readings in this interval</p>}</div>;
}
