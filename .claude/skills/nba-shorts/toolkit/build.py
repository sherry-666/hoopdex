# facts, checked, and the timeline of "Why did the AI picks flop on Christmas?"   python3 build.py
import json,os,re,urllib.request as u
g=lambda p: json.load(u.urlopen("https://www.hoopedia.xyz/api/"+p,timeout=60))
ic=dict(re.findall(r'^\s+"?([\w-]+)"?: "([\w-]+)",$',open(os.environ.get("REPO","/home/user/hoopdex")+"/web/src/components/ModelIcon.tsx").read(),re.M)); H={}
for i in("401909099","401909100"): P=g("ai-arena/game/"+i)["rounds"]["final"]["picks"]; assert len(P)==20 and not any(p["abstained"] for p in P); H[i]={p["name"]:p for p in P}
L,W=H["401909099"],H["401909100"]; names=list(L); ai=[ic[L[n]["model"].split("/")[0]]+".svg" for n in names]; has=lambda D,k,w=None:[i for i,n in enumerate(names) if re.search(k,D[n]["reason"],re.I) and (not w or D[n]["winner"]==w)]
lal=[n for n in names if L[n]["winner"]=="LAL"]; assert len(lal)==19 and all(W[n]["winner"]=="MIN" for n in names); right=[n for n in names if L[n]["winner"]=="PHI"]; assert right==["Gemini 3.8 Flash"]
rv=has(L,"Reaves","LAL"); assert len(rv)==17; assert not has(L,r"turnover|\bTOV\b|giveaway|steal"); assert not has(L,r"\btrap|blitz|double"); go=has(W,"Gobert"); assert len(go)==14; assert len(has(W,"McCain"))==1 and not has(W,"Caruso")
assert "Tyrese Maxey" in L[right[0]]["reason"] and "at the rim" in L[right[0]]["reason"]
def games(pid,n=60):
    x=g(f"player/{pid}/recent?limit={n}"); x=x if isinstance(x,list) else next(v for v in x.values() if isinstance(v,list)); return [y for y in x if y["game_date"]>"2026-10-15"]
X="2026-12-25"; d=lambda pid:next(x for x in games(pid) if x["game_date"]==X); r=d(1630559); assert r["tov"]==6
ros=lambda t,k:next(x["player_id"] for x in g(f"team/{t}/2026-27")["roster"] if k in x["name"]); G=games(ros("MIN","Gobert")); x=next(y for y in G if y["game_date"]==X); prev=[y for y in G if y["game_date"]<X and y["min"]]; assert x["tov"]==6 and x["plus_minus"]==-24 and round(sum(y["tov"] for y in prev)/len(prev))==1
rev=g("review/401909100"); assert (rev["away_score"],rev["home_score"])==(114,107); assert 107-114+24==17
mc=d(1642272); assert mc["pts"]==31; ca=games(1627936,10); y=next(y for y in ca if y["game_date"]==X); assert y["plus_minus"]==15; lm=d(ros("MIN","LaMelo")); assert lm["ast"]==4; lb=[y["ast"] for y in games(ros("MIN","LaMelo"),40) if y["min"] and "2026-10-15"<y["game_date"]<X]; assert round(sum(lb)/len(lb),1)==6.5,lb; assert next(y for y in ca if y["game_date"]==X)["started"] and [bool(y["min"]) for y in ca if "2026-12-17"<y["game_date"]<X]==[False]*4
rl=g("review/401909099"); assert (rl["away_score"],rl["home_score"])==(126,104) and (126-26,104-39)==(100,65) and 100-65==35 and 39-26==13
gr=d(ros("LAL","Grimes")); assert gr["pts"]==18==14+4 and (gr["fgm"],gr["fg3m"])==(6,3)
mx=[s for t in rl["scorers"].values() for s in t]; assert max(mx,key=lambda s:s["pts"])["name"]=="Tyrese Maxey" and max(s["pts"] for s in mx)==29
nx=[x for x in g("team/OKC/2026-27")["games"] if not x["completed"]][0]; assert (nx["opp"],nx["home"],nx["tipoff"])==("HOU",False,"2026-12-27T20:30:00Z"),nx
print("facts ok; season-high check McCain:",max(y["pts"] for y in games(1642272)))
clips=["m1","na","nc","m6"]; K=1.2; t,ws,offs=.08,[],[]
for c in clips:
    w=[x for x in json.load(open(f"v_{c}.json")) if not x["text"].startswith("[")]; offs.append(round(t,3)); ws+=[dict(t=x["text"],s=round(x["start"]+t,3),e=round(x["end"]+t,3),c=len(offs)-1) for x in w]; t=ws[-1]["e"]+.2
end=ws[-1]["e"]+1.7*K; N=lambda s:s.strip(".,:?!…")
def at(p,n=0):
    p=p.split(); h=[ws[i]["s"] for i in range(len(ws)) if [N(x["t"]) for x in ws[i:i+len(p)]]==p]; assert h,p; return h[n]
m={k:at(p,*q)+dd for k,p,dd,*q in [("flop","flop",0),("lal","Nineteen",0),("wol","All twenty",0),("both","Both",0),("one","ONE",0),
 ("s2","Start with",-.05),("sev","Seventeen",0),("none","NONE",0),("six1","SIX",0),("fb","Philly just",0),("p34","thirty-four",0),
 ("s3","But the",-.05),("dbl","double-teamed",0),("smart","too smart",0),("gives","gives up",0),("whole","whole team",0),("g14","FOURTEEN",0),("back","backed off",0),("stay","stayed with",0),("g4","FOUR more",0),("t35","THIRTY-five",0),
 ("s4","Now the",-.05),("fou","Fourteen",0),("avg","ONE turnover",0),("six2","SIX",0,1),("jump","jumped",0),("rip","ripped",0),("st4","FOUR were",0),("m24","twenty-four",0),
 ("s5","Meanwhile",-.05),("jm","Jared",0),("p31","THIRTY-one",0),("nob","nobody",0),("ac","Alex",0),("lam","LaMelo",0),("a4","just FOUR",0,1),("p15","FIFTEEN",0),
 ("s6","So which",-.05),("gem","Gemini",0),("said","It said",0),("mx","Tyrese",0),("p29","twenty-nine",0),("s7","Next up",-.05),("th","Thunder at",0),("ro","Rockets",0),("cta","Comment",0)]}
assert list(m.values())==sorted(m.values()),[(k,j) for (k,a),(j,b) in zip(m.items(),list(m.items())[1:]) if a>b]
RULE=[("the A-I picks","the AI picks"),("Nineteen of our twenty","19 of our 20"),("All twenty","All 20"),("Forty picks,","40 picks,"),("ONE was","1 was"),("Seventeen A-I's","17 AIs"),("NONE","none"),("SIX.","6."),("thirty-four to six.","34 to 6."),("FOURTEEN in","14 in"),("FOUR more.","4 more."),("THIRTY-five!","35!"),("Fourteen A-I's","14 AIs"),("averages ONE","averages 1"),("SIX!","6!"),("FOUR were","4 were"),("just FOUR.","just 4."),("than six","than 6"),("twenty-four.","24."),("one A-I named","one AI named"),("THIRTY-one.","31."),("FIFTEEN!","15!"),("which A-I got","which AI got"),("three point eight","3.8"),("twenty-nine!","29!")]
cap,i,used=[],0,set()
while i<len(ws):
    for a,b in RULE:
        n=len(a.split())
        if [x["t"] for x in ws[i:i+n]]==a.split():
            used.add(a); q=b.split(); s,e=ws[i]["s"],ws[i+n-1]["e"]; cap+=[dict(t=y,s=round(s+(e-s)*j/len(q),3),e=round(s+(e-s)*(j+1)/len(q),3),c=ws[i]["c"]) for j,y in enumerate(q)]; i+=n; break
    else: cap.append(dict(ws[i])); i+=1
print("rules not used:",[a for a,_ in RULE if a not in used]); print(" ".join(x["t"] for x in cap))
O=dict(M=dict(clips=clips,off=offs,K=K,words=cap,end=round(end,3),dur=round(end/K,3),m=m)); print("duration",O["M"]["dur"],{k:round(v/K,2) for k,v in m.items()})
c=json.load(open("court.json")); c=c["lines"]
open("data.js","w").write("const DATA="+json.dumps(dict(o=O,ai=ai,rv=rv,go=go,best=names.index(right[0]),lal=[names.index(n) for n in lal],court=c),ensure_ascii=False)+";"); json.dump(dict(o=O),open("timing.json","w"))
