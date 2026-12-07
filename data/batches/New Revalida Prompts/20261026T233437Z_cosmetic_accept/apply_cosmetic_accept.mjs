import fs from 'node:fs/promises';
import path from 'node:path';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const root = '/home/janderson/Documentos/revalida-remake';
const stage = path.join(root, 'data/batches/New Revalida Prompts/20261026T233437Z_cosmetic_accept');
const source = path.join(stage, 'before_update.xlsx');
const patch = JSON.parse(await fs.readFile(path.join(stage, 'accepted_patch.json'), 'utf8'));
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
const sheet = workbook.worksheets.getItemAt(0);
const headers = sheet.getRange('A1:G1').values[0];
const expected = ['question ID', 'Revalida ID', 'original question', 'Original Answer', 'prompt', 'New Question', 'correct_answer'];
if (JSON.stringify(headers) !== JSON.stringify(expected)) throw new Error('Cabeçalhos inesperados');
for (const entry of patch) {
  const values = sheet.getRange(`A${entry.row}:G${entry.row}`).values[0];
  if (values[0] !== entry.question_id || Number(values[1]) !== entry.revalida_id || values[5] || values[6]) {
    throw new Error(`Linha de origem divergente: ${entry.question_id}`);
  }
  sheet.getRange(`F${entry.row}:G${entry.row}`).values = [[entry.question, entry.answer]];
}
workbook.recalculate();
const updated = await SpreadsheetFile.exportXlsx(workbook);
await updated.save(path.join(stage, 'updated.xlsx'));

const grid = sheet.getRange('A1:G86').values;
if (grid.length !== 86 || grid.slice(1).some(row => !row[0] || row[5] == null || row[6] == null)) {
  throw new Error('CSV contém linhas incompletas');
}
const cell = value => {
  const text = value == null ? '' : String(value);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
};
const csv = grid.map(row => row.map(cell).join(',')).join('\n') + '\n';
await fs.writeFile(path.join(stage, 'updated.csv'), csv, 'utf8');
console.log(JSON.stringify({rows: grid.length - 1, accepted: patch.map(x => x.question_id), sheet: sheet.name}));
