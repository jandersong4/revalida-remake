"""Rasch hierárquico pareado; somente respostas observadas entram na verossimilhança."""
import hashlib, json, time, re, os, inspect
from pathlib import Path
os.environ.setdefault("MPLCONFIGDIR",str(Path(__file__).resolve().parents[1]/"data/tmp/mpl-rasch"))
import numpy as np
import pandas as pd
from scipy.special import expit
VERSIONS=['original','original_e','shift1','shift1_e','from_answers','half_1','half_2']
IDS=['question ID','Revalida ID']
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read_data(root):
    root=Path(root); source=root/'data/sample_questions.csv'
    ids=pd.read_csv(source,dtype=str)[IDS]
    if ids.isna().any().any() or ids.duplicated().any() or len(ids)!=432: raise ValueError('Origem: esperados 432 pares únicos')
    pairs=list(map(tuple,ids.values)); lookup={k:i for i,k in enumerate(pairs)}
    paths=sorted((root/'data/results/sample_questions').glob('*/*.xlsx'))
    models=sorted({p.parent.name for p in paths}); rows=[]; sources={str(source):digest(source)}; seen=set(); content={}
    for p in paths:
        m=p.parent.name
        if not p.stem.startswith(m+'_'): raise ValueError(f'Nome inválido: {p}')
        v=p.stem[len(m)+1:].split('__')[0]
        if v not in VERSIONS or (m,v) in seen: raise ValueError(f'Versão/réplica ambígua: {p}')
        seen.add((m,v)); sources[str(p)]=digest(p)
        df=pd.read_excel(p,dtype=str).fillna('')
        if not set(IDS+['question','correct_answer','answer','Version','model'])<=set(df): raise ValueError(f'Colunas: {p}')
        if df.duplicated(IDS).any(): raise ValueError(f'IDs duplicados: {p}')
        for _,r in df.iterrows():
            key=tuple(r[x] for x in IDS)
            if key not in lookup or r.Version!=v: raise ValueError(f'Identidade: {p}')
            q=r.question
            if bool(re.search(r'(?m)^\s*E\)\s*',q)) != v.endswith('_e'): raise ValueError(f'Oferta de E inconsistente: {p}')
            correct=r.correct_answer.strip().upper(); answer=r.answer.strip().upper()
            if correct not in list('ABCD'): raise ValueError(f'Gabarito inválido: {p}')
            identity=(q,correct,r['model'])
            if (key,v) in content and content[key,v]!=identity: raise ValueError(f'Questão/gabarito divergente: {p} {key}')
            content[key,v]=identity
            allowed='ABCDE' if v.endswith('_e') else 'ABCD'
            valid=answer in list(allowed)
            rows.append(dict(zip(IDS,key),modelo=m,versao=v,i=lookup[key],m=models.index(m),v=VERSIONS.index(v),answer=answer,correct_answer=correct,question=q,valid=valid,y=int(answer==correct) if valid else np.nan))
    frame=pd.DataFrame(rows)
    reference=pd.read_csv(source,dtype=str)[IDS+['correct_option']]
    checked=frame.merge(reference,on=IDS,validate='many_to_one')
    expected=checked.correct_option.str.strip().str.upper()
    shifted=checked.versao.isin(['shift1','shift1_e'])
    expected.loc[shifted]=expected[shifted].map(dict(zip('ABCD','BCDA')))
    if not expected.eq(checked.correct_answer).all(): raise ValueError('Gabarito diverge da regra canônica da versão')
    return dict(frame=frame,ids=ids,models=models,sources=sources,root=root)
def build(data,scale=1):
    os.environ.setdefault('PYTENSOR_FLAGS','base_compiledir='+str(Path('data/tmp/pytensor').resolve()))
    import pymc as pm
    import pytensor.tensor as pt
    f=data['frame']; obs=f[f.valid]; n=len(data['ids']); k=len(data['models'])
    with pm.Model(coords={'model':data['models'],'item':np.arange(n),'version':VERSIONS,'change':VERSIONS[1:]}) as model:
        raw=pm.Normal('theta_raw',0,2*scale,dims='model'); theta=pm.Deterministic('theta',raw-raw.mean(),dims='model')
        mu=pm.Normal('mu_b',0,2*scale); sigma=pm.HalfNormal('sigma_b',scale)
        b=pm.Deterministic('b',mu+sigma*pm.Normal('z_b',dims='item'),dims='item')
        delta=pm.Normal('delta',0,scale,dims='change'); tau=pm.HalfNormal('tau',scale,dims='change')
        z=pm.Normal('z_u',dims=('item','change')); u=tau*(z-z.mean(axis=0))
        change=pm.Deterministic('change_item',delta+u,dims=('item','change'))
        beta=pm.Deterministic('beta',b[:,None]+pt.concatenate([pt.zeros((n,1)),change],axis=1),dims=('item','version'))
        pm.Bernoulli('y',logit_p=theta[obs.m.to_numpy()]-beta[obs.i.to_numpy(),obs.v.to_numpy()],observed=obs.y.to_numpy().astype(int))
    return model
def model_signature():
    return hashlib.sha256(inspect.getsource(build).encode()).hexdigest()

PARAMS=['theta','b','beta','delta','tau','change_item','mu_b','sigma_b']
def fit_config(data,scale=1,draws=2000,tune=2000,chains=4):
    return dict(model_signature=model_signature(),sources=data['sources'],models=data['models'],rows=hashlib.sha256(data['frame'][['m','i','v','y']].to_json().encode()).hexdigest(),scale=scale,draws=draws,tune=tune,chains=chains,seed=20261125,target_accept=.95,cores=min(chains,4),nuts_sampler="nutpie",predictive_stride=20)

def fit(data,out,name,scale=1,draws=2000,tune=2000,chains=4):
    os.environ.setdefault('PYTENSOR_FLAGS','base_compiledir='+str(Path('data/tmp/pytensor').resolve()))
    import pymc as pm, arviz as az
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    config=fit_config(data,scale,draws,tune,chains)
    meta=out/(name+'.json'); path=out/(name+'.nc')
    if path.exists():
        if json.loads(meta.read_text())['config']!=config: raise ValueError('Cache incompatível')
        return az.from_netcdf(path)
    start=time.time()
    with build(data,scale):
        prior=pm.sample_prior_predictive(samples=100,random_seed=20261125)
        result=pm.sample(draws=draws,tune=tune,chains=chains,cores=min(chains,4),nuts_sampler="nutpie",target_accept=.95,random_seed=20261125)
        # Predictive draws retain the observed mask; absent responses are never imputed.
        predictive=pm.sample_posterior_predictive(result.sel(draw=slice(None,None,20)),random_seed=20261125,var_names=['y'])
        result.extend(predictive)
    result.extend(prior); result.to_netcdf(path)
    summary=az.summary(result,var_names=PARAMS,round_to="none")
    divergence=int(result.sample_stats.diverging.sum()); bad=not summary[['r_hat','ess_bulk','ess_tail']].notna().all().all() or result.posterior.sizes['chain']!=chains or result.posterior.sizes['draw']!=draws or divergence>0 or summary.r_hat.max()>1.01 or summary.ess_bulk.min()<400 or summary.ess_tail.min()<400
    meta.write_text(json.dumps(dict(config=config,seconds=time.time()-start,divergences=divergence,max_rhat=float(summary.r_hat.max()),min_ess=float(summary[['ess_bulk','ess_tail']].min().min()),status='pendente de revisão' if bad else 'diagnósticos numéricos aprovados'),indent=2))
    return result
def samples(result,name): return result.posterior[name].stack(sample=('chain','draw')).transpose('sample',...).values
def interval(x): return np.quantile(x,[.025,.5,.975],axis=0)
def complete_subset(data):
    f=data['frame']; n=len(data['ids'])*len(VERSIONS)
    models=[m for m in data['models'] if len(f[(f.modelo==m)&f.valid])==n]
    d=dict(data); d['models']=models; d['frame']=f[f.modelo.isin(models)].copy(); d['frame']['m']=d['frame'].modelo.map({m:i for i,m in enumerate(models)})
    return d

def export_results(data,result,out,name):
    """Export joint posterior summaries without losing the item identifiers."""
    out=Path(out)
    aggregates={}
    for var in ['theta','delta','tau']:
        q=interval(samples(result,var))
        labels=data['models'] if var=='theta' else VERSIONS[1:]
        aggregates[var]=[{ 'label':label,'lower':float(q[0,j]),'median':float(q[1,j]),'upper':float(q[2,j])} for j,label in enumerate(labels)]
    (out/(name+'_summary.json')).write_text(json.dumps(aggregates,indent=2))
    beta=interval(samples(result,'beta')); change=interval(samples(result,'change_item')); rows=[]
    for i,ids in data['ids'].iterrows():
        for j,v in enumerate(VERSIONS):
            row=dict(ids,versao=v)
            for qi,label in enumerate(['lower','median','upper']):
                row['difficulty_'+label]=beta[qi,i,j]
                row['change_'+label]=change[qi,i,j-1] if j else 0.
            rows.append(row)
    pd.DataFrame(rows).to_csv(out/(name+'_items.csv'),index=False)


def load_lazy(path):
    """Open saved groups without caching full arrays in memory."""
    import arviz as az
    import xarray as xr
    groups={g:xr.open_dataset(path,group=g,engine='h5netcdf',cache=False)
            for g in ['posterior','prior_predictive','posterior_predictive','sample_stats']}
    return az.InferenceData(**groups)


def ensure_fit(data,out,name,scale=1,draws=2000,tune=2000,chains=4,complete=False):
    """Run each fit in a separate process; reuse only matching checkpoints."""
    import subprocess, sys
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    path=out/(name+'.nc'); meta=out/(name+'.json')
    if path.exists():
        if not meta.exists() or json.loads(meta.read_text())['config']!=fit_config(data,scale,draws,tune,chains):
            raise ValueError('Cache incompatível ou incompleto: '+str(path))
    else:
        command=[sys.executable,'-m','src.rasch_analysis','--out',str(out.resolve()),'--name',name,
                 '--scale',str(scale),'--draws',str(draws),'--tune',str(tune),'--chains',str(chains)]
        if complete: command.append('--complete')
        with (out/(name+'_worker.log')).open('w') as stream:
            subprocess.run(command,cwd=data['root'],stdout=stream,stderr=subprocess.STDOUT,check=True)
    if json.loads(meta.read_text())['config']!=fit_config(data,scale,draws,tune,chains):
        raise ValueError('O processo produziu um ajuste incompatível com a seleção solicitada.')
    return load_lazy(path)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description='Ajuste Rasch isolado para limitar memória.')
    parser.add_argument('--out',required=True)
    parser.add_argument('--name',required=True)
    parser.add_argument('--scale',type=float,default=1)
    parser.add_argument('--draws',type=int,default=2000)
    parser.add_argument('--tune',type=int,default=2000)
    parser.add_argument('--chains',type=int,default=4)
    parser.add_argument('--complete',action='store_true')
    args=parser.parse_args()
    data=read_data(Path.cwd())
    if args.complete: data=complete_subset(data)
    result=fit(data,args.out,args.name,args.scale,args.draws,args.tune,args.chains)
    export_results(data,result,args.out,args.name)
