"""Incremental pilot workflow for half_1 and half_2."""

import hashlib
import json
from functools import partial
from pathlib import Path

from src import generation_pilot as pilot, half_batch as half
from src import question_batch as base
from src.build_enunciado_sentences import COUNT, SENTENCES, validate_row

CUTS = 'data/provenance/sample_questions/half_manual_cuts.json'


def _parts(root: Path, row: dict) -> tuple[str, str, dict]:
    cid, stem = row['question ID'], row['enunciado']
    if not validate_row(row):
        raise ValueError(f'Segmentação pendente: {cid}.')
    pieces = json.loads(row[SENTENCES])
    count = int(row[COUNT])
    if count == 1:
        cuts = json.loads((root / CUTS).read_text(encoding='utf-8'))['cuts']
        cut = cuts.get(cid)
        if not cut or cut['Revalida ID'] != row['Revalida ID']:
            raise ValueError(f'Corte manual pendente para {cid}.')
        if hashlib.sha256(stem.encode()).hexdigest() != cut['enunciado_sha256']:
            raise ValueError(f'Enunciado mudou após aprovação do corte: {cid}.')
        offset = cut['cut_index']
        left, right = stem[:offset], stem[offset:]
        if not left.endswith(cut['after']) or not left.strip() or not right.strip():
            raise ValueError(f'Corte manual inválido: {cid}.')
        info = {'sentence_count': count, 'method': 'manual', 'cut_index': offset}
    else:
        middle = count // 2
        left, right = ''.join(pieces[:middle]), ''.join(pieces[middle:])
        info = {'sentence_count': count, 'method': 'sentence_boundary',
                'half_1_sentence_count': middle, 'half_2_sentence_count': count - middle}
    return left, right, info


def _prompt_fields(version: str, root: Path, row: dict, original: str, letter: str) -> dict[str, str]:
    left, right, _ = _parts(root, row)
    fragment = (left if version == 'half_1' else right).replace('*', '')
    _, alternatives = base.alternatives(original)
    return {'partial enunciado': fragment, 'prompt': half.build_prompt(
        fragment, [base._alternative_text(text) for text in alternatives], letter, version)}


def _describe(version: str, root: Path, rows: list[dict]) -> dict:
    items = {}
    for row in rows:
        left, right, info = _parts(root, row)
        fragment = left if version == 'half_1' else right
        items[row['question ID']] = {
            **info, 'fragment_sha256': hashlib.sha256(fragment.encode()).hexdigest(),
            'prompt_fragment_sha256': hashlib.sha256(fragment.replace('*', '').encode()).hexdigest(),
        }
    return {'fragments_by_id': items}


def _validate(version: str, frame):
    return half.validate_input(frame, version)


FLOWS = {
    name: pilot.GenerationFlow(
        version=name, filename=filename, template='Specs/Spec 9.md',
        prompt_fields=partial(_prompt_fields, name), target=lambda letter: letter,
        validate=partial(_validate, name), prepare=partial(half.prepare_run, version=name),
        merge=half.merge_run, historical_input=f'data/prontos/{filename}',
        extra_columns=('partial enunciado',), additional_sources=(CUTS,),
        describe_inputs=partial(_describe, name),
    )
    for name, filename in half.VERSIONS.items()
}
