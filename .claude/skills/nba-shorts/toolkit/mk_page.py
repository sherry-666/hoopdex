# python3 mk_page.py   base.html + scenes.js -> page.html
# PHOTOS: round pictures of players: key -> [file, picture width, height, left, top and side of the square to show]
import json
TITLE,SUB1,SUB2="Curry vs. Gobert","Timberwolves at Warriors","December 27, 2026"
PHOTOS=dict(cu=["art/duel.png",1280,720,215,88,300],rg=["art/duel.png",1280,720,622,0,290],ba=["art/por.png",1280,720,12,18,384],gp=["art/por.png",1280,720,446,40,384],jm=["art/por.png",1280,720,884,30,384])
s=open("base.html").read()
s=s.replace('const TC={','const TC={M:["#0c2340","#a6e22e"],S:["#5b2a9d","#fff"],D:["#0b57b7","#fff"],K:["#16181b","#fff"],R:["#c8102e","#fff"],')
for k,v in dict(SCENES=open("scenes.js").read(),TITLE=TITLE,SUB1=SUB1,SUB2=SUB2,PHOTOS=json.dumps(PHOTOS)).items():
    k="/*"+k+"*/"; assert s.count(k)==1,k; s=s.replace(k,v)
open("page.html","w").write(s)
