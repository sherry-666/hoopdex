# python3 mk_page.py   puts the scenes and the words of this episode into the board: base.html + scenes.js -> page.html
import json
TITLE,SUB1,SUB2,STATS="Why did the AI picks flop?","Christmas Day","2026","Stats: Hoopedia, Dec 25."
A="AI picks: pregame. "
# the small line at the bottom of each scene: photo credit, sources, "AI-made" for drawings. One entry per scene, at most about 90 characters
CRED=["Drawing: AI-made. ","Photo: Erik Drost, CC BY 2.0. Fast breaks: game reports. "+A,"Photo: Erik Drost, CC BY 2.0. Defense, Q1: game reports. "+A,"Photo: Erik Drost, CC BY 2.0. Steals: CBS Sports. "+A,"McCain: AI-made drawing. Caruso on Ball: game reports. "+A,"Photo: Gamecock Central, CC BY 2.0. "+A,""]
# round photo magnets: key -> [file, picture width, height, left, top and side of the square to show]
PHOTOS=dict(reaves=["photos/rv22.jpg",600,600,20,0,430],gob=["photos/gob.jpg",1024,683,372,84,250],mx=["photos/mx.jpg",800,800,0,0,800],car=["photos/caruso.jpg",1024,1024,262,20,560],mcc=["art/xm_l.png",1280,720,625,20,300])
s=open("base.html").read()
for k,v in dict(SCENES=open("scenes.js").read(),TITLE=TITLE,SUB1=SUB1,SUB2=SUB2,STATS=STATS,CRED=json.dumps(CRED),PHOTOS=json.dumps(PHOTOS)).items():
    k="/*"+k+"*/"; assert s.count(k)==1,k; s=s.replace(k,v)
open("page.html","w").write(s)
