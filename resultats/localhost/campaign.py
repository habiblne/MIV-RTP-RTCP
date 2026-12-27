"""Run from the project root, see README in this directory."""
import csv, json, os, sys, platform, subprocess, shutil, traceback
from datetime import datetime
from pathlib import Path
from importlib.metadata import version
from dataclasses import asdict
sys.path.insert(0,str(Path.cwd()))
os.environ.update(PYTHONDONTWRITEBYTECODE="1",
                  MPLCONFIGDIR=str(Path(__file__).resolve().parent))
from src.benchmark import DEFAULT_SCENARIOS, Scenario, _launch, summarize
from src.metrics import experiment_dir

out = experiment_dir(Path(__file__).resolve().parent, 'run')
print(out,flush=True)
cases = dict(zip(['E1','E2','E3','E4','E5'],DEFAULT_SCENARIOS))
cases['J15']=Scenario('gop30_jitter15', jitter_ms=15)
seeds=list(range(42,47))
def system(cmd):
    return subprocess.check_output(cmd, text=True).strip()
done=set()
for path in sys.argv[1:]:
    with (Path(path)/'trials.csv').open() as f:
        done.update((r['case'],int(r['seed'])) for r in csv.DictReader(f))
metadata=dict(previous=sys.argv[1:], start=datetime.now().astimezone().isoformat(),host=platform.platform(),cpu=platform.processor(),
    logical_cpu=os.cpu_count(),python=sys.version,revision=system(['git','rev-parse','HEAD']),
    status=system(['git','status','--porcelain']),network='localhost 127.0.0.1 only',source='synthetic 640x480 30fps libx264 baseline ultrafast zerolatency',frames=900,warmup_s=3,seeds=seeds,
    scenarios={k:asdict(v) for k,v in cases.items()},buffer_ms=40,
    packages={l.split('==')[0]:version(l.split('==')[0]) for l in Path('requirements.txt').read_text(encoding='utf8').splitlines() if '==' in l})
(out/'config.json').write_text(json.dumps(metadata,indent=2),encoding='utf8')
def append(name,row):
    path=out/name
    header=not path.exists()
    with path.open('a',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=row)
        if header:w.writeheader()
        w.writerow(row)
for i,seed in enumerate(seeds):
    for j,code in enumerate(reversed(cases) if i%2 else cases):
        if (code,seed) in done:continue
        sc=cases[code]
        port=35400+2*(6*i+j)
        label=f'{code}_{seed}'
        free=shutil.disk_usage(out).free
        if free<5*1024**2:raise SystemExit('Insufficient disk space for remaining outputs')
        info=dict(case=code,seed=seed,port=port)
        def record(state):
            append('attempts.csv',dict(**info,status=state,time=datetime.now().astimezone().isoformat(),free_bytes=shutil.disk_usage(out).free))
            print(label,state,flush=True)
        record('started')
        try:
            tx,rx=_launch(out/label,sc,port,900,seed)
            result=summarize(tx,rx,900,3)
            append('trials.csv',dict(**info,**asdict(sc),**result))
        except Exception:
            (out/(label+'.error.txt')).write_text(traceback.format_exc(),encoding='utf8')
            record('failed')
            raise
        else:record('ok')
print('Finished',flush=True)
