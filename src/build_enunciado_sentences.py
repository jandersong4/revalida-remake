"""Validate sentence annotations or apply the Spec 8 alignment to the pilot."""

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from importlib.metadata import version
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from src.datasets import HISTORICAL, PILOT, source_path, source_rows

SENTENCES = 'enunciado__sentences'
COUNT = 'enunciado__sentences_count'
MODEL = 'portuguese-porttinari-ud-2.17-251125'
TOKENIZER_RELEASE = 'https://hdl.handle.net/11234/1-6046'
SENT_ID = re.compile(r'# sent_id = revalida_(\d{4})_q(\d+)-s(\d+)')
TEXT_PREFIX = '# text = '
SOURCE_CHARS = re.compile(r'\[image_box\]|\S')
SEGMENT_PROVENANCE = Path('data/provenance/sample_questions/sentence_segments')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact(text):
    return ''.join(text.split())


def align(stem, sentences):
    characters = [match for match in SOURCE_CHARS.finditer(stem) if match[0] != '[image_box]']
    positions = [match.end() for match in characters]
    normalized = [compact(s) for s in sentences]
    if not positions or not all(normalized) or not ''.join(normalized).startswith(''.join(match[0] for match in characters)):
        raise ValueError('Enunciado do CSV diverge do prefixo textual do CoNLL-U.')
    end = len(positions)
    boundaries = [0]
    count = 0
    for sentence in normalized:
        count += len(sentence)
        if count >= end:
            break
        boundaries.append(positions[count - 1])
    boundaries.append(len(stem))
    return [stem[a:b] for a, b in zip(boundaries, boundaries[1:])]


def read_conllu(path, year):
    groups = defaultdict(list)
    pending = None
    text = path.read_text(encoding='utf-8')
    if f'# udpipe_model = {MODEL}' not in text.splitlines()[:5]:
        raise ValueError(f'Modelo UDPipe divergente: {path}.')
    for line in text.splitlines():
        match = SENT_ID.fullmatch(line)
        if match:
            if pending is not None or match[1] != year:
                raise ValueError(f'ID de sentença inconsistente: {line}')
            pending = int(match[2]), int(match[3])
        elif line.startswith(TEXT_PREFIX):
            if pending is None:
                raise ValueError(f'Sentença sem ID em {path}.')
            number, position = pending
            if position != len(groups[number]) + 1:
                raise ValueError(f'Numeração de sentença descontínua: {year}/{number}/{position}.')
            groups[number].append(line[len(TEXT_PREFIX):])
            pending = None
    if pending is not None:
        raise ValueError(f'Última sentença sem texto em {path}.')
    return groups


def validate_row(row):
    value, count = row[SENTENCES], row[COUNT]
    if not value and not count:
        return False
    parts = json.loads(value)
    if (not isinstance(parts, list) or not parts
            or not all(isinstance(s, str) and s.strip() for s in parts)
            or ''.join(parts) != row['enunciado'] or str(len(parts)) != count):
        raise ValueError(f"Segmentação inconsistente: {row['question_id']}")
    return True


def plan(root, rows, reparsed=None):
    years = {r['revalida_id'] for r in rows}
    paths = {year: root / 'data' / f'Frases_prova_{year}.conllu' for year in sorted(years)}
    annotations = {year: read_conllu(path, year) for year, path in paths.items()}
    extra = json.loads(reparsed.read_text(encoding='utf-8')) if reparsed else {}
    changes, discrepancies = {}, {}
    sources = {}
    for row in rows:
        cid, year = row['question_id'], row['revalida_id']
        has_annotation = validate_row(row)
        try:
            if cid in extra:
                parsed = extra[cid]
                stem_hash = hashlib.sha256(row['enunciado'].encode()).hexdigest()
                if parsed['enunciado_sha256'] != stem_hash or parsed['model'] != MODEL:
                    raise ValueError('Modelo ou hash do enunciado reprocessado diverge.')
                sentences = [line[len(TEXT_PREFIX):] for line in parsed['result'].splitlines()
                             if line.startswith(TEXT_PREFIX)]
                origin = str(reparsed.relative_to(root))
            else:
                sentences = annotations[year].get(int(row['question_number']), [])
                origin = str(paths[year].relative_to(root))
            if not sentences:
                raise ValueError('Questão sem sentenças no CoNLL-U.')
            pieces = align(row['enunciado'], sentences)
        except ValueError as error:
            discrepancies[cid] = str(error)
            continue
        if has_annotation:
            if json.loads(row[SENTENCES]) != pieces:
                raise ValueError(f'Array existente diverge das fronteiras do parser: {cid}.')
            continue
        changes[cid] = pieces
        sources[cid] = origin
    return changes, discrepancies, sources, list(paths.values()) + ([reparsed] if reparsed else [])


def reparse_local(root, rows, discrepancies, tokenizer_path):
    from ufal.udpipe import Model, OutputFormat, ProcessingError, Sentence

    model = Model.load(str(tokenizer_path))
    if model is None:
        raise ValueError(f'Tokenizador inválido: {tokenizer_path}.')
    results = {}
    tokenizer_sha = sha256(tokenizer_path)
    for row in rows:
        cid, stem = row['question ID'], row['enunciado']
        if cid not in discrepancies:
            continue
        tokenizer = model.newTokenizer('')
        if tokenizer is None:
            raise ValueError('O modelo local não expõe um tokenizador.')
        error = ProcessingError()
        sentence = Sentence()
        writer = OutputFormat.newConlluOutputFormat()
        tokenizer.setText(stem)
        result = []
        while tokenizer.nextSentence(sentence, error):
            result.append(writer.writeSentence(sentence))
        if error.occurred():
            raise ValueError(f'{cid}: {error.message}')
        conllu = ''.join(result) + writer.finishDocument()
        sentences = [line[len(TEXT_PREFIX):] for line in conllu.splitlines()
                     if line.startswith(TEXT_PREFIX)]
        align(stem, sentences)
        results[cid] = {
            'model': MODEL, 'tokenizer_sha256': tokenizer_sha,
            'tokenizer_release': TOKENIZER_RELEASE, 'tokenizer_file': 'pt_porttinari.tokenizer',
            'ufal_udpipe_version': version('ufal.udpipe'),
            'enunciado_sha256': hashlib.sha256(stem.encode()).hexdigest(),
            'result': conllu,
        }
    supplement = root / SEGMENT_PROVENANCE / f'local_udpipe_{tokenizer_sha[:12]}.json'
    supplement.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(results, ensure_ascii=False, indent=2) + '\n'
    if supplement.is_file():
        if supplement.read_text(encoding='utf-8') != content:
            raise ValueError(f'Reprocessamento diverge do registro existente: {supplement}.')
    else:
        with supplement.open('x', encoding='utf-8') as stream:
            stream.write(content)
    return supplement


def update(root, rows, changes, discrepancies, sources, inputs):
    cp, xp = source_path(root, PILOT), source_path(root, PILOT, 'xlsx')
    before = {'csv': sha256(cp), 'xlsx': sha256(xp)}
    changed_rows = []
    for row in rows:
        cid = row['question ID']
        if not cid or row['question_id'] != cid or row['Revalida ID'] != row['revalida_id']:
            raise ValueError(f'IDs inválidos: {cid}.')
        parts = changes.get(cid)
        updated = ({**row, SENTENCES: json.dumps(parts, ensure_ascii=False), COUNT: str(len(parts))}
                   if parts else row)
        validate_row(updated)
        changed_rows.append(updated)

    provenance = root / SEGMENT_PROVENANCE / before['csv']
    provenance.mkdir(parents=True, exist_ok=True)
    for path, ext in ((cp, 'csv'), (xp, 'xlsx')):
        snapshot = provenance / f'before.{ext}'
        if not snapshot.exists():
            shutil.copy2(path, snapshot)
        if sha256(snapshot) != before[ext]:
            raise ValueError(f'Cópia anterior divergente: {snapshot}.')
    with TemporaryDirectory(dir=root / 'data/tmp', prefix='sentences-') as directory:
        staged_csv, staged_xlsx = Path(directory) / cp.name, Path(directory) / xp.name
        with staged_csv.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(changed_rows)
        if source_rows(staged_csv) != changed_rows:
            raise ValueError('CSV reaberto diverge dos valores preparados.')
        wb = load_workbook(xp)
        try:
            ws = wb['Sheet1']
            old = list(ws.values)
            headers = list(old[0])
            if headers != list(rows[0]) or len(old) != len(rows) + 1:
                raise ValueError('Esquema ou número de linhas do XLSX diverge do CSV.')
            index = {name: i for i, name in enumerate(headers)}
            expected_xlsx = [old[0]]
            for row_no, (before_row, updated, values) in enumerate(zip(rows, changed_rows, old[1:]), 2):
                for field in ('question ID', 'Revalida ID', 'enunciado', SENTENCES, COUNT):
                    actual = values[index[field]]
                    if ('' if actual is None else str(actual)) != before_row[field]:
                        raise ValueError(f'CSV e XLSX divergem em {field}: linha {row_no}.')
                if updated['question ID'] in changes:
                    ws.cell(row_no, index[SENTENCES] + 1, updated[SENTENCES])
                    ws.cell(row_no, index[COUNT] + 1, int(updated[COUNT]))
                    values = tuple(ws.cell(row_no, col).value for col in range(1, len(headers)+1))
                expected_xlsx.append(values)
            wb.save(staged_xlsx)
        finally:
            wb.close()
        check = load_workbook(staged_xlsx, read_only=True)
        try:
            if list(check['Sheet1'].values) != expected_xlsx:
                raise ValueError('XLSX reaberto diverge dos valores preparados.')
        finally:
            check.close()
        if sha256(cp) != before['csv'] or sha256(xp) != before['xlsx']:
            raise RuntimeError('As fontes mudaram durante a preparação.')
        after = {'csv': sha256(staged_csv), 'xlsx': sha256(staged_xlsx)}
        record = {
            'dataset': PILOT, 'created_at_utc': datetime.now(timezone.utc).isoformat(),
            'spec': 'Specs/Spec 8.md', 'model': MODEL,
            'sha256_before': before, 'sha256_after': after,
            'sources_sha256': {str(p.relative_to(root)): sha256(p) for p in inputs},
            'segments_added': {cid: {'count': len(parts), 'source': sources[cid]}
                               for cid, parts in changes.items()},
            'pending': discrepancies,
        }
        pending_record = Path(directory) / 'manifest.json'
        pending_record.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(staged_csv, cp)
        try:
            os.replace(staged_xlsx, xp)
            os.replace(pending_record, provenance / 'manifest.json')
        except OSError:
            shutil.copy2(provenance / 'before.csv', cp)
            shutil.copy2(provenance / 'before.xlsx', xp)
            raise
    return provenance / 'manifest.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=(PILOT, HISTORICAL), default=PILOT)
    parser.add_argument('--apply', action='store_true', help='preencher os itens alinhados no CSV e XLSX do piloto')
    parser.add_argument('--check-conllu', action='store_true', help='conferir alinhamento antes de gravar')
    parser.add_argument('--reparsed', type=Path, help='respostas CoNLL-U reprocessadas com o texto literal do sample')
    parser.add_argument('--local-tokenizer', type=Path,
                        help='tokenizador oficial pt_porttinari.tokenizer para reprocessamento local')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.apply and args.dataset != PILOT:
        parser.error('--apply requer o dataset sample_questions.')
    rows = source_rows(source_path(root, args.dataset))
    pending = [row['question ID'] if 'question ID' in row else row['question_id']
               for row in rows if not validate_row(row)]
    result = {'dataset': args.dataset, 'ready': len(rows) - len(pending), 'pending': pending}
    if args.local_tokenizer and (not args.apply or args.reparsed):
        parser.error('--local-tokenizer requer --apply e uso exclusivo de --reparsed.')
    if args.check_conllu or args.apply:
        reparsed = args.reparsed.resolve() if args.reparsed else None
        changes, discrepancies, sources, inputs = plan(root, rows, reparsed)
        if args.local_tokenizer and discrepancies:
            reparsed = reparse_local(root, rows, discrepancies, args.local_tokenizer)
            changes, discrepancies, sources, inputs = plan(root, rows, reparsed)
        result.update(alignable=len(changes), discrepancies=discrepancies,
                      counts=Counter(len(parts) for parts in changes.values()))
        if args.apply and changes:
            result['manifest'] = str(update(root, rows, changes, discrepancies, sources, inputs))
            result['ready'] += len(changes)
            result['pending'] = [cid for cid in pending if cid not in changes]
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
