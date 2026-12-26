import { createRequire } from "module"; import fs from "fs"; const { chromium } = createRequire("/")("playwright");
// node render.mjs out-dir "A=1.2,3;B=4" (chosen times)  |  node render.mjs out-dir A:12.3 K0:1.3 ... (every frame)
const FPS=30,dir=process.argv[2],args=process.argv.slice(3),N=4,t0=Date.now();const jobs=[];
if(args[0].includes("="))for(const p of args[0].split(";")){const[o,l]=p.split("=");for(const t of l.split(","))jobs.push([o,Math.round(+t*FPS)])}
else for(const a of args){const[o,d]=a.split(":");for(let i=0;i<Math.ceil(+d*FPS);i++)jobs.push([o,i])}
for(const o of new Set(jobs.map(j=>j[0]))){fs.rmSync(`${dir}/${o}`,{recursive:true,force:true});fs.mkdirSync(`${dir}/${o}`,{recursive:true})}
const url=o=>"file://"+process.cwd()+"/page.html?"+(o[0]==="M"?`o=M&i=${o[1]}`:`o=${o}`);
const size=Math.max(1,Math.ceil(jobs.length/(N*6)));const chunks=[];for(let i=0;i<jobs.length;){let j=i;while(j<jobs.length&&j-i<size&&jobs[j][0]===jobs[i][0])j++;chunks.push(jobs.slice(i,j));i=j}
await Promise.all(Array.from({length:N},async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1080,height:1920}});p.on("pageerror",e=>console.log("ERR",e.message));p.on("requestfailed",r=>console.log("MISS",r.url()));let cur="";
 for(let c;c=chunks.shift();){const o=c[0][0];if(o!==cur){await p.goto(url(o));await p.evaluate(()=>window.ready);cur=o}
  for(const[,i]of c){await p.evaluate(t=>draw(t),i/FPS);await p.screenshot({path:`${dir}/${o}/${String(i).padStart(4,"0")}.jpg`,type:"jpeg",quality:92})}}await b.close()}));
console.log(jobs.length,"frames",(Date.now()-t0)/1000+"s");
