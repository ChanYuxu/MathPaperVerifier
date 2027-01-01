import * as h from './common.js';
import {mountGraph} from './graph.js';
import {nodeName,sourceTexOptions,verifierFrontier,textValue} from './research-view.js';
import {verificationCards,nodeVerification,mountNodeCode,statementHTML,originalStatementText} from './verifier-source.js';
import {manuscriptFindingsHTML,originalProofFocus,registeredDetails,sourceOverview} from './verifier-evidence.js';
import {bindLocalEvidence} from './verifier-local-evidence.js';
import {bindSourceJumps,moduleForSnippet,mountReader,paperLayoutFor,sourceJump,workflowNextLabel} from './verifier-reader.js';
import {mountVerifierAI} from './verifier-ai.js';
import {displayReviewNotes,reportAnnotations,reviewNoteHTML} from './verifier-annotations.js';
import {mountSourceEditControls,sourceEditButton} from './verifier-source-edits.js';
import {bindProgressCards,mountReportStatistics,nodeActivityCell,nodeStatusTable,numberedNodes,progressCards,projectGraph,reportChecks,verdictBadge} from './verifier-overview.js';
import {verifierNodes, summarizeNodes, nodeStates, activityLabel, phaseName, paperProofSupported, verifierSteps, phaseDuration, phaseClock, openPhaseTime, verifierVerdict} from './node-model.js';

const stateFor = key => {h.viewState.verifierPages ??= {};return h.viewState.verifierPages[key] ??= {kind:'math',status:'',live:'',search:'',selected:null,reader:{}};};
const readerViews = {graph:'节点依赖图',source:'Lean 源码',mapping:'论文对照',literature:'文献核查',evidence:'核查记录'};
const integerFormat = new Intl.NumberFormat('zh-CN');
function phaseTokenCount(usage){
  const count=usage?.counts?.total_tokens;
  return Number.isSafeInteger(count)?integerFormat.format(count)+(usage.status==='partial'?'（部分）':''):'不可用';
}
function phaseUncached(counts){
  const value=counts?.input_tokens-counts?.cached_input_tokens;
  return Number.isSafeInteger(value)&&value>=0?integerFormat.format(value):null;
}
function phaseSummary(data,options){
  const metrics=data.role_data.phase_metrics;
  if(!metrics?.recorded)return '尚无阶段记录';
  const active=metrics.steps.find(step=>step.open_since);
  const usage=active?active.usage:metrics.usage;
  const token=usage?.counts?phaseTokenCount(usage)+' token':'token 未记录';
  if(!active)return ['累计',phaseDuration(metrics.elapsed_seconds),token].join(' · ');
  const {label,seconds}=openPhaseTime(active,phaseClock(data),{...options,offline:data.offline});
  const elapsed=Number.isFinite(seconds)?(active.elapsed_seconds??0)+seconds:active.elapsed_seconds;
  return ['Step '+active.step+' '+label,Number.isFinite(elapsed)?phaseDuration(elapsed):null,token].filter(Boolean).join(' · ');
}
function phaseDetails(data){
  const metrics=data.role_data.phase_metrics,steps=metrics?.steps??[];
  const rows=steps.map(step=>{
    const open=step.open_since?'<small>'+
      (Number.isFinite(step.running_seconds)?'截至归档 '+phaseDuration(step.running_seconds):'开始于 '+h.esc(h.date(step.open_since)))+
      '</small>':'';
    const counts=step.usage?.counts;
    const fresh=phaseUncached(counts);
    const details=counts?'<small>'+(fresh===null?'输入 '+integerFormat.format(counts.input_tokens):
      '未缓存输入 '+fresh+' · 缓存命中 '+integerFormat.format(counts.cached_input_tokens))+
      ' · 输出 '+integerFormat.format(counts.output_tokens)+'</small>':'';
    const elapsed=step.open_since&&step.elapsed_seconds==null?'尚无结束记录':phaseDuration(step.elapsed_seconds);
    const agents=(step.agents||[]).map((agent,index)=>'<small title="'+h.esc(agent.session_id)+'">Agent '+
      (index+1)+' · '+h.esc(phaseDuration(agent.elapsed_seconds))+
      (agent.open_since?(data.offline?' · 归档时区间未结束':' · 区间未结束'):'')+'</small>').join('');
    return '<tr><th scope="row">Step '+h.esc(step.step)+' '+h.esc(verifierSteps[step.step])+'</th><td>'+
      elapsed+open+agents+'</td><td>'+phaseTokenCount(step.usage)+details+'</td></tr>';
  }).join('');
  const diagnostics=metrics?.diagnostics?.map(code=>({
    invalid_phase_markers:'阶段起止记录有误。',
    invalid_native_usage:'本地 token 记录有误。',
    invalid_agent_activity:'Agent 活动记录有误。'
  })[code]).filter(Boolean).join(' ');
  const attachment=data.role_data.phase_metrics_path;
  return steps.length?'<div class="table-wrap"><table class="verifier-phase-table">'+
    '<thead><tr><th scope="col">阶段</th><th scope="col">已结束区间用时</th><th scope="col">已观测 token</th></tr></thead>'+
    '<tbody>'+rows+'</tbody></table></div>'+
    (diagnostics?'<p class="note">'+h.esc(diagnostics)+'</p>':'')+
    '<p class="note">未结束的阶段只累计到最近活动记录。各 Agent 的已记录用时分别显示。Token 包含缓存命中。</p>'+
    (attachment?h.fileButton(attachment,'查看统计记录'):''):'<p class="note">此版本没有保存阶段计量。</p>';
}
function phasePanel(data){
  return '<details class="verifier-phase-meter" id="verifier-phase-metrics" data-disclosure>'+
    '<summary><span class="verifier-phase-label">阶段用时与 token</span><span class="verifier-phase-values">'+
    h.esc(phaseSummary(data))+'</span></summary><div class="verifier-phase-detail"></div></details>';
}
function patchMarkup(element,markup){
  if(!element||element.pmrMarkup===markup)return false;
  element.innerHTML=markup;
  element.pmrMarkup=markup;
  return true;
}
function updatePhasePanel(container,data,options){
  const values=container.querySelector('.verifier-phase-values');
  if(!values)return;
  const summary=phaseSummary(data,options);
  if(values.textContent!==summary)values.textContent=summary;
  const detail=container.querySelector('.verifier-phase-detail');
  const version=JSON.stringify([data.role_data.phase_metrics,data.role_data.phase_metrics_path]);
  if(detail.pmrMetricsVersion===version)return;
  detail.pmrMetricsVersion=version;
  const scroll=detail.querySelector('.table-wrap')?.scrollLeft??0;
  if(patchMarkup(detail,phaseDetails(data))){
    const table=detail.querySelector('.table-wrap');
    if(table)table.scrollLeft=scroll;
  }
}
function readerNavigation(reader){
  return '<nav class="verifier-reader-tabs" aria-label="核验阅读方式">'+Object.entries(readerViews).map(([view,label])=>
    '<button type="button" data-reader-view="'+view+'" aria-pressed="'+(reader.view===view)+'">'+label+'</button>').join('')+
    '</nav>';
}
const dependencies = n => Array.isArray(n.dependencies)?n.dependencies:[];
const impactReasons = {
  statement_evidence_changed:'陈述、定义或其对应证据有变化',proof_evidence_changed:'证明或引用证据有变化',
  node_added:'新增节点',node_removed:'移除节点',source_binding_changed:'原文或原文定位有变化',
  declaration_mapping_changed:'Lean 对应关系有变化',source_prerequisites_changed:'原文证明前提有变化',
  source_dependent:'依赖受影响的原文节点',lean_declaration_changed:'Lean 编译声明或其依赖有变化',
  lean_source_file_changed:'依赖有改动的 Lean 文件',external_premises_changed:'外部前提有变化',
  unmapped_lean_source_changed:'改动的 Lean 模块无法按声明划定范围',
  frozen_source_changed:'论文版本有变化',project_pins_changed:'Lean 工程配置有变化',
  lean_environment_changed:'Lean 工具链或提取器有变化',imported_modules_changed:'导入模块有变化',
  incomplete_comparison_evidence:'比较证据不齐，需要保守复核'
};
const decisionLabels = {no_change_needed:'无需修改',revision_verified:'修订已复核',needs_revision:'需要修改',unresolved:'待决定'};

function impactSummary(data, nodes) {
  const impact = data.role_data.change_impact;
  const card={key:'impact',label:'改动影响'};
  if (!impact||impact.status==='no_baseline') return {...card,description:'无比较基线',body:h.empty('当前版本没有比较基线。')};
  const categories={main_results:'主要结果登记',contributions:'贡献与新颖性证据',findings:'原稿问题',
    repairs:'稿件修订',obligations:'局部 Lean 核验'};
  const changeLabels={added:'新增',removed:'移除',modified:'已修改'};
  const evidenceChanges=Object.entries(impact.manuscript_changes||{}).map(([key,rows])=>
    '<li>'+h.esc(categories[key])+' · '+Object.entries(rows).map(([id,state])=>h.esc(id+'（'+changeLabels[state]+'）')).join('、')+'</li>').join('');
  const changeList=evidenceChanges?'<ul>'+evidenceChanges+'</ul>':'';
  const nodeById = new Map(nodes.map(node => [node.id, node]));
  const review = data.role_data.revision_review||data.assessment?.change_impact_review;
  const decisions = review?.decisions || {};
  const literature = impact.literature_queue || [];
  const reviewed = row=>['no_change_needed','revision_verified'].includes(row?.decision);
  const literatureDone = literature.filter(row=>reviewed(review?.literature?.[row.kind]?.[row.id])).length;
  const literatureHTML = literature.length?'<details class="details"><summary>文献复核 · '+literatureDone+'/'+
    literature.length+'</summary>'+literature.map(row=>{
      const judgement=review?.literature?.[row.kind]?.[row.id], target=row.current||row.baseline;
      return '<p><strong>'+h.esc((row.kind==='citation'?'引用 · ':'贡献 · ')+row.id)+'</strong> · '+
        h.esc(changeLabels[row.change]+' · '+(decisionLabels[judgement?.decision]||'待独立复核'))+'</p>'+
        (target.results.length?'<p class="note">'+h.esc(target.results.join('、')+' → '+row.id)+'</p>':'')+
        target.nodes.map(id=>nodeById.has(id)?'<button type="button" class="table-button" data-impact-node="'+
          h.esc(id)+'">'+h.esc(nodeName(nodeById.get(id)))+'</button>':'<span>'+h.esc(id)+'</span>').join(' ')+
        (judgement?.reason?'<p class="note">'+h.esc(judgement.reason)+'</p>':'');
    }).join('')+'</details>':'';
  if (!impact.review_queue?.length) return {...card,done:literatureDone,total:literature.length,
    description:literature.length?'文献条目已复核':changeList?'论文核验记录有变化':'无待复核改动',
    body:literatureHTML+changeList||h.empty('版本比较没有发现需要复核的节点。')};
  const split = impact.review_queues;
  const queue=split?Object.entries(split).flatMap(([role,ids])=>ids.map(id=>decisions[id]?.[role])):
    impact.review_queue.map(id=>decisions[id]);
  const done=queue.filter(reviewed).length;
  const dimension = {statement:'陈述',proof:'证明'};
  const list = impact.nodes.filter(row => row.needs_review).map(row => {
    const node = nodeById.get(row.id), label = h.esc(node ? nodeName(node) : row.id);
    if(split){
      const entries=Object.entries(row.dimensions);
      const kind=impact.status==='conservative'?'uncertain':(entries.length>1?'both':entries[0][0]);
      const delta=!row.present_before?' · 新增':!row.present_after?' · 已移除':'';
      const item=(node?'<button type="button" class="table-button" data-impact-node="'+h.esc(row.id)+'">'+label+'</button>':label)+delta;
      const details=entries.map(([role,evidence])=>{
        const judgement=decisions[row.id]?.[role];
        return '<p><strong>'+dimension[role]+'</strong> · '+h.esc(decisionLabels[judgement?.decision]||'待独立复核')+'</p><p class="note">'+
          h.esc(evidence.reasons.map(code=>impactReasons[code]||code).join('、'))+'</p>'+
          evidence.paths.map(path=>'<p class="note">'+(path.edition==='baseline'?'基线':'当前')+' · <code>'+
            h.esc(path.path.map(vertex=>vertex.id).join(' → '))+'</code></p>'+
            (path.evidence?h.technical('新旧证据','<pre>'+h.esc(JSON.stringify(path.evidence,null,2))+'</pre>'):'' )).join('')+
          (judgement?.reason?'<p>'+h.esc(judgement.reason)+'</p>':'');
      }).join('');
      return '<details class="details" data-impact-scope="'+kind+'"><summary>'+item+'</summary>'+details+'</details>';
    }
    const decision = h.esc(decisionLabels[decisions[row.id]?.decision] || '待独立复核');
    const reasons = h.esc(row.reasons.map(code => impactReasons[code] || code).join('、'));
    return node
      ? `<button class="research-action" data-impact-node="${h.esc(row.id)}"><strong>${label}</strong><span>${decision}</span><small>${reasons}</small></button>`
      : `<div class="research-action"><strong>${label}</strong><span>${decision}</span><small>${reasons}</small></div>`;
  });
  const link = data.role_data.change_impact_path;
  const needsChange=queue.filter(row=>row?.decision==='needs_revision').length;
  const scope=split?'<p class="note">陈述复核 '+split.statement.length+' 项 · 证明复核 '+split.proof.length+
    ' 项 · 已判定需修改 '+needsChange+' 项</p>'+
    '<select data-impact-filter aria-label="筛选改动影响"><option value="">全部</option><option value="statement">仅陈述</option><option value="proof">仅证明</option><option value="both">两者</option><option value="uncertain">证据不足</option></select>':
    '<p class="note">Lean 编译声明及依赖有变化 '+impact.summary.compiled_impact+' 项。</p>';
  return {...card,done:done+literatureDone,total:queue.length+literature.length,
    description:literature.length?'受影响条目已复核':split?'陈述与证明已复核':'受影响节点已复核',
    body:scope+changeList+literatureHTML+'<div class="research-action-list">'+list.join('')+'</div>'+
      (link?h.fileButton(link,'下载影响清单'):'')};
}

function frontierSummary(nodes,outcome){
  const refuted=new Set(Object.values(outcome?.confirmed_findings||{}).filter(row=>row.kind==='theorem').map(row=>row.node));
  const frontier=outcome?.scope_complete?[]:verifierFrontier(nodes).filter(({node})=>!refuted.has(node.id));
  const total=nodes.filter(n=>!n.context&&n.state_key!=='excluded').length;
  const list=frontier.map(({node,action,reason})=>'<button type="button" class="research-action" data-frontier-node="'+
    h.esc(node.id)+'"><strong>'+h.esc(nodeName(node))+'</strong><span>'+h.esc(action)+'</span><small>'+
    h.esc(reason)+'</small></button>').join('');
  return {key:'frontier',label:'待处理节点',done:total-frontier.length,total,
    description:total?frontier.length+' 项待处理':'尚无可统计的节点',
    body:list?'<p class="note">尚有 '+frontier.length+' 个节点待处理。</p><div class="research-action-list">'+list+'</div>':
      h.empty(total?'当前范围没有待处理的数学节点。':'当前范围尚无可统计的数学节点。')};
}

function presentNode(n,data){
  const evidence=data.role_data.source_evidence;
  const definition=evidence?.definitions?.[n.id];
  const display=data.presentation?.nodes?.[n.id];
  const title=display?.numbered&&display.number?display.title:definition?.number?
    '正文定义 '+String(definition.number).padStart(2,'0'):nodeName(n);
  const is_main=evidence?.manuscript_policy?(evidence.main_nodes||[]).includes(n.id):n.is_main;
  const node={...n,display,title,is_main},checks=nodeVerification(data,node),items=[...checks.subject,...checks.proof];
  return {...node,verification:checks,display_status:n.formal_status==='refuted'?'有 Lean 反驳证据':n.context?'背景材料':(n.kind==='definition'?'定义':'主干')+' '+checks.subject.filter(c=>c.state==='passed').length+'/2'+(checks.proof.length?' · 证明 '+checks.proof.filter(c=>c.state==='passed').length+'/3':''),
    display_color:n.context?'#8c91a2':items.some(c=>c.state==='failed')?'#c35361':items.every(c=>c.state==='passed')?'#16836e':items.some(c=>c.state==='passed')?'#b77b26':'#8190a6'};
}

function nodeLiveCard(live,id,commands){
  if(!live)return '';
  const executing=live.executing&&!live.stale;
  const output=live.command?.path;
  const card=`<div class="node-live-card ${executing?'executing':''}">
    <div><strong>${h.esc(activityLabel(live))}</strong><span data-node-last-time></span></div>
    <p>${h.esc(phaseName(live.phase))} · ${h.esc(live.message)}</p>
    ${live.total?`<progress value="${Number(live.completed)||0}" max="${Number(live.total)||1}" aria-label="此节点当前步骤的已报告进度"></progress>
      <small>${h.esc(live.completed)} / ${h.esc(live.total)} · 当前步骤</small>`:''}
    ${output?`<div class="flex">${h.fileButton(output+'/stdout.txt','实时输出')}
      ${commands.has(live.command.id)?h.fileButton(output+'/receipt.json','执行回执'):''}</div>`:''}</div>`;
  return executing||live.state==='failed'?card:
    h.disclosure('节点阶段记录 · '+activityLabel(live),card,'verifier-node-activity-'+id);
}

function commandCard(c){
  return `<div class="node-command"><span>${h.esc(phaseName(c.kind))} · 退出 ${h.esc(c.exit_code)}</span><div class="flex">
    ${h.fileButton('commands/'+c.id+'/stdout.txt','输出')}${h.fileButton('commands/'+c.id+'/receipt.json','回执')}</div></div>`;
}

function patchNodeEvidence(box,data,node,page){
  const {id,activity:live}=node, subject=data.role_data.current_artifact;
  const receipts=new Map(data.commands.map(command=>[command.id,command]));
  const slot=box.querySelector('[data-node-live]');
  if(patchMarkup(slot,nodeLiveCard(live,id,receipts)))h.bindDisclosures(slot,page);
  const stamp=slot.querySelector('[data-node-last-time]');
  if(stamp){
    const time=h.date(live?.updated_at);
    if(stamp.textContent!==time)stamp.textContent=time;
  }
  const direct=data.commands.filter(command=>command.node_id===id&&command.subject_id===subject);
  const associated=[...new Set(Object.values(node.commands||{}))].map(cid=>receipts.get(cid)).filter(Boolean);
  const events=data.events.filter(event=>event.action==='live_progress'&&event.details?.node_id===id&&
    event.details?.subject_id===subject).slice(-8).reverse();
  const summary=box.querySelector('[data-node-execution] > summary');
  const title='节点执行与关联证据（'+(direct.length+associated.length)+' 项）';
  if(summary.textContent!==title)summary.textContent=title;
  patchMarkup(box.querySelector('[data-node-execution] > div'),events.map(e=>`<div class="node-event"><time>${h.date(e.time)}</time>
    <strong>${h.esc(activityLabel(e.details))} · ${h.esc(phaseName(e.details.phase))}</strong><p>${h.esc(e.details.message)}</p></div>`).join('')+
    (direct.length?'<p class="note">本节点的实际命令</p>':'')+direct.map(commandCard).join('')+
    (associated.length?'<p class="note">报告关联的构建/审计证据，可由多个节点共同引用。</p>':'')+associated.map(commandCard).join('')+
    (!direct.length&&!associated.length&&!events.length?h.empty('尚无此节点的执行回执。'):''));
}

export function render(container, data) {
  container.pmrCaptureReading?.();
  container.pmrCaptureReading=null;
  container.pmrUpdateGraph=null;
  container.pmrData = data;
  bindLocalEvidence(container);
  const assessment=data.assessment||{},nodes=verifierNodes(data).map(n=>presentNode(n,data)),
    summary=summarizeNodes(nodes),page=stateFor(data.run.key),graphKey='verifier/'+data.run.key;
  const annotations=reportAnnotations(data);
  container.pmrRefreshReviewNotes=()=>displayReviewNotes(container,annotations);
  const reader=page.reader??={};
  let refreshAI=()=>{};
  const paperLayout=paperLayoutFor(data,nodes);
  const offline=Boolean(data.offline),params=h.readerParams(data),requested=params.get('node'),view=params.get('view'),start=Number(params.get('line'));
  const savedTable=!view&&page.mode==='table';
  reader.view=view==='imports'?'source':Object.hasOwn(readerViews,view)?view:savedTable?'mapping':'graph';
  reader.imports=view==='imports'||params.get('imports')==='1';
  const order=params.get('order');
  reader.order=paperLayout&&view!=='imports'&&(order==='paper'||(order!=='dependencies'&&!reader.imports))?'paper':'dependencies';
  reader.part=paperLayout?params.get('part'):null;
  reader.section=reader.part?params.get('section'):null;
  reader.map=params.get('map')==='table'||savedTable?'table':'compare';
  reader.check=reader.view==='mapping'&&reader.map==='compare'&&reportChecks.has(params.get('check'))?params.get('check'):null;
  reader.step=reader.view==='mapping'&&reader.map==='compare'?params.get('step'):null;
  reader.literatureMode=params.get('literature')==='citations'?'citations':'novelty';
  reader.declaration=params.get('decl');
  reader.module=params.get('mod');
  reader.lines=Number.isInteger(start)&&start>0?[start,Math.max(start,Number(params.get('end'))||start)]:null;
  const mode=reader.view==='graph'?'graph':reader.view==='mapping'&&reader.map==='table'?'table':null;
  const requestedScope=params.get('graph');
  const main=nodes.filter(n=>n.is_main&&!n.context);
  const defaultScope=main.length&&(!requested||main.some(n=>n.id===requested))?'contributions':'full';
  const scope=mode==='graph'&&['full','numbered','contributions'].includes(requestedScope)?requestedScope:
    mode==='graph'?defaultScope:'full';
  const full=scope==='full', concise=scope==='numbered', numbered=numberedNodes(nodes);
  const graphNodes=full?nodes:projectGraph(nodes,concise?numbered:main);
  const graphById=new Map(graphNodes.map(n=>[n.id,n]));
  if(graphById.has(requested))page.selected=requested;
  if(!graphById.has(page.selected))page.selected=graphNodes.find(n=>n.is_main&&n.display?.paper_item)?.id||
    graphNodes.find(n=>n.is_main)?.id||graphNodes[0]?.id;
  const currentExport=data.role_data.current_is_exported===true;
  function address(changes){
    history.replaceState(null,'',h.readerHref(data,{run:data.run.key,order:paperLayout?reader.order:null,...changes}));
  }
  if(view==='imports')address({view:'source',imports:'1'});
  if(params.get('jump')==='1'){
    reader.reading={};
    address({jump:null});
  }
  function open(next,map=reader.map,step=null){
    if(next==='source'&&!reader.module&&!paperLayout){
      const snippets=nodes.find(n=>n.id===page.selected)?.display?.snippets||[];
      const snippet=snippets.find(s=>moduleForSnippet(data,s));
      if(snippet)setModule(moduleForSnippet(data,snippet).file,[snippet.start_line,snippet.end_line]);
    }
    address({view:next,map:next==='mapping'&&map==='table'?'table':null,check:null,step});
    render(container,container.pmrData||data);
  }
  function openReview(id,check,featured){
    const current=container.pmrData||data;
    const step=check==='proof-semantic'?originalProofFocus(current,id).sid:null;
    page.reportReturn={node:page.selected,scope,featured,target:id};
    address({view:'mapping',map:null,node:id,check,step:step??null,decl:null,part:null,section:null,mod:null,line:null,end:null});
    render(container,current);
    window.scrollTo(0,0);
    container.querySelector('#review-focus-title')?.focus({preventScroll:true});
  }
  function returnToOverview(){
    const origin=page.reportReturn;
    address({view:'graph',map:null,node:origin?.node??null,graph:origin?.scope??params.get('graph'),
      check:null,step:null,decl:null,part:null,section:null,mod:null,line:null,end:null});
    render(container,container.pmrData||data);
    window.scrollTo(0,0);
    const target=origin?.featured?container.querySelector('[data-report-spotlight]'):
      Array.from(container.querySelectorAll('[data-report-check-node]')).find(button=>button.dataset.reportCheckNode===origin?.target);
    (target||container.querySelector('#report-statistics-title'))?.focus({preventScroll:true});
  }
  function setLiterature(mode){
    reader.literatureMode=mode;
    address({literature:mode==='citations'?'citations':null});
  }
  function switchGraph(scope,id=page.selected){
    address({graph:scope,node:id??null,decl:null,part:null,section:null});
    render(container,container.pmrData||data);
  }
  function setNode(id,resetPosition=false){
    if(page.selected!==id||resetPosition)Object.assign(reader,{declaration:null,part:null,section:null,step:null});
    page.selected=id;
    address({node:id,decl:reader.declaration,part:reader.part,section:reader.section,step:reader.step});
    refreshAI();
  }
  function setDeclaration(declaration,module=null,lines=null,position=null){
    const part=position?.role??null,section=position?.section.id??null;
    Object.assign(reader,{declaration,module,lines,part,section});
    address({node:page.selected,decl:declaration,mod:module,line:lines?.[0],end:lines?.[1],part,section});
    refreshAI();
  }
  function setModule(id,lines=null){
    Object.assign(reader,{module:id,lines});
    address({mod:id,line:reader.lines?.[0],end:reader.lines?.[1]});
  }
  function setImports(visible){
    reader.imports=visible;
    address({imports:visible?'1':null});
  }
  function setSourceOrder(order){
    address({order,imports:order==='dependencies'?'1':null});
    render(container,container.pmrData||data);
    container.querySelector('[data-source-order][aria-pressed="true"]')?.focus({preventScroll:true});
  }
  function openSource(snippet){
    const module=moduleForSnippet(container.pmrData||data,snippet);
    if(module){
      reader.sourceReading=null;
      setModule(module.file,[snippet.start_line,snippet.end_line]);
      open('source');
    }
  }
  const formalBlockers=assessment.formalization_blockers??assessment.blockers;
  const paperSupported=currentExport&&paperProofSupported(assessment,nodes,data.role_data.source_evidence?.statements);
  const task=data.role_data.verification_task, scoped=task?.scope==='scoped';
  const routeRequired=task?task.proof_route==='required':data.role_data.source_evidence?.proof_route_required;
  const routeStatus=routeRequired
    ? '<span class="gate-value '+(assessment.original_proof_route_complete===true?'good':'neutral')+'">'+
      (task?.required_proof_ids?.length?'指定':'')+
      (assessment.original_proof_route_complete===true?'原文证明路线已核对':'原文证明路线待验收')+'</span>' : '';
  const formalVerified=nodes.filter(n=>n.formal_evidence_complete).length;
  const graphSummary=full?summary:summarizeNodes(graphNodes);
  const graphVerified=full?formalVerified:graphNodes.filter(n=>n.formal_evidence_complete).length;
  const manuscriptReview=assessment.manuscript_review||data.role_data.manuscript_review;
  const graphRefuted=graphNodes.filter(n=>n.state_key==='refuted').length;
  const nextWork=offline?'':workflowNextLabel(data.role_data.workflow,nodes);
  const strict=currentExport&&assessment.strict_formalization_complete===true&&summary.mathematical>0&&formalVerified===summary.mathematical&&
    [formalBlockers,assessment.conditional_dependencies].every(x=>x==null||Array.isArray(x)&&x.length===0);
  container.pmrVerdictEvidence={strict,paperSupported};
  const executionOptions={commandRunning:phaseClock(data).executing,...container.pmrExecutionOptions};
  const execution=h.executionStatus(data.run.activity,executionOptions).state;
  const verdict=verifierVerdict(data,{...container.pmrVerdictEvidence,execution});
  container.className='compact-workbench verifier-workbench';
  container.innerHTML = `<div class="verifier-reader-head">
    ${readerNavigation(reader)}
    ${data.role_data.current_artifact?'<button type="button" class="button secondary small verifier-ai-toggle" aria-controls="verifier-ai" aria-expanded="false" data-verifier-ai-toggle>问 AI</button>':''}
    <div class="compact-status verifier-status-line" aria-label="当前版本的验收状态">
      ${verdictBadge(verdict)}
      <strong class="${strict?'strict':''}" data-verifier-lean-status>${strict?(scoped?'范围内':'全文')+' Lean 形式化已通过（'+formalVerified+' 项）':'逐项严格验收 '+formalVerified+' / '+summary.mathematical}</strong>
      ${scoped?'<span>局部核验</span>':''}
      <span>人工${h.esc(h.label(data.run.human_review))}</span>
      ${!currentExport?'<span class="verifier-pending-export" title="历史导出记录适用于其原版本。">当前版本待导出</span>':''}
      <span data-verifier-executing-nodes ${summary.executing?'':'hidden'}>${summary.executing?'执行中 '+summary.executing:''}</span>
      ${paperSupported?'<span>'+(scoped?'范围内的':'')+'原文数学证明已有独立支持</span>':''}
      ${routeStatus}
      ${offline?'':`<span class="verifier-monitor-access"><a class="verifier-monitor-link" data-tab="logs" href="${h.esc(h.readerHref(data,{tab:'logs',run:data.run.key}))}">运行监控</a>${h.executionIndicator(data.run.activity,executionOptions)}</span>`}
    </div>
    ${phasePanel(data)}
  </div>
  ${annotations?reviewNoteHTML():''}
  ${mode==='graph'?'<div data-report-statistics></div>':''}
  ${mode?`
  <section class="panel verifier-graph-panel" data-graph-mode="${scope}" aria-label="${mode==='graph'?'节点依赖图':'核验情况'}"><div class="panel-body">
    ${mode==='graph'?`<div class="verifier-graph-heading"><h2>${scope==='contributions'?'主要贡献图':'节点依赖图'}</h2>
      <div class="verifier-graph-modes" role="group" aria-label="依赖图范围">
        <button type="button" data-graph-scope="contributions" aria-pressed="${scope==='contributions'}">主要贡献图 <small>${main.length}</small></button>
        <button type="button" data-graph-scope="numbered" aria-pressed="${concise}">简洁版 <small>${numbered.length}</small></button>
        <button type="button" data-graph-scope="full" aria-pressed="${full}">完整版 <small>${nodes.length}</small></button>
      </div></div>
      <div class="workflow-next" ${nextWork?'':'hidden'}><span><strong>下一步</strong> <span data-next-work>${h.esc(nextWork)}</span></span><button type="button" class="button secondary small" data-reader-view="evidence">查看核查记录</button></div>`:''}
    ${mode==='graph'?'<details class="compact-details verifier-graph-filters" id="verifier-graph-filters" data-disclosure><summary>筛选节点与状态</summary><div class="compact-details-body">':''}
    <div class="verifier-controls">
      <input class="search" id="node-search" aria-label="搜索核验条目" placeholder="搜索节点、陈述、Lean 声明或原文位置…">
      <select id="node-kind" aria-label="筛选核验条目"><option value="math">全部数学项</option><option value="main">主定理</option><option value="numbered">编号结论</option><option value="definition">定义</option><option value="prose">正文补充</option><option value="context">背景材料</option><option value="all">全部条目</option></select>
      <select id="node-status" aria-label="筛选节点完成情况"><option value="">全部完成情况</option><option value="@verified">核验证据齐备</option><option value="@pending">尚待完整验收</option><option value="proved">Lean 已证明</option><option value="defined">Lean 已定义</option><option value="unresolved">尚未解决</option><option value="refuted">已反驳</option><option value="dependency_blocked">依赖阻塞</option><option value="out_of_scope">明确范围外</option><option value="@needs_work">原证明或对应需复核</option></select>
      ${offline?'':'<select id="node-live-status" aria-label="筛选节点实时活动"><option value="">全部活动</option><option value="executing">实际执行中</option><option value="reported">近期阶段报告</option><option value="waiting">等待</option><option value="failed">执行失败</option><option value="stale">活动已过期</option></select>'}<button type="button" class="button secondary small" id="clear-node-filters">清除筛选</button>${mode==='table'?'<button type="button" class="button secondary small" data-reader-map="compare">PDF 对照</button>':''}</div>
    <div class="node-state-summary" aria-label="节点状态概览"><span class="node-count" id="node-match-count"></span>${[
      ['verified','形式化已验收',graphVerified],['pending','形式化待验收',graphSummary.mathematical-graphVerified-graphRefuted],
      ...(graphRefuted?[['refuted','有 Lean 反驳',graphRefuted]]:[]),
      ...(full?[['context','背景',graphSummary.context]]:[])
    ].map(([key,label,count])=>`<span class="node-state-key" style="--key-color:${nodeStates[key][1]}">${label} ${count}</span>`).join('')}</div>
    ${mode==='graph'?'</div></details>':''}
    ${graphNodes.length?`<div class="verification-workspace ${mode==='table'?'table-mode':''}">
      <div class="verification-canvas-column">${mode==='graph'?'<div id="verifier-graph"></div>'+
        (full?'<details class="research-details node-palette-details" id="verifier-node-palette-details" data-disclosure><summary>全部节点的完成情况</summary><div id="verifier-node-palette" class="node-palette"></div></details>':''):
        nodeStatusTable(data,nodes)}
      <div id="node-filter-empty" class="empty" hidden>没有匹配的节点。可清除筛选查看全部条目。</div></div>
      <aside id="verifier-node-detail" class="node-inspector" aria-label="选中节点的核验详情"></aside>
    </div>`:h.empty(concise?'当前版本尚无已定位正式编号的定义或结论。可切换完整版查看全部节点。':
      full?'尚未保存可核验的原文节点。':'当前版本尚未登记主要结果。')}
    ${mode==='graph'?h.disclosure('连线与状态说明','<p class="note">'+
      (concise?'简洁版含已定位正式编号的定义和结论。虚线表示经过隐藏的前置节点。':
        !full?'主要贡献图显示承载主要贡献的条目。虚线表示间接依赖，点击节点查看前置路径。':
        '完整版包含正文定义、辅助节点和背景材料。背景联系用虚线，缺失的报告外依赖用虚线框。')+
      ' 节点分别统计主干和证明已通过的检查项。</p>','verifier-graph-legend'):''}
  </div></section>
  ${mode==='graph'?progressCards([impactSummary(data,nodes),...sourceOverview(data,nodes),frontierSummary(nodes,manuscriptReview)],page.progressCard):''}
  ${mode==='graph'?`<section class="panel numbered-node-status" aria-label="编号条目核验情况"><div class="panel-body">
      <div class="numbered-node-heading"><h2>编号条目核验情况</h2><small id="numbered-node-count">${numbered.length} 项</small></div>
      ${numbered.length?nodeStatusTable(data,numbered,{numbered:true})+
        '<div id="numbered-filter-empty" class="empty" hidden>没有符合当前筛选的编号条目。</div>':
        h.empty('当前版本尚无已定位正式编号的定义或结论。')}
    </div></section>`:''}
  `:'<div id="verifier-reader-content"></div>'}`;
  container.pmrRefreshReviewNotes();
  const openSourceEdit=mountSourceEditControls(container,()=>({data:container.pmrData||data,nodes,reader,
    pdfPage:Number(container.querySelector('[aria-label="论文 PDF页码"]')?.value)||null}));
  refreshAI=mountVerifierAI(container,page,()=>({data:container.pmrData||data,annotations,openSourceEdit,
    node:nodes.find(n=>n.id===page.selected),declaration:reader.declaration}),route=>{
      address(route);
      render(container,container.pmrData||data);
    });
  for(const control of container.querySelectorAll('[data-reader-view],[data-reader-map]')){
    control.addEventListener('click',()=>{
      if(control.dataset.literatureSection)setLiterature(control.dataset.literatureSection);
      if(control.dataset.readerView)open(control.dataset.readerView);
      else open('mapping',control.dataset.readerMap);
      container.querySelector('[data-reader-view][aria-pressed="true"]')?.focus({preventScroll:true});
    });
  }
  h.bindDisclosures(container,page);
  container.querySelector('#verifier-phase-metrics').addEventListener('keydown',event=>{
    const meter=event.currentTarget;
    if(event.key!=='Escape'||!meter.open)return;
    event.stopPropagation();
    meter.open=false;
    meter.querySelector('summary').focus({preventScroll:true});
  });
  updatePhasePanel(container,data);
  if(!mode){
    container.pmrCaptureReading=mountReader(container.querySelector('#verifier-reader-content'),{
      data,nodes,reader,paperLayout,selected:page.selected,setNode,setModule,setImports,setSourceOrder,setDeclaration,setLiterature,open,
      annotations,refreshReviewNotes:container.pmrRefreshReviewNotes,returnToOverview
    });
    return;
  }
  bindProgressCards(container,page);
  for(const control of container.querySelectorAll('[data-graph-scope]'))control.addEventListener('click',()=>{
    if(control.getAttribute('aria-pressed')==='true')return;
    switchGraph(control.dataset.graphScope);
    container.querySelector('[data-graph-scope][aria-pressed="true"]')?.focus({preventScroll:true});
  });
  let controller=null;
  const nodeIndex=new Map(nodes.map(n=>[n.id,n]));
  const activityFor=id=>container.pmrData.role_data.node_activity?.nodes?.[id];
  const findNode=id=>nodeIndex.get(id);
  let snippetRequest;
  function inspect(id, placeholder=null) {
    snippetRequest?.abort();
    const current=container.pmrData||data,n=findNode(id)||placeholder||{id,external:true};setNode(id);
    const box=container.querySelector('#verifier-node-detail');
    if(n.external){box.innerHTML=`<span class="eyebrow">报告外依赖</span><h3>${h.esc(id)}</h3><div class="notice">当前报告引用此编号，但没有提供对应节点。不能将其显示为已证明或已完成。</div>`;container.querySelectorAll('[data-verifier-row],[data-palette-node]').forEach(el=>el.classList.remove('node-selected'));return;}
    const original=typeof n.original_proof==='object'&&n.original_proof?n.original_proof:{},
      mapped=current.files.find(f=>f.sha256&&f.sha256===n.proof_sha256&&typeof n.proof_file==='string'&&f.path.endsWith(n.proof_file)),
      excerpt=current.files.find(f=>f.sha256&&f.sha256===n.source_excerpt_sha256);
    box.innerHTML=`<div class="inspector-heading"><div><span class="eyebrow">${h.esc(n.display?.number?'PDF 第 '+n.display.page+' 页':n.display?.paper_item?(n.display.numbered?'当前论文 · PDF 编号待定位':'当前论文 · 未编号正文'):'原始候选 · 辅助项')}</span><h3 tabindex="-1">${h.esc(nodeName(n))}</h3></div>
      <div class="flex">${offline&&current.role_data.subject_sha256?'<button type="button" class="button secondary small" data-offline-annotation-node="'+h.esc(id)+'">条目批注</button>':''}
      ${n.context?'':sourceEditButton(current,id)}</div></div>${verificationCards(current,n)}
      ${annotations?.has(id)?reviewNoteHTML(id):''}
      <div data-node-live></div>
      <section class="inspector-section source-statement-section"><div class="inspector-section-head"><h4>${n.display?.context_excerpt?'原文所在段落（含上下文）':n.display?.paper_item?'原文陈述':'原始候选陈述'}</h4><div class="flex">${n.display?.pdf_file?h.fileButton(n.display.pdf_file,'原 PDF'):''}${excerpt?h.fileButton(excerpt.path,'TeX 摘录'):''}${n.display?.paper_item?'<button type="button" class="button secondary small" data-node-compare>论文对照</button>':''}</div></div>${statementHTML(current,n)}</section>
      <section class="inspector-section lean-source-section"><h4>对应 Lean 代码</h4><div data-node-code></div></section>
      ${registeredDetails(current,id,step=>sourceEditButton(current,id,{part:'proof',step,label:'审查此步'}))}${manuscriptFindingsHTML(current,nodes,id)}
      ${graphById.get(id)?.indirect_paths?.length?h.disclosure('间接依赖路径',
        '<ul>'+graphById.get(id).indirect_paths.map(path=>'<li>'+h.esc(path.map(key=>nodeName(findNode(key)||{id:key})).join(' → '))+'</li>').join('')+'</ul>',
        'verifier-indirect-paths-'+id):''}
      <section class="inspector-section"><h4>证明前提 <span>${dependencies(n).length}</span></h4><div class="dependency-chips">${dependencies(n).map(dep=>{const target=findNode(dep);return `<button type="button" data-select-dependency="${h.esc(dep)}" style="--node-color:${nodeStates[target?.state_key||'external'][1]}"><i></i>${h.esc(nodeName(target||{id:dep}))}</button>`;}).join('')||'<span class="muted">没有已列出的前置节点</span>'}</div>${Array.isArray(n.context_dependencies)&&n.context_dependencies.length?'<p class="note">背景联系（不作证明前提）：'+h.esc(n.context_dependencies.map(id=>nodeName(findNode(id)||{id})).join(', '))+'</p>':''}</section>
      <details class="details" ${n.state_key==='needs_work'?'open':''}><summary>语义与原文证明审查</summary><div class="prose small">${h.esc(n.review_reason||'未记录独立审查理由。')}</div><p class="note">原证明：${h.esc(h.label(n.proof_state))} ${h.esc(original.reason||original.summary||'')}</p></details>
      <details class="details"><summary>Lean 声明与公理</summary><div><code class="declaration-list">${h.esc(textValue(n.lean_declarations)||n.owning_declaration||'未列出证明声明')}</code><p class="note">实际依赖公理：${h.esc(textValue(n.axioms)||'未记录')}</p>${n.proof_file&&!mapped?'<p class="notice">当前清单中没有与 proof_sha256 一致的 Lean 文件，未提供替代文件链接。</p>':''}</div></details>
      <details class="technical-details" data-node-execution><summary></summary><div></div></details>
      <details class="details"><summary>原文位置、证明摘录与版本记录</summary><div><p>${h.esc(n.source_locator||'')}</p><pre>${h.esc(n.source_proof_excerpt_tex||'没有单独保存书面证明摘录。')}</pre><p class="note">原文：<code>${h.esc(n.source_sha256||'未记录')}</code></p><p class="note">审查：${h.esc(n.review_id||'未记录')} · 人工审查：${h.esc(h.label(n.human_review||data.run.human_review))}</p></div></details>`;
    container.pmrRefreshReviewNotes();
    const excerptBox=box.querySelector('#node-statement.prose');
    if(excerptBox)h.rich(excerptBox,originalStatementText(n),sourceTexOptions(current,n));
    box.querySelector('[data-node-compare]')?.addEventListener('click',()=>open('mapping','compare'));
    box.querySelectorAll('.pdf-statement img').forEach(img=>img.addEventListener('error',()=>{img.replaceWith(Object.assign(document.createElement('p'),{className:'notice',textContent:'原文 PDF 片段未能加载，请打开原 PDF 核对。'}));}));
    h.bindDisclosures(box,page);
    patchNodeEvidence(box,current,{...n,activity:activityFor(id)},page);
    bindSourceJumps(box,n,openSource);
    const target=box.querySelector('[data-node-code]');
    snippetRequest=new AbortController();
    mountNodeCode(target,current,n,snippet=>sourceJump(current,snippet),snippetRequest.signal).then(()=>{
      if(target.isConnected)bindSourceJumps(target,n,openSource);
    });
    box.querySelectorAll('[data-select-dependency]').forEach(b=>b.addEventListener('click',()=>select(b.dataset.selectDependency,true)));
    container.querySelectorAll('[data-verifier-row],[data-palette-node]').forEach(el=>{const picked=(el.dataset.id||el.dataset.paletteNode)===id;el.classList.toggle('node-selected',picked);if(el.dataset.paletteNode)el.setAttribute('aria-pressed',String(picked));});
  }
  function select(id,move=false,reveal=false){
    if(!full&&!graphById.has(id))switchGraph('full',id);
    else if(controller)controller.select(id,move);
    else if(graphById.has(id))inspect(id);
    if(reveal)container.querySelector('#verifier-node-detail')?.scrollIntoView({block:'nearest'});
  }
  if(mode==='graph'&&graphNodes.length)controller=mountGraph(container.querySelector('#verifier-graph'),graphNodes,{
    key:full?graphKey:graphKey+'/'+scope,id:'verification-graph',offline,selected:page.selected,onSelect:inspect,
    fitInitial:scope==='contributions',clearOnBlank:true,onBlank:()=>clearFilters('all'),filename:'verifier-'+scope+'-dependencies.svg'
  });else if(mode==='table'&&nodes.length)inspect(page.selected);
  const search=container.querySelector('#node-search'),kind=container.querySelector('#node-kind'),status=container.querySelector('#node-status'),liveFilter=container.querySelector('#node-live-status');
  search.value=page.search;kind.value=page.kind;status.value=page.status;if(liveFilter)liveFilter.value=page.live;
  const palette=container.querySelector('#verifier-node-palette');
  if(palette){
    palette.innerHTML=graphNodes.map(n=>`<button type="button" data-palette-node="${h.esc(n.id)}"
      class="node-tile ${n.id===page.selected?'node-selected':''}" style="--node-color:${nodeStates[n.state_key][1]}"
      aria-pressed="${n.id===page.selected}"><i></i><span>${h.esc(nodeName(n))}</span><small></small></button>`).join('');
    palette.addEventListener('click',event=>{
      const tile=event.target.closest('[data-palette-node]');
      if(tile)select(tile.dataset.paletteNode,true);
    });
  }
  function matches(n){const q=page.search.toLowerCase(),belongs=page.kind==='all'||(page.kind==='context'?n.context:!n.context&&(page.kind==='main'?n.is_main:page.kind==='numbered'?(n.display?Boolean(n.display.number):n.numbered):page.kind==='definition'?n.kind==='definition':page.kind==='prose'?!n.numbered&&n.kind!=='definition':true)),
    byStatus=!page.status||(page.status==='@verified'?n.formal_evidence_complete:page.status==='@pending'?!n.context&&!n.formal_evidence_complete:page.status==='@needs_work'?n.state_key==='needs_work':(n.formal_status||'unresolved')===page.status),a=activityFor(n.id),
    byLive=!page.live||(page.live==='executing'?a?.executing&&!a.stale:page.live==='reported'?!a?.stale&&!a?.executing&&['running','waiting'].includes(a?.state):page.live==='stale'?a?.stale:page.live==='waiting'?a?.state==='waiting'&&!a.stale:a?.state===page.live);
    return belongs&&byStatus&&byLive&&(!q||[n.id,nodeName(n),n.statement,n.source_locator,textValue(n.lean_declarations)].map(textValue).join(' ').toLowerCase().includes(q));}
  function filter(){
    const visible=graphNodes.filter(matches),ids=new Set(visible.map(n=>n.id));
    const count=container.querySelector('#node-match-count'),label=`${visible.length} / ${graphNodes.length} 个条目匹配`;
    if(count.textContent!==label)count.textContent=label;
    const empty=container.querySelector('#node-filter-empty'),numberedEmpty=container.querySelector('#numbered-filter-empty');
    if(empty&&empty.hidden!==Boolean(visible.length))empty.hidden=Boolean(visible.length);
    const numberedIds=full?ids:new Set(numbered.filter(matches).map(n=>n.id));
    const hasNumbered=numbered.some(n=>numberedIds.has(n.id));
    if(numberedEmpty&&numberedEmpty.hidden!==hasNumbered)numberedEmpty.hidden=hasNumbered;
    container.querySelectorAll('[data-verifier-row]').forEach(row=>row.toggleAttribute('hidden',
      !(row.closest('.numbered-table-scroll')?numberedIds:ids).has(row.dataset.id)));
    for(const tile of palette?.children||[]){
      const id=tile.dataset.paletteNode,n=graphById.get(id),live=activityFor(id);
      const status=n.display_status||n.state_label;
      const title=live?status+' · '+activityLabel(live)+' · '+phaseName(live.phase):status;
      const label=live&&!live.stale&&['running','waiting','failed'].includes(live.state)?activityLabel(live):status;
      tile.toggleAttribute('hidden',!ids.has(id));
      tile.classList.toggle('is-executing',Boolean(live?.executing&&!live.stale));
      if(tile.title!==title)tile.title=title;
      if(tile.lastElementChild.textContent!==label)tile.lastElementChild.textContent=label;
    }
    container.querySelectorAll('.dag-node').forEach(n=>n.classList.toggle('filter-muted',!ids.has(n.dataset.nodeId)&&!controller?.graph.byId.get(n.dataset.nodeId)?.external));}
  for(const [el,field,event] of [[search,'search','input'],[kind,'kind','change'],[status,'status','change'],[liveFilter,'live','change']])el?.addEventListener(event,()=>{page[field]=el.value;filter();});
  function clearFilters(scope='math'){Object.assign(page,{kind:scope,status:'',live:'',search:''});search.value='';kind.value=scope;status.value='';if(liveFilter)liveFilter.value='';filter();}
  container.querySelector('#clear-node-filters').addEventListener('click',()=>clearFilters());
  const statistics=container.querySelector('[data-report-statistics]');
  if(statistics)mountReportStatistics(statistics,data,nodes,page,openReview);
  container.querySelectorAll('[data-frontier-node],[data-impact-node],[data-evidence-node]').forEach(b=>b.addEventListener('click',event=>{
    event.preventDefault();
    select(b.dataset.frontierNode||b.dataset.impactNode||b.dataset.evidenceNode,true,true);
  }));
  const impactFilter=container.querySelector('[data-impact-filter]');
  function filterImpact(){
    const value=impactFilter.value;
    container.querySelectorAll('[data-impact-scope]').forEach(row=>row.hidden=Boolean(value)&&row.dataset.impactScope!==value);
  }
  if(impactFilter){
    impactFilter.value=page.impactFilter||'';
    filterImpact();
    impactFilter.addEventListener('change',()=>{page.impactFilter=impactFilter.value;filterImpact();});
  }
  container.querySelectorAll('[data-verifier-node]').forEach(b=>b.addEventListener('click',()=>select(b.dataset.verifierNode,mode==='graph',mode==='graph')));
  filter();
  const table=container.querySelector('[data-verifier-table]');
  if(table){
    page.tableScroll??={};
    if(page.tableScroll[mode])[table.scrollTop,table.scrollLeft]=page.tableScroll[mode];
    container.pmrCaptureReading=()=>{page.tableScroll[mode]=[table.scrollTop,table.scrollLeft];};
  }
  container.pmrUpdateGraph=current=>{
    controller?.updateActivity(current.role_data.node_activity?.nodes||{});
    filter();
    for(const cell of container.querySelectorAll('[data-verifier-activity]')){
      patchMarkup(cell,nodeActivityCell(activityFor(cell.dataset.verifierActivity)));
    }
    const box=container.querySelector('#verifier-node-detail'),node=findNode(page.selected);
    if(node&&box?.querySelector('[data-node-live]'))patchNodeEvidence(box,current,{...node,activity:activityFor(node.id)},page);
    const next=container.querySelector('[data-next-work]');
    if(next){
      const label=workflowNextLabel(current.role_data.workflow,nodes);
      if(next.textContent!==label)next.textContent=label;
      next.closest('.workflow-next').toggleAttribute('hidden',!label);
    }
  };
}

export function updateExecution(container,data,options){
  if(!container)return;
  container.pmrExecutionOptions=options;
  updatePhasePanel(container,data,options);
  const indicator=container.querySelector('.verifier-monitor-access [data-run-execution]');
  if(!indicator)return;
  const {state,label,detail}=h.executionStatus(data.run.activity,{commandRunning:phaseClock(data).executing,...options});
  const verdict=verifierVerdict(data,{...container.pmrVerdictEvidence,execution:state});
  const badge=container.querySelector('[data-verifier-verdict]');
  if(badge.dataset.verifierVerdict!==verdict.state)badge.dataset.verifierVerdict=verdict.state;
  if(badge.lastElementChild.textContent!==verdict.label)badge.lastElementChild.textContent=verdict.label;
  if(badge.title!==verdict.detail)badge.title=verdict.detail;
  if(indicator.dataset.runExecution!==state){
    indicator.dataset.runExecution=state;
    indicator.lastElementChild.textContent=label;
  }
  if(indicator.title!==detail)indicator.title=detail;
  const running=container.querySelector('[data-verifier-executing-nodes]');
  const count=options?.paused||options?.unavailable?0:Object.values(data.role_data.node_activity?.nodes||{})
    .filter(live=>live.executing&&!live.stale).length;
  const caption=count?'执行中 '+count:'';
  if(running.textContent!==caption)running.textContent=caption;
  running.toggleAttribute('hidden',!count);
}
export function update(container,data,options){
  if(!container)return;
  container.pmrData=data;
  updateExecution(container,data,options);
  container.pmrUpdateGraph?.(data);
}
