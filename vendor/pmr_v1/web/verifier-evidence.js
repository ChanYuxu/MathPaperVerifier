import * as h from './common.js';
import {nodeName} from './research-view.js';
import {evidenceDisclosure} from './verifier-local-evidence.js';

const roles = {definition:'引入定义', condition:'适用条件', use:'原文用法'};
const routeLabels = {faithful:'已审查一致', different_valid_route:'不同有效路线',
  failed:'存在实质差异', not_in_manuscript:'原文未展开', unresolved:'待核对'};
const dependencyLabels = {direct:'直接引用', via_helper:'经辅助声明追到', additional:'Lean 新增引用',
  not_traced:'在已审计范围内未追到', insufficient_evidence:'依赖证据不足', conditional:'显式条件'};
const useLabels = {proved:'已有 Lean 证明', conditional:'条件形式化', unresolved:'待核查',
  unverified:'Lean 证据待补', different_route:'Lean 采用其他论证', context:'背景引用'};
export const applicability = {applicable:'适用', not_applicable:'不适用', unresolved:'适用性待核'};
export const attribution = {correct:'出处正确',incorrect:'出处有误',unresolved:'出处待核'};
const premiseReview = {met:'满足',missing:'缺少前提',unresolved:'待核验'};

export const sourceReview = data =>
  data.role_data.source_review || data.assessment?.source_evidence_review || {};

export function originalProofFocus(data, id, stepId) {
  const steps = data.role_data.source_evidence?.proofs?.[id]?.steps || {};
  const route = sourceReview(data).proofs?.[id];
  const candidates = Object.keys(steps).filter(sid =>
    ['different','failed','unresolved'].includes(route?.steps?.[sid]?.decision));
  const sid = stepId && Object.hasOwn(steps,stepId) ? stepId :
    candidates.find(sid=>steps[sid].source?.text&&steps[sid].lean?.some(fragment=>fragment.source?.text)) ||
    candidates[0];
  const step=steps[sid],clause=step?.source?.text?.trimStart().match(/^\([ivxlcdm]+\)(?=\s)/i)?.[0];
  return {sid,step,clause,judgment:route?.steps?.[sid],route};
}

export function spanLocation(span) {
  return span?.page ? '第 '+span.page+' 页' : span?.line ? '第 '+span.line+' 行' : '';
}

export function spanHTML(span, label='') {
  const location = [label,span.file,spanLocation(span)].filter(Boolean).join(' · ');
  return '<p class="note">'+h.esc(location)+' '+
    (span.path?h.fileButton(span.path, '打开原文件'):'')+'</p>'+
    (span.text===undefined?'':'<pre>'+h.esc(span.text)+'</pre>');
}

const archivedType = '<p class="note">完整 Lean 类型见源文核查证据。</p>';

export function citedSourceHTML(record) {
  const additional=(record.additional_sources||[]).map(span=>spanHTML(span,'补充摘录')).join('');
  return '<p class="note">'+h.esc(record.version)+
    (record.url?' · '+h.safeLink(record.url,'查阅出版来源'):'')+'</p>'+
    (record.source?spanHTML(record.source,'外部原文'):'<p class="note">引文原文待补。</p>')+
    additional+(record.correction?'<p>'+h.esc(record.correction)+'</p>':'');
}

export function citationEvidenceHTML(data, uid, use, record) {
  const review = sourceReview(data).uses?.[uid];
  const application=use.applicability;
  const premise = (use.premises||[]).map(({id,hypothesis,evidence,hypothesis_source:source}) => {
    const match=application?.premises?.[id],verdict=review?.premises?.[id];
    return '<details class="details"><summary>'+h.esc(hypothesis)+
      (application?' · '+h.esc(premiseReview[verdict?.decision]||'待独立核验'):'')+'</summary>'+
      (source?spanHTML(source,'原引文前提'):'')+(evidence.node
      ? '<button type="button" class="table-button" data-select-dependency="'+h.esc(evidence.node)+'">'+h.esc(evidence.node)+'</button>'
      : evidence.missing?'<p class="note">'+h.esc(evidence.missing)+'</p>':spanHTML(evidence,'本文依据'))+
      (match?'<p>'+h.esc(match.reason)+'</p>':'')+
      (verdict?'<p class="note">'+h.esc(verdict.reason)+'</p>':'')+
      (match?.lean?certificateHTML(match.lean):'')+'</details>';
  }).join('');
  const downstream = Object.entries(use.downstream||{}).map(([id,state])=>
    '<li><button type="button" class="table-button" data-select-dependency="'+h.esc(id)+'">'+h.esc(id)+'</button> · '+
    (state==='conditional'?'保留显式前提':'核对前提是否已证明')+'</li>').join('');
  return (review?.reason?'<p>'+h.esc(review.reason)+'</p>':'')+
    '<p>'+h.esc(use.application)+'</p>'+spanHTML(use.source,'本文使用处')+
    citedSourceHTML(record)+
    (application?'<p><strong>参数与方向</strong> '+h.esc(application.instantiation)+'</p>'+
      '<p><strong>本步结论</strong> '+h.esc(application.conclusion)+'</p>':'')+premise+
    (use.lean_type || use.lean_type_in_archive
      ? '<p><code>'+h.esc(use.declaration)+'</code> · '+h.esc(use.coverage)+'</p>'+
        (use.lean_type ? '<pre>'+h.esc(use.lean_type)+'</pre>' : archivedType) : '')+
    (use.parameter ? '<p>公开类型中的前提 <code>'+h.esc(use.parameter)+' : '+h.esc(use.declaration)+'</code></p>' : '')+
    Object.entries(use.conditional_targets||{}).map(([name,type])=>'<p><code>'+h.esc(name)+'</code></p><pre>'+h.esc(type)+'</pre>').join('')+
    (use.reason ? '<p>'+h.esc(use.reason)+'</p>' : '')+
    (downstream ? '<p class="note">下游结论</p><ul>'+downstream+'</ul>' : '')+
    localChecksHTML(data, row=>row.use===uid);
}

const findingLabels={theorem:'原命题被反驳',proof_step:'原文推理有实质问题',citation:'引用有误',contribution:'贡献表述有误'};

export function certificateHTML(proof){
  const heading=proof.checked?'Lean 证书已检查':'Lean 证书待检查';
  const type=proof.type_ref?evidenceDisclosure(proof.type_ref,'完整 Lean 类型'):
    proof.type?'<pre>'+h.esc(proof.type)+'</pre>':proof.type_in_archive?archivedType:'';
  return '<p class="note">'+heading+' · <code>'+h.esc(proof.name)+'</code>'+
    (proof.file?' · '+h.esc(proof.file+(proof.lines?' · 第 '+proof.lines[0]+' 行':'')):'')+'</p>'+
    type+leanExcerpt(proof.source,'对应 Lean 代码')+
    (proof.dependency_boundary?'<p class="note">已声明的依赖范围 · '+
      h.esc(Object.keys(proof.dependency_boundary).join('、')||'仅审计工程及标准逻辑')+'</p>':'');
}

const localLabels = {proof_step:'局部推理',citation_premise:'引用前提',citation_conclusion:'引用结论衔接',
  statement_clause:'陈述子项',model_bridge:'模型桥接',representative_instance:'代表性实例',construction:'构造'};
const localStatus = {proved:'Lean 已证',refuted:'Lean 反驳已检查',pending:'Lean 证据待补'};
const localReview = {consistent:'语义已复核',different:'存在语义差异',unresolved:'语义待核'};
const repairLabels = {local_fix:'局部小修',substantial_completion:'实质补证',statement_revision:'命题修订'};
const originalIssue = {gap:'原稿存在缺口',major_gap:'原稿存在缺口',invalid:'原稿有误',
  faithful:'原证成立',minor_completion:'原证成立，常规步骤已补',unavailable:'原证未展开'};
const requirementLabels = {...localStatus,missing:'待登记 Lean 检查',ambiguous:'检查目标重叠'};
const clauseKinds = {binder:'对象与量词',assumption:'假设',conclusion:'结论',model:'模型'};
const clausesVerdicts = {exact:'一致',equivalent:'编码等价',stronger:'Lean 更强',weaker:'Lean 更弱',
  different:'含义不同',missing:'Lean 缺少对应',unresolved:'待核'};
const issueKinds = {source:'原稿',citation:'引用',novelty:'新颖性',translation:'Lean 翻译',
  environment:'工程环境',evidence:'证据缺失'};
const issueVerdicts = {resolved:'已处理',confirmed:'确证',dismissed:'审查未支持',unresolved:'待核'};
const editionVerdicts = {same:'已核对同版',different:'版本内容有差异',unresolved:'待独立复核'};

function localChecksHTML(data, include) {
  const evidence = data.role_data.source_evidence;
  const reviews = sourceReview(data).obligations || {};
  const rows = Object.entries(evidence?.obligations||{}).filter(([,row])=>include(row));
  const details = rows.map(([id,row])=>{
    const review = reviews[id], context = row.context || [];
    const pending = context.some(premise=>premise.state==='pending');
    const status = row.status==='proved'&&pending?'条件下已证':localStatus[row.status];
    return '<details class="details"><summary>'+h.esc(localLabels[row.kind]+' · '+status+' · '+
      (localReview[review?.decision]||'待独立复核'))+'</summary>'+
      '<p>'+h.esc(row.claim)+'</p>'+spanHTML(row.source,'原文依据')+
      context.map(premise=>'<p>'+h.esc(premise.claim+(premise.state==='pending'?'（待证）':''))+'</p>'+
        spanHTML(premise.source,'前提出处')).join('')+
      targetHTML(row)+(row.lean?certificateHTML(row.lean):'')+
      (review?.reason?'<p>'+h.esc(review.reason)+'</p>':'')+'</details>';
  }).join('');
  return details?'<details class="details"><summary>局部 Lean 核验</summary>'+details+'</details>':'';
}

function targetHTML(item) {
  return leanExcerpt(item.goal_source,'冻结的 Lean 目标');
}

function leanExcerpt(span, title) {
  if (!span) return '';
  const location=spanHTML(span);
  return span.text_ref?evidenceDisclosure(span.text_ref,title,location):
    '<details class="details"><summary>'+h.esc(title)+'</summary>'+location+'</details>';
}

function requiredHTML(rows, reviews) {
  return rows.map(([key,row])=>{
    const review=row.obligations.length===1?reviews?.[row.obligations[0]]:null;
    return '<li><strong>'+h.esc(localLabels[row.kind]+' · '+requirementLabels[row.status])+'</strong>'+
      ' <code>'+h.esc(key)+'</code><br><span class="note">'+h.esc(row.reason)+
      (review?' · '+h.esc(localReview[review.decision]):'')+'</span></li>';
  }).join('');
}

function contractNodeHTML(data,id) {
  const contract=data.role_data.source_evidence?.contract;
  if(!contract)return '';
  const review=sourceReview(data), judgments=review.contract||{};
  const checks=Object.entries(contract.required_checks||{}).filter(([,row])=>row.node===id);
  const parts=checks.filter(([key])=>key.startsWith('part:'));
  const clauses=Object.entries(contract.interfaces||{}).filter(([,row])=>row.node===id);
  const issues=Object.entries(contract.issues||{}).filter(([,row])=>row.node===id);
  const partsHTML=parts.map(([key,row])=>{
    const part=contract.parts[row.part];
    return '<details class="details"><summary>'+h.esc(part.label+' · '+requirementLabels[row.status])+'</summary>'+
      spanHTML(part.source,'陈述子项')+'<ul>'+requiredHTML([[key,row]],review.obligations)+'</ul></details>';
  }).join('');
  const otherChecks=requiredHTML(checks.filter(([key])=>!key.startsWith('part:')),review.obligations);
  const clausesHTML=clauses.map(([key,row])=>{
    const verdict=judgments.interfaces?.[key], target=row.declarations?.[verdict?.declaration];
    return '<details class="details"><summary>'+h.esc(clauseKinds[row.kind]+' · '+row.label+' · '+
      (clausesVerdicts[verdict?.decision]||'待核'))+'</summary>'+spanHTML(row.source,'原文条款')+
      (verdict?.lean_fragment?'<pre>'+h.esc(verdict.lean_fragment)+'</pre>':'')+
      (target?'<details class="details"><summary>完整 Lean 类型</summary><pre>'+h.esc(target.type)+'</pre></details>':'')+
      (verdict?.reason?'<p>'+h.esc(verdict.reason)+'</p>':'')+'</details>';
  }).join('');
  const issuesHTML=issues.map(([key,row])=>{
    const verdict=judgments.issues?.[key], repair=row.repair;
    return '<details class="details"><summary>'+h.esc(issueKinds[row.kind]+' · '+key+' · '+
      (issueVerdicts[verdict?.decision]||'待核'))+'</summary><p>'+h.esc(row.reason)+'</p>'+
      spanHTML(row.source,'问题定位')+
      (repair?spanHTML(repair.before,'修订前 Lean')+spanHTML(repair.after,'修订后 Lean'):'')+
      (row.related.length?'<p class="note">关联记录 · '+h.esc(row.related.join('、'))+'</p>':'')+
      Object.values(row.impact).map(path=>'<p class="note">'+h.esc(path.join(' → '))+'</p>').join('')+
      (verdict?.reason?'<p>'+h.esc(verdict.reason)+'</p>':'')+'</details>';
  }).join('');
  return (partsHTML||otherChecks?h.disclosure('必做的局部检查 · '+checks.length,partsHTML+
    (otherChecks?'<ul>'+otherChecks+'</ul>':''),'required-local-'+id):'')+
    (clausesHTML?h.disclosure('陈述条款与 Lean 类型',clausesHTML,'statement-clauses-'+id):'')+
    (issuesHTML?h.disclosure('关联问题与 Lean 修订',issuesHTML,'linked-issues-'+id):'');
}

function materialHTML(contract,byId){
  const label=id=>nodeName(byId.get(id)||{id});
  return Object.entries(contract?.missing||{}).map(([key,row])=>
    '<details class="details"><summary>'+h.esc(key+' · '+row.what)+'</summary><p>'+h.esc(row.where)+'</p>'+
    (row.source?spanHTML(row.source,'相关原文'):'')+
    '<ul>'+row.paths.map(item=>'<li>'+h.esc(item.path.map(step=>label(step.node)+' / '+
      (step.dimension==='proof'?'证明':'主干')).join(' → '))+'</li>').join('')+'</ul>'+
    (row.outside_impact.length?'<p class="note">未落入此影响范围 · '+h.esc(row.outside_impact.map(label).join('、'))+'</p>':'')+
    '</details>').join('');
}

export function contractReportHTML(data,nodes) {
  const contract=data.role_data.source_evidence?.contract;
  if(!contract)return '';
  const review=sourceReview(data), edition=contract.edition, judgments=review.contract||{};
  const missing=materialHTML(contract,new Map(nodes.map(node=>[node.id,node])));
  const totals=judgments.coverage||contract.coverage||{};
  const coverage=[['复合陈述子项',totals.parts],['必做局部检查',totals.required_checks]]
    .filter(([,row])=>row?.total).map(([label,row])=>h.detail(label,
      row.proved+' 已证 · '+row.refuted+' 已反驳 · '+row.pending+' 待核 / '+row.total)).join('');
  const files=new Set(data.files.map(file=>file.path));
  const editionReview=judgments.edition?.[edition?.artifact];
  const compared=edition?'<p><strong>TeX 与 PDF 版本 · '+h.esc(editionVerdicts[editionReview?.decision]||'待独立复核')+
    '</strong></p><p class="note">'+h.esc(edition.tex.file+' · '+edition.pdf.file+' · 已渲染 '+edition.pages.length+
      ' / '+edition.page_count+' 页')+'</p><div class="flex">'+edition.pages.filter(page=>files.has(page.path))
        .map(page=>h.fileButton(page.path,'第 '+page.page+' 页图')).join('')+'</div>'+
    (editionReview?.reason?'<p>'+h.esc(editionReview.reason)+'</p>':''):'';
  return compared||missing||coverage?h.disclosure('材料版本、影响与局部覆盖',compared+
    (coverage?'<div class="reader-evidence-status">'+coverage+'</div>':'')+missing,'verifier-contract-summary'):'';
}

function repairsHTML(data,id) {
  const rows = Object.entries(data.role_data.source_evidence?.repairs||{}).filter(([,row])=>row.node===id);
  const reviews = sourceReview(data).repairs || {};
  const assessment = data.assessment?.manuscript_review || data.role_data.manuscript_review;
  const details = rows.map(([rid,row])=>{
    const review = reviews[rid], result = assessment?.repairs?.[rid];
    const status = result?.status==='verified'?'修订已验证':review?.decision==='needs_work'?'修订需处理':'修订待验证';
    const original = originalIssue[result?.original_proof] || originalIssue[review?.original_issue] || '原稿结论见独立审查';
    const checks = [
      ['陈述',row.claims], ['修订步骤',row.steps], ['补充引理',row.additions]
    ].map(([label,group])=>Object.entries(group).map(([key,entry])=>
      '<details class="details"><summary>'+h.esc(label+' · '+key+' · '+localStatus[entry.status])+'</summary>'+
      (entry.role?'<p>'+h.esc(entry.role)+'</p>':'')+
      targetHTML(entry)+
      (entry.lean?certificateHTML(entry.lean):'')+
      (entry.proof_path?.length?'<p class="note">'+h.esc(entry.proof_path.join(' → '))+'</p>':'')+'</details>').join('')).join('');
    return '<details class="details"><summary>'+h.esc(repairLabels[row.kind]+' · '+status)+'</summary>'+
      '<p><strong>'+h.esc(original)+'</strong></p>'+
      (row.original_step?spanHTML(row.original_step,'原稿步骤'):row.original_statement.map(span=>spanHTML(span,'原稿陈述')).join(''))+
      spanHTML(row.revised_source,'修订文本')+'<p>'+h.esc(row.reason)+'</p>'+checks+
      Object.values(result?.impact||{}).map(path=>'<p class="note">复核路径 · '+h.esc(path.join(' → '))+'</p>').join('')+
      (review?.reason?'<p class="note">'+h.esc(review.reason)+'</p>':'')+'</details>';
  }).join('');
  return details?h.disclosure('原稿与修订对照',details,'registered-repairs-'+id):'';
}

export function manuscriptFindingsHTML(data,nodes,nodeId){
  const evidence=data.role_data.source_evidence;
  if(!evidence?.manuscript_policy)return '';
  const reviews=sourceReview(data);
  const outcome=data.assessment?.manuscript_review||data.role_data.manuscript_review;
  const label=id=>nodeName(nodes.find(node=>node.id===id)||{id});
  const findings=Object.entries(evidence.findings||{}).filter(([,row])=>!nodeId||row.node===nodeId);
  const findingsHTML=findings.map(([fid,row])=>{
    const confirmed=outcome?.confirmed_findings?.[fid],verdict=reviews.findings?.[fid];
    const stage=confirmed?'已确认':verdict?.decision==='dismissed'?'已排除':'待结案';
    return '<details class="details"><summary>'+h.esc(label(row.node)+' · '+findingLabels[row.kind]+' · '+stage)+'</summary>'+
      [].concat(row.source||[]).map(span=>spanHTML(span,'原稿证据')).join('')+
      (row.local_claim?'<p>'+h.esc(row.local_claim)+'</p>':'')+
      '<p>'+h.esc(row.reason)+'</p>'+
      (row.certificate?certificateHTML(row.certificate):row.lean?'<p><code>'+h.esc(row.lean.join('、'))+'</code></p>':'')+
      (verdict?'<p class="note">'+h.esc(verdict.reason)+'</p>':'')+
      Object.values(confirmed?.impact||{}).map(path=>'<p class="note">可能受影响 · '+h.esc(path.map(label).join(' → '))+'</p>').join('')+
      '</details>';
  }).join('');
  return findingsHTML?h.disclosure('原稿问题与结案依据',findingsHTML,'verifier-findings-'+(nodeId||'all')):'';
}

export function sourceOverview(data, nodes) {
  const evidence = data.role_data.source_evidence;
  const labels={definitions:'正文定义',citations:'外部引用',sources:'原文证据待补'};
  if (!evidence) return Object.entries(labels).map(([key,label])=>({
    key,label,description:'尚未登记',body:h.empty('当前版本尚未保存原文证据登记。')
  }));
  const review=sourceReview(data), byId=new Map(nodes.map(n=>[n.id,n]));
  const scoped=nodes.filter(n=>!n.context&&n.state_key!=='excluded');
  const localProofs=evidence.phase==='proof'?evidence.verification_task?.required_proof_ids:null;
  const targets=localProofs?.length?localProofs:scoped.map(n=>n.id);
  const definitionIds=new Set([
    ...Object.keys(evidence.definitions),
    ...(!localProofs?.length?scoped.filter(n=>n.kind==='definition'&&n.numbered===false).map(n=>n.id):[])
  ]);
  const definitions=[...definitionIds].sort((a,b)=>(evidence.definitions[a]?.number??Infinity)-(evidence.definitions[b]?.number??Infinity));
  const citations=Object.entries(evidence.uses).filter(([,use])=>use.role==='proof'||evidence.manuscript_policy);
  const citedResults=[...new Set(citations.map(([,use])=>use.result))];
  const verdicts={consistent:'已审查一致',different:'存在差异',unresolved:'待确认'};
  const nodeLink=(id,title,state,description)=>'<button type="button" class="research-action" data-evidence-node="'+
    h.esc(id)+'"><strong>'+h.esc(title)+'</strong><span>'+h.esc(state)+'</span><small>'+h.esc(description)+'</small></button>';
  const definitionsMarkup=definitions.map(id=>{
    const row=evidence.definitions[id], decision=review.definitions?.[id]?.decision;
    return nodeLink(id,row?'正文定义 '+String(row.number).padStart(2,'0'):nodeName(byId.get(id)||{id}),
      row?(verdicts[decision]||'待独立复核'):'待登记',row?.definition||'补充原文定义和 Lean 对应关系。');
  });
  const missingStatements=targets.filter(id=>!evidence.statements[id]?.length);
  const missingResults=citedResults.filter(id=>!evidence.results[id]?.source);
  const missingMaterial=Object.keys(evidence.contract?.missing||{}).length;
  const diagnostics=[...evidence.diagnostics,...evidence.route_diagnostics];
  const issueList=(label,items)=>items.length?'<p class="note">'+label+'</p><ul>'+
    items.map(item=>'<li>'+h.esc(item)+'</li>').join('')+'</ul>':'';
  return [
    {key:'definitions',label:labels.definitions,
      done:definitions.filter(id=>review.definitions?.[id]?.decision==='consistent').length,total:definitions.length,
      description:'定义语义已复核',body:definitions.length?'<div class="research-action-list">'+definitionsMarkup.join('')+'</div>':h.empty('当前范围没有已清点的正文定义。')},
    {key:'citations',label:labels.citations,
      done:citations.filter(([id,use])=>{
        const verdict=review.uses?.[id];
        if(!evidence.results[use.result]?.source)return false;
        if(!evidence.manuscript_policy)return verdict?.decision==='applicable';
        return ['correct','incorrect'].includes(verdict?.attribution)&&
          (use.role==='context'||['applicable','not_applicable'].includes(verdict?.decision));
      }).length,
      total:citations.length,description:'出处及适用性已核对',
      body:citations.length?'<button type="button" class="button secondary small" data-reader-view="literature" data-literature-section="citations">查看引用核查</button>':
        h.empty('当前范围没有已登记的外部引用。')},
    {key:'sources',label:labels.sources,done:targets.length+citedResults.length-missingStatements.length-missingResults.length,
      total:targets.length+citedResults.length+missingMaterial,description:'陈述、引文与材料',
      body:issueList('待定位的原文陈述',missingStatements.map(id=>nodeName(byId.get(id)||{id})))+
        issueList('待补的引用原文',missingResults.map(id=>evidence.results[id]?.locator||id))+
        issueList('登记与证明步骤核查',diagnostics)+materialHTML(evidence.contract,byId)||
        h.empty('当前登记没有待补的陈述、引用原文或证明步骤诊断。')}
  ];
}

export function registeredDetails(data, id, editStep=()=> '') {
  const evidence = data.role_data.source_evidence;
  if (!evidence) return '';
  const definition = evidence.definitions[id], proof = evidence.proofs[id], review = sourceReview(data);
  const definitionHTML = definition ? h.disclosure('正文定义的原文与作用域',
    '<p>'+h.esc(definition.definition)+'</p><p class="note">'+h.esc(definition.scope)+'</p>'+
    definition.spans.map(span=>spanHTML(span,roles[span.role])).join('')+
    (definition.used_by.length ? '<p class="note">使用此定义的条目</p><div class="dependency-chips">'+
      definition.used_by.map(nid=>'<button type="button" data-select-dependency="'+h.esc(nid)+'">'+h.esc(nid)+'</button>').join('')+'</div>' : '')+
    (review.definitions?.[id]?.reason ? '<p>'+h.esc(review.definitions[id].reason)+'</p>' : ''),'registered-definition-'+id) : '';
  const citations = Object.entries(evidence.uses).filter(([,use])=>use.node===id);
  const usageHTML = citations.length ? h.disclosure('本条的外部引用（'+citations.length+'）',
    citations.map(([uid,use])=>{
      const record=evidence.results[use.result], verdict=review.uses?.[uid];
      const statuses=[useLabels[use.status],attribution[verdict?.attribution],
        use.role==='proof'?applicability[verdict?.decision]||applicability.unresolved:null].filter(Boolean);
      return '<details class="details"><summary>'+h.esc([record.bib_key,record.locator,...statuses].join(' · '))+
        '</summary>'+citationEvidenceHTML(data,uid,use,record)+'</details>';
    }).join(''),'registered-citations-'+id) : '';
  const localHTML = contractNodeHTML(data,id)+localChecksHTML(data, row=>row.node===id&&!row.use)+repairsHTML(data,id);
  if (!proof) return definitionHTML+localHTML+usageHTML;
  const verdict = review.proofs?.[id];
  const steps = Object.entries(proof.steps).map(([sid,step])=>{
    const links = Object.entries(step.dependencies||{}).map(([target,row])=>
      '<li>'+h.esc(dependencyLabels[row.status])+' · '+h.esc(target.replace(/^(?:source|citation):/,''))+
      (row.path.length ? ' <code>'+h.esc(row.path.join(' → '))+'</code>' : '')+'</li>').join('');
    return '<details class="details"><summary>'+h.esc(step.claim)+'</summary>'+
      editStep(sid)+spanHTML(step.source,'原文步骤')+step.lean.map(fragment=>spanHTML(fragment.source,fragment.name)).join('')+
      (links ? '<ul>'+links+'</ul>' : '')+
      (verdict?.steps?.[sid]?.reason ? '<p>'+h.esc(verdict.steps[sid].reason)+'</p>' : '')+'</details>';
  }).join('');
  const differences = Object.entries(proof.differences||{});
  const comparison = differences.map(([key,row])=>'<li>'+h.esc(dependencyLabels[row.status])+
    ' · '+h.esc(row.target.replace(/^(?:source|citation):/,''))+
    (row.path.length ? ' <code>'+h.esc(row.path.join(' → '))+'</code>' : '')+
    (verdict?.differences?.[key]?.reason ? '<p>'+h.esc(verdict.differences[key].reason)+'</p>' : '')+'</li>').join('');
  const limits = proof.dependency_boundary||[], typeOnly = Object.keys(proof.type_only||{});
  const route = h.disclosure('原文证明路线 · '+(routeLabels[verdict?.decision]||'待独立复核'),
    (verdict?.reason ? '<p>'+h.esc(verdict.reason)+'</p>' : '')+steps+
    (comparison ? '<h5>依赖差异</h5><ul>'+comparison+'</ul>' : '')+
    ((limits.length||typeOnly.length) ? h.technical('类型引用与依赖覆盖范围',
      (typeOnly.length?'<p>仅在类型位置出现</p><code>'+h.esc(typeOnly.join('、'))+'</code>':'')+
      (limits.length?'<p>未展开的依赖边界</p><code>'+h.esc(limits.join('、'))+'</code>':'')) : ''),
    'registered-route-'+id);
  return definitionHTML+localHTML+usageHTML+route;
}
