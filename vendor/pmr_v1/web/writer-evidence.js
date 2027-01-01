import * as h from './common.js';
import {nodeName,sourceTexOptions,writerEvidenceMatches,writerEvidenceAssessment} from './research-view.js';

export async function renderWriterEvidence(element,data,{onAssessment=()=>{}}={}){
  const d=data.role_data.delivery||{},files=data.role_data.delivered||{},path=files['claim-map.json'];
  if(!path){element.innerHTML=h.empty('尚未保存当前稿件的逐条数学对应。');onAssessment({strict_complete:false});return;}
  element.innerHTML=h.empty('正在读取交付稿的数学对应…');
  const read=async file=>{const response=await fetch(h.fileUrl(data,file));if(!response.ok)throw new Error('对应文件当前不可读取。');return response.json();};
  try{
    const map=await read(path);
    const same=writerEvidenceMatches(data,map);
    const prefix='artifacts/'+d.verification?.evidence_artifact+'/';
    const index=data.files.find(f=>f.sha256&&f.path.startsWith(prefix)&&f.path.endsWith('/correspondence.json'));
    const correspondence=same&&index?await read(index.path):null;
    if(!element.isConnected)return;
    if(!same||!correspondence){element.innerHTML='<p class="note">已有结论对应表；当前尚不能确认它与数学核验属于同一稿件版本。</p>'+h.fileButton(path,'查看稿件对应表');onAssessment({strict_complete:false});return;}
    const evidence=writerEvidenceAssessment(data,map,correspondence),items=evidence.nodes.filter(node=>node.numbered);
    onAssessment(evidence);
    element.innerHTML=items.length?'<div class="manuscript-claims">'+items.map((node,i)=>{
      const checked=evidence.supported&&node.machine_complete;
      return '<details class="manuscript-claim"><summary><span>'+h.esc(h.label(node.kind))+' · '+h.esc(nodeName(node))+'</span><span class="pill '+(checked?'good':'warn')+'">'+(checked?'核验依据齐备':'待核验')+'</span></summary><div class="prose" data-article-statement="'+i+'"></div>'+h.technical('来源位置与形式化声明',h.detail('原文位置',node.source_locator)+h.detail('Lean 声明',node.lean_declarations))+'</details>';
    }).join('')+'</div>':h.empty('此对应表尚未包含当前文章的编号结论。');
    items.forEach((node,i)=>h.rich(element.querySelector('[data-article-statement="'+i+'"]'),node.statement,sourceTexOptions(data,node)));
  }catch(error){if(element.isConnected){element.innerHTML='<p class="note">'+h.esc(error.message)+'</p>'+h.fileButton(path,'查看稿件对应表');onAssessment({strict_complete:false});}}
}
