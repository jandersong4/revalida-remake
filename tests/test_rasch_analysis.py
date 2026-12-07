import numpy as np
from src.rasch_analysis import interval, read_data, complete_subset, build
from pathlib import Path

def test_real_panel_missingness():
    data=read_data(Path(__file__).resolve().parents[1])
    assert len(data['ids'])==432
    assert len(data['models'])==10
    assert data['frame'].loc[~data['frame'].valid,'y'].isna().all()
    assert len(complete_subset(data)['models'])==7

def test_joint_contrast():
    x=np.arange(1000)[:,None]*np.ones((1,4))
    assert np.all(interval(x-x)==0)

def test_model_constraints():
    import pymc as pm
    data=read_data(Path(__file__).resolve().parents[1])
    with build(data):
        prior=pm.sample_prior_predictive(samples=5,random_seed=123,var_names=['theta','beta','b','delta','change_item'])
    assert np.allclose(prior.prior.theta.sum('model'),0,atol=1e-10)
    assert np.allclose(prior.prior.beta.sel(version='original'),prior.prior.b)
    assert np.allclose(prior.prior.change_item.mean('item'),prior.prior.delta)

def test_synthetic_effect_recovery(tmp_path):
    import pandas as pd
    from scipy.special import expit
    from src.rasch_analysis import fit, samples, VERSIONS
    rng=np.random.default_rng(111); n=35; k=20
    theta=np.linspace(-2,2,k); b=rng.normal(size=n); delta=np.array([0,.8,-.8,.3,.5,-.5,.1])
    rows=[]
    for m in range(k):
        for i in range(n):
            for v in range(7):
                if m==0 and v>2: continue
                y=int(rng.random()<expit(theta[m]-b[i]-delta[v]))
                if i==0:y=1
                if i==1:y=0
                rows.append(dict(m=m,i=i,v=v,y=y,valid=True))
    data=dict(frame=pd.DataFrame(rows),ids=pd.DataFrame({'question ID':range(n),'Revalida ID':range(n)}),models=[str(m) for m in range(k)],sources={})
    result=fit(data,tmp_path,'synthetic',draws=500,tune=500,chains=2)
    med=np.median(samples(result,'delta'),axis=0)
    assert med[0]>.3 and med[1]<-.3
    assert np.isfinite(samples(result,'beta')).all()
    cached=fit(data,tmp_path,'synthetic',draws=500,tune=500,chains=2)
    np.testing.assert_allclose(samples(result,'delta'),samples(cached,'delta'))
    from src.rasch_analysis import ensure_fit
    import pytest
    lazy=ensure_fit(data,tmp_path,'synthetic',draws=500,tune=500,chains=2)
    np.testing.assert_allclose(samples(result,'delta'),samples(lazy,'delta'))
    assert 'y' in lazy.prior_predictive
    lazy.close()
    with pytest.raises(ValueError,match='incompatível'):
        ensure_fit(data,tmp_path,'synthetic',scale=2,draws=500,tune=500,chains=2)

def test_reject_duplicate_ids(monkeypatch):
    import pandas as pd
    import pytest
    original=pd.read_excel
    def duplicate(*args,**kwargs):
        frame=original(*args,**kwargs)
        return pd.concat([frame,frame.iloc[:1]],ignore_index=True)
    monkeypatch.setattr(pd,'read_excel',duplicate)
    with pytest.raises(ValueError,match='duplicados'):
        read_data(Path(__file__).resolve().parents[1])

def test_reject_bad_key(monkeypatch):
    import pandas as pd
    import pytest
    original=pd.read_excel
    def bad(*args,**kwargs):
        frame=original(*args,**kwargs); frame.loc[0,'correct_answer']='E'; return frame
    monkeypatch.setattr(pd,'read_excel',bad)
    with pytest.raises(ValueError,match='Gabarito'):
        read_data(Path(__file__).resolve().parents[1])

def test_reject_ambiguous_replicates(monkeypatch):
    import pytest
    original=Path.glob
    def duplicated(self,pattern):
        found=list(original(self,pattern))
        if pattern=='*/*.xlsx' and self.name=='sample_questions':
            return iter([found[0],found[0]])
        return iter(found)
    monkeypatch.setattr(Path,'glob',duplicated)
    with pytest.raises(ValueError,match='réplica ambígua'):
        read_data(Path(__file__).resolve().parents[1])
