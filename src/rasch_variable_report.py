"""Summaries and figures for the notebook, using joint posterior draws."""
import numpy as np
import pandas as pd
import xarray as xr

from src.rasch_analysis import VERSIONS

# The reader configures Matplotlib’s cache inside the project before pyplot initializes.
import matplotlib.pyplot as plt

SHORT = {'original': 'Original', 'original_e': 'Original + E', 'shift1': 'Shift1',
         'shift1_e': 'Shift1 + E', 'from_answers': 'From answers', 'half_1': 'Half 1', 'half_2': 'Half 2'}
QUANTILES = [.025, .5, .975]


def posterior(path):
    with xr.open_dataset(path, group='posterior', engine='h5netcdf', cache=False) as ds:
        return ds.ability.stack(sample=('chain', 'draw')).transpose('sample', 'model', 'version').values


def quantiles(values):
    return dict(zip(('lower', 'median', 'upper'), np.quantile(values, QUANTILES).tolist()))


def ranks(draws, config, members=None):
    names = config['models']
    observed = np.asarray(config['observed'])
    rows = []
    for v, version in enumerate(VERSIONS):
        indices = [i for i, m in enumerate(names) if observed[i, v] and (members is None or m in members)]
        scores = draws[:, indices, v]
        positions = np.argsort(np.argsort(-scores, axis=1, kind='stable'), axis=1, kind='stable') + 1
        output = []
        for j, i in enumerate(indices):
            r = positions[:, j]
            probabilities = (np.bincount(r, minlength=len(indices)+1)[1:] / len(r)).tolist()
            output.append(dict(model=names[i], version=version, ability=quantiles(scores[:, j]),
                               rank=quantiles(r), mean_rank=float(r.mean()),
                               p_first=probabilities[0], rank_probabilities=probabilities))
        rows.extend(sorted(output, key=lambda row: -row['ability']['median']))
    return rows


def contrasts(draws, config):
    names = config['models']
    observed = np.asarray(config['observed'])
    changes, pairwise, effect_e = [], [], []
    for i, model in enumerate(names):
        for v, version in enumerate(VERSIONS):
            if observed[i, v] and observed[i, 0] and v:
                changes.append(dict(model=model, version=version, **quantiles(draws[:, i, v] - draws[:, i, 0])))
        for label, weights in [('E na original', {1: 1, 0: -1}), ('E em shift1', {3: 1, 2: -1}),
                               ('Diferença dos efeitos de E', {3: 1, 2: -1, 1: -1, 0: 1})]:
            if all(observed[i, v] for v in weights):
                effect_e.append(dict(model=model, version=label,
                                     **quantiles(sum(w * draws[:, i, v] for v, w in weights.items()))))
        for j in range(i+1, len(names)):
            for v, version in enumerate(VERSIONS):
                if not (observed[i, v] and observed[j, v]):
                    continue
                gap = draws[:, i, v] - draws[:, j, v]
                row = dict(a=model, b=names[j], version=version, p_a_gt_b=float(np.mean(gap > 0)),
                           gap=quantiles(gap), p_inversion=None, gap_change=None)
                if observed[i, 0] and observed[j, 0]:
                    original = draws[:, i, 0] - draws[:, j, 0]
                    row.update(p_inversion=float(np.mean((original > 0) != (gap > 0))),
                               gap_change=quantiles(gap-original))
                pairwise.append(row)
    return changes, pairwise, effect_e


def common_accuracy(frame, reference):
    valid = frame[frame.valid & frame.modelo.isin(reference)]
    count = valid.groupby('i').size()
    common = valid[valid.i.isin(count[count == len(reference)*len(VERSIONS)].index)]
    table = common.groupby(['versao', 'modelo']).y.agg(['mean', 'count']).reset_index()
    table['rank'] = table.groupby('versao')['mean'].rank(ascending=False, method='min')
    return table


def save_figure(fig, out, name):
    for suffix in ('png', 'pdf'):
        fig.savefig(out / f'{name}.{suffix}', dpi=150, bbox_inches='tight')
    plt.show()
    plt.close(fig)


def forest(rows, panels, panel_field='version', value=None, xlabel='Logits'):
    cols = 3 if len(panels) > 3 else len(panels)
    fig, axes = plt.subplots(int(np.ceil(len(panels)/cols)), cols, figsize=(5.8*cols, 4.2*np.ceil(len(panels)/cols)),
                             squeeze=False, sharex=True, layout='constrained')
    for ax, panel in zip(axes.flat, panels):
        values = [x for x in rows if x[panel_field] == panel]
        values.sort(key=lambda r: (r[value] if value else r)['median'])
        q = [r[value] if value else r for r in values]
        median = np.array([r['median'] for r in q])
        ax.errorbar(median, np.arange(len(q)), xerr=[median-[r['lower'] for r in q], [r['upper'] for r in q]-median],
                    fmt='o', color='#176B88', capsize=2)
        ax.set_yticks(np.arange(len(q)), [short_model(r['model']) for r in values])
        ax.axvline(0, color='.55', ls='--', lw=1)
        ax.set(title=SHORT.get(panel, panel), xlabel=xlabel)
    for ax in list(axes.flat)[len(panels):]:
        ax.axis('off')
    return fig


def short_model(name):
    return {'mistral-small-24b-instruct-2501-quantized.w4a16': 'mistral-small',
            'nemotron-3.5-lightning-30b-a3b': 'nemotron-lightning',
            'nemotron-3.5-bolt-e4b': 'nemotron-bolt'}.get(name, name)


def tiles(matrix, columns, rows, label, cmap='viridis', limits=None, annotate=False):
    fig, ax = plt.subplots(figsize=(max(7, len(columns)*1.15), max(3, len(rows)*.45)), layout='constrained')
    cm = plt.get_cmap(cmap).copy()
    cm.set_bad('#e2e6ea')
    im = ax.imshow(np.asarray(matrix, dtype=float), cmap=cm, vmin=limits[0] if limits else None,
                   vmax=limits[1] if limits else None, aspect='auto')
    ax.set_xticks(range(len(columns)), columns, rotation=30, ha='right')
    ax.set_yticks(range(len(rows)), rows)
    fig.colorbar(im, ax=ax, label=label, shrink=.8)
    if annotate:
        for (i, j), val in np.ndenumerate(np.asarray(matrix, dtype=float)):
            if np.isfinite(val):
                color = 'white' if im.norm(val) < .47 else '#111827'
                ax.text(j, i, f'{val:.0f}', ha='center', va='center', fontsize=8, color=color)
    return fig


def pair_matrix(rows, version, models, field):
    values = np.full((len(models), len(models)), np.nan)
    for r in rows:
        if r['version'] != version or r['a'] not in models or r['b'] not in models or r[field] is None:
            continue
        i, j = models.index(r['a']), models.index(r['b'])
        values[i, j] = r[field]
        values[j, i] = 1-r[field] if field == 'p_a_gt_b' else r[field]
    return values


def pair_plot(rows, models, field, versions):
    fig, axes = plt.subplots(2, 4, figsize=(18, 9), layout='constrained')
    labels = [short_model(m) for m in models]
    cmap = plt.get_cmap('cividis').copy()
    cmap.set_bad('#e2e6ea')
    for ax, version in zip(axes.flat, versions):
        pic = ax.imshow(pair_matrix(rows, version, models, field), cmap=cmap, vmin=0, vmax=1)
        ax.set(title=SHORT[version])
        ax.set_xticks(range(len(models)), labels, rotation=65, ha='right', fontsize=7)
        ax.set_yticks(range(len(models)), labels, fontsize=7)
    for ax in list(axes.flat)[len(versions):]:
        ax.axis('off')
    fig.colorbar(pic, ax=axes, shrink=.65, label='Probabilidade posterior')
    return fig
