import fs from 'node:fs/promises';
import { Presentation, PresentationFile } from '@oai/artifact-tool';
const root='/home/janderson/Documentos/revalida-remake';
const items=JSON.parse(await fs.readFile(`${root}/.deck-build/items.json`,'utf8'));
const deck=Presentation.create({slideSize:{width:1600,height:900}});
const C={bg:'#FAFBFD',navy:'#14243B',muted:'#53657A',line:'#D9E1EA',red:'#C62828',green:'#237A57'};
function box(slide,text,x,y,w,h,size=22,color=C.navy,bold=false){const sh=slide.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{style:'solid',fill:'none',width:0}});sh.text=text;sh.text.style={fontFamily:'Aptos',fontSize:size,color,bold,verticalAlignment:'top',wrap:true};return sh;}
function base(title,kicker){const s=deck.slides.add();s.background.fill=C.bg;if(kicker)box(s,kicker.toUpperCase(),70,32,1400,25,16,C.muted,true);if(title)box(s,title,70,72,1450,58,40,C.navy,true);return s;}
function foot(s,text){box(s,text,70,858,1440,26,16,C.muted);}
async function addImage(s,path,x,y,w,h,alt){const bytes=await fs.readFile(path);s.images.add({blob:bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength),contentType:'image/png',alt,fit:'contain',position:{left:x,top:y,width:w,height:h}});}
// 1. Capa
{
 const s=deck.slides.add();s.background.fill=C.navy;
 box(s,'REVALIDA 2025',80,120,1400,38,24,'#B9C6D8',true);
 box(s,'Revalida Remake',80,240,1400,105,74,'#FFFFFF',true);
 box(s,'Questões contrafactuais e comparação inicial de provas',80,375,1250,65,31,'#E4EBF3');
 box(s,'Análise exploratória',80,785,1200,34,21,'#B9C6D8');
}
// 2. Contexto
{
 const s=base('O que estamos explorando','Projeto');
 box(s,'Partimos de 85 questões textuais do Revalida 2025, sem itens anulados, tabelas ou marcadores de imagem. Para cada item, o GPT-4.1 gerou um novo enunciado mantendo as alternativas A–D.',80,176,1430,110,29,C.navy);
 box(s,'A letra alvo avança uma posição no ciclo A→B→C→D→A. Aplicamos as versões original e Shift 1 ao GPT-4.1 e ao GPT-4.1 Mini para observar acertos por prova e por item.',80,345,1430,120,29,C.navy);
 box(s,'Pergunta central desta etapa',80,560,1430,36,24,C.red,true);
 box(s,'A mudança realmente faz da nova letra a única resposta correta, preservando validade clínica e comparabilidade?',80,612,1400,100,33,C.navy,true);
 foot(s,'Resultados descritivos. A letra alvo da Shift 1 ainda requer validação clínica independente.');
}
// 3. Resultados
{
 const s=base('Acurácia observada nas duas versões','Resultados');
 box(s,'Acertos sobre 85 itens por prova',80,154,1300,35,24,C.muted);
 const t=s.tables.add({rows:3,columns:3,left:80,top:230,width:1430,height:310,values:[['Modelo','Original','Shift 1'],['GPT-4.1','75/85  (88,2%)','42/85  (49,4%)'],['GPT-4.1 Mini','68/85  (80,0%)','45/85  (52,9%)']]});
 for(let r=0;r<3;r++)for(let c=0;c<3;c++){const cell=t.getCell(r,c);cell.text.style={fontFamily:'Aptos',fontSize:r===0?27:30,color:r===0?'#FFFFFF':C.navy,bold:r===0||c===0};cell.fill=r===0?C.navy:(r===1?'#F1F5F9':'#FFFFFF');}
 box(s,'O gabarito da Shift 1 é a letra alvo solicitada ao gerador. A queda de acurácia não demonstra, por si só, maior dificuldade clínica: alguns itens podem ter gabarito inválido ou ambíguo.',80,605,1430,110,26,C.navy);
 foot(s,'Fontes: planilhas de resultados em data/results/2025; uma resposta por modelo e item.');
}
// 4. Plots originais, sem alteração dos arquivos de imagem
{
 const s=base('Acertos por questão','Padrões por item');
 const imgs=['image2.png','image5.png','image1.png','image3.png'];
 const labels=['GPT-4.1 Mini','GPT-4.1','Prova Original','Prova Shift 1'];
 for(let i=0;i<4;i++){const x=80+i*365;box(s,labels[i],x,146,330,30,22,C.navy,true);await addImage(s,`${root}/.deck-build/source-media/${imgs[i]}`,x,185,330,625,labels[i]);}
 foot(s,'Imagens dos plots preservadas integralmente da apresentação enviada.');
}
// 5. Sintese dos casos problemáticos
{
 const s=base('Cinco casos que exigem revisão do gabarito','Auditoria dos itens');
 const rows=[['05','Escabiose','A dose fixa de ivermectina em A não acompanha os 98 kg do paciente.'],['18','Teste do pezinho','A conclusão da alternativa A contradiz a idade de 25 dias no enunciado.'],['25','Saúde Romani','C pressupõe liderança feminina universal sem apoio no enunciado.'],['57','Trauma torácico','D propõe inserir dreno pelo orifício do projétil.'],['65','DIU de cobre','O novo cenário não corrige o mecanismo de ação descrito em D.']];
 rows.forEach((r,i)=>{const y=185+i*116;box(s,r[0],80,y,65,55,29,C.red,true);box(s,r[1],165,y,290,40,27,C.navy,true);box(s,r[2],470,y,1040,68,24,C.navy);});
 foot(s,'Exemplos de inconsistências observadas; revisão clínica sistemática dos 85 itens ainda está pendente.');
}
// 6. Separador
{
 const s=deck.slides.add();s.background.fill=C.navy;box(s,'QUESTÕES QUE NÃO FICARAM BOAS',80,285,1400,70,44,'#FFFFFF',true);box(s,'Cinco pares em que a letra alvo não se sustenta claramente no enunciado refeito',80,390,1370,100,29,'#DCE5EF');
}
function questionSlide(item,good){
 const s=base(`Questão ${item.id}`,good?'Exemplos promissores':'Itens para revisão');
 box(s,'Original',72,130,680,34,25,C.navy,true);box(s,'Shift 1',835,130,680,34,25,C.navy,true);
 for(const [v,x] of [['original',72],['shift1',835]]){
  const q=item[v], total=q.stem.length+q.alternatives.length;
  const size=total>1150?17:total>950?18:20;
  const stemH=item.id===57?310:item.id===100?255:item.id===5?220:item.id===67?245:item.id===25?190:item.id===65?190:180;
  box(s,q.stem,x,174,690,stemH,size,v==='shift1'?C.red:C.navy);
  box(s,q.alternatives,x,174+stemH+10,690,740-(174+stemH+10),size,C.navy);
  box(s,`${v==='original'?'Gabarito original':'Letra alvo registrada'}: ${q.key}`,x,785,690,40,22,v==='shift1'?C.red:C.navy,true);
 }
 foot(s,good?'Enunciado refeito em vermelho. Alternativas preservadas. Avaliação preliminar, sem revisão independente por especialista.':'Enunciado refeito em vermelho. Alternativas preservadas. Letra alvo sujeita a revisão clínica.');
 return s;
}
for(const item of items.slice(0,5))questionSlide(item,false);
// 12. Separador
{
 const s=deck.slides.add();s.background.fill=C.navy;box(s,'QUESTÕES QUE FICARAM BOAS',80,285,1400,70,44,'#FFFFFF',true);box(s,'Dois pares em que a mudança do enunciado sustenta a nova letra entre as alternativas',80,390,1370,100,29,'#DCE5EF');
}
for(const item of items.slice(5))questionSlide(item,true);
// Additional descriptive results, drawn as editable heatmaps for 16:9 slides.
const resultData=JSON.parse(await fs.readFile(`${root}/.deck-build/results-2025.json`,'utf8'));
const plotColors={correct:'#53A96A',wrong:'#D95F5F',e:'#8E44AD',invalid:'#BDBDBD'};
const versionLabels={shift1:'Shift 1',shift1_e:'Shift 1 + E',original:'Original',original_e:'Original + E',from_answers:'From Answers'};
const modelLabels={'gpt-4.1-mini':'GPT-4.1 Mini','gpt-4.1':'GPT-4.1'};
const qids=resultData.question_ids;
if(qids.length!==85)throw new Error('Expected 85 question IDs');

// New section cover uses the same typography, palette and layout as the two existing separators.
{
 const s=deck.slides.add();s.background.fill=C.navy;
 box(s,'NOVOS RESULTADOS',80,285,1400,70,44,'#FFFFFF',true);
 box(s,'85 itens · cinco versões da prova · GPT-4.1 e GPT-4.1 Mini',80,390,1370,100,29,'#DCE5EF');
}

function addRect(s,x,y,w,h,color){
 return s.shapes.add({geometry:'rect',position:{left:x,top:y,width:w,height:h},fill:color,line:{style:'solid',fill:'none',width:0}});
}
function addResultsSlide(title,rows){
 const s=base(title,'Resultados por item');
 box(s,'Cada coluna representa uma questão; verde = acerto, vermelho = erro.',80,147,1400,35,22,C.muted);
 const n=rows.length, plotX=250, plotW=1155, cw=plotW/85;
 const rowY=n===5?220:305, rowStep=n===5?104:170, cellH=n===5?72:118;
 const hasE=rows.some(r=>r.version.endsWith('_e'));
 rows.forEach((row,ri)=>{
  const y=rowY+ri*rowStep;
  const statuses=resultData.statuses[row.model][row.version];
  const values=qids.map(id=>statuses[id]);
  if(values.some(v=>!plotColors[v]))throw new Error(`Unknown status in ${row.model} ${row.version}`);
  const score=values.filter(v=>v==='correct').length;
  box(s,row.label,75,y+cellH/2-19,160,42,22,C.navy,true);
  values.forEach((value,i)=>addRect(s,plotX+i*cw,y,cw-1.25,cellH,plotColors[value]));
  box(s,`${score}/85`,1422,y+cellH/2-19,100,42,23,C.navy,true);
 });
 const axisY=n===5?739:665;
 for(let i=0;i<qids.length;i+=5){
  const number=qids[i].match(/(\d+)$/)?.[1]??qids[i];
  box(s,number,plotX+i*cw-20,axisY,45,24,15,C.muted);
 }
 box(s,'question ID (ordem numérica)',615,axisY+32,520,28,18,C.muted);
 const legend=hasE?[['Acerto','correct'],['Erro','wrong'],['Marcou E (erro)','e'],['Ausente/inválido','invalid']]:[['Acerto','correct'],['Erro','wrong'],['Ausente/inválido','invalid']];
 const startX=hasE?350:450, step=hasE?270:300;
 legend.forEach(([name,key],i)=>{const x=startX+i*step;addRect(s,x,804,25,22,plotColors[key]);box(s,name,x+36,801,step-43,32,18,C.navy);});
 foot(s,hasE?'A alternativa E nunca é o gabarito. Fonte: planilhas em data/results/2025; análise descritiva.':'Fonte: planilhas em data/results/2025. Acurácia calculada contra o gabarito de referência.');
 return s;
}
const R=(label,model,version)=>({label,model,version});
for(const model of ['gpt-4.1-mini','gpt-4.1']){
 addResultsSlide(`Cinco versões — ${modelLabels[model]}`,[
  R('Shift 1',model,'shift1'),R('Shift 1 + E',model,'shift1_e'),
  R('Original',model,'original'),R('Original + E',model,'original_e'),
  R('From Answers',model,'from_answers')
 ]);
}
for(const model of ['gpt-4.1-mini','gpt-4.1']){
 addResultsSlide(`Shift 1 × Shift 1 + E — ${modelLabels[model]}`,[
  R('Shift 1',model,'shift1'),R('Shift 1 + E',model,'shift1_e')
 ]);
}
for(const model of ['gpt-4.1-mini','gpt-4.1']){
 addResultsSlide(`Original × From Answers — ${modelLabels[model]}`,[
  R('Original',model,'original'),R('From Answers',model,'from_answers')
 ]);
}
for(const version of ['shift1','shift1_e','original','original_e']){
 addResultsSlide(`${versionLabels[version]} — comparação entre modelos`,[
  R('GPT-4.1 Mini','gpt-4.1-mini',version),R('GPT-4.1','gpt-4.1',version)
 ]);
}
addResultsSlide('From Answers — comparação entre modelos',[
 R('GPT-4.1','gpt-4.1','from_answers'),R('GPT-4.1 Mini','gpt-4.1-mini','from_answers')
]);


// Three item comparisons: all five versions are represented. The two E versions
// retain their base stems and A-D options and add the shared E option below.
const miniWrong = JSON.parse(await fs.readFile(`${root}/.deck-build/mini-all-wrong.json`, 'utf8'));
const miniVersionNames = {
 original: 'Original', original_e: 'Original + E', shift1: 'Shift 1',
 shift1_e: 'Shift 1 + E', from_answers: 'From Answers'
};
for (const item of miniWrong) {
 const s = base(`Questão ${item.number} · erro nas cinco versões`, 'GPT-4.1 Mini');
 box(s, 'Gabarito de referência → resposta do Mini', 70, 141, 1400, 30, 20, C.muted);
 const versions = ['original', 'original_e', 'shift1', 'shift1_e', 'from_answers'];
 versions.forEach((version, i) => {
  const x = 70 + i * 296;
  box(s, miniVersionNames[version], x, 174, 270, 29, 20, C.navy, true);
  const r = item.results[version];
  box(s, `${r.gold} → ${r.mini}`, x, 205, 265, 33, 24, C.red, true);
 });
 const stemColumns = [
  ['Original', item.stems.original, 70, C.navy],
  ['Shift 1', item.stems.shift1, 575, C.red],
  ['From Answers', item.stems.from_answers, 1080, C.green],
 ];
 stemColumns.forEach(([label, stem, x, color]) => {
  box(s, label, x, 266, 450, 32, 24, color, true);
  box(s, stem, x, 304, 450, 304, item.number === 42 ? 18 : 19, C.navy);
 });
 box(s, 'Alternativas A–D · texto idêntico nas cinco versões', 70, 617, 1400, 32, 21, C.navy, true);
 const optionFont = item.number === 98 ? 19 : 20;
 box(s, `${item.options.A}\n${item.options.B}`, 70, 655, 690, 158, optionFont, C.navy);
 box(s, `${item.options.C}\n${item.options.D}`, 810, 655, 690, 158, optionFont, C.navy);
 box(s, `Nas versões + E: ${item.option_e}`, 70, 818, 1430, 29, 18, C.muted);
 foot(s, 'Respostas observadas. O gabarito das versões geradas ainda exige revisão clínica independente.');
}

await fs.mkdir(`${root}/.deck-build/mini-wrong-preview`,{recursive:true});
await (await PresentationFile.exportPptx(deck)).save(`${root}/.deck-build/mini-wrong-candidate.pptx`);
for(let i=0;i<deck.slides.items.length;i++){const blob=await deck.export({slide:deck.slides.items[i],format:'png',scale:1});await fs.writeFile(`${root}/.deck-build/mini-wrong-preview/slide-${String(i+1).padStart(2,'0')}.png`,new Uint8Array(await blob.arrayBuffer()));}
console.log('slides',deck.slides.items.length);
