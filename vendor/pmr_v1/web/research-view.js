// Research-facing labels and next actions. These never change saved acceptance.
import {verifierNodes,strictAssessmentSupported} from './node-model.js';
export function textValue(value){
  if(value==null)return '';
  if(typeof value!=='object')return String(value);
  if(Array.isArray(value))return value.map(textValue).filter(Boolean).join('\n');
  for(const field of ['summary','statement','reason','evidence','description','title'])if(typeof value[field]==='string')return value[field];
  return Object.entries(value).map(([key,item])=>key.replaceAll('_',' ')+': '+textValue(item)).join('\n');
}
export function researchTitle(data){
  const d=data.role_data||{},s=d.delivery||d.report||d.candidate?.problem||d.candidate||{};
  return s.title||s.problem_title||data.run.display_title||data.run.title;
}
export function statementPreview(value,limit=110){
  return String(value||'').replace(/\\(?:begin|end)\{[^}]+\}(?:\[[^\]]*\])?/g,'')
    .replace(/\\label\{[^}]*\}/g,'').replace(/\s+/g,' ').trim().slice(0,limit);
}
export function nodeName(node){
  const label=String(node.source_locator||'').match(/\/\s*(?:thm|lem|prop|ex|def):([A-Za-z0-9_-]+)/);
  const sourceName=label?label[1].replaceAll('-',' ').replaceAll('_',' '):'';
  const claimName=String(node.id||'').match(/^(?:L|T|D|P)-([A-Z][A-Z0-9-]+)$/)?.[1]?.toLowerCase().replaceAll('-',' ');
  return node.title||node.name||sourceName||((node.is_main||node.kind==='main')?'主定理':'')||claimName||statementPreview(node.statement,65)||node.id;
}
export function sourceTexOptions(data,node){
  const p=data.presentation||{},hash=node.source_sha256;
  const macros=hash?(p.sources?.[hash]?.tex_macros||(p.source_sha256===hash?p.tex_macros:{})):{};
  return {tex:true,macros:macros||{}};
}
export function contributionParts(value){
  if(!value||typeof value!=='object')return {summary:textValue(value),comparison:[],priority:''};
  return {summary:textValue(value.summary),comparison:Array.isArray(value.comparison)?value.comparison:[],priority:textValue(value.priority)};
}
export function verifierFrontier(nodes){
  const byId=new Map(nodes.map(n=>[n.id,n])),active=new Set(),visited=new Set(),cycles=new Set();
  const dependencies=node=>Array.isArray(node.dependencies)?node.dependencies:[];
  function visit(id,path=[]){
    if(active.has(id)){path.slice(path.indexOf(id)).forEach(x=>cycles.add(x));return;}
    if(visited.has(id)||!byId.has(id))return;
    active.add(id);for(const dep of dependencies(byId.get(id)))visit(dep,[...path,id]);active.delete(id);visited.add(id);
  }
  nodes.forEach(n=>visit(n.id));
  const unfinished=nodes.filter(n=>!n.context&&!n.machine_complete&&n.state_key!=='excluded');
  const rows=unfinished.map(n=>{
    const blockers=dependencies(n).filter(id=>{const dep=byId.get(id);return !dep||dep.context||!dep.machine_complete;});
    const dependents=nodes.filter(other=>dependencies(other).includes(n.id)).length;
    if(cycles.has(n.id))return {node:n,action:'修复循环依赖',reason:'此结论位于循环中；先厘清真实证明前提。',priority:0,blockers};
    if(Object.hasOwn(n,'dependencies')&&!Array.isArray(n.dependencies))return {node:n,action:'核对依赖记录',reason:'前提列表格式不完整；需回到原始证明确认。',priority:1,blockers};
    if(n.record_issue)return {node:n,action:'补齐节点记录',reason:n.record_issue,priority:1,blockers};
    if(n.state_key==='needs_work'||n.state_key==='refuted')return {node:n,action:'先核对数学问题',reason:'陈述、模型或书面证明存在待处理意见。',priority:1,blockers};
    if(blockers.length)return {node:n,action:'等待前提完成',reason:'仍有 '+blockers.length+' 项证明前提缺失或未验收。',priority:4,blockers};
    return {node:n,action:['proved','defined'].includes(n.formal_status)?'补齐对应与独立验收':'可继续形式化',reason:dependents?'完成后可支持 '+dependents+' 项直接后续结论。':'当前没有未验收的前置依赖。',priority:2,blockers};
  });
  return rows.sort((a,b)=>a.priority-b.priority);
}
export function requirementTopic(item){return item.source_topic||item.topic||item.source_requirement||item.requirement||item.id;}
export function manuscriptIssues(requirements){return requirements.filter(i=>['unresolved','failed'].includes(i.status));}
export function writerEvidenceMatches(data,map){
  const d=data.role_data?.delivery||{},path=data.role_data?.delivered?.['clean/main.tex'];
  const clean=data.files?.find(f=>f.path===path);
  return Boolean(clean?.sha256&&map.manuscript?.sha256===clean.sha256&&d.verification?.current_manuscript_sha256===clean.sha256);
}
export function writerEvidenceAssessment(data,map,correspondence){
  const d=data.role_data?.delivery||{},path=data.role_data?.delivered?.['clean/main.tex'];
  const clean=data.files?.find(f=>f.path===path),bound=writerEvidenceMatches(data,map);
  if(!bound||!correspondence)return {bound:false,nodes:[],supported:false,strict_complete:false};
  const byId=new Map(),currentIds=new Set();let conflict=false;
  for(const item of correspondence.items||[]){
    for(const node of item.node_records||[]){
      if(node.source_sha256&&node.source_sha256!==item.source_sha256)conflict=true;
      const scoped={...node,source_sha256:node.source_sha256||item.source_sha256};
      if(byId.has(node.id)&&JSON.stringify(byId.get(node.id))!==JSON.stringify(scoped))conflict=true;
      else byId.set(node.id,scoped);
      if(item.source_sha256===clean.sha256)currentIds.add(node.id);
    }
  }
  const assessment=d.verification?.assessment||{};
  const nodes=verifierNodes({assessment,role_data:{current_is_exported:data.role_data.current_is_exported===true,report:{nodes:[...byId.values()]}}});
  const math=nodes.filter(node=>!node.context);
  const supported=!conflict&&currentIds.size>0&&data.role_data.current_is_exported===true&&strictAssessmentSupported(assessment);
  return {bound:true,nodes:nodes.filter(node=>currentIds.has(node.id)),supported,strict_complete:supported&&math.length>0&&math.every(node=>node.machine_complete)};
}
export function writerVerificationSummary(data,evidence=null){
  const d=data.role_data?.delivery||{},path=data.role_data?.delivered?.['clean/main.tex'];
  const clean=data.files?.find(f=>f.path===path);
  if(data.role_data?.current_is_exported!==true||!clean?.sha256||d.verification?.current_manuscript_sha256!==clean.sha256)return '尚无与当前交付稿一致的核验记录';
  if(!evidence)return '已有同稿核验记录，正在核对逐项依据';
  return evidence.strict_complete?'当前稿件的严格核验依据齐备':'当前稿件的核验依据尚未齐备';
}
export function sourceCoverageRows(searches){
  const coverage=searches?.runs?.at(-1)?.coverage;
  if(!coverage||typeof coverage!=='object'||Array.isArray(coverage))return [];
  const labels={selected_origin:'问题原始出处',definitions:'定义与条件',global_literature_exhaustiveness:'文献覆盖范围'};
  const values={source_read:'已阅读原文',publisher_preview_only:'仅取得预览',source_read_scope_compared:'已阅读并比较范围',not_claimed:'尚未穷尽'};
  return Object.entries(coverage).filter(([key])=>key!=='purpose').map(([key,value])=>({
    label:labels[key]||key.replaceAll('_',' '),value:Object.hasOwn(values,value)?values[value]:textValue(value),
    limited:['publisher_preview_only','not_claimed','unavailable'].includes(value)}));
}
