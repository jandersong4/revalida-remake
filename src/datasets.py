"""Paths and ordered item identity shared by the pilot and historical flows."""

import csv
import sys
from pathlib import Path

PILOT = 'sample_questions'
HISTORICAL = '2025'
TEACHER_MIGRATION = Path('data/provenance/teacher_questions_flatten_20261123/manifest.json')


def check_dataset(dataset):
    if dataset not in (PILOT, HISTORICAL):
        raise ValueError(f'Dataset desconhecido: {dataset}')
    return dataset


def source_path(root, dataset, suffix='csv'):
    return Path(root) / 'data' / f'{check_dataset(dataset)}.{suffix}'


def current_dataset(root, dataset=None):
    if dataset is not None:
        return check_dataset(dataset)
    return PILOT if source_path(root, PILOT).is_file() else HISTORICAL


def teacher_dir(root, dataset):
    root = Path(root)
    folder = root / 'data/Teacher Questions'
    if check_dataset(dataset) == PILOT:
        return folder
    if (root / TEACHER_MIGRATION).is_file():
        return root / TEACHER_MIGRATION.parent / 'originals' / HISTORICAL
    return folder / HISTORICAL


def prompts_dir(root, dataset):
    folder = Path(root) / 'data/prontos'
    return folder if check_dataset(dataset) == HISTORICAL else folder / dataset


def dataset_for_proof(root, path):
    folder = teacher_dir(root, PILOT)
    parents = Path(path).relative_to(folder).parts if Path(path).is_relative_to(folder) else ()
    if parents and parents[0] not in (HISTORICAL, PILOT) and source_path(root, PILOT).is_file():
        return PILOT
    return None


def source_rows(path):
    csv.field_size_limit(sys.maxsize)
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def pilot_pairs(root):
    return [(r['question ID'], r['Revalida ID'])
            for r in source_rows(source_path(root, PILOT))]


def check_pilot_pairs(root, frame):
    pairs = list(zip(frame['question ID'], frame['Revalida ID'].astype(str)))
    if pairs != pilot_pairs(root):
        raise ValueError('IDs ou ordem da prova divergem de sample_questions.')
