# getv.py id=name ... : fetch finished takes (sound and word times) of the voice runs shown in this session
import glob,json,os,subprocess,sys
LOG=max(glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')),key=os.path.getmtime)
def tx(o):
    if isinstance(o,str): yield o
    elif isinstance(o,dict):
        for v in o.values(): yield from tx(v)
    elif isinstance(o,list):
        for v in o: yield from tx(v)
N=dict(a.split("=") for a in sys.argv[1:]); M,L={},{}
for l in open(LOG):
    if "fallback_download_url" in l and any(g in l for g in N):
        for t in tx(json.loads(l)):
            if t.startswith("{") and "fallback_download_url" in t:
                try:j=json.loads(t)
                except Exception: continue
                for m in j.get("media") or []: M[m["generation_id"]]=m
                for g in j.get("generation_links") or []: L[g["generation_id"]]=g
for g,n in N.items():
    ok=any(subprocess.run(["curl","-sfL","-o",f"v_{n}.mp3",u]).returncode==0 for u in(L[g]["fallback_download_url"],L[g]["download_url"]))
    json.dump(M[g]["words"],open(f"v_{n}.json","w")); print(n,ok,len(M[g]["words"]),M[g]["words"][-1]["end"])
