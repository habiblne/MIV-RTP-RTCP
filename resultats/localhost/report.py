"""Build report tables and figures from complete localhost runs, then run offline compression."""
import csv,sys,math,statistics as st,shutil,os
from pathlib import Path
root=Path(__file__).resolve().parent
os.environ['MPLCONFIGDIR']=str(root)
sys.path.insert(0,str(Path.cwd()))
from src.benchmark import summarize, _read_csv, _write
from src.compression_study import synthetic_clip,default_configs,run_config,write_csv
from src.metrics import experiment_dir
import matplotlib.pyplot as plt

codes=['E1','E2','E3','E4','E5','J15']
runs=[Path(p) for p in sys.argv[1:]]
data={}
history=[]
for run in runs:
    with (run/'trials.csv').open() as f:
        for row in csv.DictReader(f):
            key=row['case'],int(row['seed'])
            assert key not in data
            folder=run/('_'.join(map(str,key)))
            tx,rx=[_read_csv(folder/(name+'.csv')) for name in ('tx','rx')]
            values=summarize(tx,rx,900,3)
            for k,v in values.items():
                assert (v is None and not row[k]) or math.isclose(float(row[k]),v)
            assert values['frames_decoded']<=values['frames_assembled']<=values['frames_seen']
            values.update(sender_elapsed_s=tx[-1]['elapsed_s'],received_packets=rx[-1]['packets_recv'])
            data[key]=dict(case=key[0],seed=key[1],raw=run.name+'/'+folder.name,
                           configured_loss_pct=100*float(row['loss']),**values)
            for r in tx:
                history.append(dict(case=key[0],seed=key[1],elapsed_s=r['elapsed_s'],target_kbps=r['bitrate_bps']/1000))
assert set(data)=={(c,s) for c in codes for s in range(42,47)}
assert shutil.disk_usage(root).free > 5*1024**2
out=experiment_dir(root,'tables')
print(out,flush=True)
_write(out/'trials.csv',[data[k] for k in sorted(data)])
_write(out/'bitrate_history.csv',history)
def vals(c,k):
    return [data[c,s][k] for s in range(42,47)]
def stats(numbers):
    a=[x for x in numbers if x is not None and math.isfinite(x)]
    return dict(mean=st.mean(a) if a else None,sample_sd=st.stdev(a) if len(a)>1 else None,n=len(a))
metrics=list(next(iter(data.values())))[3:]
summary=[dict(case=c,metric=k,**stats(vals(c,k))) for c in codes for k in metrics]
_write(out/'summary.csv',summary)
_write(out/'paired.csv',[dict(comparison=b+' minus '+a,metric=k,
    **stats([y-x for x,y in zip(vals(a,k),vals(b,k)) if None not in (x,y)]))
    for a,b in [('E4','E5'),('E2','J15')] for k in metrics])
for c in codes:
    print(c,[(r['metric'],round(r['mean'],3),round(r['sample_sd'],3),r['n']) for r in summary if r['case']==c and r['n']>1])
# Compression hors ligne, même séquence et même cible pour les trois GOP.
frames=synthetic_clip(150,640,480,seed=1)
compression=[]
for cfg in default_configs(800000):
    if cfg.codec!='libx264' or cfg.bframes or cfg.options['preset']!='ultrafast':continue
    r=run_config(cfg,frames,30)
    r['ratio_bgr24']=640*480*24*30/1000/r['real_kbps']
    r['ratio_yuv420p']=640*480*12*30/1000/r['real_kbps']
    compression.append(r)
    print(cfg.gop,r['real_kbps'],r['ratio_bgr24'],r['psnr_db'],r['ssim'])
del frames
assert len(compression)==3
write_csv(compression,out/'compression.csv')
_write(out/'frame_sizes.csv',[dict(gop=r['gop'],frame=i,picture=t,bytes=n) for r in compression for i,t,n in r['_per_frame']])

plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False,
                     'text.color':'#173049','axes.titlecolor':'#173049','axes.titleweight':'bold'})
colors=['#176597','#176597','#176597','#c35822','#007669','#7554aa']
def save(fig,name,title,foot):
    fig.suptitle(title,fontsize=16,fontweight='bold',x=.06,ha='left')
    fig.text(.06,.02,foot,fontsize=10)
    fig.tight_layout(rect=(.02,.06,.99,.95),pad=1.4)
    fig.savefig(out/name,dpi=170)
    plt.close(fig)
fig,axes=plt.subplots(2,3,figsize=(12,7))
for ax,(k,label) in zip(axes.flat,[('avg_fps_decoded','Cadence décodée (images/s)'),('avg_kbps_recv','Débit RTP reçu (kbit/s)'),('avg_loss_pct','Pertes mesurées (%)'),('avg_jitter_ms','Gigue RTP (ms)'),('avg_latency_ms','Acquisition → décodage (ms)'),('avg_rtt_ms','RTT (ms)')]):
    for i,c in enumerate(codes):
        v=vals(c,k)
        p=stats(v)
        if p['n']:
            ax.scatter([i+(j-2)*.075 for j,x in enumerate(v) if x is not None],[x for x in v if x is not None],s=18,color=colors[i],alpha=.55)
            ax.errorbar(i,p['mean'],yerr=p['sample_sd'],fmt='D',color='#122e46',ms=4,capsize=4)
    ax.set_xticks(range(6),codes)
    ax.grid(axis='y',alpha=.2)
    ax.set_title(label,fontsize=11)
    ax.set_ylim(bottom=min(0,ax.get_ylim()[0]))
save(fig,'localhost.png','RTP/RTCP sur localhost  |  5 essais par condition','Points : essais individuels. Losanges : moyenne ± écart-type. E1–E3 : GOP 10/30/90. E4–E5 : pertes 5 %, adaptation OFF/ON. J15 : délai 0–15 ms.')
fig,axes=plt.subplots(1,2,figsize=(11,5))
for c,col in [('E4',colors[3]),('E5',colors[4])]:
    for seed in range(42,47):
        a=[r for r in history if r['case']==c and r['seed']==seed]
        axes[0].step([0]+[r['elapsed_s'] for r in a],[800]+[r['target_kbps'] for r in a],where='post',label=c if seed==42 else None,color=col,alpha=.7)
axes[0].set(xlabel='Temps émetteur (s)',ylabel='Cible (kbit/s)',title='Consigne relevée dans les CSV')
axes[0].legend()
for j,(k,label,col) in enumerate([('frames_seen','Vues','#8ca7be'),('frames_assembled','Assemblées','#12668c'),('frames_decoded','Décodées','#dc702e')]):
    axes[1].bar([i+(j-1)*.24 for i in range(3)],[st.mean(vals(c,k)) for c in ['E2','E4','E5']],width=.23,label=label,color=col)
axes[1].set_xticks(range(3),['E2','E4','E5'])
axes[1].set_title('Images par essai complet (moyenne)')
axes[1].legend(ncol=3,fontsize=8,loc='upper center')
axes[1].set_ylim(0,1100)
save(fig,'adaptation.png','Localhost  |  Adaptation et reconstruction H.264','GOP 30. E2 sans perte, E4 et E5 avec 5 % de pertes simulées. Seul E5 utilise le retour RTCP pour adapter le débit.')
fig,axes=plt.subplots(3,1,figsize=(10,6),sharex=True,sharey=True)
for ax,r in zip(axes,compression):
    ax.bar(range(150),[n/1000 for i,t,n in r['_per_frame']],color=['#cf5927' if t=='I' else '#176597' for i,t,n in r['_per_frame']])
    ax.set_ylabel("GOP "+str(r['gop'])+" (ko)")
axes[-1].set_xlabel("Indice de l’image")
save(fig,'gop.png','Compression H.264 hors ligne sur le PC local  |  Taille des images','Séquence texturée, 640 × 480 à 30 images/s. Orange : images I. Bleu : images P. Un essai par GOP, sans transport réseau.')
