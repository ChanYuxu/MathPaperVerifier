import * as h from './common.js';

export const roleOrder=['collector','prover','verifier','writer'];
const statusOf=p=>p.problem?.status?.value||'unresolved';
const savedState=p=>p.saved?'已入库':p.record==='candidate'?'候选 · 未入库':'独立研究任务';
const fresh=s=>Boolean(s?.activity?.executing||(s?.activity?.state==='running'&&!s.activity.stale));
export function chooseStage(problem,role){
  return [...(problem?.stages?.[role]||[])].sort((a,b)=>Number(fresh(b))-Number(fresh(a))||String(b.updated_at).localeCompare(String(a.updated_at)))[0];
}
export function problemForRun(catalog,run,id=''){
  if(id)return catalog?.problems.find(p=>p.id===id&&(p.stages.collector||[]).some(s=>s.run===run));
  const key=catalog?.run_problems?.[run]?.[0];
  return catalog?.problems.find(p=>p.key===key);
}
export function stageHref(problem,role,run=''){
  const params=new URLSearchParams({topic:problem.key});
  const chosen=run||(chooseStage(problem,role)?.run);
  if(chosen)params.set('run',chosen);
  return '/'+role+'/?'+params;
}
function liveLabel(stage){
  const a=stage?.activity;
  return a?.executing?'正在执行':a?.state==='running'&&!a.stale?'近期进展':a?.state==='failed'?'执行遇到问题':'';
}
export function summaryLabel(problem,role,stage=chooseStage(problem,role)){
  if(!stage)return role==='collector'&&problem.saved?'已入库 · 暂无收集运行记录':'尚未开始';
  return liveLabel(stage)||stage.label;
}
export function contextHTML(problem,role,run=''){
  return `<section class="problem-context" aria-label="当前问题与四阶段进展"><div class="problem-context-top"><a href="/${role}/" class="problem-back">← 全部问题</a><span class="muted">${h.esc(savedState(problem))}</span></div><h2>${h.esc(problem.title)}</h2><nav class="problem-stage-nav" aria-label="此问题的四个研究阶段">${roleOrder.map(key=>{
    const stages=problem.stages[key]||[],selected=stages.find(s=>s.run===run),stage=selected||chooseStage(problem,key);
    return `<a class="problem-stage ${key===role?'current':''} ${fresh(stage)?'stage-live':''} ${stages.length?'has-record':'no-record'}" href="${h.esc(stageHref(problem,key,stage?.run))}" ${key===role?'aria-current="step"':''} style="--stage-color:${h.roles[key].color}"><span class="problem-stage-name"><i aria-hidden="true">${h.roles[key].symbol}</i>${h.roles[key].name}<small>${h.roles[key].title}</small></span><span class="problem-stage-state">${h.esc(summaryLabel(problem,key,stage))}</span></a>`;
  }).join('')}</nav></section>`;
}
function stars(problem){
  const rating=problem.problem?.priority?.stars,difficulty=problem.problem?.difficulty?.stars;
  return `<span class="problem-card-ratings">${Number.isInteger(rating)&&rating>0&&rating<=5?'<span class="problem-stars">'+h.esc('★'.repeat(rating))+'<small>研究评级</small></span>':''}<span class="difficulty-label">${Number.isInteger(difficulty)&&difficulty>0&&difficulty<=5?'难度 '+difficulty+' 星':'难度待评'}</span></span>`;
}
export function orderedProblems(catalog,role){
  const rank=p=>fresh(chooseStage(p,role))?2:roleOrder.some(r=>fresh(chooseStage(p,r)))?1:0;
  return [...(catalog?.problems||[])].sort((a,b)=>rank(b)-rank(a)||String(b.updated_at).localeCompare(String(a.updated_at))||a.title.localeCompare(b.title));
}
export function renderLibrary(container,catalog,role){
  const params=new URL(location.href).searchParams;
  const page={q:params.get('q')||'',status:params.get('resolution')||'',stage:params.get('stage')||''};
  const problems=orderedProblems(catalog,role),total=problems.length;
  const categories=new Map();problems.forEach(p=>categories.set(p.category,(categories.get(p.category)||0)+1));
  const resolution=new Map();problems.forEach(p=>resolution.set(statusOf(p),(resolution.get(statusOf(p))||0)+1));
  container.className='linked-problem-library';
  container.innerHTML=`<section class="problem-library-summary" aria-label="问题库汇总"><div class="problem-library-intro"><div><span class="eyebrow">RESEARCH LIBRARY</span><h1>${role==='collector'?'文献与问题库':'研究问题'}</h1><p>${role==='collector'?'汇集所有已接入的收集记录，按问题查看后续研究。':'选择一个问题，查看它的'+h.roles[role].title+'与其他阶段。'}</p></div><div class="library-total"><strong>${total}</strong><span>个问题</span><small>${catalog.summary.saved} 个已入库${catalog.summary.active?' · '+catalog.summary.active+' 个正在执行':''}</small></div></div><div class="problem-coverage" aria-label="各阶段有记录的问题数">${roleOrder.map(key=>`<button type="button" data-coverage-stage="${key}" class="coverage-stage" style="--stage-color:${h.roles[key].color}" aria-pressed="false"><span>${h.roles[key].name}<strong>${catalog.summary.stages[key]}<small> / ${total}</small></strong></span><span class="coverage-track"><i style="width:${total?100*catalog.summary.stages[key]/total:0}%"></i></span><small>${h.roles[key].title}已有记录</small></button>`).join('')}</div>${role==='collector'?`<div class="library-distributions"><div><span class="detail-label">文献中的解决情况</span><div class="resolution-distribution">${[...resolution].map(([key,count])=>`<button type="button" data-resolution="${h.esc(key)}">${h.esc(h.label(key))}<strong>${count}</strong></button>`).join('')||'<span class="muted">暂无记录</span>'}</div></div><div><span class="detail-label">问题分类</span><div class="library-categories">${[...categories].map(([name,count])=>`<span>${h.esc(name)} <b>${count}</b></span>`).join('')}</div></div></div>`:''}</section>
    <section class="problem-library-results" aria-label="所有研究问题"><div class="toolbar"><input class="search" id="library-search" aria-label="搜索研究问题" placeholder="搜索问题标题、陈述、编号或关键词…"><select id="library-resolution" aria-label="按文献解决情况筛选"><option value="">全部文献状态</option>${[...resolution.keys()].map(key=>`<option value="${h.esc(key)}">${h.esc(h.label(key))}</option>`).join('')}</select><select id="library-stage" aria-label="按研究阶段筛选"><option value="">全部问题</option><option value="active">有近期研究进展</option><option value="missing">本阶段尚未开始</option>${roleOrder.map(key=>`<option value="${key}">${h.roles[key].name} 已有记录</option>`).join('')}</select><button type="button" class="button secondary small" id="library-clear">清除筛选</button></div><div class="result-summary" id="library-match-count"></div><div class="linked-problem-grid">${problems.map((p,index)=>{
      const active=roleOrder.some(key=>fresh(chooseStage(p,key)));
      return `<article class="linked-problem-card ${active?'problem-has-activity':''}" data-library-problem="${index}"><a class="topic-primary" href="${h.esc(stageHref(p,role))}"><div class="topic-card-flags">${active?'<span class="pill good">'+(p.active?'正在执行':'近期研究')+'</span>':''}${!p.saved?'<span class="pill warn">'+h.esc(savedState(p))+'</span>':''}<span>${h.esc(p.category)}</span></div><h3>${h.esc(p.title)}</h3><div class="prose topic-card-description" data-topic-description="${index}"></div><div class="topic-card-state">${role==='collector'?'<span>文献状态</span>'+h.pill(statusOf(p)):'<span>'+h.roles[role].name+'</span><strong>'+h.esc(summaryLabel(p,role))+'</strong>'}${stars(p)}</div></a><nav class="topic-card-stages" aria-label="${h.esc(p.title)}的四阶段进展">${roleOrder.map(key=>{const s=chooseStage(p,key);return `<a href="${h.esc(stageHref(p,key))}" class="${s?'has-record':'no-record'} ${fresh(s)?'stage-live':''}" style="--stage-color:${h.roles[key].color}" title="${h.esc(summaryLabel(p,key))}"><i aria-hidden="true"></i>${h.roles[key].name}<span>${s?.activity?.executing?'执行中':fresh(s)?'近期进展':s?'有记录':'未开始'}</span></a>`;}).join('')}</nav><a class="topic-card-enter" href="${h.esc(stageHref(p,role))}">${role==='collector'?'查看问题与四阶段进展':'进入'+h.roles[role].title} <span aria-hidden="true">→</span></a></article>`;
    }).join('')}</div><div class="empty" id="library-empty" hidden>${total?'没有匹配的问题，请调整检索条件。':'尚未保存研究问题。接入 Collector 工作区或启动研究后，问题会自动显示。'}</div></section>`;
  container.querySelectorAll('[data-topic-description]').forEach(el=>{
    const p=problems[Number(el.dataset.topicDescription)];h.rich(el,p.summary||p.problem?.question?.statement||'尚未保存问题简介，点击查看当前记录。');
  });
  const search=container.querySelector('#library-search'),status=container.querySelector('#library-resolution'),stage=container.querySelector('#library-stage');
  function filter(save=true){
    let count=0;const q=page.q.toLocaleLowerCase();
    container.querySelectorAll('[data-library-problem]').forEach(card=>{
      const p=problems[Number(card.dataset.libraryProblem)];
      const haystack=[p.id,p.title,p.summary,p.category,p.problem?.question?.statement].join(' ').toLocaleLowerCase();
      const stageMatch=!page.stage||(page.stage==='active'?roleOrder.some(key=>fresh(chooseStage(p,key))):page.stage==='missing'?!chooseStage(p,role):Boolean(chooseStage(p,page.stage)));
      const match=(!q||haystack.includes(q))&&(!page.status||statusOf(p)===page.status)&&stageMatch;
      card.hidden=!match;if(match)count++;
    });
    container.querySelector('#library-match-count').textContent=count+' / '+total+' 个问题';container.querySelector('#library-empty').hidden=Boolean(count);
    container.querySelectorAll('[data-coverage-stage]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.coverageStage===page.stage)));
    if(save){const url=new URL(location.href);for(const [key,value] of [['q',page.q],['resolution',page.status],['stage',page.stage]]){if(value)url.searchParams.set(key,value);else url.searchParams.delete(key);}history.replaceState(null,'',url);}
  }
  search.value=page.q;status.value=page.status;stage.value=page.stage;
  search.addEventListener('input',()=>{page.q=search.value;filter();});status.addEventListener('change',()=>{page.status=status.value;filter();});stage.addEventListener('change',()=>{page.stage=stage.value;filter();});
  container.querySelectorAll('[data-coverage-stage]').forEach(b=>b.addEventListener('click',()=>{page.stage=page.stage===b.dataset.coverageStage?'':b.dataset.coverageStage;stage.value=page.stage;filter();}));
  container.querySelectorAll('[data-resolution]').forEach(b=>b.addEventListener('click',()=>{page.status=page.status===b.dataset.resolution?'':b.dataset.resolution;status.value=page.status;filter();}));
  container.querySelector('#library-clear').addEventListener('click',()=>{page.q=page.status=page.stage='';search.value=status.value=stage.value='';filter();});filter(false);
}

export function renderUnstarted(container,problem,role){
  container.className='unstarted-stage';
  container.innerHTML=h.panel(role==='collector'&&problem.saved?'已入库的问题':h.roles[role].title+'尚未开始',role==='collector'&&problem.saved?'此问题有已保存记录，尚无对应收集任务。':'此问题尚无已接入的'+h.roles[role].name+'记录，可先查看问题与其他阶段。',`<div class="prose" id="unstarted-question"></div>${problem.problem?.sources?.length?'<div class="unstarted-sources">'+problem.problem.sources.map(s=>h.safeLink(s.url,s.title||'原始来源')).join('')+'</div>':''}<button type="button" class="button secondary small" id="copy-stage-start">复制此阶段的启动指令</button><span class="note" id="copy-stage-status" role="status"></span>`);
  h.rich(container.querySelector('#unstarted-question'),problem.problem?.question?.statement||problem.summary||'尚未保存精确问题陈述。');
  container.querySelector('#copy-stage-start').addEventListener('click',async()=>{
    const message='Use $pmr-'+role+'. Work on this exact research problem: '+problem.title+'\nProblem: '+(problem.problem?.question?.statement||problem.summary)+'\nProblem context: '+location.origin+stageHref(problem,'collector')+'\nPreserve the exact assumptions and source scope. Start a new '+role+' run only if no corresponding run already exists.';
    try{await navigator.clipboard.writeText(message);container.querySelector('#copy-stage-status').textContent='已复制，可粘贴到 Codex 启动。';}catch{container.querySelector('#copy-stage-status').textContent=message;}
  });
}
