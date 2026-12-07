"""Incremental Shift 1 generation for the multi-year pilot."""

import re
from functools import partial
from pathlib import Path

from src import generation_pilot as pilot, question_batch as base

TEMPLATE_SPEC = 'Specs/Spec 1.md'
TEMPLATE = (Path(__file__).resolve().parents[1] / TEMPLATE_SPEC).read_text(
    encoding='utf-8').split('```text\n', 1)[1].split('\n```', 1)[0]
PLACEHOLDERS = re.compile(r'\{QUESTAO_ORIGINAL\}|\{LETRA_ALVO\}')


def build_prompt(original: str, letter: str) -> str:
    values = {'{QUESTAO_ORIGINAL}': original, '{LETRA_ALVO}': base.TARGET[letter]}
    return PLACEHOLDERS.sub(lambda match: values[match[0]], TEMPLATE)


FLOW = pilot.GenerationFlow(
    version='shift1', filename=base.SHIFT1_PROMPT_NAME, template=TEMPLATE_SPEC,
    prompt_fields=lambda _root, _row, raw, key: {'prompt': build_prompt(raw, key)},
    target=base.TARGET.__getitem__, validate=base.validate_input,
    prepare=base.prepare_run, merge=base.merge_run, export_csv=True,
    historical_input='data/prontos/New Revalida Prompts.csv',
)
pilot_paths = partial(pilot.pilot_paths, FLOW)
pilot_status = partial(pilot.pilot_status, FLOW)
prepare_pilot_run = partial(pilot.prepare_pilot_run, FLOW)
submit_pilot_run = partial(pilot.submit_pilot_run, FLOW)
merge_pilot_run = partial(pilot.merge_pilot_run, FLOW)
build_pilot_exam = partial(pilot.build_pilot_exam, FLOW)
