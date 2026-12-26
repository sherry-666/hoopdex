const S1=scene(),S2=scene(),S3=scene(),S4=scene(),S5=scene(),S6=scene(),S7=scene(),SC=[S1,S2,S3,S4,S5,S6,S7],AT=[-9,M.s2,M.s3,M.s4,M.s5,M.s6,M.s7],R=[];
const tog=(e,v)=>{e.style.opacity=v?1:0},SIX="#0b57b7",ORG="#e8590c",LAK="#fdb927",PUR="#5b2a9d";
const chip=(p,f,z)=>{im("icons/"+f);return el(p,`left:0;top:0;width:${z}px;height:${z}px;margin:${-z/2}px 0 0 ${-z/2}px;border-width:${z>90?5:3}px;z-index:9`,`<img src=icons/${f}>`,"ic")};
const tick=(L,x,y,w=16,k=1)=>line(L,`M${x-26*k} ${y}L${x-6*k} ${y+22*k}L${x+30*k} ${y-28*k}`,GRN,w),cross=(L,x,y,r,w=14)=>{const a=line(L,`M${x-r} ${y-r}L${x+r} ${y+r}`,RED,w),b=line(L,`M${x+r} ${y-r}L${x-r} ${y+r}`,RED,w);return{set:u=>{a.set(seg(u,0,.5));b.set(seg(u,.45,1))}}};
const PIC="art/xm_l.png";im(PIC);
const head=(s,t)=>el(s,`left:62px;top:178px;font-size:${t.length>21?72:90}px;color:${RED}`,t,"m"),lab=(s,y,t,c=BLU)=>el(s,`left:62px;top:${y}px;font-size:58px;color:${c}`,t,"m");

// 1. the question
R[0]=(()=>{const s=S1,L=layer(s,14);el(s,"left:0;right:0;top:58px;font-size:96px","Why did the AI picks","m c");const h=el(s,`left:0;right:0;top:178px;font-size:100px;color:${RED}`,"flop on Christmas?","m c");
 const W=1000,H=W*.5625,pic=el(s,`left:40px;top:338px;width:${W}px;height:${H}px;border:8px solid #16181b;border-radius:10px;background:url(${PIC}) center/cover;box-shadow:0 12px 18px #0005;z-index:4`);
 const a=el(s,"left:80px;top:950px;font-size:64px","19 of 20 took the Lakers","m"),b=el(s,"left:80px;top:1052px;font-size:64px","20 of 20 took the Wolves","m"),x=cross(L,988,990,30,16),y=cross(L,988,1092,30,16),n=el(s,`left:0;right:0;top:1172px;font-size:108px;color:${RED}`,"1 right out of 40","m c");
 return t=>{pic.style.transform=`rotate(-1deg) scale(${1+.03*seg(t,0,M.s2)})`;h.style.transform=`scale(${1+.1*Math.sin(Math.PI*seg(t,M.flop,M.flop+.5))})`;write(a,seg(t,M.lal,M.lal+.8));write(b,seg(t,M.wol,M.wol+.8));x.set(seg(t,M.both,M.both+.25));y.set(seg(t,M.both+.2,M.both+.45));stamp(n,t-M.one,-2)}})();

// 2. pressure
R[1]=(()=>{const s=S2,L=layer(s,14),h=head(s,"The turnovers"),
 P=mag(s,{k:"reaves",t:"L",z:340,n:"Austin Reaves",fs:42}),a1=el(s,`left:460px;top:308px;font-size:58px;color:${BLU}`,"17 AIs named him","m"),I=DATA.rv.map(i=>chip(s,DATA.ai[i],56)),a2=el(s,`left:460px;top:552px;font-size:47px;color:${RED}`,"0 mentioned turnovers","m"),
 b1=lab(s,700,"What happened"),b2=el(s,"left:62px;top:786px;font-size:84px","Reaves: 6 turnovers","m"),X=[0,1,2,3,4,5].map(i=>cross(L,108+i*118,952,34,17)),
 c1=el(s,"left:62px;top:1024px;font-size:62px","Fast-break points","m"),bar=(y,nm,v,co)=>{const n=el(s,`left:62px;top:${y+8}px;font-size:54px`,nm,"m"),z=el(s,`left:280px;top:${y}px;height:84px;width:0;background:${co};border:5px solid #16181b;border-radius:0 12px 12px 0`),k=el(s,`left:0;top:${y-14}px;font-size:100px;color:${co===LAK?PUR:co}`,v,"m");return(t,t0)=>{write(n,seg(t,t0-.1,t0+.2));const w=out(seg(t,t0,t0+.4))*v*16;tog(z,t>t0);z.style.width=w+"px";k.style.left=280+w+26+"px";stamp(k,t-t0-.1,-2)}},A=bar(1118,"76ers",34,SIX),B=bar(1228,"Lakers",6,LAK);
 return t=>{write(h,seg(t,M.s2,M.s2+.8));slap(P,[238,490],t-M.sev+.2,1,-3);write(a1,seg(t,M.sev,M.sev+.7));I.forEach((e,j)=>slap(e,[490+(j%9)*63,428+Math.floor(j/9)*66],t-M.sev-.25-j*.03));write(a2,seg(t,M.none-.05,M.none+.8));
  write(b1,seg(t,M.six1-.8,M.six1-.35));write(b2,seg(t,M.six1-.5,M.six1+.15));X.forEach((e,i)=>e.set(seg(t,M.six1+i*.1,M.six1+.2+i*.1)));write(c1,seg(t,M.fb,M.fb+.6));A(t,M.p34);B(t,M.p34+.5)}})();

// 3. the switch: plain discs on a half court, a diagram and not tracking data
R[2]=(()=>{const s=S3,h=head(s,"The real story: defense"),c=court(s,15,366),dot=(co,z=64)=>el(s,`left:0;top:0;width:${z}px;height:${z}px;margin:${-z/2}px;border-radius:50%;background:${co};border:5px solid #16181b;box-shadow:0 5px 8px #0006;z-index:10`),L=layer(s,8),
 p=(x,y)=>[c.X(x),c.Y(y)],RV=mag(s,{k:"reaves",t:"L",z:138}),O=[[-21,3],[21,3],[-17,20],[8,6]],D=[[-17,4],[17,5],[-13,17],[6,3]],od=O.map(()=>dot(LAK)),dd=D.map(()=>dot(SIX)),d5=dot(SIX),
 op=el(s,`left:${c.X(-17)-64}px;top:${c.Y(20)+44}px;font-size:50px;color:${RED};z-index:12`,"Open!","m"),rg=ring(L,c.X(-17),c.Y(20),48,46,RED,8),ps=line(L,`M${V(p(-3.6,24.6))}L${V(p(-14,20.8))}`,K1,8,"16 15",24),
 e1=el(s,"left:62px;top:284px;font-size:62px;color:"+RED,"Early: two on Reaves","m"),e2=el(s,"left:62px;top:284px;font-size:62px;color:"+GRN,"Later: fewer double-teams","m"),
 leg=el(s,`left:62px;top:912px;font-size:34px`,`<span style="color:${SIX}">Blue: 76ers</span> &nbsp; <span style="color:${PUR}">Gold: Lakers</span>`,"m"),
 ps2=line(L,`M${V(p(-18.4,17))}L${V(p(-20.4,6.6))}`,K1,8,"16 15",24),gr=[0,1,2,3].map(i=>ring(L,c.X(O[i][0]),c.Y(O[i][1]),44,42,GRN,7)),
 T=(x,y,z,h,q)=>el(s,`left:${x}px;top:${y}px;font-size:${z}px`,h,"m"),h1=T(420,980,46,`<span style="color:${BLU}">Score</span>`),h2=T(760,980,46,`<span style="color:${BLU}">Q. Grimes</span>`),
 r1=T(62,1050,54,"1st quarter"),r2=T(62,1140,54,"After that"),a1=T(420,1046,58,`<span style="color:${PUR}">Lakers +13</span>`),a2=T(760,1046,58,"14 points"),b1=T(420,1136,58,`<span style="color:${SIX}">76ers +35</span>`),b2=T(760,1136,58,`<span style="color:${RED}">4 points</span>`),
 z=el(s,`left:0;right:0;top:1256px;font-size:52px;color:${RED}`,"AIs that mentioned a double-team: 0","m c");
 {const d=[...s.querySelectorAll(".s")].find(e=>e.textContent.startsWith("Diagram"));d.style.left="auto";d.style.right="166px";d.style.top="908px";d.innerHTML="Diagram, not tracking data"}
 return t=>{write(h,seg(t,M.s3,M.s3+.6));slap(RV,p(1,27),t-M.s3-.2);od.forEach((e,i)=>slap(e,p(...O[i]),t-M.s3-.25-i*.05));const u=io(seg(t,M.dbl-.25,M.dbl+.3)),v=io(seg(t,M.back,M.back+.6)),mv=(a,b,q)=>[mix(a[0],b[0],q),mix(a[1],b[1],q)];
  dd.forEach((e,i)=>{let q=D[i];if(i===2)q=mv(mv(q,[-4.6,25.2],u),q,v);slap(e,p(...q),t-M.s3-.4-i*.05)});slap(d5,p(...mv([4,21],[4.4,23],u)),t-M.s3-.6);
  const o=t>M.dbl+.3&&t<M.back+.2;op.style.opacity=o?1:0;rg.set(seg(t,M.dbl+.3,M.dbl+.7),o?1:0);ps.set(o?seg(t,M.gives,M.gives+.5):0,o?1:0);ps2.set(o?seg(t,M.whole,M.whole+.45):0,o?1:0);gr.forEach((e,i)=>e.set(seg(t,M.stay+i*.14,M.stay+.4+i*.14)));
  write(e1,t<M.back?seg(t,M.dbl-.1,M.dbl+.5):0);write(e2,seg(t,M.back,M.back+.6));write(leg,seg(t,M.s3+.5,M.s3+1));
  write(r1,seg(t,M.g14-.5,M.g14));write(h2,seg(t,M.g14-1.2,M.g14-.5));stamp(a2,t-M.g14,-1);write(h1,seg(t,M.g14+.5,M.g14+.8));stamp(a1,t-M.g14-.9,-1);write(r2,seg(t,M.g4-.8,M.g4-.2));stamp(b2,t-M.g4,-1);stamp(b1,t-M.t35,-1);write(z,seg(t,M.t35+.35,M.t35+.95))}})();

// 4. Gobert
R[3]=(()=>{const s=S4,L=layer(s,14),h=head(s,"Gobert's rough night"),P=mag(s,{k:"gob",t:"N",z:360,n:"Rudy Gobert",fs:46}),a1=el(s,`left:484px;top:316px;font-size:58px;color:${BLU}`,"14 AIs called him","m"),a2=el(s,`left:484px;top:386px;font-size:58px;color:${BLU}`,"a Wolves strength","m"),I=DATA.go.map(i=>chip(s,DATA.ai[i],66)),
 b=lab(s,706,"Gobert's turnovers"),n1=el(s,"left:62px;top:786px;font-size:60px","Average","m"),n2=el(s,"left:62px;top:872px;font-size:60px","Christmas","m"),x1=cross(L,452,826,30,16),X=[0,1,2,3,4,5].map(i=>cross(L,452+i*94,912,32,17)),SC=[0,1,2,3].map(i=>ring(L,452+i*94,912,44,42,ORG,7)),t1=el(s,`left:62px;top:968px;font-size:56px;color:${ORG}`,"At least 4 were steals","m"),t2=el(s,"left:62px;top:1038px;font-size:38px","SGA, K. Williams, Peavy, Hartenstein","m"),
 c1=el(s,"left:62px;top:1112px;font-size:54px","Wolves with him on court","m"),c=el(s,`left:0;right:0;top:1160px;font-size:160px;color:${RED}`,"-24","m c"),d=el(s,`left:0;right:0;top:1328px;font-size:46px;color:${GRN}`,"Without him: +17","m c");
 return t=>{write(h,seg(t,M.s4,M.s4+.9));slap(P,[250,500],t-M.s4-.35,1,-3);write(a1,seg(t,M.fou-.05,M.fou+.6));write(a2,seg(t,M.fou+.6,M.fou+1.2));I.forEach((e,j)=>slap(e,[520+(j%7)*78,520+Math.floor(j/7)*80],t-M.fou-.2-j*.04));write(b,seg(t,M.avg-.5,M.avg));write(n1,seg(t,M.avg-.1,M.avg+.3));x1.set(seg(t,M.avg+.1,M.avg+.35));write(n2,seg(t,M.six2-.6,M.six2-.2));X.forEach((e,i)=>e.set(seg(t,M.six2+i*.09,M.six2+.18+i*.09)));SC.forEach((e,i)=>e.set(seg(t,M.st4-.1+i*.12,M.st4+.2+i*.12)));write(t1,seg(t,M.st4-.4,M.st4+.3));write(t2,seg(t,M.st4+.2,M.st4+.9));write(c1,seg(t,M.m24-1.1,M.m24-.4));stamp(c,t-M.m24,-3);write(d,seg(t,M.m24+.35,M.m24+.8))}})();

// 5. the helpers
R[4]=(()=>{const s=S5,L=layer(s,8),h=head(s,"Big help for the Thunder"),A=mag(s,{k:"mcc",t:"O",z:430,n:"Jared McCain",fs:50}),C=x=>`left:${x-240}px;width:480px;`,
 p=el(s,C(284)+`top:792px;font-size:230px;color:${ORG}`,"31","m c"),pp=el(s,C(284)+"top:1016px;font-size:60px","points","m c"),
 B=mag(s,{k:"car",t:"O",z:430,n:"Alex Caruso",fs:50}),
 c0=el(s,C(800)+"top:774px;font-size:46px","LaMelo's assists","m c"),c3=el(s,C(800)+"top:830px;font-size:50px",`Average 6.5, <span style="color:${RED}">now 4</span>`,"m c"),c1=el(s,C(800)+`top:884px;font-size:150px;color:${ORG}`,"+15","m c"),c2=el(s,C(800)+"top:1020px;font-size:50px","with him on court","m c"),
 K=[284,800].map(x=>el(s,C(x)+"top:1122px;font-size:44px;color:"+BLU,"AIs that named him:","m c")),v=[["1",284],["0",800]].map(([q,x])=>el(s,C(x)+`top:1176px;font-size:150px;color:${RED}`,q,"m c"));
 return t=>{write(h,seg(t,M.s5,M.s5+.9));slap(A,[284,530],t-M.jm+.75,1,-3);write(K[0],seg(t,M.jm-.7,M.jm-.2));stamp(v[0],t-M.jm+.1,-2);stamp(p,t-M.p31,-2);write(pp,seg(t,M.p31+.2,M.p31+.6));slap(B,[796,530],t-M.nob-.05,1,3);write(K[1],seg(t,M.nob,M.nob+.5));stamp(v[1],t-M.nob-.5,2);write(c0,seg(t,M.lam,M.lam+.5));write(c3,Math.min(seg(t,M.lam+.8,M.lam+1.3)*.62,1)+seg(t,M.a4-.1,M.a4+.3)*.38);stamp(c1,t-M.p15,2);write(c2,seg(t,M.p15-1,M.p15-.2))}})();

// 6. the one that got it right
R[5]=(()=>{const s=S6,L=layer(s,14),h=el(s,"left:0;right:0;top:172px;font-size:88px","Who got it right?","m c"),g=chip(s,DATA.ai[DATA.best],180),n=el(s,`left:290px;top:322px;font-size:78px;color:${BLU}`,"Gemini 3.8 Flash","m"),n2=el(s,"left:290px;top:420px;font-size:46px","The only AI that took the 76ers","m"),
 a=lab(s,560,"It said:"),b=el(s,"left:62px;top:640px;font-size:57px","Maxey can hurt them at the rim","m"),k=tick(L,980,310,24,1.5),P=mag(s,{k:"mx",t:"P",z:440,n:"Tyrese Maxey",fs:52}),p=el(s,`left:560px;width:480px;top:800px;font-size:290px;color:${SIX}`,"29","m c"),q=el(s,"left:560px;width:480px;top:1086px;font-size:60px","points,","m c"),q2=el(s,"left:560px;width:480px;top:1158px;font-size:48px","most in the game","m c");
 return t=>{write(h,seg(t,M.s6,M.s6+.9));slap(g,[166,410],t-M.gem);write(n,seg(t,M.gem,M.gem+.8));write(n2,seg(t,M.gem+.7,M.gem+1.5));k.set(seg(t,M.gem+1.1,M.gem+1.5));write(a,seg(t,M.said,M.said+.3));write(b,seg(t,M.said+.3,M.said+1.8));slap(P,[290,1030],t-M.mx,1,-3);stamp(p,t-M.p29,2);write(q,seg(t,M.p29+.2,M.p29+.5));write(q2,seg(t,M.p29+.4,M.p29+.8))}})();

// 7. next game
R[6]=(()=>{const s=S7,L=layer(s,4),h=el(s,"left:0;right:0;top:190px;font-size:78px","Next: Sunday, 3:30 pm ET","m c"),A=el(s,`left:0;right:0;top:360px;font-size:190px;color:${SIX}`,"Thunder","m c"),vs=el(s,"left:0;right:0;top:560px;font-size:90px","at","m c"),B=el(s,`left:0;right:0;top:640px;font-size:190px;color:${RED}`,"Rockets","m c"),
 c1=el(s,"left:0;right:0;top:922px;font-size:80px","Comment your winner","m c"),c2=el(s,"left:0;right:0;top:1050px;font-size:84px",`<span style="color:${SIX}">Thunder</span> or <span style="color:${RED}">Rockets?</span>`,"m c"),cb=line(L,"M300 1176C250 1178 185 1176 146 1172C92 1166 70 1146 68 1090C66 1010 70 900 128 892C400 884 700 886 950 890C1002 892 1014 912 1015 990C1016 1120 1002 1172 950 1176C760 1182 560 1180 372 1179C352 1208 318 1226 262 1236C290 1214 302 1198 300 1176",K1,8),lg=el(s,"left:392px;top:1260px;width:70px","<img src=logo.svg width=70>"),u=el(s,"left:480px;top:1268px;font-size:56px","hoopedia.xyz","m");
 return t=>{write(h,seg(t,M.s7+.05,M.s7+.9));stamp(A,t-M.th,-2);stamp(vs,t-M.ro+.2,0);stamp(B,t-M.ro,2);write(c1,seg(t,M.cta,M.cta+.6));cb.set(seg(t,M.cta+.2,(M.cta+.55)+.1));stamp(c2,t-(M.cta+.55),-1);lg.style.opacity=u.style.opacity=t>(M.cta+.55)+.5?1:0}})();
