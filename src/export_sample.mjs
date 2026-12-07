import fs from "node:fs/promises";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const books = JSON.parse(await fs.readFile("books.json", "utf8"));
for (const [name, { headers, rows, sheet }] of Object.entries(books)) {
  const workbook = Workbook.create();
  const worksheet = workbook.worksheets.add(sheet);
  worksheet.getRangeByIndexes(0, 0, rows.length + 1, headers.length).values = [headers, ...rows];
  worksheet.getRangeByIndexes(0, 0, 1, headers.length).format = {
    fill: "#214E70", font: { bold: true, color: "#FFFFFF" },
  };
  worksheet.freezePanes.freezeRows(1);
  const widths = { enunciado: 70, question: 73, prompt: 85, enunciado__sentences: 65 };
  const wrapped = new Set([...Object.keys(widths), "A", "B", "C", "D"]);
  for (const [index, header] of headers.entries()) {
    const column = worksheet.getRangeByIndexes(0, index, rows.length + 1, 1);
    column.format.columnWidth = widths[header] ?? (wrapped.has(header) ? 29 : Math.max(16, header.length + 3));
    if (wrapped.has(header)) {
      worksheet.getRangeByIndexes(1, index, rows.length, 1).format.wrapText = true;
    }
  }
  const body = worksheet.getRangeByIndexes(1, 0, rows.length, headers.length);
  body.format.verticalAlignment = "top";
  body.format.autofitRows();
  // Excel caps the height of a row. The entire literal stays in the cell.
  for (const [index] of rows.entries()) {
    const row = worksheet.getRangeByIndexes(index + 1, 0, 1, headers.length);
    if (row.format.rowHeight > 409) row.format.rowHeight = 409;
  }
  const preview = await workbook.render({
    sheetName: sheet, range: "A1:F3", scale: 0.85, format: "png",
  });
  await fs.writeFile(name + ".png", new Uint8Array(await preview.arrayBuffer()));
  const output = await SpreadsheetFile.exportXlsx(workbook);
  await output.save(name);
}
