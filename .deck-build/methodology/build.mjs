import fs from 'node:fs/promises';
import crypto from 'node:crypto';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { Presentation, PresentationFile } from '@oai/artifact-tool';
import { finalizePresentation } from '/home/janderson/.codex/plugins/cache/openai-primary-runtime/presentations/26.1105.12137/skills/presentations/container_tools/artifact_tool_utils.mjs';

const root = '/home/janderson/Documentos/revalida-remake';
const outDir = `${root}/.deck-build/methodology`;
const refDeck = `${root}/slides/Revalida_Remake_apresentacao_novos_resultados.pptx`;
const finalPath = `${root}/slides/Revalida_Remake_entrega_parcial_metodologia.pptx`;
const plot = JSON.parse(await fs.readFile(`${outDir}/plot-data.json`, 'utf8'));
if ([plot.original,plot.shift1,plot.from_answers].some(d=>d.ids.length!==85) ||
    [plot.shift1,plot.from_answers].some(d=>d.ids.some((id,i)=>id!==plot.original.ids[i]))) {
  throw new Error('Os 85 IDs de Original, Shift 1 e From Answers não estão alinhados.');
}

const deck = Presentation.create({ slideSize: { width: 1600, height: 900 } });
const C = { bg: '#FAFBFD', navy: '#14243B', muted: '#53657A', line: '#D9E1EA', red: '#C62828', green: '#237A57', greenCell: '#53A96A', redCell: '#D95F5F', pale: '#F1F5F9', white: '#FFFFFF' };
function txt(s, text, x, y, w, h, size=25, color=C.navy, bold=false) {
  const z=s.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{style:'solid',fill:'none',width:0}});
  z.text=text; z.text.style={fontFamily:'Aptos',fontSize:size,color,bold,verticalAlignment:'top',wrap:true}; return z;
}
function rect(s,x,y,w,h,color) { return s.shapes.add({geometry:'rect',position:{left:x,top:y,width:w,height:h},fill:color,line:{style:'solid',fill:'none',width:0}}); }
function base(title,kicker,num) {
  const s=deck.slides.add();s.background.fill=C.bg;
  txt(s,kicker.toUpperCase(),70,32,1300,25,16,C.muted,true);
  txt(s,title,70,72,1450,62,40,C.navy,true);
  txt(s,String(num).padStart(2,'0'),1470,36,80,25,16,C.muted);
  return s;
}
function foot(s,text) { txt(s,text,70,854,1450,34,16,C.muted); }
function notes(s,secs,body,source) { s.speakerNotes.text=`Tempo sugerido: ${secs}s.\n\n${body}\n\nFontes: ${source}`; }

// 1 — capa
{
  const s=deck.slides.add();s.background.fill=C.navy;
  txt(s,'REVALIDA REMAKE · ENTREGA PARCIAL',80,118,1420,42,24,'#B9C6D8',true);
  txt(s,'LLMs em via de mão dupla',80,240,1420,105,70,C.white,true);
  txt(s,'Gerar questões, responder questões e medir o que isso revela',80,390,1370,100,31,'#E4EBF3');
  txt(s,'Metodologia · 10 minutos',80,785,1200,34,21,'#B9C6D8');
  notes(s,20,'Apresente a ideia geral: avaliar modelos nas duas direções, produzindo e respondendo questões médicas. O foco da entrega parcial é explicitar construto, desenho, métricas e plano de análise.', 'RoteiroSlideMetodologia.md; EspecificaçãoDoProjeto.md.');
}

// 2 — recapitulação: construto e via de mão dupla
{
  const s=base('Avaliar LLMs em via de mão dupla','Projeto e objetivos',2);
  txt(s,'Responder',84,195,590,54,33,C.navy,true);
  txt(s,'Escolher uma alternativa pode refletir conhecimento, reconhecimento de padrão ou chute.',84,255,600,126,27,C.navy);
  txt(s,'Gerar',850,195,590,54,33,C.red,true);
  txt(s,'Criar um enunciado para uma resposta-alvo exige selecionar e reorganizar informação clínica.',850,255,600,150,27,C.navy);
  rect(s,780,196,2,225,C.line);
  txt(s,'Construto proposto',84,465,500,38,24,C.red,true);
  txt(s,'Capacidade de manipular informação médica sob restrições para construir uma questão com uma única melhor resposta.',84,520,1385,138,33,C.navy,true);
  txt(s,'Hipótese: gerar uma boa questão fornece evidência adicional de compreensão — desde que a qualidade clínica seja verificada.',84,715,1390,85,25,C.muted);
  foot(s,'Geradores produzem itens; outros LLMs os respondem. A psicometria orienta a interpretação conjunta.');
  notes(s,75,'A premissa é que acertar uma questão de múltipla escolha pode envolver padrões ou chute. Ao gerar um contrafactual, o modelo precisa manipular o caso para tornar uma alternativa específica correta. Isso pode revelar capacidade mais profunda, mas a geração fluente não prova compreensão. O construto é a manipulação de informação clínica sob restrições, com validade da resposta única. Usaremos modelos geradores e respondentes e ferramentas da psicometria para analisar os resultados.', 'AI Measurement Science, caps. 1 e 3; RoteiroSlideMetodologia.md.');
}

// 3 — fontes de dados
{
  const s=base('O Revalida e o corpus do projeto','Fontes de dados',3);
  txt(s,'Revalida',80,185,560,53,33,C.navy,true);
  txt(s,'Exame federal aplicado pelo Inep para revalidar diplomas de Medicina obtidos no exterior.',80,250,650,140,28,C.navy);
  rect(s,790,190,2,243,C.line);
  txt(s,'≈ 1.300',860,185,570,92,66,C.red,true);
  txt(s,'questões disponíveis para a expansão do estudo',860,288,560,100,27,C.navy);
  rect(s,80,477,1400,2,C.line);
  txt(s,'Piloto de 2025',80,525,520,40,25,C.red,true);
  txt(s,'100 questões na fonte local',80,585,640,63,32,C.navy,true);
  txt(s,'85 itens textuais nas cinco versões',800,585,640,63,32,C.navy,true);
  txt(s,'Excluídos: itens com imagem, tabela ou anulados.',80,695,1380,55,25,C.muted);
  foot(s,'O corpus amplo ainda precisa de caracterização por ano, formato, duplicatas e gabarito.');
  notes(s,55,'Defina o Revalida como o exame do Inep para revalidação de diplomas médicos estrangeiros. O projeto dispõe, segundo o acervo informado, de aproximadamente 1.300 questões para expansão. No repositório atual, a fonte de 2025 tem 100 questões; o piloto usa 85 itens textuais após excluir imagens, tabelas e anuladas. A composição e a proveniência da coleção ampla ainda precisam ser documentadas antes da análise.', 'Informação do pesquisador sobre o acervo amplo; data/2025.csv; data/tests/2025; AI Measurement Science, caps. 1 e 2.');
}

// 4 — metodologia: versões
{
  const s=base('Cinco versões pareadas da prova','Metodologia',4);
  const rows=[['Original','Questão humana com A–D.'],['Original + E','Original acrescida de “Nenhuma das alternativas anteriores está correta”.'],['Shift 1','Novo enunciado para deslocar o gabarito em A→B→C→D→A.'],['Shift 1 + E','Shift 1 acrescida da alternativa E.'],['From Answers','Novo enunciado gerado só a partir de A–D e do gabarito original.']];
  rows.forEach(([name,desc],i)=>{const y=168+i*124;rect(s,80,y+8,8,81,(i===1||i===3)?C.red:C.navy);txt(s,name,108,y,355,85,27,C.navy,true);txt(s,desc,500,y,990,86,25,C.navy);if(i<4)rect(s,80,y+105,1400,1,C.line);});
  txt(s,'Mesmo ID em todas as versões. E nunca é o gabarito; Shift 1 ainda requer revisão clínica.',80,790,1430,52,22,C.red,true);
  foot(s,'O pareamento permite comparar respostas de um mesmo item sob transformações distintas.');
  notes(s,65,'As cinco versões formam condições pareadas por question ID. A versão E vem sempre depois daquela da qual deriva. Na Shift 1, o gerador recebe uma letra-alvo e preserva as alternativas; na From Answers, recebe apenas alternativas e gabarito. A E nunca é correta por definição experimental. O gabarito-alvo da Shift 1 é referência provisória, sujeita a revisão clínica.', 'Specs 3, 5 e 6; data/tests/2025; AI Measurement Science, caps. 2 e 9.');
}

// 5 — metodologia: exploração e validade
{
  const s=base('Da geração à evidência de validade','Metodologia e curso',5);
  const stages=[['1','Gerar','LLM constrói versões sob restrições.'],['2','Revisar','Especialistas avaliam resposta única, clínica e dificuldade.'],['3','Responder','Outros LLMs resolvem cada versão.'],['4','Comparar','Analisamos mudanças pareadas por item e modelo.']];
  stages.forEach(([n,h,b],i)=>{const x=78+i*375;txt(s,n,x,205,75,65,52,C.red,true);txt(s,h,x,292,310,55,31,C.navy,true);txt(s,b,x,372,315,175,24,C.navy);if(i<3)rect(s,x+335,230,2,320,C.line);});
  rect(s,80,615,1400,2,C.line);
  txt(s,'Conexão com AI Measurement Science',80,655,1160,42,24,C.red,true);
  txt(s,'Definir o construto → reunir evidências de validade → testar a qualidade dos itens sintéticos.',80,710,1400,72,27,C.navy);
  foot(s,'Fluência textual e acurácia isolada não bastam para validar uma questão gerada.');
  notes(s,65,'A exploração segue quatro etapas. Geração com restrições, revisão por especialistas, aplicação a modelos respondentes e comparação pareada. O curso orienta a definir o construto antes da interpretação de escores e a buscar evidências de validade para itens sintéticos. A revisão clínica checará se a letra pretendida é a única defensável e se conteúdo e dificuldade são equivalentes ao original. A composição do painel está em aberto.', 'AI Measurement Science, caps. 1, 3, 5 e 12.4; RoteiroSlideMetodologia.md.');
}

// 6 — exploração: comparação direta de três versões
{
  const s=base('GPT-4.1 Mini em três versões pareadas','Metodologia · exploração',6);
  txt(s,'Cada coluna representa o mesmo item nas três versões.',80,150,1350,38,23,C.muted);
  const x0=260, plotW=1128, cw=plotW/85;
  const rows=[['Original',plot.original],['Shift 1',plot.shift1],['From Answers',plot.from_answers]];
  rows.forEach(([label,d],ri)=>{
    const y=225+ri*170;
    txt(s,label,80,y+33,170,55,26,C.navy,true);
    d.statuses.forEach((st,i)=>rect(s,x0+i*cw,y,cw-1.15,108,st==='correct'?C.greenCell:C.redCell));
    txt(s,`${d.correct}/85`,1410,y+35,130,50,27,C.navy,true);
  });
  for(let i=0;i<85;i+=10){const qnum=plot.original.ids[i].match(/(\d+)$/)?.[1]??String(i+1);txt(s,qnum,x0+i*cw-15,748,50,28,17,C.muted);}
  rect(s,545,785,25,22,C.greenCell);txt(s,'Acerto',585,782,140,28,18,C.navy);
  rect(s,770,785,25,22,C.redCell);txt(s,'Erro',810,782,140,28,18,C.navy);
  foot(s,'Resultados exploratórios: gabarito de Shift 1 ainda requer revisão clínica.');
  notes(s,65,'Compare as três faixas alinhadas pelo mesmo question ID. O GPT-4.1 Mini acertou 68/85 na Original, 45/85 na Shift 1 e 75/85 na From Answers. Estes números são descritivos. A queda na Shift 1 pode refletir dificuldade, problemas do gabarito gerado ou outras diferenças; não estabelece causa. From Answers conserva o gabarito original. Há uma resposta por item e versão.', 'data/results/2025/GPT 4.1 Mini/gpt-4.1-mini_original.xlsx; gpt-4.1-mini_shift1.xlsx; gpt-4.1-mini_from_answers.xlsx.');
}

// 7 — métricas psicométricas e linguísticas
{
  const s=base('O que mediremos em cada questão?','Métricas de avaliação',7);
  txt(s,'TRI e psicometria',80,180,650,45,31,C.navy,true);
  rect(s,80,245,680,5,C.navy);
  txt(s,'Dificuldade',80,290,290,40,26,C.red,true);
  txt(s,'Proporção de acertos por item; parâmetros Rasch/2PL se os dados permitirem.',80,335,670,115,25,C.navy);
  txt(s,'Discriminação',80,490,320,40,26,C.red,true);
  txt(s,'Quanto o item distingue respondentes de desempenho geral distinto; examinar ajuste e incerteza.',80,535,670,130,25,C.navy);
  txt(s,'Análises linguísticas',840,180,650,45,31,C.navy,true);
  rect(s,840,245,640,5,C.navy);
  txt(s,'BLEU e ROUGE',840,290,360,40,26,C.red,true);
  txt(s,'Semelhança lexical entre enunciados, sem incluir as alternativas fixas.',840,335,620,115,25,C.navy);
  txt(s,'Parser sintático',840,490,380,40,26,C.red,true);
  txt(s,'Estrutura, complexidade, negações e possíveis pistas de redação.',840,535,620,130,25,C.navy);
  rect(s,80,725,1400,2,C.line);
  txt(s,'Revisão clínica é indispensável: nenhuma métrica isolada valida o gabarito ou a equivalência.',80,763,1410,55,23,C.red,true);
  foot(s,'Com apenas quatro modelos no piloto, estimativas de dificuldade e discriminação por item são instáveis.');
  notes(s,90,'Distingua as famílias de medida. Na psicometria, p de acerto descreve dificuldade para o grupo de respondentes; a discriminação avalia separação de respondentes com desempenho distinto. Correlação item–total corrigida e modelos Rasch/2PL são possíveis quando houver mais modelos, variabilidade e ajuste suficiente. No piloto com quatro modelos, tais estimativas são instáveis. Em linguística, BLEU e ROUGE comparam apenas enunciados, pois alternativas preservadas inflariam a semelhança. Um parser sintático pode descrever estrutura, complexidade, negações e pistas. Nenhuma dessas medidas isoladas valida clinicamente uma questão.', 'AI Measurement Science, caps. 3, 5, 7 e 12.4.3; RoteiroSlideMetodologia.md.');
}

// 8 — PCA
{
  const s=base('Como os padrões de acerto se distribuem?','Métricas · PCA exploratória',8);
  const bytes=await fs.readFile(`${root}/data/plots/2025/pca_padroes_acerto_slide.png`);
  s.images.add({blob:bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength),contentType:'image/png',alt:'PCA dos padrões binários de acerto de quatro modelos nas cinco versões, com linhas entre Original e Shift 1 do mesmo item',fit:'contain',position:{left:67,top:155,width:1100,height:650}});
  txt(s,'425',1200,220,330,95,62,C.red,true);
  txt(s,'pares item–versão',1200,325,330,60,25,C.navy,true);
  txt(s,'4 modelos\n× 5 versões\n× 85 itens',1200,430,330,155,25,C.navy);
  txt(s,'O gráfico descreve padrões de resposta; não explica a causa das diferenças.',1200,650,310,120,22,C.muted);
  foot(s,'PCA de acertos binários. Quatro modelos permitem, no máximo, 16 padrões distintos.');
  notes(s,65,'A PCA foi construída sobre quatro variáveis binárias de acerto, uma por modelo, para 425 pontos item–versão. PC1 explica 71,9% e PC2 13,7% da variância. Pontos levemente deslocados permitem ver sobreposição; linhas ligam o original ao Shift 1 do mesmo item. Os agrupamentos refletem combinações de acerto e erro dos quatro modelos; não evidenciam por si uma mudança de construto ou dificuldade. Uma PCA de embeddings dos enunciados seria análise diferente, ainda planejada.', 'PCA de padrões de acerto por questão e versão.ipynb; data/plots/2025/pca_padroes_acerto_slide.png; planilhas de resultados.');
}

// 9 — plano experimental e de análise
{
  const s=base('Do piloto à análise do corpus amplo','Plano experimental e análise',9);
  const steps=[
    ['1','Curadoria','Caracterizar as ≈1.300 questões e explicitar inclusões e exclusões.'],
    ['2','Revisão','Especialistas adjudicam gabarito, conteúdo e dificuldade dos pares.'],
    ['3','Aplicação','Mais modelos e repetições sob condições comparáveis.'],
    ['4','Integração','Respostas, TRI, linguística, PCA e taxonomia de erros.'],
  ];
  steps.forEach(([n,h,b],i)=>{
    const x=78+i*375;
    txt(s,n,x,205,80,70,57,C.red,true);
    txt(s,h,x,305,310,55,31,C.navy,true);
    txt(s,b,x,380,315,185,24,C.navy);
    if(i<3)rect(s,x+335,250,2,340,C.line);
  });
  rect(s,80,655,1400,2,C.line);
  txt(s,'Comparações centrais',80,705,340,35,24,C.red,true);
  txt(s,'Transições por item · efeito de E · rankings · dificuldade e discriminação.',420,703,1060,75,26,C.navy);
  foot(s,'Separar análise exploratória de testes confirmatórios e relatar incerteza.');
  notes(s,65,'Primeiro caracterizar o acervo amplo, com anos, gabaritos, itens anulados e multimodais. Em paralelo, especialistas adjudicarão os itens gerados. Depois aplicar as versões a mais modelos, famílias e repetições com protocolo comparável. Analisar transições pareadas de acerto, frequência de E, estabilidade do ranking, linguagem dos enunciados e PCA. Estimar dificuldade, discriminação e eventual TRI apenas quando a amostra e o ajuste sustentarem. Registrar hipótese e critérios antes de testes confirmatórios; examinar possíveis efeitos de posição, pistas e contaminação por treino.', 'AI Measurement Science, caps. 5.12, 9 e 13.5; RoteiroSlideMetodologia.md.');
}

// 10 — resultados esperados e impacto
{
  const s=deck.slides.add();s.background.fill=C.navy;
  txt(s,'RESULTADOS ESPERADOS E IMPACTO',80,102,1390,40,24,'#B9C6D8',true);
  txt(s,'O que esperamos entregar',80,200,1400,84,53,C.white,true);
  const lines=[
    'Um conjunto pareado de questões revisadas e um protocolo auditável.',
    'Evidências sobre geração e resposta, com dificuldade e discriminação quando estimáveis.',
    'Uma taxonomia de erros de geração e de comportamento dos respondentes.',
  ];
  lines.forEach((line,i)=>{txt(s,String(i+1).padStart(2,'0'),85,335+i*115,70,50,29,'#E16B6B',true);txt(s,line,175,329+i*115,1270,75,28,C.white);});
  txt(s,'Impacto: avaliar LLMs além do acerto em múltipla escolha, sem presumir que gerar uma questão fluente seja suficiente.',80,750,1390,88,27,'#DCE5EF',true);
  notes(s,35,'Esperamos entregar um benchmark pareado revisado, protocolo auditável e taxonomia de erros. A contribuição será entender quando o modelo consegue manipular informação médica para construir uma questão válida e quando apenas reproduz pistas ou cria ambiguidade. Não presumimos equivalência à prova original; a evidência clínica e psicométrica decidirá.', 'RoteiroSlideMetodologia.md; EspecificaçãoDoProjeto.md; AI Measurement Science.');
}

await fs.mkdir(`${outDir}/preview`,{recursive:true});
await (await PresentationFile.exportPptx(deck)).save(`${outDir}/candidate.pptx`);
// O exportador atual usa Arial no tema quando o conteúdo não grava a fonte nos runs.
// O deck de referência usa Aptos; alinhar o tema preserva texto editável e a tipografia.
execFileSync('/home/janderson/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3',
  [`${outDir}/set_theme_font.py`,`${outDir}/candidate.pptx`],{stdio:'inherit'});
for(let i=0;i<deck.slides.items.length;i++){
  const blob=await deck.export({slide:deck.slides.items[i],format:'png',scale:1});
  await fs.writeFile(`${outDir}/preview/slide-${String(i+1).padStart(2,'0')}.png`,new Uint8Array(await blob.arrayBuffer()));
}
const sourceSha=crypto.createHash('sha256').update(await fs.readFile(refDeck)).digest('hex');
const skill='/home/janderson/.codex/plugins/cache/openai-primary-runtime/presentations/26.1105.12137/skills/presentations';
const receipt=await finalizePresentation({
  workspaceDir:root,candidatePath:`${outDir}/candidate.pptx`,finalPath,
  pythonExecutable:'/home/janderson/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3',
  integrityValidatorPath:path.join(skill,'container_tools/inspect_presentation_package_integrity.py'),
  layoutValidatorPath:path.join(skill,'container_tools/inspect_presentation_layout_geometry.py'),
  layoutArgs:['--expected-slide-size-emu','15240000,8572500','--validate-heading-fit'],
  explicitTotalSlideCount:10,requiredNativeTableOwnerSlides:[],requiredNativeChartOwnerSlides:[],
  fontPolicy:{basis:'reference',families:['Aptos'],referencePath:refDeck,referenceSha256:sourceSha},
  verifyArtifactToolImport:true,receiptPath:`${outDir}/validation.json`
});
console.log(JSON.stringify({finalPath,slides:deck.slides.items.length,receipt},null,2));
