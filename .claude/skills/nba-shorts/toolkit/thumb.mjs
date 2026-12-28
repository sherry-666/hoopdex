import { createRequire } from "module"; const { chromium } = createRequire("/")("playwright");
const b=await chromium.launch(),p=await b.newPage({viewport:{width:1080,height:1920}});p.on("pageerror",e=>console.log("ERR",e.message));
await p.goto("file://"+process.cwd()+"/page.html?o=M");await p.evaluate(()=>window.ready);await p.evaluate(()=>draw(0));
await p.evaluate(async()=>{
 cap.style.display="none";for(const s of SC)s.style.display="none";for(const e of [...st.children])if(+e.style.zIndex>=30)e.style.display="none";
 const s=scene();s.style.display="";s.style.top="0";s.style.clipPath="none";
 el(s,"left:0;right:0;top:222px;font-size:140px","Curry's secret","m c");
 el(s,"left:120px;top:378px;width:840px;height:200px;background:#ffe94a;transform:rotate(-1.1deg);border-radius:20px 64px 24px 56px","");
 el(s,`left:0;right:0;top:402px;font-size:168px;color:${RED}`,"weapon?","m c");
 const T=634,H=694,W=H*16/9,sl=40,bd=13;
 const o=el(s,`left:0;top:${T}px;width:1080px;height:${H}px;background:#16181b;clip-path:polygon(0 0,100% ${sl}px,100% 100%,0 ${H-sl}px);z-index:5`);
 el(o,`left:0;top:0;width:1080px;height:${H}px;clip-path:polygon(0 ${bd}px,100% ${sl+bd}px,100% ${H-bd}px,0 ${H-sl-bd}px);background:url(art/duel.png) ${-(W-1080)*.6}px 24px/${W}px ${H}px no-repeat`);
 const tag=(x,w,r,c,k,h)=>el(s,`left:${x}px;top:${T+H-170}px;width:${w}px;font-size:66px;background:${c};color:${k};padding:14px 0;border:6px solid #16181b;border-radius:16px;transform:rotate(${r}deg);z-index:8`,h,"m c");tag(150,270,-2,GSW,"#ffc72c","Curry");tag(640,330,2,MIN,"#a6e22e","Gobert");
 const lz=170;el(s,`left:${530-lz/2}px;top:${T+H-lz/2-30}px;width:${lz}px;height:${lz}px;transform:rotate(8deg);z-index:14;filter:drop-shadow(0 6px 7px #0006)`,`<img src=logo.svg width=${lz} height=${lz} style="display:block">`);
 el(s,`left:0;right:0;top:1410px;font-size:128px;color:${ORG}`,"44 points","m c");
 el(s,"left:0;right:0;top:1552px;font-size:100px","last time","m c");
 await Promise.all([...document.images].map(i=>i.decode().catch(()=>0)));const q=new Image();q.src="art/duel.png";await q.decode();await new Promise(r=>setTimeout(r,250))});
await p.screenshot({path:process.argv[2]});await b.close();
