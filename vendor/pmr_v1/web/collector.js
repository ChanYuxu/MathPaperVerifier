import * as h from './common.js';
import {sourceCoverageRows,textValue} from './research-view.js';

function coverageHTML(value){
  if(value==null||value==='')return '<p>未记录覆盖说明。</p>';
  if(typeof value!=='object')return '<p>'+h.esc(value)+'</p>';
  if(Array.isArray(value))return value.length?'<ul>'+value.map(item=>'<li>'+coverageHTML(item)+'</li>').join('')+'</ul>':'<p>未记录覆盖说明。</p>';
  const labels={purpose:'本批检索目的',selected_origin:'原始问题来源',definitions:'定义与条件',global_literature_exhaustiveness:'全局文献穷尽性'};
  const states={source_read:'已阅读原文',publisher_preview_only:'仅获取出版社预览',source_read_scope_compared:'已阅读原文并比较适用范围',not_claimed:'未声称已穷尽'};
  return Object.entries(value).map(([key,item])=>'<div class="detail-row"><div class="detail-label">'+h.esc(Object.hasOwn(labels,key)?labels[key]:key)+'</div><div class="detail-value">'+(item&&typeof item==='object'?coverageHTML(item):h.esc(Object.hasOwn(states,item)?states[item]:item??'未记录'))+'</div></div>').join('')||'<p>未记录覆盖说明。</p>';
}

function sourceHTML(problem){
  const sources=problem?.sources||[];
  return `<div class="source-evidence-grid">${sources.map(s=>`<article class="source-evidence-card"><div class="source-card-top"><span class="pill">${h.esc(({origin:'问题来源',closest_related:'最近相关工作',direct_progress:'后续进展'})[s.role]||s.role||'来源')}</span></div><h3>${h.safeLink(s.url,s.title)}</h3><div class="source-locator">${h.esc(s.evidence_locator?.value||s.locator||'缺少原文定位')}</div>${s.evidence_locator?.excerpt?`<blockquote>${h.esc(s.evidence_locator.excerpt)}</blockquote>`:''}<div class="evidence-pair"><div><strong>此来源支持</strong><p>${h.esc(textValue(s.supports)||'尚未说明具体支持内容。')}</p></div><div><strong>适用边界与待核查处</strong><p>${h.esc(textValue(s.limitations)||'尚未记录适用边界，需进一步核查。')}</p></div></div><details class="details"><summary>来源版本与证据绑定</summary><p class="note">${h.esc(s.version||'未记录来源版本')}</p><code>${h.esc(s.evidence_artifact||'未绑定冻结证据')}</code></details></article>`).join('')||h.empty('此条目尚无保存的来源证据。')}</div>`;
}

function searchHTML(searches,queries){
  return `${(searches?.runs||[]).slice(-1).map(r=>`<div class="search-scope"><strong>${r.complete?'此检索批次已记录完成':'此检索批次覆盖尚未闭合'}</strong>${coverageHTML(r.coverage)}<span>${h.date(r.time)}</span></div>`).join('')}${queries.length?`<div class="table-wrap"><table><thead><tr><th>检索来源与时间</th><th>实际查询</th><th>结果与边界</th></tr></thead><tbody>${queries.map(q=>`<tr><td>${h.esc(q.provider)}<div class="muted">${h.date(q.observed_at)}</div></td><td><span class="query-text">${h.esc(q.query)}</span><div class="muted">${h.esc(q.watermark||'')}</div></td><td>${h.pill(q.status)}<div class="query-bounds">${h.esc(textValue(q.bounds||q.limits)||'未记录完整覆盖范围。')}</div></td></tr>`).join('')}</tbody></table></div>`:h.empty('尚无结构化检索记录。来源报告中的说明可在成果文件查看。')}<p class="note">检索条目数表示保存的查询记录，不代表文献总数或穷尽性。有限检索不能直接证明问题公开未解。</p>`;
}

function signature(value){
  if(Array.isArray(value))return '['+value.map(signature).join(',')+']';
  if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(key=>JSON.stringify(key)+':'+signature(value[key])).join(',')+'}';
  return JSON.stringify(value);
}
function questionText(problem){return textValue(problem.question?.summary||problem.summary||problem.question?.statement)||'尚未保存问题简介，点击查看已记录的内容。';}
function starText(value){return Number.isInteger(value)&&value>0&&value<=5?'★'.repeat(value):'尚未评级';}
function ratingHTML(problem){
  const difficulty=problem.difficulty?.stars;
  return '<span class="problem-stars"><span aria-label="研究评级 '+h.esc(problem.priority?.stars||'未记录')+' 星">'+h.esc(starText(problem.priority?.stars))+'</span><small>研究评级</small></span><span class="difficulty-label">'+(Number.isInteger(difficulty)&&difficulty>0&&difficulty<=5?'难度 '+difficulty+' 星':'难度待评')+'</span>';
}

export function render(container,data,options={}){
  h.viewState.collectorPages??={};
  const params=new URL(location.href).searchParams;
  const page=h.viewState.collectorPages[data.run.key]??={};
  for(const key of ['q','status','category','rating'])page[key]=params.get(key)||'';
  const d=data.role_data,problems=d.problems||[],candidate=d.candidate?.problem||d.candidate||{},queries=Object.values(d.searches?.queries||{});
  const hasCandidate=Boolean(candidate.id||candidate.title||candidate.question);
  const candidateID=String(candidate.id||'current-candidate');
  const savedCandidate=problems.find(p=>String(p.id)===candidateID);
  const updated=Boolean(savedCandidate&&signature(savedCandidate)!==signature(candidate));
  const entries=problems.map(problem=>({problem,record:'library',updated:String(problem.id)===candidateID&&updated}));
  if(!savedCandidate&&(candidate.title||candidate.question))entries.unshift({problem:candidate,record:'candidate',updated:false});
  const categories=[...new Set(entries.map(e=>e.problem.category_id).filter(Boolean))].sort();

  function urlFor(problem=null,record='library'){
    if(!problem&&options.backHref)return options.backHref;
    const url=new URL(location.href);
    url.hash='';url.searchParams.set('run',data.run.key);url.searchParams.set('tab','research');
    url.searchParams.delete('problem');url.searchParams.delete('record');
    for(const key of ['q','status','category','rating']){if(page[key])url.searchParams.set(key,page[key]);else url.searchParams.delete(key);}
    if(problem){url.searchParams.set('problem',String(problem.id||candidateID));if(record==='candidate')url.searchParams.set('record','candidate');}
    return url.pathname+url.search;
  }
  const requested=params.get('problem')||(options.problem?String(options.problem.id||candidateID):null),record=params.get('record')||options.record||'library';
  if(requested){
    const p=hasCandidate&&record==='candidate'&&requested===candidateID?candidate:options.problem&&String(options.problem.id||candidateID)===requested?options.problem:record==='library'?problems.find(p=>String(p.id)===requested):null;
    if(!p){container.innerHTML='<a class="problem-back" href="'+h.esc(urlFor())+'">← 返回问题列表</a>'+h.panel('指定的问题记录不可用','请返回列表选择已接入的条目。',h.empty('此链接没有对应的问题记录；页面保留你指定的问题标识。'));return;}
    const sameCandidate=signature(p)===signature(candidate);
    const gaps=sameCandidate?sourceCoverageRows(d.searches).filter(row=>row.limited):[];
    const leads=Array.isArray(p.remaining_priority_leads)?p.remaining_priority_leads.map(textValue).filter(Boolean):[];
    container.innerHTML=(options.embedded?'':'<a class="problem-back" href="'+h.esc(urlFor())+'">← 返回问题列表</a>')+`
      <section class="panel problem-detail-heading"><div class="panel-body"><div class="pill-row"><span class="pill">${record==='candidate'?'当前候选版本':'已入库的问题记录'}</span>${h.pill(p.problem_kind||'candidate')}${h.pill(p.origin?.verification_state||'unresolved')}</div>${options.embedded?'':'<h2>'+h.esc(p.title||'研究问题')+'</h2>'}<div class="problem-detail-status"><span>解决情况</span>${h.pill(p.status?.value||'unresolved')}${ratingHTML(p)}</div>${record==='library'&&updated&&requested===candidateID?'<div class="notice">此问题有尚待分别审查的候选更新。<a href="'+h.esc(urlFor(candidate,'candidate'))+'">查看当前候选更新 →</a></div>':''}</div></section>
      <nav class="problem-section-nav" aria-label="问题详情章节"><a href="#problem-statement">完整问题</a><a href="#problem-sources">来源证据 · ${(p.sources||[]).length}</a><a href="#problem-rating-details">评级依据</a><a href="#problem-search-details">检索记录 · ${queries.length}</a></nav>
      <section id="problem-statement">${h.panel('完整问题与研究范围','',`<div class="prose problem-full-statement"></div><details class="details" open><summary>假设与研究背景</summary><div class="prose small">${h.esc([textValue(p.question?.assumptions),textValue(p.question?.background)].filter(Boolean).join('\n\n')||'尚未单独记录；请以完整问题陈述为准。')}</div></details>${h.detail('解决情况的文献范围',p.status?.scope)}${h.detail('来源与提出方式',p.origin?.description)}`)}</section>
      ${leads.length||gaps.length?h.panel('仍需核实的文献','按本问题保存的待补查线索与适用检索范围。','<div class="research-action-list">'+leads.map(lead=>'<article class="research-action"><span>'+h.esc(lead)+'</span></article>').join('')+gaps.map(gap=>'<article class="research-action"><strong>'+h.esc(gap.label)+'</strong><span>'+h.esc(gap.value)+'</span></article>').join('')+'</div>'):''}
      <section id="problem-sources">${h.panel('此问题的来源证据','原文定位、实际支持内容与适用边界。',sourceHTML(p))}</section>
      <section id="problem-rating-details">${h.panel('研究评级与难度','沿用已保存的评估，分别说明评级和难度。',h.detail('研究星级',p.priority?.stars?p.priority.stars+' 星':'尚未评级')+h.detail('评级依据',p.priority?.reason)+h.detail('难度评估',Number.isInteger(p.difficulty?.stars)&&p.difficulty.stars>0&&p.difficulty.stars<=5?p.difficulty.stars+' 星':'尚未保存独立难度评估')+(p.difficulty?.reason?h.detail('难度依据',p.difficulty.reason):'')+'<p class="note">研究星级不能代替难度、文献优先权、证明正确性或作者批准。</p>')}</section>
      <details class="research-details" id="problem-search-details"><summary>工作区检索与覆盖边界（${queries.length} 条）</summary><p class="note">查询按工作区保存，按各条实际查询的范围判断；并未逐条绑定本问题。</p>${h.panel('实际检索记录','',searchHTML(d.searches,queries))}</details>`;
    h.rich(container.querySelector('.problem-full-statement'),p.question?.statement||p.question?.summary||'尚未保存精确问题陈述。');
    container.querySelector('[href="#problem-search-details"]').addEventListener('click',()=>{container.querySelector('#problem-search-details').open=true;});
    return;
  }

  container.innerHTML=`<section class="collector-catalog" aria-label="研究问题列表"><div class="toolbar collector-filters"><input class="search" id="problem-search" placeholder="搜索标题、简介或问题条件…" aria-label="搜索问题"><select id="problem-status" aria-label="筛选解决情况"><option value="">全部解决情况</option>${[...new Set(entries.map(e=>e.problem.status?.value).filter(Boolean))].sort().map(value=>'<option value="'+h.esc(value)+'">'+h.esc(h.label(value))+'</option>').join('')}</select>${categories.length>1?'<select id="problem-category" aria-label="筛选问题分类"><option value="">全部分类</option>'+categories.map(value=>'<option value="'+h.esc(value)+'">'+h.esc(value)+'</option>').join('')+'</select>':''}<select id="problem-rating" aria-label="筛选研究星级"><option value="">全部星级</option><option value="1">1 星</option><option value="2">2 星</option><option value="3">3 星</option><option value="0">尚未评级</option></select><button class="button secondary small" id="clear-problem-filters">清除筛选</button></div><div class="result-summary" id="problem-match-count"></div><div class="problem-card-grid">${entries.map(({problem:p,record,updated},index)=>`<a class="problem-card" href="${h.esc(urlFor(p,record))}" data-problem-card="${index}" aria-label="查看问题详情：${h.esc(p.title||'当前研究候选')}"><div class="problem-card-flags">${record==='candidate'?'<span class="pill warn">候选 · 未入库</span>':''}${updated?'<span class="pill warn">有候选更新</span>':''}</div><h2>${h.esc(p.title||'当前研究候选')}</h2><div class="prose problem-card-summary" data-card-summary="${index}"></div><div class="problem-card-meta"><div class="problem-card-resolution"><span>解决情况</span>${h.pill(p.status?.value||'unresolved')}</div><div class="problem-card-ratings">${ratingHTML(p)}</div></div><span class="problem-card-open">查看问题与证据 <span aria-hidden="true">→</span></span></a>`).join('')}</div><div id="problem-empty" class="empty" hidden>${entries.length?'没有匹配的问题，可清除筛选继续浏览。':'尚未保存问题。完成问题收集后，条目会以卡片出现在这里。'}</div></section>`;
  container.querySelectorAll('[data-card-summary]').forEach(el=>h.rich(el,questionText(entries[Number(el.dataset.cardSummary)].problem)));
  const controls=[['problem-search','q'],['problem-status','status'],['problem-category','category'],['problem-rating','rating']];
  function filter(saveURL=false){
    const q=page.q.toLowerCase();let count=0;
    container.querySelectorAll('[data-problem-card]').forEach(card=>{
      const entry=entries[Number(card.dataset.problemCard)],p=entry.problem;
      const match=(!q||JSON.stringify(p).toLowerCase().includes(q))&&(!page.status||p.status?.value===page.status)&&(!page.category||p.category_id===page.category)&&(!page.rating||String(p.priority?.stars||0)===page.rating);
      card.hidden=!match;if(match)count++;
      card.href=urlFor(p,entry.record);
    });
    container.querySelector('#problem-match-count').textContent=count+' / '+entries.length+' 个问题';
    container.querySelector('#problem-empty').hidden=Boolean(count);
    if(saveURL)history.replaceState(null,'',urlFor());
  }
  controls.forEach(([id,key])=>{const el=container.querySelector('#'+id);if(!el)return;el.value=page[key];el.addEventListener(id==='problem-search'?'input':'change',()=>{page[key]=el.value;filter(true);});});
  container.querySelector('#clear-problem-filters').addEventListener('click',()=>{controls.forEach(([id,key])=>{page[key]='';const el=container.querySelector('#'+id);if(el)el.value='';});filter(true);});
  filter();
}
