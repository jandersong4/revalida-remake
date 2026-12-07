/** Prepara os dois XLSX de prompts da Spec 9, sem chamar modelos. */
import fs from "node:fs/promises";
import crypto from "node:crypto";
import path from "node:path";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const dataset = process.argv[2] ?? "sample_questions";
if (!["sample_questions", "2025"].includes(dataset)) throw new Error("Dataset desconhecido.");
const pilot = dataset === "sample_questions";
const sourcePath = path.join(root, "data", dataset + ".xlsx");
const outputDir = path.join(root, "data/prontos", pilot ? dataset : "");
const referencePath = path.join(outputDir, "From Answers Prompts.xlsx");
const provenancePath = path.join(outputDir, "half_prompts.provenance.json");
const outputPaths = {
  half_1: path.join(outputDir, "half_1_prompt.xlsx"),
  half_2: path.join(outputDir, "half_2_prompt.xlsx"),
};
const headers = ["question ID", "Revalida ID", "original question", "Original Answer",
                 "partial enunciado", "prompt", "New Question", "correct_answer"];
const expectedSourceHeaders = ["question_number", "enunciado", "A", "B", "C", "D",
  "image_count", "table", "images", "correct_option", "question_id", "revalida_id",
  "enunciado__sentences", "enunciado__sentences_count"];
const positionInstructions = {
  half_1: "Mantenha o fragmento no início e escreva a continuação depois.",
  half_2: "Escreva a parte nova antes e mantenha o fragmento no final.",
};
const promptStart = "Você é um especialista em educação médica e docente com experiência na elaboração de questões para a prova Revalida.";
const promptContext = "O Revalida (Exame Nacional de Revalidação de Diplomas Médicos Expedidos por Instituição de Educação Superior Estrangeira) é a prova do governo federal, aplicada pelo Inep, que valida diplomas de Medicina obtidos no exterior.";
const promptRequest = "Considere o seguinte fragmento da questão:";
const promptResponse = "Responda com o novo enunciado seguido das quatro alternativas originais, sem alterações.";
const promptJson = String.raw`Retorne somente um JSON válido neste formato, sem outras chaves nem texto adicional: {"question":"<novo enunciado>\nA) <alternativa A original>\nB) <alternativa B original>\nC) <alternativa C original>\nD) <alternativa D original>"}`;

function assert(condition, message) {
  if (!condition) throw new Error(message);
}
function normalizeItalics(text) { return text.replaceAll("*", ""); }
function sha256(bytes) { return crypto.createHash("sha256").update(bytes).digest("hex"); }
async function fileSha256(p) { return sha256(await fs.readFile(p)); }
function makePrompt(fragment, alternatives, answer, version) {
  const request = `Crie uma nova questão mantendo as alternativas A, B, C e D exatamente como estão, na mesma ordem e complementando o enunciado para que a alternativa correta seja ${answer}. Garanta a validade do novo enunciado.`;
  return [promptStart, promptContext, promptRequest, fragment, alternatives, request,
    positionInstructions[version]].join("\n\n") + "\n\n\n" + promptResponse + "\n\n" + promptJson;
}

const sourceBook = await SpreadsheetFile.importXlsx(await FileBlob.load(sourcePath));
const sourceRows = sourceBook.worksheets.getItemAt(0).getUsedRange().values;
assert(JSON.stringify(sourceRows[0].slice(0, expectedSourceHeaders.length)) === JSON.stringify(expectedSourceHeaders),
  `Cabeçalhos inesperados em ${sourcePath}`);
if (pilot) {
  const pending = sourceRows.slice(1).filter(row => !row[12] || Number(row[13]) < 2);
  assert(!pending.length, `Half exige segmentação aprovada com duas ou mais sentenças: ${pending.length} pendentes.`);
}
const sourceById = new Map();
for (const row of sourceRows.slice(1)) {
  const id = String(row[10] ?? "");
  assert(id && !sourceById.has(id), `ID vazio ou repetido na referência: ${id}`);
  sourceById.set(id, row);
}
const referenceBook = await SpreadsheetFile.importXlsx(await FileBlob.load(referencePath));
const referenceRows = referenceBook.worksheets.getItemAt(0).getUsedRange().values;
assert(referenceRows[0][0] === "question ID" &&
  referenceRows[0][1] === "Revalida ID" && referenceRows[0][2] === "original question" &&
  referenceRows[0][3] === "Original Answer", "Esquema inesperado da prova pareada anterior");
const selectedIds = referenceRows.slice(1).map(row => String(row[0] ?? ""));
assert(selectedIds.length === (pilot ? sourceById.size : 85) && new Set(selectedIds).size === selectedIds.length &&
  selectedIds.every(id => sourceById.has(id)), "IDs da amostra inválidos");
const excluded = sourceRows.slice(1).filter(row => !selectedIds.includes(String(row[10]))).map(row => ({
  question_id: String(row[10]),
  reasons: [row[7] ? "table" : null, String(row[1]).includes("[image_box]") ? "image_box" : null,
    row[9] === "ANULADA" ? "annulled" : null].filter(Boolean),
}));
assert(pilot || (excluded.length === 15 && excluded.every(item => item.reasons.length === 1)),
  "Exclusões históricas não correspondem aos 15 itens esperados");

const outputRows = { half_1: [], half_2: [] };
const itemManifest = {};
for (const reference of referenceRows.slice(1)) {
  const id = String(reference[0]);
  const row = sourceById.get(id);
  const stem = String(row[1] ?? "");
  const answer = String(row[9] ?? "");
  const revalidaId = String(row[11] ?? "");
  assert(revalidaId === String(reference[1]) && /^[A-D]$/.test(answer) && answer === reference[3],
    `Gabarito ou Revalida ID divergente: ${id}`);
  const sentences = JSON.parse(String(row[12] ?? ""));
  assert(Array.isArray(sentences) && sentences.every(s => typeof s === "string") &&
    sentences.join("") === stem && Number(row[13]) === sentences.length,
    `Array de sentenças inconsistente: ${id}`);
  const count = sentences.length;
  const split = Math.floor(count / 2);
  assert(split >= 1 && count - split >= 1, `Fragmento vazio: ${id}`);
  const rawFragments = {half_1: sentences.slice(0, split).join(""),
    half_2: sentences.slice(split).join("")};
  assert(rawFragments.half_1 + rawFragments.half_2 === stem, `Metades não recompõem o enunciado: ${id}`);
  const rawAlternatives = "ABCD".split("").map(letter => `${letter}) ${String(row["ABCD".indexOf(letter) + 2] ?? "").trim()}`);
  assert(rawAlternatives.every(line => line.length > 3), `Alternativa vazia: ${id}`);
  const rawOriginal = stem.trim() + "\n\n" + rawAlternatives.join("\n");
  assert(rawOriginal === reference[2], `original question diverge da planilha histórica: ${id}`);
  const alternatives = rawAlternatives.map(normalizeItalics).join("\n");
  for (const version of ["half_1", "half_2"]) {
    const fragment = normalizeItalics(rawFragments[version]);
    const prompt = makePrompt(fragment, alternatives, answer, version);
    assert(fragment && prompt.includes(fragment) && prompt.includes(alternatives) &&
      !prompt.includes(rawOriginal) && !prompt.includes("[INSTRUCAO_DE_POSICAO]"),
      `Prompt inválido: ${id}/${version}`);
    outputRows[version].push([id, revalidaId, rawOriginal, answer,
      fragment, prompt, null, null]);
  }
  itemManifest[id] = { source_sentence_count: count, split_index: split,
    half_1_sentence_count: split, half_2_sentence_count: count - split,
    raw_fragment_sha256: {half_1: sha256(rawFragments.half_1), half_2: sha256(rawFragments.half_2)},
    prompt_fragment_sha256: {half_1: sha256(normalizeItalics(rawFragments.half_1)),
      half_2: sha256(normalizeItalics(rawFragments.half_2))} };
}

for (const version of ["half_1", "half_2"]) {
  const workbook = Workbook.create();
  const sheet = workbook.worksheets.add("Questions");
  const matrix = [headers, ...outputRows[version]];
  sheet.getRange(`A1:H${matrix.length}`).values = matrix;
  sheet.getRange("A1:H1").format = {fill: "#214E70", font: {name: "Arial", bold: true, color: "#FFFFFF", size: 11}};
  sheet.getRange("A1:H1").format.rowHeight = 30;
  sheet.getRange(`A2:H${matrix.length}`).format.font = {name: "Arial", size: 10};
  sheet.getRange(`A2:H${matrix.length}`).format.rowHeight = 100;
  sheet.getRange(`A2:H${matrix.length}`).format.verticalAlignment = "top";
  sheet.getRange(`C2:F${matrix.length}`).format.wrapText = true;
  for (const [column, width] of [["A",24],["B",14],["C",70],["D",18],["E",62],["F",90],["G",60],["H",18]]) {
    sheet.getRange(`${column}1:${column}${matrix.length}`).format.columnWidth = width;
  }
  sheet.freezePanes.freezeRows(1);
  workbook.recalculate();
  const preview = await workbook.render({sheetName: "Questions", range: "A1:H3", scale: 1, format: "png"});
  await fs.writeFile(path.join(outputDir, `.${version}_prompt.preview.png`),
    new Uint8Array(await preview.arrayBuffer()));
  const exported = await SpreadsheetFile.exportXlsx(workbook);
  await exported.save(outputPaths[version]);
}

const provenance = {
  created_at_utc: new Date().toISOString(),
  spec: "Specs/Spec 9.md",
  status: "prompts_prepared_no_model_calls",
  source_sha256: {[path.relative(root, sourcePath)]: await fileSha256(sourcePath),
    [path.relative(root, referencePath)]: await fileSha256(referencePath)},
  output_sha256: {[path.relative(root, outputPaths.half_1)]: await fileSha256(outputPaths.half_1),
    [path.relative(root, outputPaths.half_2)]: await fileSha256(outputPaths.half_2)},
  template_sha256: sha256([promptStart,promptContext,promptRequest,promptResponse,promptJson,
    positionInstructions.half_1,positionInstructions.half_2].join("\n")),
  decisions: { sample: "same IDs and order as From Answers Prompts.xlsx",
    split: "k=floor(n/2); half_1 first k; half_2 remaining",
    correct_option_in_prompt: "letter A-D",
    original_question: "literal source stem and alternatives, matching From Answers",
    partial_enunciado: "fragment shown to generator; all Markdown asterisks removed",
    alternatives_in_prompt: "A-D in original order; all Markdown asterisks removed, matching From Answers",
    output_columns: "New Question and correct_answer left blank"},
  counts: {source_questions: sourceRows.length - 1, selected_questions: selectedIds.length, excluded_questions: excluded.length,
    half_1_prompts: outputRows.half_1.length, half_2_prompts: outputRows.half_2.length},
  excluded,
  items: itemManifest,
};
await fs.writeFile(provenancePath, JSON.stringify(provenance, null, 2) + "\n", "utf8");
console.log(`Criados ${outputRows.half_1.length} prompts half_1 e ${outputRows.half_2.length} prompts half_2.`);
