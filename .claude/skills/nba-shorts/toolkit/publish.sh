# bash publish.sh out-name   renders every frame, puts the cover (thumb.png) into the last half second, adds the sound, checks length and loudness
set -e; mkdir -p out; D=$(python3 -c "import json;print(json.load(open('timing.json'))['o']['M']['dur'])"); rm -rf mv_; node render.mjs mv_ "M:$D"
python3 - <<'P'
import glob
from PIL import Image
f=sorted(glob.glob("mv_/M/*.jpg")); c=Image.open("thumb.png").convert("RGB")
for p in f[-15:]: c.save(p,quality=95,subsampling=0)
print(len(f),"frames, the last 15 are the cover")
P
ffmpeg -v error -y -framerate 30 -i mv_/M/%04d.jpg -i mix_M.wav -c:v libx264 -preset medium -crf 19 -pix_fmt yuv420p -af "alimiter=limit=0.76:attack=2:release=60:level=false" -c:a aac -b:a 192k -movflags +faststart -shortest out/$1.mp4
ffprobe -v error -count_frames -show_entries stream=codec_name,width,height,r_frame_rate,duration,nb_read_frames -of csv=p=0 out/$1.mp4 & ffmpeg -hide_banner -i out/$1.mp4 -vf blackdetect=d=0.05 -af "silencedetect=n=-45dB:d=0.7,ebur128=peak=true" -f null - 2>&1 | grep -E "I:|Peak:|black_start|silence_start" | tail -4 & wait; ls -la out/$1.mp4
python3 voice_check.py out/$1.mp4   # stops with an error if a spoken word is missing
