import fs from 'node:fs/promises';
import { Presentation, PresentationFile } from '@oai/artifact-tool';
const items=JSON.parse(await fs.readFile(new URL('./items.json',import.meta.url),'utf8'));
const deck=Presentation.create({slideSize:{width:1600,height:900}});
function box(slide,text,x,y,w,h,size,color,bold=false){
 const sh=slide.shapes.add({geometry:'textbox',position:{left:x,top:y,width:w,height:h},fill:'none',line:{style:'solid',fill:'none',width:0}});
 sh.text=text;sh.text.style={fontFamily:'Arial',fontSize:size,color,bold,verticalAlignment:'top',wrap:true};return sh;
}
for(const item of items){
 const slide=deck.slides.add();slide.background.fill='#FFFFFF';
 box(slide,`Questão ${item.id}`,64,28,1100,48,34,'#152238',true);
 box(slide,'Original',64,92,710,35,25,'#152238',true);
 box(slide,'Shift 1',830,92,710,35,25,'#152238',true);
 for(const [v,x] of [['original',64],['shift1',830]]){
  const q=item[v];
  const total=q.stem.length+q.alternatives.length;
  const size=total>1150?17:total>950?18:20;
  const stemColor=v==='shift1'?'#C62828':'#253247';
  const stemH=item.id===57?310:item.id===5?220:item.id===25?190:item.id===65?190:180;
  box(slide,q.stem,x,140,710,stemH,size,stemColor);
  box(slide,q.alternatives,x,140+stemH+10,710,720-(140+stemH+10),size,'#253247');
  box(slide,`${v==='original'?'Gabarito original':'Letra alvo registrada'}: ${q.key}`,x,790,710,48,22,v==='shift1'?'#C62828':'#152238',true);
 }
 box(slide,'Vermelho: enunciado refeito. As alternativas foram preservadas. A letra alvo da Shift 1 não foi validada clinicamente.',64,856,1470,26,16,'#536175');
}
await (await PresentationFile.exportPptx(deck)).save('slides/Comparacao_questoes_Shift_1.pptx');
for(let i=0;i<deck.slides.items.length;i++){
 const png=await deck.export({slide:deck.slides.items[i],format:'png',scale:1});
 await fs.writeFile(`.slides-build/slide-${i+1}.png`,new Uint8Array(await png.arrayBuffer()));
}
