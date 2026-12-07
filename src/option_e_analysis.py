"""Read-only, paired descriptive analysis of option E in consolidated results."""

from __future__ import annotations

import hashlib
import re
from io import BytesIO
from pathlib import Path

import pandas as pd

IDS = ["question ID", "Revalida ID"]
VERSIONS = ["original", "original_e", "shift1", "shift1_e", "from_answers", "half_1", "half_2"]
LABELS = dict(zip(VERSIONS, ["Original", "Original + E", "Shift 1", "Shift 1 + E",
                                 "From Answers", "Half 1", "Half 2"]))
E_VERSIONS = {"original_e", "shift1_e"}
KEYS = ["modelo", "versao"]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_panel(root, dataset, models=None, versions=None):
    """Return one common valid-response panel and a complete exclusion audit.

    Reject ambiguous replicates and missing combinations instead of silently
    selecting runs or changing the respondent set between versions.
    """
    root = Path(root)
    if dataset not in {"2025", "sample_questions"}:
        raise ValueError(f"Dataset não reconhecido: {dataset}")
    versions = list(VERSIONS if versions is None else versions)
    if not versions or len(set(versions)) != len(versions) or set(versions) - set(VERSIONS):
        raise ValueError("Selecione versões canônicas, únicas e não vazias.")
    folder = root / "data/results" / dataset
    paths = sorted(folder.glob("*/*.xlsx"))
    models = sorted({p.parent.name for p in paths}) if models is None else list(models)
    if not models or len(set(models)) != len(models):
        raise ValueError(f"Nenhum modelo ou modelos repetidos em {folder}")
    files = {}
    ignored = []
    for path in paths:
        model = path.parent.name
        if model not in models:
            ignored.append(str(path.relative_to(root)))
            continue
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", model):
            raise ValueError(f"ID de pasta não canônico: {path}")
        prefix = model + "_"
        if not path.stem.startswith(prefix):
            raise ValueError(f"Prefixo não corresponde ao respondente: {path}")
        version = path.stem[len(prefix):].split("__", 1)[0]
        if version not in VERSIONS:
            raise ValueError(f"Versão desconhecida: {path}")
        if version not in versions:
            ignored.append(str(path.relative_to(root)))
            continue
        key = (model, version)
        if key in files:
            raise ValueError(f"Réplica ambígua para {key}: {files[key]} / {path}")
        files[key] = path
    missing = [(m, v) for m in models for v in versions if (m, v) not in files]
    if missing:
        raise ValueError(f"Faltam arquivos para {missing}. Ajuste a seleção explicitamente.")

    source_path = root / "data" / f"{dataset}.csv"
    source_bytes = source_path.read_bytes()
    source_columns = ["question_id", "revalida_id"] if dataset == "2025" else IDS
    source_ids = pd.read_csv(BytesIO(source_bytes), usecols=source_columns, dtype="string")
    source_ids = source_ids.rename(columns=dict(zip(source_columns, IDS)))[IDS]
    if source_ids.isna().any().any() or source_ids.duplicated(IDS).any():
        raise ValueError(f"Identificadores ausentes ou duplicados na origem: {source_path}")
    source_index = pd.MultiIndex.from_frame(source_ids)
    sources = [{"path": str(source_path.relative_to(root)),
                "sha256": hashlib.sha256(source_bytes).hexdigest(), "role": "IDs de origem"}]
    frames = []
    valid_sets = []
    audit_rows = []
    for (model, version), path in files.items():
        content = path.read_bytes()
        df = pd.read_excel(BytesIO(content), dtype="string")
        required = set(IDS + ["question", "answer", "correct_answer", "Version", "model"])
        if required - set(df.columns):
            raise ValueError(f"Colunas ausentes em {path}: {required - set(df.columns)}")
        if df[IDS].isna().any().any() or df[IDS].apply(lambda s: s.str.strip().eq("")).any().any():
            raise ValueError(f"Identificadores vazios em {path}")
        if df.duplicated(IDS).any():
            raise ValueError(f"Pares de identificadores duplicados em {path}")
        index = pd.MultiIndex.from_frame(df[IDS])
        if not index.isin(source_index).all():
            raise ValueError(f"Par de IDs não pertence à origem: {path}")
        if df["Version"].isna().any() or not df["Version"].eq(version).all():
            raise ValueError(f"Version diverge do nome do arquivo: {path}")
        presented_e = df["question"].str.contains(r"(?m)^\s*E\)\s*", regex=True, na=False)
        if df["question"].isna().any() or not presented_e.eq(version in E_VERSIONS).all():
            raise ValueError(f"Apresentação da alternativa E diverge da versão: {path}")
        clean = df[IDS + ["answer", "correct_answer", "model"]].copy()
        clean["answer_raw"] = clean["answer"]
        for column in ["answer", "correct_answer"]:
            clean[column] = clean[column].str.strip().str.upper()
        if not clean["correct_answer"].isin(list("ABCD")).all():
            raise ValueError(f"Gabarito fora de A–D; requer revisão do escopo: {path}")
        clean = clean.rename(columns={"model": "gerador"})
        clean["modelo"], clean["versao"] = model, version
        clean["e_oferecida"] = version in E_VERSIONS
        clean["resposta_valida"] = clean["answer"].isin(list("ABCDE" if version in E_VERSIONS else "ABCD"))
        clean["escolheu_e"] = clean["answer"].eq("E").fillna(False)
        clean["concorda_gabarito"] = clean["answer"].eq(clean["correct_answer"]).fillna(False)
        clean["arquivo"] = str(path.relative_to(root))
        frames.append(clean)
        valid_sets.append(set(index[clean["resposta_valida"].to_numpy(dtype=bool)]))
        audit_rows.append({"modelo": model, "versao": version, "itens_arquivo": len(df),
                           "respostas_validas": int(clean["resposta_valida"].sum()),
                           "ausentes_invalidas": int((~clean["resposta_valida"]).sum()),
                           "e_sem_oferta": int((clean["escolheu_e"] & ~clean["e_oferecida"]).sum())})
        sources.append({"path": str(path.relative_to(root)),
                        "sha256": hashlib.sha256(content).hexdigest(), "role": "resultado",
                        "modelo": model, "versao": version, "rows": len(df)})
    common = set.intersection(*valid_sets)
    if not common:
        raise ValueError(f"Nenhum item comum com resposta válida em {dataset}")
    all_rows = pd.concat(frames, ignore_index=True)
    in_panel = pd.MultiIndex.from_frame(all_rows[IDS]).isin(common)
    panel = all_rows.loc[in_panel].copy()
    excluded = all_rows.loc[~in_panel].copy()
    excluded["motivo"] = excluded["resposta_valida"].map({
        True: "item ausente ou inválido em outra combinação",
        False: "resposta ausente/inválida nesta combinação"})
    audit = pd.DataFrame(audit_rows)
    audit["itens_comuns"] = len(common)
    audit["fora_painel"] = audit["itens_arquivo"] - len(common)
    assert panel.groupby(KEYS).size().eq(len(common)).all()
    return {"dataset": dataset, "panel": panel, "audit": audit, "excluded": excluded,
            "sources": sources, "ignored": ignored, "models": models, "versions": versions,
            "common_ids": pd.DataFrame(sorted(common), columns=IDS), "n": len(common)}


def summarize(panel):
    table = panel.groupby(KEYS, sort=False).agg(
        itens=("answer", "size"), n_e=("escolheu_e", "sum"), e_oferecida=("e_oferecida", "first"))
    table["taxa_e_observada"] = table["n_e"] / table["itens"]
    table["taxa_e_oferecida"] = table["taxa_e_observada"].where(table["e_oferecida"])
    return table.reset_index()


def compare_e(panel):
    """Paired E frequencies and overlap for the two versions offering E."""
    keys = ["modelo"] + IDS
    a = panel.loc[panel["versao"].eq("original_e"), keys + ["escolheu_e"]]
    b = panel.loc[panel["versao"].eq("shift1_e"), keys + ["escolheu_e"]]
    paired = a.merge(b, on=keys, suffixes=("_original", "_shift1"), validate="one_to_one")
    if paired.empty:
        return pd.DataFrame()
    rows = []
    for model, group in paired.groupby("modelo", sort=True):
        a, b = group["escolheu_e_original"], group["escolheu_e_shift1"]
        rows.append({"modelo": model, "itens_pareados": len(group),
                     "e_original": int(a.sum()), "e_shift1": int(b.sum()),
                     "taxa_original_e": float(a.mean()), "taxa_shift1_e": float(b.mean()),
                     "delta_pp": 100 * float(b.mean() - a.mean()),
                     "e_em_ambas": int((a & b).sum()),
                     "e_so_original": int((a & ~b).sum()),
                     "e_so_shift1": int((~a & b).sum()),
                     "sem_e_em_ambas": int((~a & ~b).sum())})
    return pd.DataFrame(rows)


def transitions_to_e(panel):
    """Count baseline agreement/disagreement transitions to E, preserving IDs."""
    details = []
    for base, added in [("original", "original_e"), ("shift1", "shift1_e")]:
        if not {base, added}.issubset(set(panel["versao"])):
            continue
        columns = ["modelo"] + IDS + ["answer", "correct_answer", "concorda_gabarito"]
        joined = panel.loc[panel["versao"].eq(base), columns].merge(
            panel.loc[panel["versao"].eq(added), columns], on=["modelo"] + IDS,
            suffixes=("_base", "_com_e"), validate="one_to_one")
        if not joined["correct_answer_base"].eq(joined["correct_answer_com_e"]).all():
            raise ValueError(f"Gabarito mudou entre {base} e {added}")
        joined["comparacao"] = f"{base} → {added}"
        joined["categoria"] = "Não escolheu E"
        is_e = joined["answer_com_e"].eq("E")
        joined.loc[is_e & joined["concorda_gabarito_base"], "categoria"] = "Concordava → E"
        joined.loc[is_e & ~joined["concorda_gabarito_base"], "categoria"] = "Divergia → E"
        details.append(joined)
    return pd.concat(details, ignore_index=True) if details else pd.DataFrame()
