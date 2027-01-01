import * as h from './common.js';

const list = value => value == null ? [] : Array.isArray(value) ? value : [value];
const prose = value => typeof value === 'string' ? value : value == null ? '' : JSON.stringify(value);
const issueSeverity = {critical:'严重问题',high:'高优先级',major:'实质问题',blocking:'阻塞',minor:'次要问题',low:'低优先级',info:'说明'};
const issueScopes = {bibliography:'文献引用',original_proof:'原文证明',source_coverage:'原文覆盖',
  statement:'陈述',model:'数学模型',proof:'证明',external_dependencies:'外部引用'};
const routeNotes = {different_valid_route:'采用了不同的有效 Lean 证明',not_in_manuscript:'原文未展开证明',
  unresolved:'证明路线待核对'};

function checkList(items){
  const rows=items.map(item=>'<li>'+h.esc(prose(item))+'</li>');
  const visible=6;
  if(rows.length<=visible)return '<ul class="review-checklist">'+rows.join('')+'</ul>';
  return '<ul class="review-checklist">'+rows.slice(0,visible).join('')+'</ul>'+
    '<details class="details review-more"><summary>展开其余 '+(rows.length-visible)+' 项</summary>'+
    '<ul class="review-checklist" aria-label="其余核查项">'+rows.slice(visible).join('')+'</ul></details>';
}

function issueHTML(issue){
  if(!issue||typeof issue!=='object')return '<li class="issue">'+h.esc(prose(issue))+'</li>';
  const severity=issueSeverity[issue.severity]||issue.severity||'审查发现';
  const label=[severity,issueScopes[issue.scope]||issue.scope,issue.status==='recorded'?'已记录':issue.status&&h.label(issue.status)].filter(Boolean);
  const finding=issue.finding||issue.description||issue.reason||issue.details||issue.summary;
  const location=issue.location||issue.locator||issue.node_id;
  const remedy=issue.recommendation||issue.suggestion;
  return '<li class="issue"><strong>'+h.esc(label.join(' · '))+'</strong>'+
    (finding?'<div>'+h.esc(prose(finding))+'</div>':'')+
    (location?'<div class="note">位置 '+h.esc(prose(location))+'</div>':'')+
    (remedy?'<div class="note">建议 '+h.esc(prose(remedy))+'</div>':'')+'</li>';
}

function reviewNotes(review, data, current){
  const notes=[...list(review.notes),...list(review.remarks),...list(review.limitations)].map(note=>{
    if(!note||typeof note!=='object')return prose(note);
    const explanation=note.text||note.note||note.description||note.summary||note.reason;
    return explanation?[note.title,prose(explanation)].filter(Boolean).join(' · '):prose(note);
  }).filter(Boolean);
  const human=current?data.run.human_review:review.human_review;
  if(human==='pending')notes.push(current?'人工审查仍待完成。':'该版本记录的人工审查状态为待审查。');
  const routes=new Map();
  for(const row of list(review.proof_correspondence)){
    if(!Object.hasOwn(routeNotes,row?.status))continue;
    if(!routes.has(row.status))routes.set(row.status,new Set());
    if(row.id)routes.get(row.status).add(row.id);
  }
  for(const [status,ids] of routes)if(ids.size)notes.push(ids.size+' 项'+routeNotes[status]+'。');
  return [...new Set(notes)];
}

export function reviewCard(review,data,current,phase){
  const checks=list(review.checked_items),issues=list(review.issues),notes=reviewNotes(review,data,current);
  const title=phase||(current?'当前版本审查':'历史版本审查');
  const record=data.files.find(file=>file.path.startsWith('reviews/'+review.id+'/')&&file.name.endsWith('.json'));
  const technical=h.technical('版本绑定与原始记录',
    h.detail('审查记录',review.id)+h.detail('对应版本',review.subject_id)+h.detail('审查会话',review.reviewer)+
    (record?h.fileButton(record.path,'查看原始审查'):''));
  return '<article class="review-card structured-review '+(current?'review-current':'')+
    '" data-review-row data-status="'+h.esc(review.verdict)+'"><header class="structured-review-head">'+
    '<h3>'+title+'</h3><div class="flex">'+h.pill(review.verdict)+
    '<time datetime="'+h.esc(review.created_at)+'">'+h.esc(h.date(review.created_at))+'</time></div></header>'+
    '<div class="structured-review-grid"><section><h4>审查结论</h4><p class="review-narrative">'+
    h.esc(prose(review.summary)||'未提供结论说明。')+'</p></section>'+
    (checks.length?'<section><h4>已核查范围 <span>'+checks.length+' 项</span></h4>'+checkList(checks)+'</section>':'')+'</div>'+
    (issues.length?'<section class="review-extra"><h4>审查发现 <span>'+issues.length+' 项</span></h4><ul class="review-issues">'+issues.map(issueHTML).join('')+'</ul></section>':'')+
    (notes.length?'<aside class="review-remarks"><h4>备注</h4><ul>'+notes.map(note=>'<li>'+h.esc(note)+'</li>').join('')+'</ul></aside>':'')+
    technical+'</article>';
}

export function renderReviews(container,data){
  const subject=data.role_data.current_artifact;
  const current=[],history=[];
  for(const review of [...data.reviews].reverse()){
    if(subject&&review.subject_id===subject)current.push(reviewCard(review,data,true));
    else history.push(reviewCard(review,data,false));
  }
  const toolbar='<div class="toolbar"><input id="review-search" class="search" type="search" data-remember placeholder="搜索审查结论、核查范围或备注…" aria-label="搜索审查记录">'+
    '<select id="review-status" data-remember aria-label="筛选审查结论"><option value="">全部审查结论</option><option value="passed">已通过</option>'+
    '<option value="ready_for_verifier">可交核验</option><option value="needs_work">需修订</option><option value="rejected">未通过</option>'+
    '<option value="inconclusive">未定</option><option value="quarantined">已隔离</option></select></div>';
  const previous=history.length?h.disclosure('历史版本审查（'+history.length+' 条）',history.join(''),'review-history'):'';
  container.innerHTML=h.panel('独立审查意见','',toolbar+(current.join('')||h.empty('当前版本尚未保存独立审查。'))+previous+
    '<p class="empty" id="review-filter-empty" hidden>没有匹配的审查记录。</p>');
  h.viewState.reviewPages??=new Map();
  if(!h.viewState.reviewPages.has(data.run.key))h.viewState.reviewPages.set(data.run.key,{});
  h.bindDisclosures(container,h.viewState.reviewPages.get(data.run.key));
  const search=container.querySelector('#review-search'),status=container.querySelector('#review-status');
  const historyView=container.querySelector('#review-history'),empty=container.querySelector('#review-filter-empty');
  const cards=[...container.querySelectorAll('[data-review-row]')];
  function filter(){
    const term=search.value.trim().toLocaleLowerCase(),selected=status.value;
    for(const card of cards)card.hidden=!(card.textContent.toLocaleLowerCase().includes(term)&&(!selected||card.dataset.status===selected));
    if(historyView){
      historyView.hidden=!historyView.querySelector('[data-review-row]:not([hidden])');
      if((term||selected)&&!historyView.hidden)historyView.open=true;
    }
    empty.hidden=!(term||selected)||cards.some(card=>!card.hidden);
  }
  search.addEventListener('input',filter);status.addEventListener('change',filter);filter();
}
