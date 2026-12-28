set -e; python3 build.py | tail -3; python3 mk_page.py; rm -rf frames_test
node render.mjs frames_test "$(node -e '
const o=eval(require("fs").readFileSync("data.js","utf8")+";DATA").o.M,m=o.m,K=o.K,f=k=>m[k]/K;
process.stdout.write("M="+[.1,f("hurt")+.2,f("four")+.5,f("s1")-.2,f("fin")-.02,f("fin")+.2,f("flip")+.2,f("s2")-.2,f("no")+.9,f("scr")+1.5,f("s3")-.2,f("cut2")-.1,f("fifty")+.1,f("twel")+.4,f("s5")-.2,f("oct")-.7,f("six")+1.2,f("f44")+.4,f("s6")-.2,f("pick")+.4,f("att")+.1,f("s7")-.2,f("e7")-.2,f("s8")-.2,f("weap")-.3,f("gone")+.2,f("s9")-.2,o.dur-.9].map(x=>x.toFixed(2)).join(","))')" & A=$!
wait $A; node thumb.mjs thumb.png
python3 - <<'P'
import glob
from PIL import Image
f=sorted(glob.glob("frames_test/M/*.jpg"))+["thumb.png"]; W,H=480,853; s=Image.new("RGB",(W*6,H*5))
for i,p in enumerate(f): s.paste(Image.open(p).convert("RGB").resize((W,H)),((i%6)*W,(i//6)*H))
s.save("sheet.jpg",quality=90)
P
