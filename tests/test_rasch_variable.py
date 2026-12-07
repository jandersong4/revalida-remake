from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit

from src.rasch_analysis import IDS, VERSIONS, read_data
from src.rasch_variable import build, configuration, partition, populations, run_fit
from src.rasch_variable_report import contrasts, posterior, ranks


def test_real_coverage_and_partition():
    data = read_data(Path.cwd())
    observed, ref = populations(data)
    assert len(ref) == 9 and observed.sum() == 66
    assert observed[data['models'].index('gemma-2-9b-it')].sum() == 3
    config = configuration(data, 'sete_completos')
    assert len(config['reference']) == 7
    _, train, held, ids = partition(data, 'reservado_variavel')
    _, train_stable, held_stable, ids_stable = partition(data, 'reservado_estavel')
    assert len(ids) == 86 and set(train.i).isdisjoint(held.i)
    assert train.equals(train_stable) and held.equals(held_stable)
    np.testing.assert_array_equal(ids, ids_stable)
    assert train.valid.all() and held.valid.all()


def test_synthetic_inversion(tmp_path):
    import pymc as pm
    rng = np.random.default_rng(998)
    n_items = 75
    models = ['a', 'b', 'c', 'incomplete']
    ability = np.array([[1.2, -1.5], [-1.2, 1.5], [0., 0.], [-.6, -.6]])
    b = rng.normal(size=n_items)
    rows = []
    for m in range(len(models)):
        for v in range(len(VERSIONS)):
            if m == 3 and v > 2:
                continue
            for i in range(n_items):
                if m == 2 and i % 11 == 0:
                    continue
                y = int(rng.random() < expit(ability[m, int(v == 1)] - b[i]))
                rows.append(dict(m=m, i=i, v=v, y=y, valid=True))
    frame = pd.DataFrame(rows)
    data = dict(frame=frame, models=models, sources={}, ids=pd.DataFrame({k: range(n_items) for k in IDS}))
    observed, ref = populations(data)
    with build(data, frame):
        prior = pm.sample_prior_predictive(draws=5, var_names=['gamma', 'ability', 'beta', 'b', 'delta', 'change_item'],
                                           random_seed=143)
    run_fit(data, tmp_path, 'principal', draws=300, tune=300, chains=2)
    np.testing.assert_allclose(prior.prior.ability.isel(model=ref).mean('model'), 0, atol=1e-12)
    np.testing.assert_allclose(prior.prior.gamma.sel(version='original'), 0)
    np.testing.assert_allclose(prior.prior.beta.sel(version='original'), prior.prior.b)
    np.testing.assert_allclose(prior.prior.change_item.mean('item'), prior.prior.delta)
    draws = posterior(tmp_path / 'principal.nc')
    cfg = dict(models=models, observed=observed)
    changes, pairs, _ = contrasts(draws, cfg)
    inversion = next(r for r in pairs if r['a'] == 'a' and r['b'] == 'b' and r['version'] == 'original_e')
    assert inversion['p_inversion'] > .95 and inversion['gap_change']['upper'] < 0
    assert next(r for r in changes if r['model'] == 'a' and r['version'] == 'original_e')['upper'] < 0
    summaries = ranks(draws, cfg)
    assert sum(r['model'] == 'incomplete' for r in summaries) == 3
    for v in VERSIONS:
        np.testing.assert_allclose(sum(r['p_first'] for r in summaries if r['version'] == v), 1)
