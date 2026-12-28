# python3 voice_check.py out/NAME.mp4
# Is every spoken word really in the final file? Loudness alone cannot tell: the music hides a silent clip.
# 1) every word of every take v_*.mp3 is audible  2) every 1.2 s of each take is found in the final file, at its time
import json,re,subprocess,sys
import numpy as np
def pcm(f,af,sr):
    return np.frombuffer(subprocess.run(["ffmpeg","-v","error","-i",f,"-af",af,"-ac","1","-ar",str(sr),"-f","f32le","-"],capture_output=True,check=True).stdout,np.float32)
BAND=",highpass=f=250,lowpass=f=3400"
o=json.loads(re.search(r"const DATA=(.*);",open("data.js").read())[1])["o"]["M"]; K=o["K"]; bad=quiet=n=0
F=pcm(sys.argv[1],"anull"+BAND,8000)
def best(b,a):   # highest normalised match of a inside b
    m=2**int(np.ceil(np.log2(len(a)+len(b)))); c=np.fft.irfft(np.fft.rfft(b,m)*np.conj(np.fft.rfft(a,m)),m)[:len(b)-len(a)+1]
    return (c/(np.sqrt(np.convolve(b**2,np.ones(len(a)),"valid")*(a**2).sum())+1e-9)).max()
for f,off in zip(o["clips"],o["off"]):
    W=[w for w in json.load(open(f"v_{f}.json")) if not w["text"].startswith("[")]; raw=pcm(f"v_{f}.mp3","anull",16000)
    for w in W:
        x=raw[max(0,int((w["start"]-.08)*16000)):int((w["end"]+.08)*16000)]
        if not len(x) or 20*np.log10(np.sqrt((x**2).mean())+1e-9)<-45: quiet+=1; print("silent word",f,w["text"],round(w["start"],1))
    x=pcm(f"v_{f}.mp3",f"atempo={K}"+BAND,8000)
    for s in np.arange(0,W[-1]["end"]-.8,1.2):
        a=x[int(s/K*8000):int((s+1.2)/K*8000)]; p=int((off+s)/K*8000); b=F[max(0,p-800):p+len(a)+800]
        if len(a)<800 or len(b)<len(a): n+=1; bad+=1; print("no sound to compare",f,round(float(s),1)); continue
        r=best(b,a); n+=1; bad+=r<.35
        if r<.35: print("missing",f,round(float(s),1),"match",round(float(r),2))
print(n,"pieces checked, missing:",bad,"| silent words:",quiet); sys.exit(bool(bad or quiet))
