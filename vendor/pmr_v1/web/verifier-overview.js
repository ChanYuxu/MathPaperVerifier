import * as h from './common.js';
import {nodeName} from './research-view.js';
import {activityLabel,phaseName} from './node-model.js';
import {nodeVerification} from './verifier-source.js';
import {originalProofFocus} from './verifier-evidence.js';

const numberedKinds=new Set(['definition','lemma','proposition','theorem','corollary']);
const numberOrder=new Intl.Collator('zh-CN',{numeric:true});
const dependencies=node=>Array.isArray(node?.dependencies)?node.dependencies:[];

export function numberedNodes(nodes){
  return nodes.filter(n=>!n.context&&n.display?.numbered===true&&n.display.number&&
    numberedKinds.has(String(n.display.kind||n.kind).toLowerCase())).sort((a,b)=>
      numberOrder.compare(a.display.number,b.display.number));
}

export function projectGraph(nodes,selection){
  const byId=new Map(nodes.map(n=>[n.id,n])),visible=new Set(selection.map(n=>n.id));
  return selection.map(node=>{
    const direct=new Set(dependencies(node).filter(id=>visible.has(id)));
    const paths=new Map(),visited=new Set(),pending=dependencies(node).filter(id=>!visible.has(id)).map(id=>[node.id,id]);
    for(let index=0;index<pending.length;index++){
      const path=pending[index],id=path.at(-1);
      if(visible.has(id)){
        if(id!==node.id&&!direct.has(id)&&!paths.has(id))paths.set(id,path);
      }else if(!visited.has(id)){
        visited.add(id);
        const hidden=byId.get(id);
        if(hidden&&!hidden.context)for(const parent of dependencies(hidden))pending.push([...path,parent]);
      }
    }
    return {...node,dependencies:[...direct,...paths.keys()],context_dependencies:[],
      indirect_dependencies:[...paths.keys()],indirect_paths:[...paths.values()]};
  });
}

export {projectGraph as numberedGraph};

const notApplicable={key:'not-applicable',state:'neutral',value:'—',reason:'此条目没有独立的证明核查。'};

export function nodeActivityCell(activity){
  return activity?'<span class="live-state '+(activity.executing?'executing':'')+'">'+
    h.esc(activityLabel(activity))+'</span><small class="muted">'+h.esc(phaseName(activity.phase))+'</small>':'—';
}

export function nodeStatusTable(data,nodes,{numbered=false}={}){
  const rows=nodes.map(n=>{
    const {subject,proof}=n.verification||nodeVerification(data,n);
    const checks=[...subject,...(proof.length?proof:[notApplicable,notApplicable,notApplicable])];
    const page=n.display?.page;
    return `<tr data-verifier-row data-id="${h.esc(n.id)}"><th scope="row">
      <button type="button" class="table-button row-title" data-verifier-node="${h.esc(n.id)}">${h.esc(nodeName(n))}</button>
      ${n.is_main?'<span class="main-result-badge">主要结果</span>':''}
      ${page?`<small class="muted">第 ${h.esc(page)} 页</small>`:''}</th>${checks.map(c=>
        `<td data-check="${h.esc(c.key)}"><span class="gate-value ${c.state==='passed'?'good':c.state==='failed'?'bad':'neutral'}" title="${h.esc(c.reason)}">${h.esc(c.value)}</span></td>`).join('')}
      ${!data.offline&&!numbered?`<td data-verifier-activity="${h.esc(n.id)}">${nodeActivityCell(n.activity)}</td>`:''}</tr>`;
  }).join('');
  return `<div class="table-wrap verifier-table-scroll${numbered?' numbered-table-scroll':''}" data-verifier-table>
    <table aria-label="${numbered?'按论文编号的核验情况':'全部条目的核验情况'}">
      <thead><tr><th scope="col">原文条目</th><th scope="col">主干代码</th><th scope="col">主干语义</th>
      <th scope="col">证明代码</th><th scope="col">编译</th><th scope="col">证明语义</th>
      ${!data.offline&&!numbered?'<th scope="col">实时活动</th>':''}</tr></thead><tbody>${rows}</tbody>
    </table></div>`;
}

export const reportChecks=new Map([
  ['code','主干代码'],['semantic','主干语义'],['proof-code','证明代码'],
  ['compile','证明编译'],['proof-semantic','原证路线']
]);
const reportOutcomes=new Map([
  ['passed','通过'],['failed','有差异'],['refuted','有反驳'],['alternate','已另证'],
  ['no-original','原文无展开证明'],['pending','待核查']
]);
const numberFormat=new Intl.NumberFormat('zh-CN');

export function mountReportStatistics(host,data,nodes,page,onSelect){
  const scope=nodes.filter(node=>!node.context&&node.state_key!=='excluded');
  const groups=new Map([...reportChecks].map(([key])=>[key,new Map()]));
  for(const node of scope){
    for(const check of [...node.verification.subject,...node.verification.proof]){
      const group=groups.get(check.key);
      const entries=group.get(check.outcome)||[];
      entries.push({node,value:check.value});
      group.set(check.outcome,entries);
    }
  }
  const cards=[...reportChecks].map(([key,label])=>{
    const group=groups.get(key);
    const buckets=[...reportOutcomes].map(([outcome,name])=>[outcome,name,group.get(outcome)?.length||0]);
    const total=buckets.reduce((sum,[,,count])=>sum+count,0);
    const passed=group.get('passed')?.length||0;
    const segments=buckets.filter(([,,count])=>count>0).map(([outcome,,count])=>
      `<span class="report-outcome-${outcome}" style="flex-grow:${count}"></span>`).join('');
    const buttons=buckets.filter(([,,count])=>count>0).map(([outcome,name,count])=>
      `<button type="button" class="report-outcome-${outcome}" data-report-check="${key}" data-report-outcome="${outcome}"
        aria-label="${label} · ${name} ${numberFormat.format(count)} 项" aria-expanded="false" aria-controls="report-check-detail">
        ${name} <b>${numberFormat.format(count)}</b></button>`).join('');
    return `<section class="report-check"><h3>${label}</h3>${total?
      `<p class="report-check-total"><strong>${numberFormat.format(passed)}</strong> / ${numberFormat.format(total)} 通过</p>
       <div class="report-check-bar" aria-hidden="true">${segments}</div><div class="report-check-counts">${buttons}</div>`:
      '<p class="report-check-total">无适用条目</p>'}</section>`;
  }).join('');
  const alternate=groups.get('proof-semantic').get('alternate')||[];
  const alternateIds=new Set(alternate.map(row=>row.node.id));
  const featured=numberedNodes(scope).find(node=>{
    if(!alternateIds.has(node.id))return false;
    const {step,judgment}=originalProofFocus(data,node.id);
    return judgment?.reason&&step?.source?.text&&step.lean?.some(fragment=>fragment.source?.text);
  });
  const spotlight=featured?'<button type="button" class="report-spotlight" data-report-spotlight>'+
    '<span><small>原证路线待核</small><strong>'+h.esc(nodeName(featured)+(originalProofFocus(data,featured.id).clause||''))+'</strong></span>'+
    '<span class="report-spotlight-action">查看原文、Lean 与审查理由 <span aria-hidden="true">↗</span></span></button>':'';
  host.innerHTML=`<section class="report-statistics" aria-labelledby="report-statistics-title">
    <div class="report-statistics-head"><h2 id="report-statistics-title">核验统计</h2>
      <p>${numberFormat.format(scope.length)} 个范围内数学条目 · 各图按适用条目统计</p></div>
    <div class="report-check-grid">${cards}</div>
    ${spotlight}<section id="report-check-detail" aria-label="统计对应条目" hidden></section></section>`;
  const detail=host.querySelector('#report-check-detail');
  const controls=[...host.querySelectorAll('[data-report-check]')];
  function show(key,outcome){
    const rows=groups.get(key)?.get(outcome);
    page.reportBucket=rows?[key,outcome]:null;
    for(const button of controls)button.setAttribute('aria-expanded',String(Boolean(rows)&&
      button.dataset.reportCheck===key&&button.dataset.reportOutcome===outcome));
    detail.hidden=!rows;
    if(!rows)return;
    detail.innerHTML=`<h3>${reportChecks.get(key)} · ${reportOutcomes.get(outcome)} · ${numberFormat.format(rows.length)} 项</h3>
      <ul>${rows.map(({node,value})=>`<li><button class="table-button" type="button"
        data-report-check-node="${h.esc(node.id)}">${h.esc(nodeName(node))}</button><span>${h.esc(value)}</span></li>`).join('')}</ul>`;
  }
  for(const opener of controls)opener.addEventListener('click',()=>{
    if(opener.getAttribute('aria-expanded')==='true')show();
    else show(opener.dataset.reportCheck,opener.dataset.reportOutcome);
  });
  detail.addEventListener('click',event=>{
    const node=event.target.closest('[data-report-check-node]');
    if(node&&page.reportBucket)onSelect(node.dataset.reportCheckNode,page.reportBucket[0],false);
  });
  if(featured)host.querySelector('[data-report-spotlight]').addEventListener('click',()=>
    onSelect(featured.id,'proof-semantic',true));
  show(...(page.reportBucket||[]));
}

export function verdictBadge({state,label,detail}){
  return `<span class="verifier-verdict" data-verifier-verdict="${h.esc(state)}" role="status" title="${h.esc(detail)}">
    <i aria-hidden="true"></i><b>${h.esc(label)}</b></span>`;
}

export function progressCards(cards,selected){
  const tiles=cards.map(({key,label,done,total,description})=>{
    const ratio=total>0?Math.floor(done*100/total):null;
    return `<button type="button" class="verifier-progress-card" data-verifier-progress="${key}"
      aria-expanded="${key===selected}" aria-controls="verifier-progress-${key}">
      <span class="verifier-progress-title">${h.esc(label)}</span>
      <span class="verifier-progress-value"><strong>${ratio==null?'—':ratio+'%'}</strong>
      ${total>0?`<small>${done} / ${total}</small>`:''}</span>
      <span class="verifier-progress-caption">${h.esc(description)}</span>
    </button>`;
  }).join('');
  return `<section class="verifier-progress" aria-label="分项核查进度"><div class="verifier-progress-strip">${tiles}</div>
    ${cards.map(({key,label,body})=>`<section id="verifier-progress-${key}" class="verifier-progress-detail panel"
      aria-label="${h.esc(label)}" data-verifier-progress-detail="${key}"${key===selected?'':' hidden'}>
      <div class="panel-body">${body}</div></section>`).join('')}</section>`;
}

export function bindProgressCards(container,page){
  const buttons=container.querySelectorAll('[data-verifier-progress]');
  const panels=container.querySelectorAll('[data-verifier-progress-detail]');
  for(const button of buttons)button.addEventListener('click',()=>{
    const key=button.dataset.verifierProgress;
    page.progressCard=page.progressCard===key?null:key;
    for(const target of buttons)target.setAttribute('aria-expanded',String(target.dataset.verifierProgress===page.progressCard));
    for(const panel of panels)panel.hidden=panel.dataset.verifierProgressDetail!==page.progressCard;
  });
}
