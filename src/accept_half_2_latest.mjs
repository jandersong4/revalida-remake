/** Aplica às 11 pendências a última saída estruturalmente válida, sem novo LLM. */
import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const source = path.join(root, 'data/prontos/half_2_prompt.xlsx');
const rawRun = path.join(root, 'data/batches/half_2_prompt/20261113T180010Z_7c33384b');
const policyRun = path.join(root, 'data/batches/half_2_prompt/policy_accept_latest_20261113');
const preview = path.join(root, 'data/prontos/.half_2_policy_preview.png');
const mode = process.argv[2];

function assert(test, message) { if (!test) throw new Error(message); }
function hash(data) { return crypto.createHash('sha256').update(data).digest('hex'); }
function options(question) {
  const normalized = question.replaceAll('\r\n', '\n');
  const markers = [...normalized.matchAll(/^([A-D])\)\s*/gm)];
  assert(markers.map(m => m[1]).join('') === 'ABCD', 'Alternativas A–D inválidas');
  return markers.map((m, i) => normalized.slice(m.index + m[0].length,
    i < 3 ? markers[i + 1].index : normalized.length).trim().replace(/\*([^*\n]+)\*/g, '$1'));
}

const beforeBytes = await fs.readFile(source);
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
const sheet = workbook.worksheets.getItem('Questions');
const matrix = sheet.getRange('A1:H86').values;
assert(matrix.length === 86 && JSON.stringify(matrix[0]) === JSON.stringify([
  'question ID', 'Revalida ID', 'original question', 'Original Answer',
  'partial enunciado', 'prompt', 'New Question', 'correct_answer',
]), 'Cabeçalho ou tamanho inesperado');

if (mode === '--preview') {
  const image = await workbook.render({sheetName: 'Questions', range: 'A1:H10', scale: 1, format: 'png'});
  await fs.writeFile(preview, new Uint8Array(await image.arrayBuffer()));
  console.log(preview);
  process.exit(0);
}
assert(mode === '--apply', 'Use --preview ou --apply');

const review = JSON.parse(await fs.readFile(path.join(rawRun, 'review.json'), 'utf8'));
const pending = matrix.slice(1).filter(r => r[6] == null || r[6] === '').map(r => r[0]);
assert(pending.length === 11 && new Set(pending).size === 11, 'Esperadas 11 questões pendentes');
assert(JSON.stringify(pending.slice().sort()) === JSON.stringify(Object.keys(review.failed).sort()),
  'Pendências não coincidem com a última tentativa');
assert(matrix.slice(1).every(r => (r[6] == null || r[6] === '') === (r[7] == null || r[7] === '')),
  'Questão e gabarito preenchidos parcialmente');

const rawLines = (await fs.readFile(path.join(rawRun, 'output.jsonl'), 'utf8')).trim().split('\n');
const byId = new Map();
for (const line of rawLines) {
  const item = JSON.parse(line);
  assert(!byId.has(item.custom_id), `Resposta duplicada: ${item.custom_id}`);
  byId.set(item.custom_id, item);
}
const selected = [];
for (const cid of pending) {
  const rowIndex = matrix.findIndex((r, i) => i > 0 && r[0] === cid);
  const row = matrix[rowIndex];
  const item = byId.get(cid);
  assert(item && !item.error && item.response?.status_code === 200, `Resposta remota inválida: ${cid}`);
  const choice = item.response.body?.choices?.[0];
  assert(choice?.finish_reason === 'stop' && !choice.message?.refusal, `Resposta incompleta: ${cid}`);
  const parsed = JSON.parse(choice.message.content);
  assert(Object.keys(parsed).length === 1 && typeof parsed.question === 'string' &&
    parsed.question.trim(), `JSON inválido: ${cid}`);
  assert(JSON.stringify(options(parsed.question)) === JSON.stringify(options(row[2])),
    `Alternativas alteradas: ${cid}`);
  assert('ABCD'.includes(row[3]) && row[3].length === 1, `Gabarito inválido: ${cid}`);
  sheet.getRange(`G${rowIndex + 1}:H${rowIndex + 1}`).values = [[parsed.question, row[3]]];
  selected.push({question_id: cid, row: rowIndex + 1,
    question_sha256: hash(Buffer.from(parsed.question, 'utf8')),
    correct_answer: row[3]});
}

await fs.mkdir(policyRun, {recursive: false});
await fs.copyFile(source, path.join(policyRun, 'before_policy.xlsx'));
workbook.recalculate();
const temporary = path.join(policyRun, 'half_2_prompt.writing.xlsx');
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(temporary);
const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(temporary));
const after = reopened.worksheets.getItem('Questions').getRange('A1:H86').values;
assert(after.length === matrix.length, 'Exportação alterou contagem de linhas');
for (let i = 0; i < matrix.length; i++) {
  for (let j = 0; j < 8; j++) {
    if (j === 6 || j === 7) continue;
    assert(after[i][j] === matrix[i][j], `Célula não alvo alterada: ${i + 1},${j + 1}`);
  }
}
assert(after.slice(1).every(r => typeof r[6] === 'string' && r[6].trim() &&
  typeof r[7] === 'string' && 'ABCD'.includes(r[7])), 'Exportação deixou questões pendentes');
const outputBytes = await fs.readFile(temporary);
await fs.rename(temporary, source);
const record = {
  spec: 'Specs/Spec 10.md', selection_rule: 'latest structurally valid response per pending ID',
  fragment_preservation_required: false,
  raw_run: path.relative(root, rawRun),
  raw_output_sha256: hash(await fs.readFile(path.join(rawRun, 'output.jsonl'))),
  input_xlsx_sha256: hash(beforeBytes), output_xlsx_sha256: hash(outputBytes),
  selected,
};
await fs.writeFile(path.join(policyRun, 'selection.json'), JSON.stringify(record, null, 2) + '\n');
console.log(JSON.stringify({output: source, selected: selected.length, policyRun}));
