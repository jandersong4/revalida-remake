import fcntl
import hashlib
import json
import re
import tempfile
import uuid
from datetime import datetime, timezone
from importlib.metadata import version as package_version
from time import perf_counter

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

VERSIONS = (
    ("original", ("original question.xlsx",)),
    ("original_e", ("original question_E.xlsx",)),
    ("shift1", ("gpt-4.1_shift_1.xlsx", "gpt-4.1_shift1.xlsx")),
    ("shift1_e", ("gpt-4.1_shift_1_E.xlsx", "gpt-4.1_shift1_e.xlsx")),
    ("from_answers", ("gpt-4.1_from_answers.xlsx",)),
    ("half_1", ("gpt-4.1_half_1.xlsx",)),
    ("half_2", ("gpt-4.1_half_2.xlsx",)),
)
REQUIRED = ('question ID', 'Revalida ID', 'question', 'correct_answer', 'prompt', 'model')
E_OPTION = 'E) Nenhuma das alternativas anteriores está correta.'

LETTERS = {version: tuple("ABCDE" if version.endswith("_e") else "ABCD")
           for version, _ in VERSIONS}
OUTPUT_COLUMNS = (*REQUIRED, "answer", "justification", "Version", "categoria")
POLICY = {"initial_max_tokens": 1200, "initial_temperature": 0.4,
          "temperature_step": 0.1, "max_attempts_per_run": 10, "output_mode": "free_json_first"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("chave JSON duplicada")
    return obj


def parse_answer(text, version):
    start = text.find("{") if isinstance(text, str) else -1
    if start < 0:
        raise ValueError("JSON ausente")
    try:
        obj, _ = json.JSONDecoder(object_pairs_hook=unique_keys).raw_decode(text, start)
    except json.JSONDecodeError as exc:
        raise ValueError("primeiro JSON inválido") from exc
    if not isinstance(obj, dict) or set(obj) != {"answer", "justification"}:
        raise ValueError("JSON deve conter exatamente answer e justification")
    answer, justification = obj["answer"], obj["justification"]
    if answer not in LETTERS[version]:
        raise ValueError("alternativa fora do conjunto da versão")
    if not isinstance(justification, str) or not justification.strip():
        raise ValueError("justificativa ausente ou vazia")
    if len(justification) > 32767 or ILLEGAL_CHARACTERS_RE.search(justification):
        raise ValueError("justificativa excede os limites de uma célula XLSX")
    try:
        justification.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("justificativa contém Unicode inválido") from exc
    return answer, justification


def alternatives(question):
    text = question.replace("\r\n", "\n")
    markers = list(re.finditer(r"(?m)^([A-D])\)\s*", text))
    if [marker.group(1) for marker in markers] != list("ABCD"):
        raise ValueError("Alternativas A–D ausentes, repetidas ou fora de ordem.")
    options = [text[marker.end():markers[i + 1].start() if i < 3 else len(text)].strip()
               for i, marker in enumerate(markers)]
    if not text[:markers[0].start()].strip() or not all(options):
        raise ValueError("Enunciado ou alternativa vazia.")
    return [re.sub(r"\*([^*\n]+)\*", r"\1",
                   re.sub(r"[ \t]*(?:\n[ \t]*)+", " ", option))
            for option in options]


def read_exams(root):
    resolved = {}
    for version, names in VERSIONS:
        found = [root / name for name in names if (root / name).is_file()]
        if len(found) > 1:
            raise ValueError(f"{version}: dois arquivos possíveis em {root}: {found}")
        if found:
            resolved[version] = found[0]
    required = [version for version, _ in VERSIONS[:5]]
    missing = [version for version in required if version not in resolved]
    if missing:
        raise FileNotFoundError(f"Provas ausentes em {root}: {', '.join(missing)}")
    if ("half_1" in resolved) != ("half_2" in resolved):
        raise FileNotFoundError("As versões half_1 e half_2 devem estar presentes juntas.")
    exams, inputs = {}, {}
    for version, path in resolved.items():
        filename = path.name
        before = sha256(path.read_bytes())
        with path.open("rb") as stream:
            workbook = load_workbook(stream, read_only=True)
            try:
                worksheet = workbook["Questions"]
                source_rows = iter(worksheet.values)
                header = next(source_rows, None)
                if header is None:
                    raise ValueError(f"{filename}: cabeçalho ausente.")
                required_columns = REQUIRED
                duplicated = [column for column in (*REQUIRED, "categoria") if header.count(column) > 1]
                if duplicated:
                    raise ValueError(f"{filename}: colunas duplicadas {duplicated!r}.")
                missing_columns = [column for column in required_columns if column not in header]
                if missing_columns:
                    raise ValueError(
                        f"{filename}: colunas ausentes {missing_columns!r}; "
                        f"cabeçalho encontrado: {header!r}."
                    )
                indices = [header.index(column) for column in REQUIRED]
                category_index = header.index("categoria") if "categoria" in header else None
                rows = [tuple(source_row[index] for index in indices)
                        + (source_row[category_index] if category_index is not None else None,)
                        for source_row in source_rows if any(value is not None for value in source_row)]
            finally:
                workbook.close()
        if sha256(path.read_bytes()) != before:
            raise ValueError(f"{filename}: arquivo foi alterado durante a leitura.")
        if not rows:
            raise ValueError(f"{filename}: prova vazia.")
        inputs[version] = {"path": str(path), "sha256": before, "items": []}
        exams[version] = rows
        origin = "original" if version.startswith("original") else "gpt-4.1"
        seen = set()
        for qid, rid, question, key, prompt, model, category in rows:
            match = re.fullmatch(r"revalida_([0-9]{4})_[0-9]+", str(qid))
            if (not match or str(rid) != match.group(1)
                    or qid in seen or key not in ("A", "B", "C", "D")):
                raise ValueError(f"{filename}: IDs ou gabarito inválidos em {qid!r}.")
            seen.add(qid)
            if (model != origin or not isinstance(question, str) or not question.strip()
                    or not isinstance(prompt, str) or not prompt.strip()):
                raise ValueError(f"{filename}: origem, questão ou prompt inválido em {qid}.")
            inputs[version]["items"].append({
                "question ID": qid, "Revalida ID": rid,
                "prompt_sha256": sha256(prompt.encode("utf-8")),
            })

    original_ids = [row[0] for row in exams["original"]]
    for version, rows in exams.items():
        if [row[0] for row in rows] != original_ids:
            raise ValueError(f"{version}: IDs ou ordem diferentes da prova original.")
    rotation = {"A": "B", "B": "C", "C": "D", "D": "A"}
    for version, rows in exams.items():
        for index, (row, original) in enumerate(zip(rows, exams["original"])):
            if row[0] != original[0] or str(row[1]) != str(original[1]) or row[6] != original[6]:
                raise ValueError(f"{version}: IDs, ordem ou categoria divergem em {row[0]}.")
            expected_key = rotation[original[3]] if version.startswith("shift1") else original[3]
            if row[3] != expected_key:
                raise ValueError(f"{version}: gabarito divergente em {row[0]}.")
            if version.endswith("_e"):
                base_question = exams[version[:-2]][index][2]
                expected = base_question + "\n" + E_OPTION
                if row[2] != expected:
                    raise ValueError(f"{version}: questão difere da variante sem E em {row[0]}.")
            elif alternatives(row[2]) != alternatives(original[2]):
                raise ValueError(f"{version}: alternativas divergentes em {row[0]}.")
    return exams, inputs
