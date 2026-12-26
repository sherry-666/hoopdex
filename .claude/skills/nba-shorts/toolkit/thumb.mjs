// node thumb3.mjs out.png   the cover with the drawn duel: headline with the logo as its full stop, the picture, the 20 AIs, the two questions
import { createRequire } from "module"; const { chromium } = createRequire("/")("playwright");
const b=await chromium.launch(),p=await b.newPage({viewport:{width:1080,height:1920}});p.on("pageerror",e=>console.log("ERR",e.message));
await p.goto("file://"+process.cwd()+"/page.html?o=M");await p.evaluate(()=>window.ready);await p.evaluate(()=>draw(0));
await p.evaluate(async()=>{
 cap.style.display="none";for(const s of SC)s.style.display="none";for(const e of [...st.children])if(+e.style.zIndex>=30)e.style.display="none";
 const s=scene();s.style.display="";s.style.clipPath="none";
 el(s,"left:0;right:0;top:70px;font-size:142px","40 AI picks.","m c");
 el(s,`left:0;right:0;top:252px;font-size:160px;color:${SIX}`,"39 wrong.","m c");
 const T=490,H=800,W=H*16/9,sl=40,bd=13;
 const o=el(s,`left:0;top:${T}px;width:1080px;height:${H}px;background:#16181b;clip-path:polygon(0 0,100% ${sl}px,100% 100%,0 ${H-sl}px);z-index:5`);
 el(o,`left:0;top:0;width:1080px;height:${H}px;clip-path:polygon(0 ${bd}px,100% ${sl+bd}px,100% ${H-bd}px,0 ${H-sl-bd}px);background:url(art/xm_l.png) ${-(W-1080)*.52}px 0/${W}px ${H}px no-repeat`);
 const lz=170;el(s,`left:${540-lz/2}px;top:${T+H-lz/2-40}px;width:${lz}px;height:${lz}px;transform:rotate(8deg);z-index:14;filter:drop-shadow(0 6px 7px #0006)`,`<img src=logo.svg width=${lz} height=${lz} style="display:block">`);
 el(s,`left:0;right:0;top:1404px;font-size:142px;color:${RED}`,"Why did","m c");
 el(s,"left:34px;top:1640px;width:1012px;height:164px;background:#ffe94a;transform:rotate(-1.1deg);border-radius:20px 64px 24px 56px","");
 el(s,"left:0;right:0;top:1644px;font-size:138px","the AIs flop?","m c");
 await Promise.all([...document.images].map(i=>i.decode().catch(()=>0)));const q=new Image();q.src="art/xm_l.png";await q.decode();await new Promise(r=>setTimeout(r,250))});
await p.screenshot({path:process.argv[2]});await b.close();
