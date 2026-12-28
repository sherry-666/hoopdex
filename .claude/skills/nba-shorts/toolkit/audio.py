NSW=1
import json,subprocess,sys,numpy as np
from concurrent.futures import ThreadPoolExecutor as P
sr=48000; T=json.load(open("timing.json"))["o"]; R=np.random.default_rng(7)
def filt(x,lo,hi):
    F=np.fft.rfft(x); f=np.fft.rfftfreq(len(x),1/sr); return np.fft.irfft(F/(1+(np.maximum(lo,1)/np.maximum(f,1))**6)**.5/(1+(f/hi)**6)**.5,len(x))
ax=lambda d:np.arange(int(d*sr))/sr
nz=lambda d,dec,lo,hi:filt(R.standard_normal(int(d*sr))*np.exp(-ax(d)/dec),lo,hi)
hz=lambda n:440*2**((n-69)/12)
def norm(x,p=1.):return x*p/np.abs(x).max()
def sweep(a,b,d,dec,tau): t=ax(d);f=b+(a-b)*np.exp(-t/tau);return np.sin(2*np.pi*np.cumsum(f)/sr)*np.exp(-t/dec)
kick=norm(sweep(150,46,.32,.13,.025)+.25*np.pad(nz(.01,.004,800,6000),(0,int(.32*sr)-int(.01*sr))))
clap=norm(nz(.18,.05,900,5200)); hat=norm(nz(.06,.016,7000,15000)); rim=norm(nz(.05,.01,1800,4200))
pop=lambda f=520:norm(sweep(f,f*1.9,.09,.035,.02)); thud=norm(sweep(130,42,.4,.12,.03)+.5*np.pad(nz(.12,.03,200,2500),(0,int(.4*sr)-int(.12*sr))))
def whoosh(d=.4): t=ax(d); return norm(filt(R.standard_normal(len(t)),400,5000)*np.sin(np.pi*t/d)**2)
tick=norm(nz(.03,.005,1500,6000)+.6*np.sin(2*np.pi*320*ax(.03))*np.exp(-ax(.03)/.006))
click=norm(np.concatenate([nz(.03,.004,900,7000),np.zeros(int(.02*sr)),1.3*nz(.05,.007,500,5000)]))
def ring(fs,d,dec): t=ax(d); return norm(sum(a*np.sin(2*np.pi*f*t) for f,a in fs)*np.exp(-t/dec))
coin=ring([(1480,1),(2960,.4),(4430,.25)],.25,.06); ding=ring([(1046.5,1),(2093,.5),(3140,.3)],1.1,.32); bell=ring([(4100,1),(5270,.8),(6730,.6),(8100,.4)],.12,.03)
def pluck(n,d=.35,dec=.14,h=((1,1),(4,.22))): return ring([(hz(n)*k,a) for k,a in h],d,dec)
bassn=lambda n,d=.42,dec=.2:ring([(hz(n)*k,a) for k,a in((1,1),(2,.45),(3,.18),(4,.07))],d,dec)
chip=lambda n,d=.13,dec=.07:norm(filt(np.sign(np.sin(2*np.pi*hz(n)*ax(d)))*np.exp(-ax(d)/dec),60,6500))
def pad(ns,d): t=ax(d); e=np.minimum(1,np.minimum(t/.5,(d-t)/.5)).clip(0); return norm(sum(np.sin(2*np.pi*hz(n)*k*(1+dt)*t)/k**2 for n in ns for k in(1,2,3) for dt in(-.002,.002))*e)
down=norm(sweep(620,38,.7,.3,.16)); buzz=norm(filt(np.sign(np.sin(2*np.pi*116*ax(.35)))*np.exp(-ax(.35)/.2),60,1800)); 
class Tr:
    def __init__(s,d): s.b=np.zeros(int((d+.02)*sr)); s.d=d
    def add(s,t,x,g=1.):
        i=int(round(t*sr)); 
        if i<0: x=x[-i:]; i=0
        e=min(len(s.b),i+len(x)); 
        if e>i: s.b[i:e]+=x[:e-i]*g
def beat(tr,bpm,t0,t1,k=(0,1.5,2.5),c=(1,3),h=.5,bass=None,kg=.9,cg=.45,hg=.16,bg=.55):
    q=60/bpm; n=0
    while t0+n*4*q<t1:
        z=t0+n*4*q
        for b in k:
            if z+b*q<t1: tr.add(z+b*q,kick,kg)
        for b in c:
            if z+b*q<t1: tr.add(z+b*q,clap,cg)
        if h:
            for j in range(int(4/h)):
                if z+j*h*q<t1: tr.add(z+j*h*q,hat,hg*(1 if j%2 else .6))
        if bass:
            for b,nn in bass[n%len(bass)]:
                if z+b*q<t1: tr.add(z+b*q,bassn(nn),bg)
        n+=1
def make(o):
    X=T[o]; K=X["K"]; D=X["dur"]; m={a:b/K for a,b in X["m"].items()}; bed,fx=Tr(D),Tr(D)
    if o=="M":
        # marker on a whiteboard: short scratchy strokes, with a slight squeak
        def squeak(d,f=2300,sq=.12):
            d=max(.08,d); t=ax(d); am=.55+.45*np.abs(np.sin(2*np.pi*R.uniform(7,10)*t+R.uniform(0,6))); e=np.minimum(1,np.minimum(t/.02,(d-t)/.05)).clip(0)
            return norm((filt(R.standard_normal(len(t)),1300,5200)+sq*6*np.sin(2*np.pi*np.cumsum(f*(1+.05*np.sin(2*np.pi*5*t)))/sr)*np.clip(np.sin(2*np.pi*3.1*t),0,1)*.12)*am*e)
        clack=norm(np.pad(nz(.03,.004,1500,9000),(0,int(.12*sr)-int(.03*sr)))+.8*np.pad(sweep(420,180,.1,.02,.01),(0,int(.12*sr)-int(.1*sr))))
        def wipe(d): t=ax(d); return norm(filt(R.standard_normal(len(t)),260,2600)*(np.abs(np.sin(np.pi*t/d*5))**.7)*np.minimum(1,np.minimum(t/.03,(d-t)/.06)).clip(0))
        q=60/92; riff=[[40,None,None,43,None,45,None,None],[40,None,None,47,None,45,43,None],[36,None,None,40,None,43,None,None],[38,None,None,42,None,45,None,43]]; ch=[(64,67,71),(64,67,74),(64,67,72),(62,66,69)]
        for n in range(int(D/(4*q))+1):
            z=n*4*q
            for b,g in((0,.9),(1.75,.5),(2.5,.75)): 
                if z+b*q<D-.5: bed.add(z+b*q,kick,g)
            for b in(1,3): 
                if z+b*q<D-.5: bed.add(z+b*q,rim,.55); bed.add(z+b*q,clap,.16)
            for j in range(8):
                if z+j*q/2<D-.5:
                    bed.add(z+j*q/2+(.03 if j%2 else 0),hat,.13 if j%2 else .07)
                    if riff[n%4][j]: bed.add(z+j*q/2,bassn(riff[n%4][j],.5,.24),.62)
            for b in(.5,2.5):
                if z+b*q<D-.6: [bed.add(z+b*q+i*.012,pluck(x,.7,.26,((1,1),(2,.3),(3,.08))),.16) for i,x in enumerate(ch[n%4])]
        S=lambda k,d,dt=0,g=.2:fx.add(m[k]+dt/K,squeak(d/K),g)
        C=lambda k,dt=0,g=.55:fx.add(m[k]+dt/K,clack,g)
        H=lambda k,dt=0,g=.8:fx.add(m[k]+dt/K,thud,g)
        swish=norm(filt(R.standard_normal(int(.28*sr))*np.exp(-ax(.28)/.08),900,7000))
        for k in["s%d"%i for i in range(1,10)]: fx.add(m[k]-.12/K,wipe(.62/K),.42)
        n20=lambda k,n,g=.18,dt=.1,st=.018:[fx.add(m[k]+(dt+i*st)/K,clack,g) for i in range(n)]
        B=lambda k,dt=0:fx.add(m[k]+dt/K,buzz,.18); G=lambda k,dt=0:fx.add(m[k]+dt/K,ding,.35); W=lambda k,dt=0:fx.add(m[k]+dt/K,swish,.4); Z=lambda k,dt=0:fx.add(m[k]+dt/K,whoosh(.45),.4)
        fx.add(.0,thud,1.2);fx.add(.02,buzz,.2);H("hurt",0,1.4);W("hurt");H("four",0,1.);S("why",.9,0,.13);H("sec",0,1.2);G("sec",.05)
        H("s6",.1,1.);n20("s6",14,.2,.6,.05);S("pick",.6,0,.13);H("elev",0,1.1);S("elev",.7,.7,.12);S("att",.8,.1,.13);H("none",0,1.2);B("none",.05);S("gob",.6,0,.14)
        S("s1",.9,0,.14);C("big",0,.9);S("shut",1.2,0,.12);C("shut",.35,.9);H("fin",0,1.1);G("fin",.05);C("but",.1,.9);S("but",1.2,.2,.12);C("steph",0,.9);H("flip",0,1.2);B("flip",.05);S("more",.6,-.3,.12)
        S("s2",1.,0,.14);S("no",.8,0,.12);H("cuts",0,1.1);G("cuts",.05);C("scr",.1,.9);S("scr",.9,.2,.12);H("one",.4,1.1);W("one",.3);H("lea",.6,.7)
        S("s3",.6,0,.14);C("s3",.1,.8);C("s3",.2,.5);Z("s3",.5);H("open",0,1.1);G("open",.05);Z("step");Z("step",.7);H("empty",0,1.2);W("empty",.15)
        S("s4",.9,0,.14);C("bas",0,.9);H("cut2",-.3,1.);S("cut2",.6,0,.12);C("gp",0,.9);n20("fifty",26,.12,-.2,.03);H("twel",.05,1.2);n20("twel",12,.3,-.1,.05);G("twel",.1);S("twel",.6,.7,.12)
        S("s5",.8,0,.14);S("oct",1.1,-1.1,.12);C("six",-.4,.9);n20("six",16,.28,.05,.07);H("f44",0,1.2);W("f44");G("f44",.1);C("gob2",0,.9);S("min20",.6,0,.13);H("onep",0,1.1);B("onep",.05)
        S("s7",1.,0,.14);C("elb",-.3,.9);S("elb",.8,.3,.12);H("prob",0,1.);S("with",.5,0,.12);n20("with",18,.15,.5,.05);H("e7",0,1.);G("e7",.05);S("wo",.5,0,.12);n20("wo",13,.15,.4,.05);H("f9",0,1.1);B("f9",.05)
        S("s8",.6,0,.14);C("sits",0,.9);S("sits",.8,.5,.12);S("weap",.8,-.5,.12);H("gone",0,1.2);B("gone",.05);S("own",.8,0,.13);H("lean",.9,.8);H("p55",.7,.7)
        sw_=lambda k,dt,g=.4:fx.add(m[k]+dt/K,swish,g)
        [sw_(*x) for x in (("steph",1.05),("flip",1.15),("more",.75),("scr",2.15),("cut2",-.15))]
        [sw_("no",.12+.62*i,.22) for i in range(5)]; [sw_("twel",.02+.115*i,.2) for i in range(12)]; [sw_("six",.5+.135*i,.2) for i in range(16)]
        H("fin",-.05,1.2); H("oct",-1,1.2); B("oct",-1); H("weap",-.35,1.2)
        H("s9",.05,1.);H("s9",.15,.8);S("s9",.6,.1,.14);S("cta",.5,0,.16);H("cta",.4,.9);G("cta",.45)
    v=np.zeros(len(bed.b))
    for c,off in zip(X["clips"],X["off"]):
        raw=subprocess.run(["ffmpeg","-v","error","-i",f"v_{c}.mp3","-af",f"atempo={K},highpass=f=70,acompressor=threshold=-26dB:ratio=3:attack=4:release=110,loudnorm=I=-16:TP=-1.5:LRA=7","-ar",str(sr),"-ac","1","-f","f32le","-"],capture_output=True).stdout
        x=np.frombuffer(raw,np.float32); i=int(off/K*sr); e=min(len(v),i+len(x)); v[i:e]+=x[:e-i]
    w=int(.06*sr); env=np.convolve(np.abs(v),np.ones(w)/w,"same"); env=np.convolve(env,np.ones(w*2)/(w*2),"same"); duck=1-.62*np.clip(env/.05,0,1)
    fade=np.ones(len(v)); n=int(.35*sr); fade[-n:]=np.linspace(1,0,n)**1.5
    b=bed.b*dict(M=.40,A=.34,B=.38,C=.5,D=.6,E=.34,F=.42)[o]*duck; f=fx.b*.42*(1-.35*np.clip(env/.05,0,1)); mix=(v+b+f)*fade; act=env>.02; rms=lambda x:20*np.log10(np.sqrt((x[act]**2).mean())+1e-9)
    raw=mix.astype(np.float32).tobytes(); subprocess.run(["ffmpeg","-v","error","-y","-f","f32le","-ar",str(sr),"-ac","1","-i","-","-af","loudnorm=I=-14:TP=-1.5:LRA=9","-ar",str(sr),"-ac","2",f"mix_{o}.wav"],input=raw,check=True)
    return o,"voice %.1f dB, music %.1f, effects %.1f"%(rms(v),rms(b),rms(f)),"peak %.2f"%np.abs(mix).max()
if __name__=="__main__":
    print(*P(4).map(make,sys.argv[1:] or T),sep="\n")
