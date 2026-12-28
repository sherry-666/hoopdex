import glob,json,os,subprocess,sys
LOG=max(glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')),key=os.path.getmtime)
def tx(o):
    if isinstance(o,str): yield o
    elif isinstance(o,dict):
        for v in o.values(): yield from tx(v)
    elif isinstance(o,list):
        for v in o: yield from tx(v)
N=dict(a.split("=") for a in sys.argv[1:]); L={}
for l in open(LOG):
    if "fallback_download_url" in l:
        for t in tx(json.loads(l)):
            if t.startswith("{") and "fallback_download_url" in t:
                try:j=json.loads(t)
                except Exception: continue
                for g in j.get("generation_links") or []: L[g["generation_id"]]=g
for g,n in N.items():
    print(n,g in L and any(subprocess.run(["curl","-sfL","-o",n,u]).returncode==0 for u in(L[g]["fallback_download_url"],L[g]["download_url"])))
