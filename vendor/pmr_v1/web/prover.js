import * as h from './common.js';
import {mountGraph} from './graph.js';
import {nodeName,contributionParts,textValue,statementPreview} from './research-view.js';
import {activityLabel, phaseName} from './node-model.js';

export function render(container,data){
  h.viewState.proverPages??={};
  const page=h.viewState.proverPages[data.run.key]??={version:'',selected:null,search:'',view:'reading'};
  const d=data.role_data,versions=d.versions||[],current=d.current_artifact;
  if(page.version&&!versions.some(v=>v.id===page.version))page.version='';
  const version=versions.find(v=>v.id===page.version),c=version?.candidate||d.candidate||{},subject=version?.id||current,
    historical=subject!==current,claims=c.claims||[],obligations=c.obligations||[],branches=h.array(c.branches),sources=Array.isArray(c.sources)?c.sources:[],
    resolved=obligations.filter(o=>o.status==='resolved').length,
    challengePassed=!historical&&d.current_is_exported===true&&data.assessment.internal_challenge==='passed',
    reviews=data.reviews.filter(r=>r.subject_id===subject),live=historical?{}:d.node_activity?.nodes||{};
  if(!claims.some(n=>n.id===page.selected))page.selected=claims.find(n=>n.is_main||n.id.startsWith('M-'))?.id||claims.at(-1)?.id;
  const contribution=contributionParts(c.contribution_assessment);
  container.className='compact-workbench prover-workbench';
  const pendingObligations=obligations.filter(o=>o.status!=='resolved');
  const obligationHTML=items=>items.map(o=>`<details class="item-card"><summary><span class="flex"><strong>${h.esc(statementPreview(o.statement)||o.id)}</strong>${h.pill(o.status==='open'?'open_obligation':o.status)}</span></summary><div class="prose small">${h.esc(o.statement)}</div><p class="note">${h.esc(o.resolution||'尚无具体解决记录。')}</p></details>`).join('');
  const versionHTML=`<div class="version-bar"><span>${historical?'历史证明候选':'当前证明候选'}</span>${versions.some(v=>v.id!==current)?`<label>候选版本 <select id="candidate-version" aria-label="选择候选版本"><option value="">当前版本</option>${versions.filter(v=>v.id!==current).map((v,i)=>`<option value="${h.esc(v.id)}">保存版本 ${i+1} · ${v.claim_count} 项结论</option>`).join('')}</select></label>`:''}</div>${c.summary?'<div class="prose small">'+h.esc(c.summary)+'</div>':''}`;
  container.innerHTML=`<section class="compact-goal prover-context"><div class="compact-status">${h.pill(challengePassed?'完整证明候选已通过内部挑战':historical?'历史证明候选':'书面证明候选',challengePassed?'good':'')}<span>${claims.length} 项结论</span><span>人工${h.esc(h.label(data.run.human_review||'pending'))}</span></div>${historical?'<div class="notice">正在阅读历史候选；当前版本的挑战结果不适用于此处。</div>':d.current_is_exported===false?'<div class="notice">此检查点尚未导出验收；历史交付的通过状态不适用于新内容。</div>':''}${h.disclosure('数学目标、摘要与候选版本','<div class="prose" id="target-statement"></div>'+versionHTML,'prover-target-details')}</section>
    ${pendingObligations.length?h.disclosure('未闭合的证明义务（'+pendingObligations.length+'）',obligationHTML(pendingObligations),'prover-open-obligations',true):''}
    <section class="panel" aria-label="证明与依赖"><div class="panel-body">${claims.length?`<div class="toolbar"><div class="segmented"><button data-proof-view="reading" class="${page.view==='reading'?'active':''}" aria-pressed="${page.view==='reading'}">阅读证明</button><button data-proof-view="graph" class="${page.view==='graph'?'active':''}" aria-pressed="${page.view==='graph'}">证明依赖图</button></div><input id="claim-search" class="search" placeholder="搜索结论、陈述与证明…" aria-label="搜索证明结论"><span class="muted" id="claim-match-count"></span></div>${page.view==='graph'?'<div id="proof-graph"></div>':''}<div class="proof-reading-workspace"><nav id="claim-outline" class="claim-outline" aria-label="候选结论目录"></nav><article id="claim-detail" class="claim-reader" aria-label="选中结论的完整证明"></article></div>`:h.empty('尚未保存证明结论。')}</div></section>
    ${branches.length||c.active_route||c.next_step?h.disclosure('证明路线与下一步',h.detail('当前方法',branches.find(b=>b.id===c.active_route)?.mechanism||c.active_route)+h.detail('下一步',challengePassed?'内部挑战已通过，可交 Verifier；后续核验单独记录。':c.next_step)+branches.map((b,i)=>`<details class="item-card"><summary><span class="flex"><strong>${h.esc(b.title||b.name||statementPreview(b.mechanism||b.method||b.approach,90)||'路线 '+(i+1))}</strong>${h.pill(b.status||b.state||'candidate')}</span></summary><div class="prose small">${h.esc(b.summary||b.mechanism||b.method||b.approach||'未保存方法摘要。')}</div>${h.detail('关键步骤',b.hardest_step_addressed||b.bottleneck)}${b.next_decisive_test?h.detail('后续检查',b.next_decisive_test):''}</details>`).join(''),'prover-routes'):''}
    ${resolved?h.disclosure('已闭合的证明义务（'+resolved+'）',obligationHTML(obligations.filter(o=>o.status==='resolved')),'prover-resolved-obligations'):''}
    ${(c.failed_routes||[]).length?h.disclosure('保留的失败路线',h.array(c.failed_routes).map(f=>`<details class="item-card"><summary>${h.esc(typeof f==='string'?f:f.title||statementPreview(f.summary||f.reason)||'失败路线')}</summary><div class="prose small">${h.esc(typeof f==='string'?f:f.summary||f.reason||JSON.stringify(f))}</div></details>`).join(''),'prover-failed-routes'):''}
    ${c.contribution_note||contribution.summary||contribution.comparison.length||contribution.priority||sources.length?h.disclosure('贡献与来源边界','<div class="prose small" id="contribution-note"></div>'+(sources.length?'<details class="details"><summary>候选引用的来源（'+sources.length+' 项）</summary><div>'+sources.map(s=>h.detail(s.id||s.title||'来源',typeof s==='string'?s:s.statement||s.title||s.evidence||textValue(s))).join('')+'</div></details>':''),'prover-source-details'):''}`;
  h.rich(container.querySelector('#target-statement'),c.target_statement||'尚未保存精确目标。');
  const contributionBox=container.querySelector('#contribution-note');if(contributionBox)contributionBox.innerHTML=(c.contribution_note||contribution.summary?'<p>'+h.esc(c.contribution_note||contribution.summary)+'</p>':'')+contribution.comparison.map(x=>'<article class="contribution-comparison">'+h.detail('已有工作',x.known)+h.detail('本次结果',x.candidate_difference||x.difference)+'</article>').join('')+(contribution.priority?h.detail('优先权核查',contribution.priority):'');
  const versionSelect=container.querySelector('#candidate-version');if(versionSelect){versionSelect.value=page.version;versionSelect.addEventListener('change',()=>{page.version=versionSelect.value;render(container,data);});}
  container.querySelectorAll('[data-proof-view]').forEach(b=>b.addEventListener('click',()=>{page.view=b.dataset.proofView;render(container,data);}));
  h.bindDisclosures(container,page);
  if(!claims.length)return;
  let graph;
  function show(id,external){
    const n=claims.find(n=>n.id===id);page.selected=id;
    const box=container.querySelector('#claim-detail');
    if(!n){box.innerHTML=`<h3>${h.esc(id)}</h3><div class="notice">此依赖没有出现在当前候选结论清单中。需按原始来源核查，不能视为已证节点。</div>`;return;}
    const a=live[id],liveHTML=a?'<div class="node-live-card"><strong>'+h.esc(activityLabel(a))+' · '+h.esc(phaseName(a.phase))+'</strong><p>'+h.esc(a.message)+'</p></div>':'';
    box.innerHTML=`<div class="item-card-head"><div>${h.label(n.kind||'assertion')!==nodeName(n)?'<span class="eyebrow">'+h.esc(h.label(n.kind||'assertion'))+'</span>':''}<h3>${h.esc(nodeName(n))}</h3></div>${h.pill(n.status||'candidate')}</div><div class="prose claim-statement"></div><div class="dependency-chips">${(n.dependencies||[]).map(d=>`<button data-proof-dependency="${h.esc(d)}">${h.esc(nodeName(claims.find(n=>n.id===d)||{id:d}))}</button>`).join('')||''}</div>${a?((a.executing&&!a.stale)||a.state==='failed'?liveHTML:h.disclosure('节点阶段记录 · '+activityLabel(a),liveHTML,'prover-node-activity-'+id)):''}<div class="proof-block"><div class="eyebrow">完整书面证明候选</div><div class="prose claim-proof"></div></div><p class="proof-scope-note">书面证明候选 · 形式化由 Verifier 核验</p>`;
    h.rich(box.querySelector('.claim-statement'),n.statement);h.rich(box.querySelector('.claim-proof'),n.proof||'尚未保存完整书面证明。');h.bindDisclosures(box,page);
    box.querySelectorAll('[data-proof-dependency]').forEach(b=>b.addEventListener('click',()=>select(b.dataset.proofDependency,true)));
    container.querySelectorAll('[data-claim]').forEach(b=>{b.classList.toggle('node-selected',b.dataset.claim===id);b.setAttribute('aria-pressed',String(b.dataset.claim===id));});
  }
  const select=(id,move=false)=>graph?graph.select(id,move):show(id);
  function filter(){const q=page.search.toLowerCase(),matches=claims.filter(n=>(n.id+' '+nodeName(n)+' '+n.statement+' '+n.proof).toLowerCase().includes(q));container.querySelector('#claim-match-count').textContent=matches.length+' / '+claims.length+' 项结论';container.querySelector('#claim-outline').innerHTML=matches.length?matches.map(n=>`<button data-claim="${h.esc(n.id)}" aria-pressed="${n.id===page.selected}" class="${n.id===page.selected?'node-selected':''}"><strong>${h.esc(nodeName(n))}</strong><span>${h.esc(n.statement)}</span><small>${h.esc(h.label(n.kind||'assertion'))} · ${(n.dependencies||[]).length} 项依赖</small></button>`).join(''):h.empty('没有匹配项。');container.querySelectorAll('[data-claim]').forEach(b=>b.addEventListener('click',()=>select(b.dataset.claim,true)));}
  const search=container.querySelector('#claim-search');search.value=page.search;search.addEventListener('input',()=>{page.search=search.value;filter();});filter();
  if(page.view==='graph')graph=mountGraph(container.querySelector('#proof-graph'),claims.map(n=>({...n,activity:live[n.id],state_key:n.proof?'candidate':'pending',state_label:n.proof?'已有书面证明候选':'缺少书面证明'})),{key:'prover/'+data.run.key+'/'+subject,id:'proof-dependencies',selected:page.selected,onSelect:show,filename:'prover-dependencies.svg'});
  else show(page.selected);
}
