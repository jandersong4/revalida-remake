"""Rasch pareado com desvios de habilidade por versão."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
from scipy.special import expit

from src.rasch_analysis import VERSIONS, complete_subset, digest, read_data

SEED = 20261125
FITS = ('principal', 'prior_duplo', 'sete_completos', 'reservado_variavel', 'reservado_estavel')
BASE = Path('data/plots/rasch_habilidade_variavel/sample_questions')
PROTOCOL = Path('Analises/Rasch habilidade variável.md')


def populations(data):
    frame = data['frame']
    valid = frame[frame.valid]
    observed = np.zeros((len(data['models']), len(VERSIONS)), dtype=bool)
    observed[valid.m, valid.v] = True
    return observed, np.flatnonzero(observed.all(axis=1))


def partition(data, name):
    if name == 'sete_completos':
        data = complete_subset(data)
    valid = data['frame'][data['frame'].valid]
    reserved = np.sort(np.random.default_rng(SEED).permutation(len(data['ids']))[:round(.2 * len(data['ids']))]) if name.startswith('reservado_') else np.array([], dtype=int)
    held = valid.i.isin(reserved)
    return data, valid[~held], valid[held], reserved


def build(data, train, scale=1, variable=True):
    import pymc as pm
    import pytensor.tensor as pt

    n, k = len(data['ids']), len(data['models'])
    observed, reference = populations(data)
    if len(reference) < 2:
        raise ValueError('São necessários ao menos dois respondentes de referência.')
    coords = dict(model=data['models'], item=np.arange(n), version=VERSIONS, change=VERSIONS[1:])
    with pm.Model(coords=coords) as model:
        raw = pm.Normal('theta_raw', 0, 2 * scale, dims='model')
        theta = pm.Deterministic('theta', raw - raw[reference].mean(), dims='model')
        gamma = pt.zeros((k, len(VERSIONS)))
        if variable:
            sigma_gamma = pm.HalfNormal('sigma_gamma', scale)
            for v in range(1, len(VERSIONS)):
                active = np.flatnonzero(observed[:, v])
                local_ref = np.flatnonzero(np.isin(active, reference))
                z = pm.Normal(f'z_gamma_{v}', shape=len(active))
                gamma = pt.set_subtensor(gamma[active, v], sigma_gamma * (z - z[local_ref].mean()))
        gamma = pm.Deterministic('gamma', gamma, dims=('model', 'version'))
        ability = pm.Deterministic('ability', theta[:, None] + gamma, dims=('model', 'version'))
        mu = pm.Normal('mu_b', 0, 2 * scale)
        sigma = pm.HalfNormal('sigma_b', scale)
        b = pm.Deterministic('b', mu + sigma * pm.Normal('z_b', dims='item'), dims='item')
        delta = pm.Normal('delta', 0, scale, dims='change')
        tau = pm.HalfNormal('tau', scale, dims='change')
        z = pm.Normal('z_u', dims=('item', 'change'))
        change = pm.Deterministic('change_item', delta + tau * (z - z.mean(axis=0)), dims=('item', 'change'))
        beta = pm.Deterministic('beta', b[:, None] + pt.concatenate([pt.zeros((n, 1)), change], axis=1), dims=('item', 'version'))
        pm.Bernoulli('y', logit_p=ability[train.m.to_numpy(), train.v.to_numpy()] -
                     beta[train.i.to_numpy(), train.v.to_numpy()], observed=train.y.to_numpy().astype(int))
    return model


def configuration(data, name, draws=2000, tune=2000, chains=4):
    selected, train, held, ids = partition(data, name)
    observed, reference = populations(selected)
    return dict(name=name, inputs=data['sources'], implementation=digest(__file__),
                reader=digest(Path(__file__).with_name('rasch_analysis.py')), protocol=digest(PROTOCOL),
                models=selected['models'], reference=[selected['models'][i] for i in reference],
                observed=observed.tolist(), held_items=ids.tolist(), train=len(train), held=len(held),
                draws=draws, tune=tune, chains=chains, seed=SEED, scale=2 if name == 'prior_duplo' else 1,
                variable=name != 'reservado_estavel', backend='nutpie', target_accept=.95)


def save_json(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + '.partial')
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False))
    temp.replace(path)


def predictive(dataset, frame, models, seed):
    """Marginal predictive scores and replicated cell rates using the observed mask."""
    rng = np.random.default_rng(seed)
    ability = dataset.ability.values.reshape(-1, len(models), len(VERSIONS))
    if 'beta' in dataset:
        beta = dataset.beta.values.reshape(-1, dataset.sizes['item'], len(VERSIONS))
    else:
        baseline = dataset.b.values.reshape(-1, dataset.sizes['item'])
        changes = dataset.change_item.values.reshape(-1, dataset.sizes['item'], len(VERSIONS)-1)
        beta = np.concatenate([baseline[:, :, None], baseline[:, :, None] + changes], axis=2)
    groups, pointwise = [], []
    for (m, v), block in frame.groupby(['m', 'v'], sort=True):
        y = block.y.to_numpy()
        p = expit(ability[:, m, v, None] - beta[:, block.i.to_numpy(), v])
        mean = p.mean(axis=0)
        log_probability = np.log(np.clip(np.where(y == 1, mean, 1 - mean), 1e-15, 1))
        pointwise.extend(log_probability.tolist())
        replicated = (rng.random(p.shape) < p).mean(axis=1)
        low, high = np.quantile(replicated, [.025, .975])
        groups.append(dict(model=models[m], version=VERSIONS[v], n=len(block), observed=float(y.mean()),
                           predicted=float(mean.mean()), lower=float(low), upper=float(high),
                           log_score=float(log_probability.mean())))
    return dict(groups=groups, log_score=float(np.mean(pointwise)),
                cell_mae=float(np.mean([abs(g['observed'] - g['predicted']) for g in groups])))


def diagnostics(result, data, config):
    import arviz as az
    groups = []
    names = ['theta', 'b', 'delta', 'tau', 'change_item', 'mu_b', 'sigma_b']
    if config['variable']:
        names += ['sigma_gamma', 'gamma', 'ability']
    observed, _ = populations(data)
    def add_stats(array, name):
        stats = az.summary(array.to_dataset(name=name), kind='diagnostics', round_to='none')
        for label, row in stats.iterrows():
            groups.append(dict(parameter=str(label), **{k: float(row[k]) if np.isfinite(row[k]) else None
                                                       for k in ('r_hat', 'ess_bulk', 'ess_tail')}))
    for name in names:
        array = result.posterior[name]
        if name in ('gamma', 'ability'):
            mask = observed.copy()
            if name == 'gamma':
                mask[:, 0] = False
            array = array.stack(cell=('model', 'version')).isel(cell=np.flatnonzero(mask.ravel()))
        add_stats(array, name)
    for version in VERSIONS[1:]:
        difficulty = result.posterior.b + result.posterior.change_item.sel(change=version, drop=True)
        add_stats(difficulty.expand_dims(version=[version]), 'beta')
    divergence = int(result.sample_stats.diverging.sum())
    undefined = any(None in (g['r_hat'], g['ess_bulk'], g['ess_tail']) for g in groups)
    max_rhat = max((g['r_hat'] for g in groups if g['r_hat'] is not None), default=None)
    min_ess = min((g[k] for g in groups for k in ('ess_bulk', 'ess_tail') if g[k] is not None), default=None)
    good = not undefined and divergence == 0 and max_rhat <= 1.01 and min_ess >= 400
    return dict(divergences=divergence, max_rhat=max_rhat, min_ess=min_ess,
                status='diagnósticos numéricos aprovados' if good else 'pendente de revisão', parameters=groups)


def run_fit(data, out, name, draws=2000, tune=2000, chains=4):
    os.environ.setdefault('PYTENSOR_FLAGS', 'base_compiledir=' + str(Path('data/tmp/pytensor').resolve()))
    import pymc as pm
    config = configuration(data, name, draws, tune, chains)
    selected, train, held, _ = partition(data, name)
    start = time.monotonic()
    keep = ['theta', 'gamma', 'ability', 'b', 'delta', 'tau', 'change_item', 'mu_b', 'sigma_b']
    if config['variable']:
        keep.append('sigma_gamma')
    with build(selected, train, config['scale'], config['variable']):
        prior = pm.sample_prior_predictive(draws=100, random_seed=SEED, var_names=['ability', 'beta'])
        result = pm.sample(draws=draws, tune=tune, chains=chains, cores=min(4, chains),
                           nuts_sampler='nutpie', target_accept=.95, random_seed=SEED,
                           discard_tuned_samples=True, progressbar=False, var_names=keep,
                           compute_convergence_checks=False, nuts_sampler_kwargs={'save_warmup': False})
    if (result.posterior.sizes['chain'], result.posterior.sizes['draw']) != (chains, draws):
        raise RuntimeError('A amostragem terminou com tamanho diferente do solicitado.')
    evaluation = held if len(held) else train
    prior_results = predictive(prior.prior, evaluation, selected['models'], SEED)
    post_results = predictive(result.posterior.isel(draw=slice(None, None, 20)), evaluation, selected['models'], SEED)
    diag = diagnostics(result, selected, config)
    temp = out / (name + '.partial.nc')
    result.to_netcdf(temp)
    temp.replace(out / (name + '.nc'))
    save_json(out / (name + '.json'), dict(config=config, diagnostics=diag, prior=prior_results,
                                           posterior=post_results, seconds=time.monotonic() - start))


def ensure(data, out, name, draws=2000, tune=2000, chains=4):
    expected = configuration(data, name, draws, tune, chains)
    manifest, posterior = out / (name + '.json'), out / (name + '.nc')
    if manifest.exists() or posterior.exists():
        if not (manifest.exists() and posterior.exists()):
            raise ValueError(f'Cache incompleto para {name}. Use uma nova pasta de execução.')
        result = json.loads(manifest.read_text())
        if result['config'] != expected:
            raise ValueError(f'Cache incompatível para {name}. Use uma nova pasta de execução.')
        return result
    command = [sys.executable, '-m', 'src.rasch_variable', '--out', str(out.resolve()), '--worker', name,
               '--draws', str(draws), '--tune', str(tune), '--chains', str(chains)]
    with (out / (name + '_worker.log')).open('w') as log:
        subprocess.run(command, cwd=data['root'], stdout=log, stderr=subprocess.STDOUT, check=True)
    return ensure(data, out, name, draws, tune, chains)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--worker', choices=FITS)
    parser.add_argument('--draws', type=int, default=2000)
    parser.add_argument('--tune', type=int, default=2000)
    parser.add_argument('--chains', type=int, default=4)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    panel = read_data(Path.cwd())
    if args.worker:
        run_fit(panel, args.out, args.worker, args.draws, args.tune, args.chains)
    else:
        save_json(args.out / 'configurations.json', {name: configuration(panel, name, args.draws, args.tune, args.chains) for name in FITS})
        for fit in FITS:
            print(fit, flush=True)
            ensure(panel, args.out, fit, args.draws, args.tune, args.chains)
