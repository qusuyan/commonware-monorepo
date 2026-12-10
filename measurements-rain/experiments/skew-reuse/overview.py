#!/usr/bin/env python3
"""Presentation figures from a completed fixed-batch experiment; raw data unchanged."""
import argparse
import collections
import json
import statistics as stats
from pathlib import Path
import os
import tempfile
import textwrap
os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "qmdb-overview-mpl"))
os.environ.setdefault("XDG_CACHE_HOME", str(Path(tempfile.gettempdir()) / "qmdb-overview-cache"))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

VARIANTS = ['any_unordered_btree', 'current_ordered']
NAMES = {'any_unordered_btree':'Any', 'current_ordered':'Current'}
COLORS = {'any_unordered_btree':'#35618f', 'current_ordered':'#be6a36'}
STAGES = {
    'Record reads':['journal_read_ns','floor_read_ns'],
    'Lookup & operation preparation':['index_probe_ns','op_gen_ns','diff_sort_await_ns'],
    'Compaction scan & moves':['floor_scan_ns','floor_classify_move_ns'],
    'Operation-tree Merkleization':['ops_tree_merkleize_ns'],
    'Current bitmap & graft':['current_overlay_ns','current_graft_ns'],
    'Batch setup & residual':['stage_writes_ns','unaccounted_ns'],
}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('--output',type=Path,help='Write to a new directory instead of analysis/overview')
    args=p.parse_args()
    root=args.root
    completion=json.loads((root/'complete.json').read_text())
    groups=collections.defaultdict(list)
    configs=[]
    for path in sorted(root.glob('*/*/*/summary.json')):
        summary=json.loads(path.read_text()); c=summary['configuration']
        rows=[json.loads(l) for l in path.with_name('samples.jsonl').read_text().splitlines()]
        if not summary['complete'] or len(rows)!=c['trace']['batches']:
            raise ValueError(f'incomplete run: {path}')
        groups[c['pass'],float(c['trace']['weight_exponent']),c['variant']].append(rows)
        configs.append(c)
    assert len(configs)==completion['process_runs']
    signatures={(c['trace']['keys'],c['trace']['updates'],c['trace']['batches'],c['mode']) for c in configs}
    assert len(signatures)==1
    k,d,b,mode=next(iter(signatures))
    assert mode=='evolving'
    exponents=sorted({c['trace']['weight_exponent'] for c in configs})
    assert len(exponents)>=2, 'Comparison figures require at least two exponents'
    nruns={len(groups['primary',s,v]) for s in exponents for v in VARIANTS}
    assert len(nruns)==1
    n=next(iter(nruns)); assert n>1
    labels=['Uniform (s=0)' if s==0 else f'Zipf weights (s={s:g})' for s in exponents]
    out=args.output if args.output is not None else root/'analysis'/'overview';out.mkdir()
    plt.rcParams.update({'font.size':11,'axes.spines.top':False,'axes.spines.right':False,'figure.dpi':140,'savefig.dpi':180})
    source=f'{root.name} | {k:,} keys; {b} batches x {d} distinct overwrites; all batches retained'
    metrics={}
    def save(fig,name,note,stacked=False,diagnostic=False):
        # Reserve separate bands for title, legend, plot, and wrapped source notes.
        handles, legend_labels = fig.axes[0].get_legend_handles_labels()
        fig.legend(handles,legend_labels,loc='upper center',bbox_to_anchor=(.5,.915),
                   ncol=2,frameon=False,fontsize=10,columnspacing=2.5,handletextpad=.7)
        fig.subplots_adjust(left=.24 if stacked else .085,right=.94 if stacked else .98,
                            top=.735 if diagnostic else .77,bottom=.25,wspace=.27)
        caption=textwrap.fill(source,width=145)+'\n'+textwrap.fill(note,width=145)
        fig.text(.025,.025,caption,fontsize=8,color='#555555',va='bottom',linespacing=1.5)
        fig.savefig(out/f'{name}.png');fig.savefig(out/f'{name}.pdf');plt.close(fig)
    def means(s,v,phase,kind):
        return [stats.mean(r[phase]['sample']['wall_ns'] if kind=='wall' else r[phase]['normalized']['total_cpu_ns'] for r in rows)/1e6 for rows in groups['primary',s,v]]

    fig,axes=plt.subplots(1,2,figsize=(13,6.4))
    for ax,kind,title in zip(axes,['wall','cpu'],['Preparation elapsed time','Preparation CPU consumption']):
        for vi,v in enumerate(VARIANTS):
            xs=np.arange(len(exponents))+(vi-.5)*.30
            vals=[means(s,v,'preparation',kind) for s in exponents]
            avg=[stats.mean(a) for a in vals];sd=[stats.stdev(a) for a in vals]
            ax.bar(xs,avg,width=.27,color=COLORS[v],alpha=.78,label=NAMES[v],yerr=sd,capsize=4)
            for x,a,m,s in zip(xs,vals,avg,exponents):
                ax.scatter(x+np.linspace(-.055,.055,n),a,color='#222222',s=20,zorder=5)
                ax.annotate(f'{m:.3f}',(x,m),xytext=(0,21),textcoords='offset points',ha='center',fontsize=10)
                metrics[f'{kind}/s{s:g}/{v}']={'run_means_ms':a,'mean_ms':stats.mean(a),'run_sd_ms':stats.stdev(a)}
        ax.set_xticks(range(len(exponents)),labels);ax.set_ylabel('Milliseconds per batch');ax.set_xlabel('Selection weights');ax.set_title(title,pad=12);ax.set_ylim(0,ax.get_ylim()[1]*1.18);ax.grid(axis='y',alpha=.15)
    fig.suptitle('Preparation cost across access concentrations',fontsize=15,y=.975)
    save(fig,'01-preparation-wall-and-cpu',f'Primary runs: bars = mean of {n} process means; dots = process means; whiskers = sample SD, not confidence intervals. CPU = all-thread user + kernel.')

    fig,ax=plt.subplots(figsize=(12.5,4.2+1.15*len(exponents)))
    phases=['preparation','application','commit','counter overhead / gaps']
    palette=['#35618f','#8da1b9','#c4c4c4','#6a6a6a']
    xs=[];ticklabels=[]
    for si,s in enumerate(exponents):
        for vi,v in enumerate(VARIANTS):
            x=si*3+vi;xs.append(x);ticklabels.append(f'{NAMES[v]}\n{labels[si]}')
            rows=groups['primary',s,v]
            phase=[stats.mean(means(s,v,p,'wall')) for p in phases[:3]]
            e2e=stats.mean(stats.mean(r['end_to_end_ns'] for r in run)/1e6 for run in rows)
            residual=e2e-sum(phase);assert residual>=0
            bottom=0
            for value,label,color in zip(phase+[residual],phases,palette):
                ax.barh(x,value,left=bottom,height=.65,color=color,label=label if si==vi==0 else None);bottom+=value
            ax.text(bottom+.04,x,f'{e2e:.2f} ms',va='center')
    ax.set_yticks(xs,ticklabels);ax.invert_yaxis();ax.set_xlabel('Mean elapsed time per durable batch (ms)');ax.set_xlim(0,ax.get_xlim()[1]*1.13)
    fig.suptitle('Where durable batch time is spent',fontsize=15,y=.975)
    save(fig,'02-durable-batch-phases',f'Primary only; mean of {n} process means. Commit after every batch; no sync call. Residual is outer interval minus phase wall intervals.',stacked=True)

    fig,axes=plt.subplots(1,len(exponents),figsize=(max(12,4.8*len(exponents)),6.4),sharey=True)
    for ax,s,label in zip(axes,exponents,labels):
        for v in VARIANTS:
            values=np.array([[r['preparation']['sample']['wall_ns']/1e6 for r in rows] for rows in groups['primary',s,v]])
            for run in values:ax.plot(range(b),run,color=COLORS[v],alpha=.23,lw=.8)
            ax.plot(range(b),values.mean(axis=0),color=COLORS[v],lw=1.8,label=NAMES[v])
        ax.set_title(label,pad=12);ax.set_xlabel(f'Batch index (0-{b-1})');ax.set_ylim(bottom=0);ax.grid(alpha=.15)
    axes[0].set_ylabel('Preparation elapsed time (ms per batch)')
    fig.suptitle('Preparation cost across the batch sequence',fontsize=15,y=.975)
    save(fig,'03-preparation-trajectories',f'Primary runs: thin lines = {n} process repeats; bold = mean at each batch index. No smoothing, trimming or steady-state claim.')

    fig,ax=plt.subplots(figsize=(13,5.0+1.1*len(exponents)))
    colors=['#35618f','#9bb4ce','#d3c2a5','#64786c','#be6a36','#dadada']
    ticks=[];names=[];stackrecords=[]
    for si,s in enumerate(exponents):
        for vi,v in enumerate(VARIANTS):
            x=si*3+vi;ticks.append(x);names.append(f'{NAMES[v]}\n{labels[si]}')
            runs=groups['diagnostic',s,v];assert len(runs)==1;rows=runs[0]
            left=0;record={}
            for (label,fields),color in zip(STAGES.items(),colors):
                value=stats.mean(sum(r['breakdown'][f] for f in fields) for r in rows)/1e6
                ax.barh(x,value,left=left,color=color,height=.65,label=label if si==vi==0 else None);left+=value;record[label]=value
            total=stats.mean(r['breakdown']['total_ns'] for r in rows)/1e6
            assert abs(left-total)<1e-9
            ax.text(left+.02,x,f'{left:.3f} ms',va='center');stackrecords.append({'exponent':s,'variant':v,'group_ms':record})
    ax.set_yticks(ticks,names);ax.invert_yaxis();ax.set_xlabel('Mean diagnostic preparation time per batch (ms)');ax.set_xlim(0,ax.get_xlim()[1]*1.15)
    fig.suptitle('Diagnostic preparation: grouped work',fontsize=15,y=.975)
    save(fig,'04-diagnostic-attribution',
         'Diagnostic only: one process per condition; grouped stages sum to its own preparation total. Group definitions saved in chart-data.json.',
         stacked=True,diagnostic=True)
    (out/'chart-data.json').write_text(json.dumps({'source':str(root.resolve()),'preparation_metrics':metrics,'diagnostic_stage_mapping':STAGES,'diagnostic_groups':stackrecords},indent=2))
    print(out.resolve())

if __name__=='__main__':main()
