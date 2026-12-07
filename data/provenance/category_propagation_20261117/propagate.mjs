import fs from 'node:fs/promises';
import path from 'node:path';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const files = JSON.parse(await fs.readFile('tmp/category_propagation/files.json', 'utf8'));
const categories = JSON.parse(await fs.readFile('tmp/category_propagation/mapping.json', 'utf8'));
const stage = 'tmp/category_propagation/staged';
for (let i = 0; i < files.length; i++) {
  const source = files[i];
  const wb = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
  const sheet = wb.worksheets.getItem('Questions');
  const isResult = source.startsWith('data/results/2025/');
  const lastColumn = isResult ? 'I' : 'F';
  const addedColumn = isResult ? 'J' : 'G';
  const lastHeader = sheet.getRange(`${lastColumn}1`).values[0][0];
  const expectedHeader = isResult ? 'Version' : 'model';
  if (lastHeader !== expectedHeader || sheet.getRange(`${addedColumn}1`).values[0][0] !== null) {
    throw new Error(`Cabeçalho inesperado em ${source}`);
  }
  const ids = sheet.getRange('A2:A86').values.map(row => String(row[0] ?? ''));
  if (ids.length !== 85 || new Set(ids).size !== 85 || ids.some(id => !categories[id])) {
    throw new Error(`IDs inválidos em ${source}`);
  }
  sheet.getRange(`${addedColumn}1`).copyFrom(sheet.getRange(`${lastColumn}1`), 'all');
  sheet.getRange(`${addedColumn}1`).values = [['categoria']];
  sheet.getRange(`${addedColumn}2:${addedColumn}86`).values = ids.map(id => [categories[id]]);
  sheet.getRange(`${addedColumn}1`).format.columnWidth = 34;
  wb.recalculate();
  if (i === 0 || (isResult && i === 7)) {
    const preview = await wb.render({sheetName:'Questions',range:`A1:${addedColumn}5`,scale:1,format:'png'});
    await fs.writeFile(`tmp/category_propagation/after_${isResult ? 'result' : 'teacher'}.png`,new Uint8Array(await preview.arrayBuffer()));
  }
  const destination = path.join(stage, source);
  await fs.mkdir(path.dirname(destination), {recursive:true});
  const blob = await SpreadsheetFile.exportXlsx(wb);
  await blob.save(destination);
  console.log(`${i + 1}/${files.length} ${source}`);
}
