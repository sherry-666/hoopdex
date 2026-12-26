set -e; python3 build.py | tail -1; python3 mk_page.py; rm -rf frames_test
node render.mjs frames_test "$(node -e '
const o=eval(require("fs").readFileSync("data.js","utf8")+";DATA").o.M,m=o.m,K=o.K,f=k=>m[k]/K;
process.stdout.write("M="+[f("one")+.4,f("g14")+1.2,f("t35")+.95,f("m24")+.75,f("s6")-.2,f("p29")+.7,f("p34")+.8,f("back")-.3,f("p15")+.9,f("st4")+1].map(x=>x.toFixed(2)).join(","))')" & A=$!
wait $A; node thumb.mjs thumb.png
python3 - <<'P'
import glob
from PIL import Image
f=sorted(glob.glob("frames_test/M/*.jpg"))+["thumb.png"]; W,H=480,853; s=Image.new("RGB",(W*5,H*2))
for i,p in enumerate(f): s.paste(Image.open(p).convert("RGB").resize((W,H)),((i%5)*W,(i//5)*H))
s.save("sheet.jpg",quality=90)
P
