# facts, checked, and the timeline of "Curry is playing hurt. So why is Gobert his secret weapon?" (pre-game, Dec 27, 2026).
# The checks compare with the site as it was before that game: replace them with the facts of the new episode.
import json,os,re,urllib.request as u
g=lambda p: json.load(u.urlopen("https://www.hoopedia.xyz/api/"+p,timeout=60))
ic=dict(re.findall(r'^\s+"?([\w-]+)"?: "([\w-]+)",$',open(os.environ.get("REPO","/home/user/hoopdex")+"/web/src/components/ModelIcon.tsx").read(),re.M))
icon=lambda p:ic[p["model"].split("/")[0]]+".svg"
A=g("ai-arena/game/401910204")["rounds"]; print("final picks in:",len(A["final"]["picks"])); A=A["early"]["picks"]; mi=[p for p in A if p["winner"]=="MIN"]; rim=[p for p in mi if re.search(r"\brim\b|inside|interior",p["reason"])]
assert (len(A),len(mi),len(rim))==(20,14,11) and not any(re.search("gobert|rudy",p["reason"] or "",re.I) for p in A)
P=g("predict/game/401910204"); mod=[100*(1-P["home_win"]),100*P["home_win"]]; print("model",mod,P["snapshot_at"]); assert round(mod[0])==55 and round(mod[1])==45
X={(x["def"]["name"],x["off"]["name"]):(x["def"]["type"],x["off"]["type"]) for x in P["matchup_items"]["GSW"]}
R=g("roles/matchups"); on={x["name"]:x["type_id"] for x in R["offense"]}; dn={x["name"]:x["type_id"] for x in R["defense"]}
eff=lambda n:next(c["effect"] for c in R["cells"] if c["season"]=="2025-26" and c["def_type"]==dn[X["Rudy Gobert",n][0]] and c["off_type"]==on[X["Rudy Gobert",n][1]])
print("rim protector vs",eff("Charles Bassey"),eff("Stephen Curry")); assert round(eff("Charles Bassey"))==-28 and round(eff("Stephen Curry"))==19
TT={p["kind"]:p for p in g("team/GSW/2026-27/tactics")["plays"]}; assert TT["Cut"]["rank"]==1 and [(x["name"],x["poss"]) for x in TT["Cut"]["leaders"]][0]==("Charles Bassey",82)
cu=g("player/201939/tactics?season=2026-27")[0]; sc=next(p["ppp"] for p in cu["plays"] if p["kind"]=="OffScreen"); lg=TT["OffScreen"]["league_ppp"]; assert (round(sc,2),round(lg,2))==(1.54,1.01)
assert next((x["passes"],x["assists"]) for x in cu["sent"] if x["name"]=="Gary Payton II")==(52,12)
def games(pid):
    x=g(f"player/{pid}/recent?limit=45"); x=x if isinstance(x,list) else next(v for v in x.values() if isinstance(v,list)); return {y["game_date"]:y for y in x if y["min"]}
c=games(201939); z=c["2026-10-28"]; assert (z["pts"],z["ftm"],z["fta"])==(44,16,16); z=games(203497)["2026-10-28"]; assert (z["min"],z["pts"])==(20,1)
G=[x for x in g("team/GSW/2026-27")["games"] if x["completed"] and x["season_type"]==2]; w=[x["team_score"]>x["opp_score"] for x in G if x["game_date"] in c]; n=[x["team_score"]>x["opp_score"] for x in G if x["game_date"] not in c]; print("with",sum(w),len(w),"without",sum(n),len(n)); assert (sum(w),len(w),sum(n),len(n))==(11,18,4,13)
G=sorted(G,key=lambda x:x["game_date"]); WL=[[int(x["team_score"]>x["opp_score"]) for x in G if (x["game_date"] in c)==k] for k in (True,False)]; assert [sum(v) for v in WL]==[11,4] and [len(v) for v in WL]==[18,13]; print("oct28",[x for x in G if x["game_date"]=="2026-10-28"])
print("injuries",[(i["name"],i["status"]) for i in P["injuries"]]); assert ("Stephen Curry","Probable") in [(i["name"],i["status"]) for i in P["injuries"]]
print("facts ok")
clips=["v0","a","b","c","d"]; K=1.2; t,ws,offs=.08,[],[]
for c in clips:
    w=[x for x in json.load(open(f"v_{c}.json")) if not x["text"].startswith("[")]; offs.append(round(t,3)); ws+=[dict(t=x["text"],s=round(x["start"]+t,3),e=round(x["end"]+t,3),c=len(offs)-1) for x in w]; t=ws[-1]["e"]+.2
end=ws[-1]["e"]+1.7*K; N=lambda s:s.strip(".,:?!…")
def at(p,n=0):
    p=p.split(); h=[ws[i]["s"] for i in range(len(ws)) if [N(x["t"]) for x in ws[i:i+len(p)]]==p]; assert h,p; return h[n]
m={k:at(p,*q)+dd for k,p,dd,*q in [("hurt","HURT",0),("four","FOUR-time",0),("why","So why",0),("sec","SECRET",0),
 ("s1","Big men",-.05),("big","Big men",0),("shut","SHUT DOWN",0),("fin","inside",0),("but","But against",0),("steph","Steph",0,1),("flip","FLIPS",0),("more","MORE than",0),
 ("s2","And Golden",-.05),("no","No team",0),("cuts","CUTS",0),("scr","And Curry",0),("one","One point",0),("lea","The league",0),
 ("s3","So stay",-.05),("open","OPEN",0),("step","Step out",0),("empty","EMPTY",0),
 ("s4","Who gets",-.05),("bas","Charles",0),("cut2","cuts",0),("gp","Gary",0),("fifty","fifty-two",0),("twel","TWELVE",0),
 ("s5","So get",-.05),("oct","October",0),("six","SIXTEEN",0),("f44","FORTY-four",0),("gob2","Gobert Twenty",0),("min20","Twenty minutes",0),("onep","ONE point",0),
 ("s6","FOURTEEN of",-.05),("pick","Minnesota over",0),("elev","ELEVEN of",0),("att","attack",0),("none","Not ONE",.3),("gob","mentioned Gobert",.36),
 ("s7","Now the",-.05),("elb","elbow",0),("prob","PROBABLE",0),("with","With him",0),("e7","eleven and",0),("wo","WITHOUT",0),("f9","NINE",0),
 ("s8","If he",-.05),("sits","sits",0),("weap","weapon is",0),("gone","GONE",0),("own","Our own",0),("lean","leans",0),("p55","fifty-five",0),
 ("s9","So Warriors",-.05),("cta","Comment",0)]}
assert list(m.values())==sorted(m.values()),[(k,j) for (k,a),(j,b) in zip(m.items(),list(m.items())[1:]) if a>b]
RULE=[("FOURTEEN of","14 of"),("twenty A-I's","20 AIs"),("ELEVEN of","11 of"),("One point FIVE points a try.","1.5 points a try."),("gets ONE.","gets 1."),("fifty-two passes.","52 passes."),("TWELVE became","12 became"),("SIXTEEN for sixteen","16 for 16"),("FORTY-four.","44."),("Twenty minutes.","20 minutes."),("ONE point.","1 point."),("eleven and seven.","11 and 7."),("Four and NINE.","4 and 9."),("fifty-five percent.","55 percent.")]
cap,i,used=[],0,set()
while i<len(ws):
    for a,b in RULE:
        n=len(a.split())
        if [x["t"] for x in ws[i:i+n]]==a.split():
            used.add(a); q=b.split(); s,e=ws[i]["s"],ws[i+n-1]["e"]; cap+=[dict(t=y,s=round(s+(e-s)*j/len(q),3),e=round(s+(e-s)*(j+1)/len(q),3),c=ws[i]["c"]) for j,y in enumerate(q)]; i+=n; break
    else: cap.append(dict(ws[i])); i+=1
print("rules not used:",[a for a,_ in RULE if a not in used]); print(" ".join(x["t"] for x in cap))
O=dict(M=dict(clips=clips,off=offs,K=K,words=cap,end=round(end,3),dur=round(end/K,3),m=m)); print("duration",O["M"]["dur"])
open("data.js","w").write("const DATA="+json.dumps(dict(o=O,min=[icon(p) for p in sorted(mi,key=lambda p:p not in rim)],wl=WL,scr=[sc,lg],mod=mod,court=json.load(open("court.json"))["lines"]),ensure_ascii=False)+";"); json.dump(dict(o=O),open("timing.json","w"))
