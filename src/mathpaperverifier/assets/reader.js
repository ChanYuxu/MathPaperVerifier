(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let state = JSON.parse($('initial').textContent), readerBinding = state.lean_files ? state.reader_binding : null;
  let detailHash = null, paperHash = null, pendingPaperPage = null, pendingLeanJump = false, changed = new Map(), timer, loadedData = null;
  let sourceReviews = new Map(), sourceMaterials = new Map();
  const sourceConfirmed = use => use.source_status==='verified' && ['consistent','valid'].includes(sourceReviews.get(use.id));
  const textConfirmed = use => {
    const row=sourceMaterials.get(use.id);
    return sourceConfirmed(use) && (row?.text_available ?? ['pdf','document'].includes(row?.material));
  };
  const key = 'mpv-reading:' + state.request_sha256;
  let view = {tab:'overview', node:null, part:'statement', step:null, citation:null, file:null, graph:'full', files:'paper', literatureNode:'', split:50, paperTop:0, leanTop:0, leanLeft:0, paperText:false};
  try { view = {...view, ...JSON.parse(localStorage.getItem(key) || '{}')}; } catch {}
  const labels = {snapshot:'Snapshot',partial:'Incomplete candidate',pending:'Pending', ready:'Ready', running:'Running', done:'Complete', complete:'Run complete', failed:'Failed', blocked:'Blocked', paused:'Paused', pause_requested:'Pausing', interrupted:'Interrupted', reworking:'Revising', accepted:'Accepted', interim:'Interim', completed_with_findings:'Closed with findings', needs_revision:'Revision needed', passed:'Passed', review_required:'Review needed', not_applicable:'N/A', valid:'Valid', routine_omission:'Routine omission', local_error:'Local error', substantive_gap:'Substantive gap', invalid:'Invalid argument', unresolved:'Undecided', faithful:'Faithful', conventional_completion:'Routine expansion', local_repair:'Local repair', substantive_completion:'Substantive completion', alternative:'Alternative proof', unavailable:'Insufficient evidence', defined:'Defined', proved:'Proved', refuted:'Refuted', conditional:'Conditional', outside_scope:'Out of scope', routine_completion:'Routine completion', alternative_proof:'Alternative proof', statement_revision:'Revised claim', translation_repair:'Lean translation repair', source_update:'Updated source', equivalent_reorganization:'Equivalent reorganization', review_correction:'Corrected review', consistent:'Consistent', different:'Mismatch', minor_completion:'Minor completion', gap:'Gap', not_found:'No match found', prior_result:'Prior result',possible_corollary:'Prior work · Possible corollary',possible_extension:'Prior work · Possible extension',partial_overlap:'Prior work · Partial overlap',different_proof:'Prior work · Different proof', reduction:'Reduction to prior work', strict_extension:'Strict extension', supported:'Supported', overstated:'Overstated', verified:'Source verified', incorrect:'Incorrect source', applicable:'Applicable', background:'Background', reviewed:'Reviewed', unchanged:'Unchanged'};
  const label = x => x==='not_expanded' ? 'Not expanded' : labels[x] || x || 'Pending';
  const num = x => Number.isInteger(x) ? x.toLocaleString('en') : 'Unreported';
  const kind = {definition:'Definition', construction:'Construction', theorem:'Theorem', lemma:'Lemma', proposition:'Proposition', corollary:'Corollary', claim:'Claim'};
  const contributionKind = {result:'Result',new_proof:'New proof',extension:'Extension',construction:'Construction',counterexample:'Counterexample',problem_solution:'Open problem solved'};
  const equationIndex=new WeakMap(), noEquationLabels=new Set();
  const equations=/\\begin\{(equation|align|alignat|flalign|gather|multline|eqnarray)\*?\}([\s\S]*?)\\end\{\1\*?\}/g;
  const texLabels=/\\label\s*\{([^}]+)\}/g;
  function equationLabels(files) {
    if(!files)return noEquationLabels;
    if(equationIndex.has(files))return equationIndex.get(files);
    const labels=new Map(), displays=new Set();
    for(const [file,source] of Object.entries(files)){
      if(!file.endsWith('.tex'))continue;
      const tex=source.replace(/(?<!\\)%[^\n]*/g,'');
      for(const [,name] of tex.matchAll(texLabels))labels.set(name,(labels.get(name)||0)+1);
      for(const display of tex.matchAll(equations))
        for(const [,name] of display[2].matchAll(texLabels))displays.add(name);
    }
    const unique=new Set([...displays].filter(name=>labels.get(name)===1));
    equationIndex.set(files,unique);
    return unique;
  }
  function nodeTitle(node) {
    const label = node.tex_label;
    const equation = node.printed_number && label && (equationLabels(state.source_files).has(label)
      || [...(node.source?.excerpt||'').matchAll(equations)]
        .some(parts=>[...parts[2].matchAll(texLabels)].some(match=>match[1]===label)));
    if(equation){
      const number=String(node.printed_number).trim();
      return 'Equation '+(number.startsWith('(')&&number.endsWith(')')?number:'('+number+')');
    }
    if(node.kind==='claim'&&!node.printed_number&&!node.supplement_number&&node.label)return node.label;
    return `${kind[node.kind] || node.kind} ${node.printed_number || node.supplement_number || node.label}`;
  }
  const texLabel = node => node.tex_label || (node.origin==='numbered'?'No TeX label in source':null);
  const badge = (value, title) => `<span class="badge ${value === true || value === 'passed' ? 'good' : value === false || value === 'pending' ? 'muted' : value === 'not_applicable' ? 'muted' : 'attention'}">${esc(title || (typeof value === 'boolean' ? value ? 'Complete' : 'Pending' : label(value)))}</span>`;
  const jsonDetails = (title, value) => `<details><summary>${esc(title)}</summary><pre>${esc(JSON.stringify(value, null, 2))}</pre></details>`;
  const sourceLink = (title, url) => typeof url === 'string' && /^https?:\/\/[^\s<>"']+$/i.test(url)
    ? `<a target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(title)}</a>` : '';
  function sourceLinksInText(text) {
    const value = String(text ?? '');
    let cursor = 0, output = '';
    for (const match of value.matchAll(/\[([^\]\r\n]+)\]\((https?:\/\/[^\s<>]+?)\)(?=\s|$|[.,;:!?])|(https?:\/\/[^\s<>]+)/gi)) {
      const url=match[2]||(match[3]||'').replace(/[.,;:!?]+$/,'');
      const trailing=match[3]?.slice(url.length)||'';
      const link=sourceLink(match[1]||url,url);
      output += esc(value.slice(cursor, match.index)) + (link?link+esc(trailing):esc(match[0]));
      cursor = match.index + match[0].length;
    }
    return output + esc(value.slice(cursor));
  }
  function proofAccount(id) {
    const assessed=state.acceptance.manuscript_review?.nodes?.find(row=>row.node===id);
    if(assessed)return {original:assessed.original_proof,route:assessed.lean_route};
    const reviewed=state.reviews?.proof_review?.proof_assessments?.find(row=>row.node===id);
    if(reviewed)return {original:reviewed.original_proof,route:reviewed.route};
    return null;
  }
  function reviewFindings() {
    const rows=[...Object.values(state.reviews||{}).flatMap(review=>review.findings||[]),...(state.acceptance.findings||[])];
    return [...new Map(rows.map(row=>[row.id,row])).values()];
  }
  function save() { try { localStorage.setItem(key, JSON.stringify(view)); } catch {} }
  function update(id, value, render) {
    const hash = JSON.stringify(value);
    if (changed.get(id) === hash) return;
    changed.set(id, hash);
    const target=$(id), top=target.scrollTop, left=target.scrollLeft;
    const detailKey=summary=>summary.parentElement.dataset.interfaceEvidence ||
      (summary.parentElement.dataset.dependencyNode ? 'dependency:'+summary.parentElement.dataset.dependencyNode : summary.textContent);
    const open=new Set([...target.querySelectorAll('details[open] > summary')].map(detailKey));
    render();
    target.querySelectorAll('details > summary').forEach(summary=>{
      if(open.has(detailKey(summary)))summary.parentElement.open=true;
    });
    target.scrollTop=top;
    target.scrollLeft=left;
  }
  function tab(name) {
    const switching=view.tab!==name;
    view.tab = ['overview','reader','literature','reviews'].includes(name) ? name : 'overview';
    document.body.dataset.tabName=view.tab;
    if (view.tab!=='overview' && $('network').classList.contains('expanded')) expandGraph(false);
    for (const id of ['overview','reader','literature','reviews']) $(id).hidden = id !== view.tab;
    document.querySelectorAll('[data-tab]').forEach(node => {
      node.classList.toggle('selected', node.dataset.tab === view.tab);
      node.setAttribute('aria-current',node.dataset.tab === view.tab?'page':'false');
    });
    if(switching)window.scrollTo(0,0);
    requestAnimationFrame(fit); save();
  }
  function fit() { if (view.tab === 'reader') $('reader').style.height = Math.max(380, innerHeight - $('reader').getBoundingClientRect().top - 16) + 'px'; }
  const materialLimit = (kind, prefix='Checked only') => kind==='abstract'?prefix+' the abstract':kind==='record'?prefix+' the bibliographic record':'';
  function accessNotice(uses) {
    const rows=[];
    let missing=0, preprints=0, limited=0;
    for(const u of uses||[]){
      const edition=u.edition_access?.selected;
      const limit=materialLimit(sourceMaterials.get(u.id)?.material, 'Only');
      const tags=[];
      if(u.source_status==='unavailable'){
        missing++;
        tags.push(edition==='unavailable'?'Full text unavailable. Source check skipped.':'Source pending');
      }else{
        if(edition==='preprint'){preprints++;tags.push('Preprint');}
        if(limit){limited++;tags.push(limit);}
      }
      if(tags.length)rows.push(`<article><strong>${esc(u.id)} · ${tags.join(' · ')}</strong><p>${esc(u.source_locator)} · ${esc(u.edition_access?.note||u.reason)}</p></article>`);
    }
    if(!rows.length)return '';
    return `<details data-source-access><summary>Source access · Preprints ${preprints} · Missing texts ${missing}${limited?' · Abstract or metadata only '+limited:''}</summary>${rows.join('')}</details>`;
  }
  function renderScope() {
    const scope=state.verification_scope;
    if(!scope)return '';
    const effective=scope.scope==='revision'?scope.revision_scope:scope.scope;
    const name=(scope.scope==='revision'?'Revision review · ':'')+(effective==='whole-paper'?'Whole paper':'Local check');
    const route=scope.proof_route==='required'
      ?(scope.proof_route_nodes.length?'Follow the original proof for selected items':'Follow the original proof throughout')
      :'Review each proof route';
    return `<small data-verification-scope>Scope · ${esc(name)}${scope.targets.length?' · '+scope.targets.map(esc).join(', '):''}</small>
      <small data-proof-route>Proof policy · ${esc(route)}${scope.proof_route_nodes.length?' · '+scope.proof_route_nodes.map(esc).join(', '):''}</small>`;
  }
  const phaseTitles={formalization:'Formalization',verification:'Verification',delivery:'Delivery'};
  function writtenProgress(row){
    if(!row)return '';
    const note=({deferred:'Full review pending',pending:'Not started',running:'Under review',reported:'Feedback received'})[row.state];
    return 'Source preview '+row.reported+' / '+row.expected+' · '+note+(row.attention?' · '+row.attention+' need review':'');
  }
  function renderPipeline(){
    const plan=state.pipeline;
    if(!plan)return;
    const elapsed=s=>[Math.floor(s/3600),Math.floor(s/60)%60,Math.floor(s%60)].map(n=>String(n).padStart(2,'0')).join(':');
    const phases=Object.entries(phaseTitles).map(([k,name],i)=>{
      const p=plan.phases[k];
      const running=p.running.length && state.executor_alive;
      const signal=k==='verification'&&(state.literature_hold||state.citation_hold)
        ? (running?'Verifying · Sources needed':'Sources needed')
        : p.state==='skipped'?'Skipped':!state.executor_alive&&p.state==='running'?label(state.control):label(p.state);
      const total=Number.isFinite(p.input_tokens)&&Number.isFinite(p.output_tokens)?p.input_tokens+p.output_tokens:null;
      const usage=total===null?'':'<span class="short-value" title="'+num(total)+' tokens'+(p.unsettled?' (partial)':'')+'">'+mpvUI.compact.format(total)+' tokens'+(p.unsettled?'*':'')+'</span>';
      return '<button class="phase stage '+esc(p.state)+(running?' live':'')+'" data-phase="'+k+'" aria-controls="monitor" aria-expanded="'+$('monitor').open+'">'+
        '<i class="progress-icon">'+mpvUI.icon(['layers','shield','box'][i])+'</i>'+
        '<b>'+name+'</b><span>'+esc(signal)+'</span>'+
        '<progress aria-label="'+name+'" max="'+(p.jobs||1)+'" value="'+p.done+'"></progress>'+
        (p.state==='skipped'?'':'<small>'+elapsed(p.seconds)+usage+'</small>')+'</button>';
    }).join('');
    update('phase-strip', phases, ()=>{
      const focus=document.activeElement?.dataset.phase;
      $('phase-strip').innerHTML=phases;
      if(focus)Array.from($('phase-strip').children).find(el=>el.dataset.phase===focus)?.focus({preventScroll:true});
    });
    const meta=state.graph_snapshot||{}, ver=meta.versions?.at(-1);
    const caption={extracted:'Extracted · Citation links pending',working:'Working graph · Review pending',submitted:'Inventory submitted · Pending confirmation',reviewed:'Graph reviewed',revising:'Revising · Previous inventory'};
    const candidate={build_passed:'Project built. Verification pending.',candidate_complete:'Candidate ready for verification',partial:'Incomplete candidate'};
    const early=Object.values(state.node_progress||{}).map(p=>p.written_preview).filter(Boolean);
    const deferred=early.filter(p=>p.state==='deferred').length;
    const earlyRows=field=>early.reduce((sum,p)=>sum+p[field],0);
    const preflight=early.length&&!state.acceptance?.manuscript_review?.nodes?.length?
      'Source preview received '+earlyRows('reported')+' / '+earlyRows('expected')+' comments'+
      (deferred?', '+deferred+' items awaiting full review':'')+(earlyRows('attention')?', '+earlyRows('attention')+' need attention':''):'';
    $('graph-version').textContent=[caption[meta.state],meta.version?.slice(0,8),preflight,
      ver?'Added '+ver.added.length+', changed '+ver.changed.length+', removed '+ver.removed.length+' items':'',
      state.candidate_only?candidate[plan.candidate?.status]:'',
      state.candidate_only&&state.mappings?.length?'Candidate source linked '+state.mappings.length+' / '+state.nodes.length+' items'+(state.candidate_steps?.length?', '+state.candidate_steps.length+' steps':'')+', Semantic review pending':'',
      view.graph==='lean'?'Lean dependencies between mapped items':view.graph==='diff'?'Differences may be intentional.':
      view.graph==='impact'?'Items affected by revision':''].filter(Boolean).join(' · ');
    const panel=$('phase-detail');
    if(panel){
      const titles={initialization:'Setup',...phaseTitles};
      panel.innerHTML='<p>Active time '+elapsed(plan.active_seconds)+' · Overlap '+elapsed(plan.overlap_seconds)+
        ' · Counts reflect current tasks and may grow as the inventory develops.</p>'+
        '<table><tr><th>Stage</th><th>Complete</th><th>Time</th><th>Uncached</th><th>Cached</th><th>Output</th><th>Retries</th></tr>'+
        Object.entries(plan.phases).map(([k,p])=>'<tr><td>'+titles[k]+'</td><td>'+p.done+'/'+p.jobs+'</td><td>'+elapsed(p.seconds)+'</td><td>'+num(p.uncached_input_tokens)+'</td><td>'+num(p.cached_input_tokens)+'</td><td>'+num(p.output_tokens)+'</td><td>'+p.repeated_attempts+'</td></tr>').join('')+
        '</table><small>Cached tokens are included in input. Retries include recovery and revisions. Missing data are excluded. Overlapping intervals count once.</small>';
    }
  }
  $('phase-strip').onclick=()=>{$('monitor').open=!$('monitor').open;};
  $('monitor').addEventListener('toggle',()=>document.querySelectorAll('[data-phase]').forEach(
    button=>button.setAttribute('aria-expanded',String($('monitor').open))));
  function expandGraph(on){
    const panel=$('network'),button=$('expand-graph');
    panel.classList.toggle('expanded',on);
    button.setAttribute('aria-pressed',String(on));
    button.title=on?'Exit expanded view (Esc)':'Expand graph';
    button.setAttribute('aria-label',button.title);
    button.innerHTML=mpvUI.icon(on?'shrink':'expand');
    for(const el of document.querySelectorAll('.topbar, main > :not(#overview), #overview > :not(#network)')) el.inert=on;
    if(pinned)centerPin();
    if(!on && view.tab==='overview')button.focus({preventScroll:true});
  }
  $('expand-graph').onclick=()=>expandGraph(!$('network').classList.contains('expanded'));
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && $('network').classList.contains('expanded') && !$('graph-search').value){
      event.preventDefault();event.stopPropagation();expandGraph(false);
    }
  },true);
  function graphNodes(){
    const all=state.nodes||[], mode=view.graph;
    if(mode==='impact'){
      const p=state.change_impact?.baseline?state.change_impact:state.source_change_plan;
      const ids=new Set([...(state.graph_snapshot?.versions?.at(-1)?.possibly_affected||[])]);
      if(p?.baseline)for(const row of [...p.statement,...p.proof])ids.add(row.node);
      return all.filter(n=>ids.has(n.id));
    }
    if(!['lean','diff'].includes(mode))return all;
    const present=new Set(), index=state.dependency_comparison||{};
    const mapped=all.map(n=>{
      const x={...n,statement_dependencies:[],proof_dependencies:[],context_dependencies:[]};
      for(const [id,record] of Object.entries(index[n.id]||{})){
        const seen=record.alignment?.observed||[];
        const disputed=record.status!=='outside_branch'&&(!['traced','context_only'].includes(record.status)||record.alignment?.issues?.length);
        if(mode==='diff'?!disputed:!seen.length)continue;
        present.add(n.id);present.add(id);
        const roles=mode==='diff'&&!seen.length?(record.roles||[]):seen;
        for(const role of roles) {
          const k=['statement','definition'].includes(role)?'statement':role==='proof'?'proof':'context';
          if(!x[k+'_dependencies'].includes(id))x[k+'_dependencies'].push(id);
        }
      }
      return x;
    });
    return mapped.filter(n=>present.has(n.id)||mode==='lean'&&Object.hasOwn(index,n.id));
  }

  function render() {
    renderPipeline();
    $('title').textContent=mpvUI.paperTitle(state.title);
    $('title').title=state.title;
    $('edition').textContent=state.following?'Observer':state.read_only?'Archive · Read only':'';
    if(state.workbench&&!$('to-tasks')){
      const link=document.createElement('a'); link.id='to-tasks'; link.href=state.workbench;
      link.innerHTML=mpvUI.icon('back')+'Workspace'; $('title').parentElement.prepend(link);
    }
    $('state').dataset.control=state.control;
    $('state').dataset.accepted=String(state.acceptance.status==='accepted');
    $('state').innerHTML = `<i class="signal ${state.executor_alive ? 'on' : ''}"></i>${esc(label(state.control))}`;
    update('summary', [state.acceptance, state.delivery_binding, state.review_source, state.pipeline?.candidate_binding, state.control, state.usage.synthetic_sessions, state.report_recovery, state.verification_scope, state.literature_hold, state.citation_hold, state.executor_alive], () => {
      const result = state.acceptance;
      $('summary').innerHTML = `<div class="result-title"><strong data-verdict="${esc(result.status)}">${esc(label(result.status))}</strong><small class="human-status">Human review pending</small>`
        + (state.delivery_available && document.body.dataset.live === 'true' ? [['report.html','Offline report'],['lean-project.zip','Lean source'],['verification.zip','Evidence'],['release.json','Manifest']].map(([file,name])=>`<a download="${file}" href="/${file}?binding=${encodeURIComponent(state.delivery_binding)}">${name} ↓</a>`).join('') : '')
        + (!state.delivery_available&&state.review_source&&document.body.dataset.live==='true'?`<a download="review-source.zip" href="/review-source.zip?binding=${encodeURIComponent(state.review_source.reader_binding)}">Download source · Unverified ↓</a>`:'')
        + (!state.delivery_available&&state.pipeline?.candidate_binding&&document.body.dataset.live==='true'?`<a download="candidate.zip" href="/candidate.zip?binding=${encodeURIComponent(state.pipeline.candidate_binding)}">${state.review_source?'Candidate project':'Download candidate'} · Unverified ↓</a>`:'')+'</div>'
        + (state.review_source?`<small class="review-source-info">Current version · ${num(state.review_source.lean_files)} Lean files · ${num(state.review_source.coverage)} items · ${esc(state.review_source.source_sha256.slice(0,10))} ${state.snapshot?' linked review-source.zip · ':''}No final review</small>`:'')
        + (state.citation_hold?.pending?.length ? '<button type="button" class="hold-link" data-show-source-hold>Edition pending · '+num(state.citation_hold.pending.length)+' uses View source →</button>' : '')
        + (state.literature_hold ? `<button type="button" class="hold-link" data-show-hold>Literature pending · ${num(state.literature_hold.pending.length)} items ${state.executor_alive?'Other checks continue':'Paper not yet accepted'} Details →</button>` : '')
        + (state.snapshot?.kind==='interim'?'<p class="attention">Snapshot · For inspection only. Acceptance and delivery are pending.</p>':'')
        + (state.review_request?`<p class="note">Review version · ${esc(state.review_request.node)} · ${esc(state.review_request.question)}</p>`:'')
        + (result.reader_recheck?'<details><summary>Independent review · '+esc(result.reader_recheck.node)+'</summary>'+
          Object.values(result.reader_recheck.judgments).flatMap(part=>part.checks).map(c=>'<p><b>'+esc(({direct:'Direct review',round_trip:'Back-translation',original_proof:'Written proof',proof_route:'Lean route'})[c.aspect]||c.aspect)+'</b> · '+esc(label(c.decision))+' '+esc(c.reason)+'</p>').join('')+
          (result.reader_recheck.missing.length?'<p>Missing '+esc(result.reader_recheck.missing.join(', '))+'</p>':'')+'</details>':'')
        + renderScope()
        + (state.verification_scope||result.dimensions?'<button id="summary-toggle" aria-expanded="false">Details ↓</button>':'')
        + (state.usage.synthetic_sessions ? '<p class="attention">Synthetic test. These records do not certify a manuscript.</p>' : '')
        + (state.report_recovery ? '<p class="note">Recovered report · Same checkpoint and usage. Report review and archive replay are repeated.</p>' : '')
        + (result.dimensions ? `<div class="chips">${Object.entries(result.dimensions).filter(([k]) => k !== 'human_review').map(([k,v]) => badge(v, (({strict_formalization:'Formalization', statement_fidelity:'Statements', dependency_fidelity:'Dependencies', original_written_proof:'Written proof', original_route:'Proof route', scope_closed:'Scope closed', all_source_texts_checked:'Source coverage'})[k]||k) + ' · ' + (v ? 'Passed' : k==='all_source_texts_checked' ? 'Partial' : 'Pending'))).join('')}</div>` : '')
        + (result.blockers?.length ? `<details><summary>${result.blockers.length} open ${result.blockers.length===1?'issue':'issues'}</summary>${result.blockers.map(text => `<p class="attention">${esc(text)}</p>`).join('')}</details>` : '');
    });
    const toggle=$('summary-toggle');
    if(toggle){
      const sync=()=>{
        const open=$('summary').classList.contains('more');
        toggle.textContent=open?'Hide details ↑':'Details ↓';
        toggle.setAttribute('aria-expanded',String(open));
      };
      toggle.onclick=()=>{$('summary').classList.toggle('more');sync();};
      sync();
    }
    update('recovery', state.recovery || {}, () => {
      const info=state.recovery, events=info?.events || [];
      const box=$('recovery');
      box.hidden=!events.length;
      if (!events.length) return;
      box.dataset.restored=['preflight_restored','unwrap_json'].includes(events.at(-1).action);
      const names={unwrap_json:'Removed JSON wrapper',machine_retry:'Temporary error. Retry scheduled.',review_return:'Missing submission data',
        owner_started:'Original session revising',owner_finished:'Original session returned',supervisor_started:'Supervisor diagnosing',
        supervisor_finished:'Supervisor responded',preflight_restored:'Preflight restored. Acceptance pending.',review_held:'Review evidence needed',
        branch_parked:'Branch paused. Other work can proceed.',patch_staged:'Proposed patch saved separately. Not applied.',
        proposal_unavailable:'Could not propose a patch',recheck_sources:'Check source location',recheck_index:'Check review IDs',
        propose_patch:'Suggest patch',hold:'Keep blocked'};
      const title=r=>[names[r.action]||r.action,names[r.decision],r.count ? r.count+' items' : '',r.repeat?'Issue persists':''].filter(Boolean).join(' · ');
      const cost=u=>'Input '+num(u?.input_tokens)+' / Output '+num(u?.output_tokens);
      const detail=info.owner_turns===0 && info.supervisor_sessions===0 && !info.partial ? 'Automated' :
        Math.round(info.seconds)+' s · '+cost(info.usage)+(info.partial?' · Usage incomplete':'');
      box.innerHTML='<summary>Recovery · '+esc(title(events.at(-1)))+' <small>'+detail+'</small></summary>'
        +'<table><tr><th>Task</th><th>Recent actions</th><th>Time &amp; tokens</th></tr>'+events.map(r=>
        '<tr><td>'+esc(r.job)+'</td><td>'+esc(title(r))+'</td><td>'+(r.seconds!=null ? Math.round(r.seconds)+' s · '+cost(r.usage) : '—')+'</td></tr>').join('')+'</table>';
    });
    update('stages', [state.stages, state.usage, state.cache], () => {
      const names = ['Intake','Inventory','Statements','Proofs & literature','Checks & reviews','Assessment','Delivery'];
      $('stages').innerHTML = names.map((name,index) => { const s = state.stages[index+1] || {done:0,total:0,seconds:0}; return `<div class="stage"><small>STEP ${index+1}</small><strong>${name}</strong><progress value="${s.done}" max="${s.total || 1}"></progress><small>${s.done}/${s.total} · Elapsed ${Math.round(s.seconds)} s${s.measured_attempts ? `<br>Worker time ${Math.round(s.measured_worker_seconds)} s${s.unmeasured_attempts ? ' (partial)' : ''}` : ''}</small><small>Input ${num(s.input_tokens)}<br>Cached ${num(s.cached_input_tokens)} · Uncached ${num(s.uncached_input_tokens)}<br>Output ${num(s.output_tokens)}</small></div>`; }).join('');
      const u = state.usage;
      $('resources').textContent = `Agent sessions ${u.observed_sessions} · Turns ${u.observed_turns ?? u.observed_sessions} (Author continuations ${u.author_continuations || 0}) · Reviews reused ${u.reused_review_items || 0} · Inherited records ${u.inherited_records || 0} · Test sessions ${u.synthetic_sessions} (Excluded from live token) · Input ${num(u.input_tokens)} / Cached ${num(u.cached_input_tokens)} / Uncached ${num(u.uncached_input_tokens)} / Output ${num(u.output_tokens)}.${u.unreported_sessions ? `Including ${u.unreported_sessions} turns with incomplete data token; Only reported usage is included.` : ''}Receipts reused ${state.cache?.hits || 0}  times · Module checks reused ${state.cache?.reused_modules || 0}  times. Overlap counts once. Pauses and interruptions are excluded.`;
    });
    update('jobs', state.jobs, () => $('jobs').innerHTML = '<table><tr><th>Task</th><th>Stage</th><th>Status</th></tr>' + state.jobs.map(job => `<tr><td>${esc(job.id)}${job.batch_sections?.length ? `<small>Section batch · ${job.target_nodes?.length || 0} items</small>` : ''}${job.continuation ? ' · Continue author session' : ''}${job.reused_items?.length ? ` · Reused ${job.reused_items.length} independent checks` : ''}${job.origin?.kind === 'inherited' ? ' · Previous evidence' : ''}</td><td>${job.stage}<small>${job.elapsed_seconds===null?'':Math.round(job.elapsed_seconds)+' s'} · ${esc(job.backend)}</small></td><td>${esc(label(job.state))}<small>Input ${num(job.usage?.input_tokens)} / Cached ${num(job.usage?.cached_input_tokens)} / Output ${num(job.usage?.output_tokens)}</small>${job.error ? `<p class="attention">${esc(job.error)}</p>` : ''}</td></tr>`).join('') + '</table>');
    const numberedEquations=[...equationLabels(state.source_files)];
    update('checks-summary', [state.nodes,state.node_progress,state.acceptance.manuscript_review,state.reviews?.proof_review,numberedEquations],drawMeasures);
    update('graph', [state.reader_binding,state.nodes, state.node_progress, view.graph,numberedEquations], drawGraph);
    update('node-list', [state.nodes, state.node_progress, state.acceptance, state.repairs, state.reviews?.proof_review,numberedEquations], drawList);
    update('files', [Object.keys(state.lean_files || {}), state.nodes, state.module_imports, view.files, Boolean(state.lean_zip), state.delivery_binding,state.reader_binding,numberedEquations], renderFiles);
    sourceMaterials=new Map((state.citation_materials?.rows||[]).map(r=>[r.id,r]));
    update('reviews', [state.citations,state.citation_materials,state.reviews, state.repairs, state.math_returns, state.revision_history, state.proof_impact, state.registry?.references, state.change_impact, state.dependency_comparison, state.step_dependency_comparison, state.acceptance.dependency_fidelity, state.interface_revisions, state.mappings, state.proof_steps, state.acceptance.findings, state.verification_scope, state.reader_binding, state.nodes, numberedEquations], renderReviews);
    const finalChecks=state.reviews?.final_review?.checks||[];
    const sourceChecks=state.reviews?.final_review ? finalChecks : state.source_reviews||[];
    sourceReviews=new Map(sourceChecks.filter(r=>r.aspect==='citation_source' && r.reason?.trim()).map(r=>[r.item,r.decision]));
    const confirmedKinds = finalChecks
      .filter(row=>row.aspect==='contribution'&&row.decision==='consistent').map(row=>row.item);
    update('literature', [state.citations, state.citation_materials, state.literature_hold, state.citation_hold, state.literature, state.historical_receipts, state.registry, state.reader_binding, state.node_progress,
      state.acceptance.manuscript_review, state.reviews?.proof_review, confirmedKinds, [...sourceReviews], view.literatureNode,numberedEquations], () => renderLiterature(confirmedKinds));
    const nodes = state.nodes || [], progress = state.node_progress || {};
    const done = nodes.filter(n => progress[n.id]?.merged).length;
    const uses = state.citations || [], registered = state.registry?.citation_uses || [];
    $('counts').innerHTML = `<span><b>${nodes.length}</b> Items</span><span><b>${nodes.filter(n=>n.main_result).length}</b> Main results</span><span><b>${nodes.length ? Math.round(done/nodes.length*100) : 0}%</b> Integrated</span>${registered.length?`<span><b>${uses.filter(textConfirmed).length}/${registered.length}</b> Sources</span>`:''}`;
    tab(view.tab);
    if (view.node && view.tab === 'reader' && nodes.some(n=>n.id===view.node)) showNode(false);
  }
  // Applicable items, not raw job counters. Compiled replacements and
  // counterexamples cannot make the written-route bar green.
  const measures = [
    ['statement_code','Statements','Written','All registered items'],
    ['statement_semantics','Meaning','Matched','All registered items'],
    ['proof_code','Proofs','Written','Items requiring a proof'],
    ['proof_compiled','Build','Compiled','Items requiring a proof'],
    ['proof_semantics','Fidelity','Original route','Non-definition items requiring route review']
  ];
  const groupName = {ok:'Complete', pending:'Pending', running:'In progress', attention:'Review needed',
                     repaired:'Repairs', alternative:'Alternative proof', refuted:'Refuted', conditional:'Conditional'};
  let groups = new Map(), detailChoice = null;
  function checkBucket(key, n, p, assessed, finding) {
    if (key.startsWith('proof_') && n.kind === 'definition') return null;
    if (key === 'proof_semantics') {
      if (n.scope_role === 'prerequisite' || p[key] === 'outside_scope' || p[key] === 'not_applicable'
          || assessed?.original === 'not_applicable' || assessed?.original === 'not_expanded') return null;
      if (finding?.conclusion === 'refuted' || finding?.negative_components?.length) return 'refuted';
      if (assessed?.route === 'alternative') return 'alternative';
      if (['conventional_completion','local_repair','substantive_completion'].includes(assessed?.route)) return 'repaired';
      if (finding?.conclusion === 'conditional') return 'conditional';
      if (finding?.review_conflict || ['invalid','gap'].includes(assessed?.original)
          || p[key] === 'review_required') return 'attention';
      if (finding) return finding.original_route_formalized === true ? 'ok' : 'pending';
      if (p[key] === 'passed' && ['faithful','equivalent_reorganization'].includes(assessed?.route)
          && assessed?.original === 'valid') return 'ok';
    } else if (key === 'proof_code') {
      if (finding?.conclusion === 'refuted') return 'refuted';
      if (finding?.conclusion === 'conditional') return 'conditional';
      if (p[key] === true) return 'ok';
    } else if (p[key] === true || p[key] === 'passed') return 'ok';
    if (p[key] === 'review_required') return 'attention';
    return (Array.isArray(p.active_axes)?p.active_axes.includes(key):p.active) ? 'running' : 'pending';
  }
  function drawMeasures() {
    const nodes = state.nodes || [], final = new Map((state.acceptance.manuscript_review?.nodes || []).map(r=>[r.node,r]));
    $('checks-summary').hidden = nodes.length === 0;
    const items = nodes.map(n=>[n, state.node_progress?.[n.id] || {}, proofAccount(n.id), final.get(n.id)]);
    groups = new Map();
    $('checks-summary').innerHTML = measures.map(([key,name,good,scope])=>{
      const bins = new Map(Object.keys(groupName).map(k=>[k,[]]));
      let size = 0;
      for (const row of items) {
        const bin = checkBucket(key, ...row);
        if (bin !== null) { bins.get(bin).push(row); size++; }
      }
     groups.set(key, bins);
      const total=bins.get('ok').length;
      const title = name+' · '+scope+' '+size+' items.'+(size?good+' '+total+' items':'N/A');
      const pieces=[...bins].filter(([,list])=>list.length).map(([bin,list])=>{
        const label = (bin==='ok'?good:groupName[bin])+' '+list.length+' items';
        return '<button data-measure="'+key+'" data-bucket="'+bin+'" aria-label="'+name+' · '+label+'" title="'+label+'" style="flex:'+list.length+'"></button>';
      }).join('');
      return '<section class="measure" data-chart="'+key+'" title="'+title+'"><button class="measure-count" data-measure="'+key+'" '+
        (size?'':'disabled')+' aria-label="'+title+'"><span class="metric-name">'+name+'</span><strong>'+(size?total+'<small> / '+size+'</small>':'—')+
        '</strong></button><div class="segments">'+pieces+'</div></section>';
    }).join('');
    drawDetail();
  }
  function drawDetail() {
    const el=$('checks-detail');
    if (!detailChoice || !groups.has(detailChoice.key)) { el.hidden=true; return; }
    const {key,bin}=detailChoice, [,name,good,scope] = measures.find(row=>row[0]===key);
    const bins=groups.get(key);
    const rows=[...bins].flatMap(([b,list])=>list.map(row=>[b,...row]));
    const filter=(b,txt,count)=>'<button data-measure="'+key+'" data-bucket="'+b+'" class="'+(b===bin?'selected':'')+'">'+txt+' '+count+'</button>';
    const filters=filter('all',scope,rows.length)+[...bins].filter(([,l])=>l.length)
      .map(([b,l])=>filter(b,b==='ok'?good:groupName[b],l.length)).join('');
    const selected=rows.filter(([b])=>bin==='all'||bin===b);
    const detail=selected.map(([b,n,p,a,f])=>{
      const notes=key.startsWith('proof_')?[a?'Source '+label(a.original)+' · Route '+label(a.route):writtenProgress(p.written_preview), f?'Claim '+label(f.conclusion):''].filter(Boolean).join(' · '):'';
      return '<div class="check-row"><span class="bucket-tag" data-bucket="'+b+'">'+(b==='ok'?good:groupName[b])+'</span>'+
        '<button data-node="'+esc(n.id)+'" data-part="'+(key.startsWith('proof_')?'proof':'statement')+'">'+esc(nodeTitle(n))+
        (n.main_result?' ★':'')+' <span class="subtle">'+esc(n.label)+'</span></button><small>'+esc(notes)+'</small>'+
        '<button data-pin="'+esc(n.id)+'">Show in graph</button></div>';
    }).join('');
    el.hidden=false;
    el.innerHTML='<div class="check-filters"><strong>'+name+'</strong>'+filters+'<button data-close-check aria-label="Close details">×</button></div>'+
      '<div class="check-rows">'+(detail||'<p>No items in this group.</p>')+'</div>';
  }
  let chart=null, pinned=null, direction='both';
  function graphIndex(all) {
    const byId=new Map(all.map(n=>[n.id,n]));
    const indexes=new Map();
    for(const n of all) {
      const parents = new Map();
      for (const kind of ['statement','proof','context']) for (const id of n[kind+'_dependencies'] || []) {
        if(!byId.has(id) || id===n.id)continue;
        if (!parents.has(id)) parents.set(id,[]);
        parents.get(id).push(kind);
      }
      indexes.set(n.id, parents);
    }
    const nodes=all.filter(n=>view.graph==='main'?n.main_result:view.graph==='simple'?n.origin==='numbered':true);
    const ids=new Set(nodes.map(n=>n.id)), up=new Map(), down=new Map(nodes.map(n=>[n.id,new Set()]));
    for(const n of nodes) {
      const out=new Map(), queue=[[n.id,[n.id]]], seen=new Set([n.id]);
      for(let i=0;i<queue.length;i++){
        const [from,via]=queue[i];
        for(const id of indexes.get(from).keys()) {
          if(seen.has(id))continue;
          seen.add(id);
          if(ids.has(id)) {out.set(id,[...via,id]);down.get(id).add(n.id);}
          else queue.push([id,[...via,id]]);
        }
      }
      up.set(n.id,out);
    }
    // Linear topological placement, with a safe provisional column for a cycle
    // in a candidate graph. A layout never decides whether a graph is sound.
    const pending=new Map(nodes.map(n=>[n.id,up.get(n.id).size]));
    const ready=nodes.filter(n=>!pending.get(n.id)).map(n=>n.id), levels=new Map(nodes.map(n=>[n.id,0]));
    for(let i=0;i<ready.length;i++) {
      const id=ready[i];
      for(const next of down.get(id)) {
        levels.set(next, Math.max(levels.get(next),levels.get(id)+1));
        pending.set(next, pending.get(next)-1);
        if(!pending.get(next))ready.push(next);
      }
    }
    const rows=new Map(), xy=new Map();
    let width=280,height=150;
    nodes.forEach(n=>{
      const d=levels.get(n.id),r=rows.get(d)||0,x=20+d*262,y=18+r*82;
      rows.set(d,r+1);xy.set(n.id,[x,y]);
      width=Math.max(width,x+236);height=Math.max(height,y+78);
    });
    return {nodes,byId,indexes,up,down,xy,width,height};
  }
  function graphZoom(value,center=false) {
    const container=$('graph'), svg=container.querySelector('svg');
    if(!chart || !svg)return;
    const previous=Number(svg.getAttribute('width'))/chart.width;
    let scale=Number(value);
    if(value==='fit')scale=(container.clientWidth-4)/chart.width;
    scale=Number.isFinite(scale)?Math.max(.2,Math.min(2.5,scale)):1;
    view.graphZoom=scale;
    svg.setAttribute('width',String(chart.width*scale));svg.setAttribute('height',String(chart.height*scale));
    document.querySelector('[data-zoom="reset"]').textContent=Math.round(scale*100)+'%';
    if(center&&previous>0){
      container.scrollLeft=(container.scrollLeft+container.clientWidth/2)*scale/previous-container.clientWidth/2;
      container.scrollTop=(container.scrollTop+container.clientHeight/2)*scale/previous-container.clientHeight/2;
      if(pinned)centerPin();
    }
  }
  function centerPin(){
    if(!chart?.xy.has(pinned))return;
    const [x,y]=chart.xy.get(pinned), box=$('graph'),scale=view.graphZoom||1;
    box.scrollLeft=(x+107)*scale-box.clientWidth/2;
    box.scrollTop=(y+27)*scale-box.clientHeight/2;
  }
  function traceGraph() {
    const box=$('graph');
    if(!chart?.xy.has(pinned))pinned=null;
    const walk=links=>{
      const found=new Set(), q=pinned?[pinned]:[];
      for(let i=0;i<q.length;i++){
        for(const id of links.get(q[i]).keys())if(id!==pinned&&!found.has(id)){found.add(id);q.push(id);}
      }
      return found;
    };
    const before=walk(chart.up),after=walk(chart.down);
    const active=new Set([pinned,...(direction==='down'?[]:before),...(direction==='up'?[]:after)]);
    for(const el of box.querySelectorAll('.node')){
      const id=el.dataset.node;
      el.classList.toggle('dim',Boolean(pinned)&&!active.has(id));
      el.classList.toggle('focus-node',id===pinned);
      el.classList.toggle('before-node',before.has(id)&&active.has(id));
      el.classList.toggle('after-node',after.has(id)&&active.has(id));
    }
    for(const el of box.querySelectorAll('.edge')) {
      const on=Boolean(pinned)&&active.has(el.dataset.from)&&active.has(el.dataset.to);
      el.classList.toggle('trace',on);
      el.classList.toggle('dim',Boolean(pinned)&&!on);
    }
    for(const btn of document.querySelectorAll('[data-trace]')){
      btn.disabled=!pinned;
      btn.classList.toggle('selected',Boolean(pinned)&&btn.dataset.trace===direction);
      btn.setAttribute('aria-pressed',String(Boolean(pinned)&&btn.dataset.trace===direction));
    }
    $('graph-tools').classList.toggle('tracing',Boolean(pinned));
    $('graph-caption').textContent=pinned?
      nodeTitle(chart.byId.get(pinned))+' · Upstream '+before.size+' · Downstream '+after.size:
      '';
  }
  function pinItem(id){
    if(!(state.nodes||[]).some(n=>n.id===id))return;
    if(!chart?.xy.has(id)){view.graph='full';drawGraph();save();}
    pinned=id;traceGraph();centerPin();
    $('graph-hits').hidden=true;
    $('graph-search').value='';
  }
  function searchGraph(){
    const q=$('graph-search').value.trim().toLocaleLowerCase(),hits=$('graph-hits');
    const rows=q?(state.nodes||[]).filter(n=>[nodeTitle(n),n.id,n.tex_label,n.label,n.printed_number,n.supplement_number]
      .some(v=>v!=null&&String(v).toLocaleLowerCase().includes(q))):[];
    hits.innerHTML=rows.length?rows.map(n=>'<button data-pin="'+esc(n.id)+'">'+esc(nodeTitle(n))+
      ' <small>'+esc(n.label)+' · '+esc(n.tex_label||n.id)+'</small></button>').join(''):'<span>No matches</span>';
    hits.hidden=!q;
  }
  function drawGraph() {
    const all=graphNodes(),box=$('graph');
    renderPipeline();
    $('graph-tools').hidden=!all.length;
    const stamp=JSON.stringify([view.graph,all.map(n=>[n.id,nodeTitle(n),n.label,n.origin,n.main_result,
      n.statement_dependencies,n.proof_dependencies,n.context_dependencies])]);
    if(chart?.stamp!==stamp){
      chart=graphIndex(all);chart.stamp=stamp;
      if(pinned&&!chart.xy.has(pinned))pinned=null;
      const {nodes,byId,up,indexes,xy,width,height}=chart;
      const roles={statement:'Statement',proof:'Proof',context:'Context'};
      const edges=nodes.flatMap(n=>[...up.get(n.id)].map(([id,path])=>{
        const [x,y]=xy.get(id),[a,b]=xy.get(n.id),kinds=indexes.get(n.id).get(path[1]);
        const title=path.map((k,i)=>nodeTitle(byId.get(k))+(i===path.length-1?'':' ← '+indexes.get(k).get(path[i+1]).map(s=>roles[s]).join('/')+'Dependencies · ')).join('');
        const mode=path.length>2?'via':kinds.includes('statement')?'statement':kinds[0];
        const sx=x+214,sy=y+27,ey=b+27;
        // Keep multi-column edges in the gutters between rows. The tag and title
        // retain the exact underlying path, including hidden intermediate items.
        const lane=y+68+(mode==='proof'?4:mode==='context'?-4:0);
        const route=a-x>262
          ? 'C'+(sx+23)+' '+sy+' '+(sx+10)+' '+lane+' '+(sx+33)+' '+lane+
            ' H'+(a-34)+' C'+(a-13)+' '+lane+' '+(a-20)+' '+ey+' '+a+' '+ey
          : 'C'+(sx+27)+' '+sy+' '+(a-27)+' '+ey+' '+a+' '+ey;
        return '<path class="edge '+mode+'-edge" data-from="'+esc(id)+'" data-to="'+esc(n.id)+'" d="M'+sx+' '+sy+' '+route+'"><title>'+esc(title)+'</title></path>';
      })).join('');
      const cards=nodes.map(n=>{
        const [x,y]=xy.get(n.id),title=nodeTitle(n),name=title.length>21?title.slice(0,20)+'…':title;
        return '<g class="node" tabindex="0" role="button" aria-label="'+esc(title)+'" data-node="'+esc(n.id)+'" transform="translate('+x+','+y+')">'+
          '<rect width="214" height="54" rx="11"/><title>'+esc(title+' · '+n.label)+'</title>'+
          '<path class="node-flag '+(n.main_result?'key-node':n.kind==='definition'?'definition':'')+'" d="M1 16v22"/>'+
          '<text x="14" y="22" textLength="'+Math.min(161,Math.round([...name].reduce((v,c)=>v+(c.charCodeAt(0)>256?12:7.1),0))+(n.main_result?14:0))+'" lengthAdjust="spacingAndGlyphs">'+esc(name)+(n.main_result?' ★':'')+'</text>'+
          '<circle class="node-status" cx="17" cy="37" r="3"/><text class="sub" x="25" y="41"></text>'+
          '<g class="anchor" data-pin="'+esc(n.id)+'" tabindex="0" role="button" aria-label="Trace '+esc(title)+'"><title>Trace dependencies and uses</title><circle cx="194" cy="26" r="12"/><circle cx="194" cy="26" r="5"/><circle cx="194" cy="26" r="1.5"/></g></g>';
      }).join('');
      box.innerHTML=nodes.length?'<svg width="'+width+'" height="'+height+'" viewBox="0 0 '+width+' '+height+'" aria-label="Dependency graph">'+edges+cards+'</svg>':'<p class="note">No items in this view yet. Try Numbered or wait for more evidence.</p>';
      const widthPx=box.clientWidth, cols=Math.ceil(widthPx/262);
      const scale=widthPx>800 && width>widthPx ? Math.max(.86,(widthPx-5)/(cols*262-5)) : 1;
      graphZoom(view.graphZoom||scale);
      traceGraph();
      if($('graph-search').value) searchGraph();
    }
    for(const el of box.querySelectorAll('.node')){
      const p=state.node_progress?.[el.dataset.node]||{},n=chart.byId.get(el.dataset.node);
      el.classList.toggle('done',!!p.merged && !p.upstream);
      el.classList.toggle('active',!!p.active);
      el.classList.toggle('held',!!p.upstream||p.statement_semantics==='review_required'||p.proof_semantics==='review_required');
      const activity={statement_code:'Writing statement',statement_semantics:'Reviewing statement',proof_code:'Writing proof',proof_compiled:'Checking proof',proof_semantics:'Reviewing route',written:'Reading source',merge:'Integrating'};
      const labels=(p.active_axes||[]).map(k=>activity[k]).filter(Boolean);
      const status=p.upstream?.status==='blocked'?'Dependency blocked':
        p.upstream?.status==='waiting'?(p.upstream.prior_merge?'Prior review kept · Awaiting upstream repair':'Awaiting upstream repair'):
        p.merged?'Integrated':p.active?(labels.length===1?labels[0]:labels.length>1?'Multiple checks running':'In progress'):p.statement_semantics==='review_required'||p.proof_semantics==='review_required'?'Review needed':
        p.proof_compiled?'Proof compiled':p.statement_checked?'Statement checked':p.statement_code?'Statement ready':n.kind==='definition'?'Definition pending':'Statement and proof pending';
      if(el.querySelector('.sub').textContent!==status)el.querySelector('.sub').textContent=status;
    }
    document.querySelectorAll('[data-graph]').forEach(b=>b.classList.toggle('selected', b.dataset.graph===view.graph));
  }
  $('graph-search').addEventListener('input',searchGraph);
  $('graph-search').addEventListener('keydown',e=>{
    if(e.key==='Escape'){$('graph-hits').hidden=true;$('graph-search').value='';}
    if(e.key==='Enter')$('graph-hits').querySelector('[data-pin]')?.click();
  });
  $('graph').addEventListener('keydown',e=>{
    if(e.key==='Escape'){pinned=null;traceGraph();}
    if(e.key==='Enter'||e.key===' '){
      const target=e.target.closest('[data-pin],[data-node]');
      if(target){e.preventDefault();target.dispatchEvent(new MouseEvent('click',{bubbles:true}));}
    }
  });
  function overviewClick(event){
    if(!event.target.closest('.graph-search'))$('graph-hits').hidden=true;
    const closest=s=>event.target.closest(s);
    const metric=closest('[data-measure]');
    if(metric){
      const key=metric.dataset.measure,bin=metric.dataset.bucket||'all';
      detailChoice=detailChoice?.key===key&&detailChoice.bin===bin&&metric.classList.contains('measure-count')?null:{key,bin};
      drawDetail();return true;
    }
    if(closest('[data-close-check]')){detailChoice=null;drawDetail();return true;}
    const trace=closest('[data-trace]'),pin=closest('[data-pin]'),zoom=closest('[data-zoom]');
    if(pin){pinItem(pin.dataset.pin);return true;}
    if(trace){
      if(trace.dataset.trace==='clear')pinned=null;else direction=trace.dataset.trace;
      traceGraph();return true;
    }
    if(zoom){
      const op=zoom.dataset.zoom;
      graphZoom(op==='fit'?'fit':op==='reset'?1:(view.graphZoom||1)*(op==='in'?1.2:1/1.2),true);
      save();return true;
    }
    if(closest('#graph')&&!closest('[data-node]')){pinned=null;traceGraph();return true;}
    return false;
  }
  function progressBadge(p,field,title) {
    if(p.upstream?.status==='waiting' && p.upstream.prior?.[field] && !p.active_axes?.includes(field)
        && (p[field]===false || p[field]==='pending')) {
      return badge('pending',field.endsWith('_code')?'Previously complete':field==='proof_compiled'?'Previously compiled':'Previously reviewed');
    }
    return badge(p[field] ?? 'pending',title);
  }
  function drawList() {
    const findings=reviewFindings();
    $('node-list').innerHTML = '<table><thead><tr><th>Paper item</th><th>Statements / Meaning</th><th>Proofs / Build / Meaning</th><th>Source and repairs</th></tr></thead><tbody>' + [...(state.nodes || [])].sort((a,b)=>a.ordinal-b.ordinal).map(n=>{
      const p=state.node_progress?.[n.id]||{}, a=proofAccount(n.id);
      const sourceStatus=a?`Source ${label(a.original)} · Route ${label(a.route)}`:n.kind==='definition'?'N/A':'Review needed';
      return `<tr><td><button data-node="${esc(n.id)}">${esc(nodeTitle(n))}${n.main_result?' ★ Main result':''}</button><small>${esc(texLabel(n) || n.id)}</small>${p.upstream?'<small>'+esc((p.upstream.status==='blocked'?'Dependency blocked':p.upstream.prior_merge?'Prior review kept pending upstream repair':'Awaiting upstream repair')+' · '+p.upstream.path.join(' → '))+'</small>':''}</td><td>${progressBadge(p,'statement_code')} ${progressBadge(p,'statement_semantics')}</td><td>${n.kind==='definition'?'—':progressBadge(p,'proof_code')+progressBadge(p,'proof_compiled',p.proof_compiled?'Compiled':'Awaiting build')+progressBadge(p,'proof_semantics')}</td><td>${esc(sourceStatus)}${findings.filter(row=>row.node===n.id).map(row=>`<small>${esc(row.id)}</small>`).join('')}${p.inherited?.length?'<small>Includes prior evidence · Links rechecked for this version</small>':''}${(state.repairs || []).filter(r=>r.node===n.id).map(r=>`<small>${esc(label(r.kind))} · ${esc(r.id)}</small>`).join('')}</td></tr>`;
    }).join('') + '</tbody></table>';
  }
  function lines(target,text,start=0,end=0,file=null,offset=0) {
    const pre=document.createElement('pre'); String(text).split('\n').forEach((text,index)=>{const number=index+1+offset,span=document.createElement('span');span.className='line'+(number>=start&&number<=end?' highlight':'');span.dataset.line=number;if(file)span.dataset.leanFile=file;const em=document.createElement('em');em.textContent=number;span.append(em,document.createTextNode(text));pre.append(span);}); $(target).replaceChildren(pre);
  }
  function sourceLocation(node, source, part) {
    const registered=part==='proof'?node.proof_pdf_location:part==='statement'?node.pdf_location:null;
    const pageSource=source.file.match(/^(.*\.pdf)\.pages\/(\d+)\.txt$/);
    if(pageSource){
      const file=pageSource[1], page=Number(pageSource[2]);
      return {file,page,box:registered?.file===file&&registered.page===page?registered.box:null};
    }
    if(state.source_mode==='tex' && state.tex_preview?.compiled){
      const preview=state.tex_preview;
      const proofOwner=node.tex_label?preview.records?.[node.tex_label]?.node:null;
      const candidates=Object.values(preview.records||{}).filter(r=>r.file===source.file&&r.part===part&&r.page&&r.node);
      const identified=candidates.filter(r=>r.node===node.id || (proofOwner&&r.node===proofOwner));
      const inRange=candidates.filter(r=>r.line>=source.start_line&&r.line<=source.end_line);
      const match=identified.length===1?identified[0]:inRange.length===1?inRange[0]:null;
      const found=match || (part==='statement'&&node.tex_label?preview.labels?.[node.tex_label]:null);
      const anchors=preview.line_pages?.[source.file];
      const pages=state.pdf_pages?.['reading-copy.pdf'];
      let physical=null;
      if(anchors && Number.isInteger(source.start_line) && Number.isInteger(source.end_line)) {
        for(let line=source.start_line;line<=Math.min(source.end_line,source.start_line+2000);line++){
          if(Number.isInteger(anchors[line])&&pages?.[anchors[line]-1]){physical=anchors[line];break;}
        }
      }
      const page=physical||found?.page;
      if(page && pages?.[page-1])return {file:'reading-copy.pdf',page,preview:true,synctex:!!physical};
      // An isolated math-display line can lack a SyncTeX record. Only offer
      // an explicitly approximate jump if its two immediate neighbours agree.
      if(anchors && source.start_line===source.end_line){
        const before=anchors[source.start_line-1],after=anchors[source.end_line+1];
        if(Number.isInteger(before)&&before===after&&pages?.[before-1])
          return {file:'reading-copy.pdf',page:before,preview:true,adjacent:true};
      }
      if(pages?.length)return {file:'reading-copy.pdf',page:1,preview:true,unlocated:true};
    }
    return registered;
  }
  function showSource(source, location, pages, jump, renderedTitle=null) {
    const hasPdf=Boolean(pages?.length), target=location?JSON.stringify([location.file,location.page]):null;
    if(jump)pendingPaperPage=hasPdf?null:target;
    const bound=JSON.stringify([state.request_sha256,location,source,hasPdf,renderedTitle,state.tex_preview?.pdf_sha256,Boolean(state.source_files?.[source.file])]);
    if(bound!==paperHash){
      paperHash=bound;
      if(renderedTitle){
        $('paper').replaceChildren(window.mpvTypeset(source,state,renderedTitle));
        if(jump)$('paper').scrollTop=0;
      }else if(hasPdf) {
        $('paper').innerHTML = pages.map((image,index)=>{const linked=typeof image==='object', raw=linked?'':atob(image.slice(0,44)),u=offset=>((raw.charCodeAt(offset)*16777216)+(raw.charCodeAt(offset+1)<<16)+(raw.charCodeAt(offset+2)<<8)+raw.charCodeAt(offset+3));return `<div class="pdf-page" data-page="${index+1}"><span class="page-number">${index+1}</span><img loading="lazy" width="${linked?Number(image.width):u(16)}" height="${linked?Number(image.height):u(20)}" src="${linked?esc(image.url):'data:image/png;base64,'+image}" alt="Source page ${index+1}">${location.page===index+1&&location.box?`<div class="pdf-box" style="left:${location.box[0]*100}%;top:${location.box[1]*100}%;width:${(location.box[2]-location.box[0])*100}%;height:${(location.box[3]-location.box[1])*100}%"></div>`:''}</div>`;}).join('');
      } else {
        const full=state.source_files?.[source.file];
        lines('paper',full??source.excerpt,source.start_line,source.end_line,null,full==null?source.start_line-1:0);
      }
    }
    if(hasPdf&&(jump||pendingPaperPage===target)){
      pendingPaperPage=null;
      requestAnimationFrame(()=>$('paper').querySelector(`[data-page="${location.page}"]`)?.scrollIntoView({block:'start'}));
    }
    if(!hasPdf&&!location&&jump)requestAnimationFrame(()=>{
      const line=$('paper').querySelector('.highlight');if(line)$('paper').scrollTop=Math.max(0,line.offsetTop-65);
    });
  }
  function sourceNavigation(source, location, anchor, pages) {
    if(location && anchor?.status==='verified' && anchor.file===location.file && anchor.start_page===location.page){
      const pageRange=anchor.start_page===anchor.end_page?anchor.start_page:anchor.start_page+'–'+anchor.end_page;
      return `<small data-pdf-anchor="verified">PDF p. ${esc(pageRange)} · Verified</small>`;
    }
    if(!location&&!anchor)return '';
    const page=location?`PDF p. ${location.page}`:'PDF page unknown';
    const precision=location?.box?'Unverified paragraph boundary':'Unverified position';
    const span=source.file+':'+source.start_line+(source.end_line!==source.start_line?'–'+source.end_line:'');
    const textKind=source.file.endsWith('.tex')?'TeX':'Source text';
    const explanation=anchor?.reason?' title="'+esc(anchor.reason)+'"':'';
    const action=pages?.length?` <button data-source-view="${view.paperText?'pdf':'text'}">${view.paperText?'Back to PDF':'View '+textKind} ${view.paperText?'':esc(span)}</button>`:'';
    return `<small data-pdf-anchor="unresolved"${explanation}>${esc(page)} · ${esc(precision)}${action||' · '+esc(span)}</small>`;
  }
  function showNode(jump=true) {
    const node=state.nodes.find(n=>n.id===view.node); if(!node)return;
    markSelection(jump);
    const mapping=state.mappings?.find(m=>m.node===view.node), step=view.step?node.proof_steps.find(s=>s.id===view.step):null;
    const sourceSteps=state.candidate_only&&mapping?.provisional?state.candidate_steps:state.proof_steps;
    const codeStep=step?sourceSteps?.find(s=>s.node===node.id&&s.step===step.id):null;
    const file=view.file || codeStep?.file || (view.part==='proof'?mapping?.proof_file:null) || mapping?.file;
    const start=view.file?0:codeStep?.start_line || (view.part==='proof'?mapping?.proof_start_line:null) || mapping?.start_line;
    const end=view.file?0:codeStep?.end_line || (view.part==='proof'?mapping?.proof_end_line:null) || mapping?.end_line;
    const cite=state.registry?.citation_uses?.find(row=>row.id===view.citation&&row.node===node.id);
    const source=cite?.source || step?.source || (view.part==='proof'?node.proof_source:null) || node.source;
    const location=sourceLocation(node,source,cite||step?null:view.part), pages=state.pdf_pages?.[location?.file];
    const pdfAnchor=(!cite&&!step)?state.pdf_anchors?.[node.id]?.[view.part]:null;
    const code=file?state.lean_files?.[file]:null;
    const title=nodeTitle(node);
    const hash=JSON.stringify([node.id,title,view.part,view.step,view.citation,file,start,end,state.reader_binding,
      pdfAnchor,location,view.paperText,view.texMode,Boolean(pages?.length),Boolean(code)]);
    const p=state.node_progress?.[node.id]||{}, a=proofAccount(node.id);
    const preliminary=!a?writtenProgress(p.written_preview):'';
    const proofStatus=(preliminary?preliminary+' · ':'')+`Proof: ${label(p.proof_code?'done':'pending')} · Build: ${label(p.proof_compiled?'passed':'pending')} · Written proof: ${label(a?.original)} · Lean route: ${label(a?.route)}`;
    const waiting=p.upstream?.status==='blocked'?'Dependency blocked · ':p.upstream?.status==='waiting'?'Awaiting upstream repair · This version · ':'';
    const contextNotice=p.background_warnings?.length?'Background issue, no effect here '+p.background_warnings.join(', ')+' · ':'';
    const summary=waiting+contextNotice+(view.part==='proof'?proofStatus:'Statement: '+label(p.statement_code?'done':'pending')+
      ' · Semantic review: '+label(p.statement_semantics))+' · '+(file || 'Lean source pending');
    if(detailHash===hash&&!jump){
      const current=$('reader-heading').querySelector('[data-current-status]');
      if(current&&current.textContent!==summary)current.textContent=summary;
      return;
    }
    detailHash=hash;
    $('reader-heading').innerHTML=`<strong>${esc(title)}${node.main_result?' ★ Main result':''}</strong><span class="reader-actions"><button data-node="${esc(node.id)}">Statement</button>${node.kind!=='definition'?`<button data-node="${esc(node.id)}" data-part="proof">Proof</button>`:''}${node.proof_steps.map(s=>`<button data-node="${esc(node.id)}" data-part="proof" data-step="${esc(s.id)}">${esc(s.id)}</button>`).join('')}</span><small data-current-status>${esc(summary)}</small>`;
    if(mapping?.provisional){
      const revision=state.navigation_previous?'Previous inventory under review · ':'';
      const fallback=codeStep?.provisional?' · Author location within verified declaration':step&&!codeStep?' · Showing declaration. Step not mapped separately.':
        view.part==='proof'&&!mapping.proof_file?' · Showing candidate. No separate proof location.':'';
      $('reader-heading').insertAdjacentHTML('beforeend','<small data-candidate-link>'+revision+'Candidate mapping · Compiler location. Independent review pending.'+fallback+'</small>');
    }
    for(const control of $('reader-heading').querySelectorAll('.reader-actions button')){
      const active=(control.dataset.part||'statement')===view.part && (control.dataset.step||null)===(view.step||null);
      control.setAttribute('aria-pressed',String(active));
      if(active)control.parentNode.scrollLeft=Math.max(0,control.offsetLeft-control.parentNode.offsetLeft-30);
    }
    if(texLabel(node))$('reader-heading').insertAdjacentHTML('beforeend',`<small data-source-label>TeX label · ${esc(texLabel(node))}</small>`);
    if(cite||step)$('reader-heading').insertAdjacentHTML('beforeend',`<small>${cite?'Citation '+esc(cite.bibliographic_source):'Inference'} · ${esc(source.file)}:${esc(source.start_line)}${source.end_line!==source.start_line?'–'+esc(source.end_line):''}</small>`);
    if(state.workbench&&!state.read_only){
      const link=document.createElement('a');link.href=state.workbench+'&node='+encodeURIComponent(node.id)+'&review=1';
      link.textContent='Request review';link.className='review-link';$('reader-heading').append(link);
    }
    if(state.source_mode==='tex'&&source.file.endsWith('.tex')){
      const available=pages?.length,mode=view.texMode==='pdf'&&!available?'rendered':view.texMode||'rendered';
      const toolbar=document.createElement('div');toolbar.className='source-options';
      const choices=[['rendered','Preview'],['text','TeX source · '+source.file+':'+source.start_line]];
      if(available)choices.push(['pdf',location.unlocated?'PDF · Unmapped':'PDF p. '+location.page+(location.adjacent?' (nearby line)':'')]);
      choices.forEach(([key,name])=>{
        const b=document.createElement('button');b.type='button';b.textContent=name;b.dataset.sourceView=key;
        b.classList.toggle('selected',key===mode);toolbar.append(b);
      });
      $('reader-heading').append(toolbar);
      showSource(source,mode==='pdf'?location:null,mode==='pdf'?pages:null,jump,mode==='rendered'?title+(view.part==='proof'?' · Proof':''):null);
    }else{
      $('reader-heading').insertAdjacentHTML('beforeend',sourceNavigation(source,location,pdfAnchor,pages));
      showSource(source,view.paperText?null:location,view.paperText?null:pages,jump);
    }
    lines('lean',code || (file?'Reviewed source for this item is not yet integrated.':'No registered Lean declarations.'),start,end,file);
    const jumpLean=!view.file&&(jump||pendingLeanJump), leanReady=Boolean(code&&start&&end);
    pendingLeanJump=jumpLean&&!leanReady;
    if(!jump){ $('paper').scrollTop=view.paperTop; $('lean').scrollTop=view.leanTop; $('lean').scrollLeft=view.leanLeft; }
    if(jumpLean&&leanReady)requestAnimationFrame(()=>{
      if(detailHash!==hash)return;
      const pane=$('lean'),line=pane.querySelector('.highlight');
      if(line){
        const distance=line.getBoundingClientRect().top-pane.getBoundingClientRect().top;
        pane.scrollTop=Math.max(0,pane.scrollTop+distance-Math.min(90,pane.clientHeight*.18));
        pane.scrollLeft=0;
      }
    });
  }
  function selectNode(id,part='statement',step=null,citation=null) { view={...view,node:id,part,step,citation,file:null,paperText:false};tab('reader');showNode(true);save(); }
  function reverseLeanLocation(file, line) {
    const matches=[];
    const add=(node,part,step,source,first,last)=>{
      if(source===file&&line>=first&&line<=last)matches.push({node,part,step,length:last-first});
    };
    for(const m of state.mappings||[]){
      add(m.node,'statement',null,m.file,m.start_line,m.end_line);
      add(m.node,'proof',null,m.proof_file,m.proof_start_line,m.proof_end_line);
    }
    for(const s of (state.candidate_only?state.candidate_steps:state.proof_steps)||[])add(s.node,'proof',s.step,s.file,s.start_line,s.end_line);
    matches.sort((a,b)=>a.length-b.length||Number(Boolean(b.step))-Number(Boolean(a.step)));
    if(!matches.length)return;
    const same=target=>target.node===view.node&&target.part===view.part&&target.step===view.step;
    const activate=index=>{
      const target=matches[index];
      if(!target)return;
      selectNode(target.node,target.part,target.step,same(target)?view.citation:null);
      $('reverse-binding')?.remove();
      if(matches.length===1)return;
      const chooser=document.createElement('label');
      chooser.id='reverse-binding';
      chooser.textContent='This Lean line maps to several passages';
      const select=document.createElement('select');
      select.setAttribute('aria-label','Select the passage for this Lean line');
      matches.forEach((match,position)=>{
        const node=state.nodes.find(row=>row.id===match.node);
        const text=(node?nodeTitle(node):match.node)+' · '+(match.step|| (match.part==='proof'?'Proof':'Statement'));
        select.add(new Option(text,position,false,index===position));
      });
      select.addEventListener('change',()=>activate(Number(select.value)));
      chooser.append(select);
      $('reader-heading').append(chooser);
    };
    activate(Math.max(0,matches.findIndex(same)));
  }
  function renderImport(module) {
    const target=module.replaceAll('.','/')+'.lean';
    return Object.hasOwn(state.lean_files||{},target)
      ?`<button data-file="${esc(target)}">${esc(module)}</button>`
      :`<small>${esc(module)} · No source included</small>`;
  }
  function tree(paths,prefix='') {
    const groups=new Map(); for(const path of paths){const first=path.slice(prefix.length).split('/')[0];if(!groups.has(first))groups.set(first,[]);groups.get(first).push(path);}
    return [...groups].sort(([a],[b])=>a.localeCompare(b)).map(([name,values])=>{const full=prefix+name;return values.length===1&&values[0]===full?`<button data-file="${esc(full)}">${esc(name)}</button>`:`<details open><summary>${esc(name)}/</summary>${tree(values,full+'/')}</details>`;}).join('');
  }
  function markSelection(jump=false){
    for(const button of $('files').querySelectorAll('button')) {
      const active=button.dataset.files ? button.dataset.files===view.files :
        button.dataset.node ? button.dataset.node===view.node && !view.file : button.dataset.file===view.file;
      button.classList.toggle('selected',active);
      button.setAttribute('aria-pressed',String(active));
      if(jump&&active&&button.dataset.node){
        const list=$('files'),top=button.offsetTop-list.offsetTop;
        if(top<list.scrollTop+50||top+button.offsetHeight>list.scrollTop+list.clientHeight)
          list.scrollTop=top-60;
      }
    }
  }
  function renderFiles() {
    const files=Object.keys(state.lean_files||{}),changes=state.project_changes;
    $('files').innerHTML='<div class="file-modes"><button data-files="paper">Paper order</button><button data-files="tree">Files</button><button data-files="imports">Imports</button></div>'
      +(view.files==='paper'?(state.nodes||[]).slice().sort((a,b)=>a.ordinal-b.ordinal).map(n=>`<button data-node="${esc(n.id)}">${esc(nodeTitle(n))}${n.main_result?' ★':''}</button>`).join(''):view.files==='imports'?files.map(f=>`<details><summary>${esc(f)}</summary>${(state.module_imports?.[f]||[]).map(renderImport).join('')||'<small>No explicit imports</small>'}</details>`).join(''):tree(files))
      +(changes?.current?'<details><summary>'+(changes.external?'Imported project':'Candidate')+' to current · '+(changes.lean_sources_unchanged?'Lean unchanged':'Code changes')+'</summary>'+
        ['new','changed','deleted'].map((k,i)=>'<p>'+['Added','Changed','Removed'][i]+' '+changes[k].length+'</p>'+changes[k].map(f=>'<small>'+esc(f)+'</small>').join('')).join('')+'</details>':'')
      +(!files.length?'<p class="note">Source becomes available after the first item is checked and merged.</p>':'')
      +(state.lean_zip?`<a download="lean-project.zip" href="data:application/zip;base64,${state.lean_zip}">Download Lean source ZIP ↓</a>`:
        document.body.dataset.live==='true'&&state.delivery_binding?`<a download="lean-project.zip" href="/lean-project.zip?binding=${encodeURIComponent(state.delivery_binding)}">Download Lean source ZIP ↓</a>`:'')
      +Object.entries(state.pdfs||{}).map(([name,bytes])=>`<a download="${esc(name.split('/').pop())}" href="${typeof bytes==='object'?esc(bytes.url):'data:application/pdf;base64,'+bytes}">${state.source_mode==='tex'?'Reading copy':'Original'} PDF ↓</a>`).join('');
    markSelection();
  }
  function currentReviewLocation(check) {
    const mapping=state.mappings?.find(row=>check.item===row.node||check.item.startsWith(row.node+'/'));
    if(!mapping)return '';
    const isProof=/proof|step|dependency/.test(check.aspect)&&Boolean(mapping.proof_file);
    const step=state.proof_steps?.find(row=>row.node===mapping.node&&(check.item===row.step||check.item.startsWith(row.step+'/')||check.item===row.node+'/'+row.step||check.item.startsWith(row.node+'/'+row.step+'/')));
    const file=step?.file||(isProof?mapping.proof_file:mapping.file);
    const first=step?.start_line||(isProof?mapping.proof_start_line:mapping.start_line);
    const last=step?.end_line||(isProof?mapping.proof_end_line:mapping.end_line);
    if(!file||!first||!last)return '';
    return `<small>Current Lean · ${esc(file)}:${esc(first)}–${esc(last)} <button data-node="${esc(mapping.node)}" data-part="${step||isProof?'proof':'statement'}"${step?` data-step="${esc(step.step)}"`:''}>Locate</button></small>`;
  }
  function renderMachineChecks() {
    const machine=state.machine_checks;
    if(!machine?.processes)return '';
    const titles={'full-build':'Full build','isolated-build':'Isolated build',scan:'Placeholder and trust checks',
                  audit:'Type and axiom audit',replay:'Lean Kernel replay'};
    const coverage=machine.audit_summary;
    const build=Object.entries(machine.processes).map(([name,record])=>`<article data-machine-check="${esc(name)}" data-receipt-sha="${esc(record.sha256)}">
      <strong>${esc(titles[name]||name)}</strong> ${badge(record.state,record.state==='passed'?'Passed':'Failed')}
      <p>${name==='scan'&&record.findings!=null?'Scan findings '+num(record.findings)+' items · ':''}${Number.isFinite(record.elapsed_seconds)?record.elapsed_seconds.toFixed(1)+' s':''}</p>
      ${name==='audit'&&coverage?.modules?`<small>${num(coverage.modules.length)}  project modules · ${num(coverage.inspected_declarations)}  declarations checked · ${num(coverage.certificates)} certificates</small><p>Axioms used ${esc(coverage.used_axioms.join(', ')||'None')}</p>`:''}
      ${jsonDetails('Check receipts and coverage',{attempt:machine.attempt,...record,...(name==='audit'?{coverage}: {})})}</article>`).join('');
    const archive=machine.archive;
    const reproduction=archive?`<article data-archive-reproduction data-archive-sha="${esc(archive.archive_sha256)}">
      <strong>Lean source ZIP Reproduction</strong> ${badge(archive.ok&&archive.clean_extraction?'passed':'pending',archive.ok&&archive.clean_extraction?'Passed':'Pending')}
      <p>${archive.clean_extraction?'Rebuild and replay from archive · ':''}${num(archive.declarations)} local declarations</p>
      <small>ZIP SHA-256 ${esc(archive.archive_sha256)}</small>${jsonDetails('Extraction, rebuild and replay',archive)}</article>`:'';
    return build||reproduction?`<h2>Machine checks</h2><div class="machine-checks">${build}${reproduction}</div>`:'';
  }
  function interfaceSource(snapshot, title, full=false) {
    if(!snapshot)return '<div><small>'+esc(title)+' · Target absent in this version</small></div>';
    const code=String(snapshot.code ?? '');
    const preview=code.split('\n',9).slice(0,8).join('\n').slice(0,880);
    const at=snapshot.location;
    return `<div data-interface-snapshot="${esc(snapshot.attempt)}">
      <small>${esc(title)} · ${esc(snapshot.attempt.slice(0,8))}</small>
      <small>${esc(snapshot.declaration)}</small>
      ${at?`<small data-interface-location>${esc(at.file)}:${esc(at.start_line)}–${esc(at.end_line)}</small>`:''}
      <pre class="interface-source-code">${esc(full ? code : preview+(preview.length<code.length?'…':''))}</pre>
      ${full?`<small>Compiled type</small><pre class="interface-exact-type" data-interface-type>${esc(snapshot.type)}</pre>
        ${snapshot.definition_body?`<small>Definition body</small><pre class="interface-exact-type" data-interface-definition-body>${esc(snapshot.definition_body)}</pre>`:''}`:''}</div>`;
  }
  function renderInterfaceRevision(row) {
    const decision=state.reviews?.final_review?.interface_revision_decisions?.find(item=>item.id===row.id);
    const current=state.mappings?.find(item=>item.node===row.node&&item.file&&item.start_line);
    return `<article data-interface-revision="${esc(row.id)}">
      <strong>${esc(row.part==='definition'?'Definition retranslation':'Statement retranslation')} · ${esc(row.node)}</strong>
      ${badge(decision?'passed':'pending',decision?label(decision.classification):'Classification pending')}
      <p>${esc(decision?.reason||'Changes to types, bodies and code are tracked automatically. Independent reviewers classify mathematical changes.')}</p>
      <div class="source-comparison">${interfaceSource(row.before,'Previous Lean snapshot')}${interfaceSource(row.after,'At statement review Lean snapshot')}</div>
      ${current?`<button data-node="${esc(row.node)}" data-part="statement" data-current-interface>Go to current Lean declaration</button>`:''}
      <details class="interface-evidence" data-interface-evidence="${esc(row.id)}">
        <summary>Lean types and versions${row.local_goals?.length?' · '+num(row.local_goals.length)+' local goals changed':''}</summary><div data-interface-evidence-body></div>
      </details></article>`;
  }
  function showInterfaceEvidence(event) {
    const details=event.target;
    if(!details.dataset?.interfaceEvidence)return;
    const body=details.querySelector('[data-interface-evidence-body]');
    if(!details.open){body?.replaceChildren();return;}
    const row=(state.interface_revisions||[]).find(item=>item.id===details.dataset.interfaceEvidence);
    if(!body||!row||body.firstChild)return;
    const metadata=({code,type,definition_body,...rest})=>rest;
    const {local_goals:goals=[],...record}=row;
    const local=goals.map(goal=>`<section data-interface-local-goal="${esc(goal.id)}">
      <h3>Local checks · ${esc(goal.id)}</h3>
      <div class="source-comparison">${interfaceSource(goal.before,'Previous local goals',true)}${interfaceSource(goal.after,'Local goals at statement review',true)}</div></section>`).join('');
    body.innerHTML=`<div class="source-comparison" data-interface-root-comparison>${interfaceSource(row.before,'Previous Lean snapshot',true)}${interfaceSource(row.after,'At statement review Lean snapshot',true)}</div>`
      +local+jsonDetails('Versions, checks and prior review',{...record,before:metadata(row.before),after:metadata(row.after),
        local_goals:goals.map(goal=>({id:goal.id,before:goal.before&&metadata(goal.before),after:goal.after&&metadata(goal.after)}))});
  }
  const dependencyNames={
    statement:'Statement',proof:'Proof',context:'Context',statement_type:'Statement type',statement_body:'Statement body',
    definition_type:'Definition type',definition_body:'Definition body',proof_type:'Proof type',proof_annotation:'Proof annotation',
    proof_statement_only:'Statement only',unclassified:'Unknown role',missing_statement:'Missing statement dependency',
    missing_proof:'Missing proof dependency',extra_statement:'Extra statement dependency',extra_proof:'Extra proof dependency',
    incomplete_evidence:'Incomplete evidence',proposition_as_data:'Statement cited, proof use unconfirmed',context_used:'Background used in derivation',
    unregistered_reference:'Missing from source graph',transitive_only:'Indirect path only',missing_declaration:'Declaration missing',
    ambiguous_owner:'Unknown declaration owner',shared_declaration:'Shared declaration',outside_branch:'Check after merge',
    owner_outside_proof_body:'Declaration absent from proof body',
    traced:'Traceable',lean_new_use:'Lean New reference',type_only:'Type or merged path only',context_only:'Context only',
    review_required:'Review needed',explained:'Explained',open:'Open',reviewed:'Reviewed',different:'Differences'
  };
  const dependencyLabel=value=>dependencyNames[value]||value;
  const dependencyChecks={dependencies:'Graph review',statement_dependency_difference:'Statement review',
    dependency_difference:'Proof review',step_dependency_difference:'Step review',
    final_dependency_difference:'Final review',final_step_dependency_difference:'Final step review'};
  let dependencyView;
  function renderDependencies() {
    const notes=state.reviews?.graph_review?.research_notes||[];
    const optional=notes.length?`<details><summary>Research suggestions · ${num(notes.length)} records</summary>${notes.map(r=>
      `<article><strong>${esc(r.item)} · ${esc(r.aspect)}</strong><p>${esc(r.suggestion)}</p><small>Reason for exclusion · ${esc(r.outside_scope)}</small></article>`).join('')}</details>`:'';
    const nodes=new Map((state.nodes||[]).map(n=>[n.id,n])), groups=new Map(), reviews=new Map();
    const uses=new Map((state.registry?.citation_uses||[]).map(u=>['external:'+u.id,u]));
    for(const role of ['graph_review','statement_review','proof_review','final_review']){
      for(const check of state.reviews?.[role]?.checks||[]){
        if(!Object.hasOwn(dependencyChecks,check.aspect))continue;
        if(!reviews.has(check.item))reviews.set(check.item,[]);
        reviews.get(check.item).push(check);
      }
    }
    for(const node of nodes.values()){
      const rows=[];
      const add=(owner,edges,step)=>Object.entries(edges||{}).forEach(([target,record])=>{
        const item=owner+'/'+target;
        const flag=record.status!=='outside_branch'&&(!['traced','context_only'].includes(record.status)||!!record.alignment?.issues?.length);
        const final=(reviews.get(item)||[]).filter(c=>c.aspect===(step?'final_step_dependency_difference':'final_dependency_difference'));
        const explained=flag&&final.length===1&&final[0].reason?.trim()&&['consistent','valid'].includes(final[0].decision);
        rows.push({step,target,record,item,flag,explained});
      });
      add(node.id,state.dependency_comparison?.[node.id],null);
      for(const step of node.proof_steps||[]){
        const owner=node.id+'/'+step.id;
        add(owner,state.step_dependency_comparison?.[owner],step);
      }
      if(rows.length||reviews.has(node.id))groups.set(node.id,rows);
    }
    dependencyView={groups,nodes,reviews,uses};
    if(!groups.size)return optional;
    const verdict=state.acceptance.dependency_fidelity;
    const counts=verdict?.counts;
    const totals=counts?`<small>${num(counts.edges)} comparisons · ${num(counts.differences)} differences · ${num(counts.open)} open</small>`:'';
    const routes=verdict?.different_routes?.length?`<small>Different proof route · ${verdict.different_routes.map(esc).join(', ')}</small>`:'';
    const cards=[...groups].map(([id,rows])=>{
      const flags=rows.filter(row=>row.flag&&!row.explained).length;
      const explained=rows.filter(row=>row.explained).length;
      return `<details data-dependency-node="${esc(id)}"><summary>${esc(nodeTitle(nodes.get(id)))} · ${esc(id)}
        ${badge(false,rows.length?num(rows.length)+' comparisons':'Source graph only')}${flags?badge('attention',num(flags)+' differences'):''}${explained?badge(false,num(explained)+'  with final explanations'):''}</summary>
        <div data-dependency-body></div></details>`;
    }).join('');
    return `<section data-dependency-comparison><h2>Source and Lean dependencies ${verdict?.status?badge(verdict.status==='reviewed'?'passed':'attention',dependencyLabel(verdict.status)):''}</h2>
      ${totals}${routes}<small>Items follow manuscript order. Paths show compiler references. Independent reviewers judge fidelity.</small>
      ${cards}${optional}${verdict?jsonDetails('Receipts and exceptions',verdict):''}</section>`;
  }
  function showDependencyEvidence(event) {
    const panel=event.target, id=panel.dataset.dependencyNode;
    if(!id||!panel.open||!panel.isConnected)return;
    const body=panel.querySelector('[data-dependency-body]');
    if(!body||body.childElementCount)return;
    const {nodes,uses,reviews,groups}=dependencyView;
    const checks=(item,aspect)=>(reviews.get(item)||[]).filter(c=>aspect.includes(c.aspect)).map(c=>
      `<p data-dependency-review="${esc(c.aspect)}"><b>${esc(dependencyChecks[c.aspect])}</b> · ${esc(label(c.decision))} ${esc(c.reason)}</p>`).join('');
    const graph=checks(id,['dependencies']);
    const link=(node,title,part='statement',step=null)=>`<button data-node="${esc(node)}" data-part="${part}"${step?` data-step="${esc(step.id)}"`:''}>${esc(title)}</button>`;
    body.innerHTML=`<div>${link(id,'Locate source and Lean')} ${graph||'<small>No graph review yet</small>'}</div>`+
     groups.get(id).map(({target,record,step,item,flag,explained})=>{
        const dep=nodes.get(target), use=uses.get(target), alignment=record.alignment;
        const expected=alignment?.expected||record.roles||[];
        const title=dep?link(target,nodeTitle(dep)):use?`<button data-citation-use="${esc(use.id)}">Locate citation ${esc(use.id)}</button>`:esc(target);
        const paths=Object.entries(alignment?.paths||{}).map(([role,path])=>
          `<div data-dependency-role="${esc(role)}"><b>${esc(dependencyLabel(role))}</b> <code>${esc(path.join(' → '))}</code></div>`).join('');
        const review=checks(item,step?['step_dependency_difference','final_step_dependency_difference']:
          ['statement_dependency_difference','dependency_difference','final_dependency_difference']);
        const issues=alignment?.issues||[];
        const proof=step||expected.includes('proof')||alignment?.observed?.includes('proof');
        const at=step?.source||(proof?nodes.get(id).proof_source:nodes.get(id).source);
        return `<article data-dependency-target="${esc(target)}"${step?` data-dependency-step="${esc(step.id)}"`:''}>
          ${!step&&proof&&expected.includes('statement')?link(id,'Statement'):''}
          ${link(id,step?'Inference '+step.id:proof?'Proof':'Statement',proof?'proof':'statement',step)} Compare ${title}
          ${badge(flag&&!explained?'attention':'pending',explained?'Final explanation attached':dependencyLabel(record.status))}
          ${issues.map(i=>badge('attention',dependencyLabel(i))).join('')}
          <div class="dependency-columns"><div><small>Registered source</small>${esc(expected.map(dependencyLabel).join(', ')||(alignment?'No dependency':'Unclassified'))}
          ${at?`<small>${esc(at.file)} · ${esc(at.start_line)}–${esc(at.end_line)} line</small>`:''}${step?`<p>${esc(step.claim)}</p>`:''}</div>
          <div><small>Lean Observed use</small>${paths||(alignment?'No role-specific path':'Legacy record without role')}
          ${!paths&&(record.path||record.type_or_combined_path)?`<small>Merged or indirect path · ${esc((record.path||record.type_or_combined_path).join(' → '))}</small>`:''}
          ${record.scope==='owning_declaration'?`<small class="attention">Declaration only ${esc(record.owner)}. Use in this step is unconfirmed.</small>`:''}</div></div>
          ${review||(flag?'<small>No independent explanation yet</small>':'')}</article>`;
      }).join('');
  }
  function renderReviews() {
    const findings=reviewFindings().map(row=>`<article data-review-finding="${esc(row.id)}"><strong>${esc(row.id)}</strong><p>${esc(row.claim)}</p>${row.source?`<small>${esc(row.source.file)}:${esc(row.source.start_line)}–${esc(row.source.end_line)}</small><pre>${esc(row.source.excerpt)}</pre>`:''}</article>`).join('');
    const pending=(state.acceptance.next_steps||[]).filter(row=>row.job);
    const nextSteps=pending.length?`<details><summary>${pending.length} open items and evidence versions</summary>${pending.map(row=>
      `<article><strong>Step ${row.step} · ${esc(row.job)}</strong><p>${esc(row.reason)}</p>
        ${row.item?jsonDetails('Open items',row.item):''}${jsonDetails('Evidence version',row.evidence)}</article>`).join('')}</details>`:'';
    const repairs=(state.repairs||[]).map(r=>`<article><strong>${esc(label(r.kind))} · ${esc(r.node)} · ${esc(r.id)}</strong><p>${esc(r.reason)}</p><div class="source-comparison"><div><small>Original verdict retained</small><pre>${esc(r.original_source.excerpt)}</pre></div><div><small>Revision / Additional proof</small><pre>${esc(r.revised_source.excerpt)}</pre></div></div>${jsonDetails('Goals, new lemmas and scope',r)}</article>`).join('');
    const interfaces=(state.interface_revisions||[]).map(renderInterfaceRevision).join('');
    const replay=state.machine_checks?.kernel_replay;
    const actions={revise:'Revision requested',adjudicate:'Sent for adjudication',hold:'Evidence needed',adjudicated:'Adjudicated',closed:'Passed on recheck'};
    const mathReturns = renderMathReturns(state.math_returns||[]);
    const revisions=state.revision_history||[], impacts=state.proof_impact||[];
    const causes={same_obligation:'Returned again',review_checkpoint:'Adjudication checkpoint',
      local_revision:'Local revision',confirmed_revision:'Adjudicator requests revision',
      unresolved_site:'Local issue unresolved. Overall assessment held.',unverified_scope:'Cannot verify scope or revision history'};
    const lanes={source:'Registered source',attribution:'Citation ownership',citation:'Applicability',inference:'Inference',statement:'Statement'};
    const history=!revisions.length&&!impacts.length?'':'<details data-revision-decisions><summary>Revisions and adjudication · '+num(revisions.length)+' records</summary>'+
      revisions.slice().reverse().map(r=>'<article><strong>'+esc(actions[r.action]||r.action)+'</strong> · '+esc(r.job)+
        '<p>Returns '+num(r.returns)+' · Affected items '+num(r.issues)+'</p>'+
        (r.trigger?'<strong>'+esc(causes[r.trigger]||r.trigger)+'</strong>':'')+
        (r.site_changes?'<p>New location '+num(r.site_changes.new)+' · Evidence changed '+num(r.site_changes.changed)+
          ' · Evidence unchanged '+num(r.site_changes.unchanged)+'</p>':'')+
        (r.unlocated?'<p>Scope unknown '+num(r.unlocated)+' items</p>':'')+
        (r.sites||[]).map(s=>'<p>'+esc([lanes[s.lane]||s.lane,s.owner,s.step||s.use,
          s.file+' L'+s.first+(s.first===s.last?'':'–'+s.last)].filter(Boolean).join(' · '))+'</p>').join('')+
        (r.reason?'<p>'+esc(r.reason)+'</p>':'')+(r.details||[]).map(d=>{
          const decision=(r.decisions||[]).find(a=>a.id===d.id);
          return '<details><summary>'+esc(d.target.filter(Boolean).join(' · '))+
            (d.consecutive>1?' · Repeated evidence '+num(d.consecutive)+' times':'')+'</summary>'+
            d.objections.map(o=>'<p>'+esc(o)+'</p>').join('')+
            (decision?'<strong>'+esc(decision.decision==='resolved'?'Objection resolved':'Closed with findings')+'</strong><p>'+esc(decision.reason)+
            '</p><small>'+esc(decision.evidence)+'</small><p>'+esc(decision.effect)+'</p>':'')+'</details>';
        }).join('')+'<small>Receipt '+esc(r.attempt)+'</small></article>').join('')+
      impacts.map(r=>jsonDetails('Items affected by proof changes: '+num(r.nodes.length)+' · '+(r.complete?'Source and Lean paths':'Incomplete evidence. Expand review.'),r)).join('')+'</details>';
    const local=(state.registry?.references||[]).filter(ref=>ref.local_step&&ref.local_premise);
    const parts=(state.registry?.references||[]).filter(ref=>ref.label_owner);
    const refLink=(id,caption,part='statement')=>{
      const n=(state.nodes||[]).find(row=>row.id===id);
      return '<button data-node="'+esc(id)+'" data-part="'+esc(part)+'">'+esc(caption)+' · '+esc(n?nodeTitle(n):id)+'</button>';
    };
    const partReferences=parts.length?'<details data-embedded-references><summary>Cited item and definition or construction used · '+num(parts.length)+' uses</summary>'+
      parts.map(ref=>'<article><strong>'+esc(ref.target)+'</strong> <small>'+esc(ref.source.file)+':'+esc(ref.source.start_line)+'</small><p>'+esc(ref.reason)+'</p>'+
        refLink(ref.node,ref.role==='proof'?'Proof citation':'Statement citation',ref.role)+refLink(ref.label_owner,'Source label')+
        refLink(ref.resolved_node,'Actual use')+'</article>').join('')+'</details>':'';
    const premises=new Map((state.registry?.premises||[]).map(row=>[row.id,row]));
    const supported=[...premises.values()].filter(row=>row.supporting_sources?.length);
    const sourceRole={definition:'Defining formula',earlier_result:'Prior result',specialization:'Application',assumption:'Source hypotheses'};
    const passage=source=>`<small>${esc(source.file)}:${esc(source.start_line)}–${esc(source.end_line)}</small><pre>${esc(source.excerpt)}</pre>`;
    const supportingPremises=supported.length?`<details><summary>Premise source · ${num(supported.length)} records</summary>${
      supported.map(row=>`<article data-premise-support="${esc(row.id)}"><strong>${esc(row.claim)}</strong>
        ${passage(row.source)}${row.supporting_sources.map(entry=>`<p>${esc(sourceRole[entry.role]||entry.role)} · ${esc(entry.reason)}</p>${passage(entry.source)}`).join('')}</article>`).join('')
    }</details>`:'';
    const localReferences=local.length?`<details><summary>Proof citation within the same item · ${num(local.length)}</summary>${
      local.map(ref=>`<article><strong>${esc(ref.target)}</strong><p>${esc(premises.get(ref.local_premise)?.claim)}</p>
        <small>${esc(ref.source.file)}:${esc(ref.source.start_line)} · ${esc(ref.reason)}</small>
        <button data-node="${esc(ref.node)}" data-part="proof" data-step="${esc(ref.local_step)}">Locate citation step and Lean source</button></article>`).join('')
      }</details>`:'';
    const kernel=replay?`<article data-kernel-replay><strong>Lean Kernel replay · Passed</strong>
      <p>${num(replay.declarations.length)} local declarations · ${num(replay.kernel_declaration_count)} declarations replayed · ${num(replay.modules.length)} modules loaded</p>
      <small>Replay skipped ${num(replay.skipped.length)} items</small>
      ${replay.skipped.length?jsonDetails('Skipped declarations and reasons',replay.skipped):''}</article>`:'';
    $('reviews').innerHTML=renderScope()+accessNotice(state.citations)+mathReturns+nextSteps+renderDependencies()+renderMachineChecks()+kernel+(findings?'<h2>Independent findings</h2>'+findings:'')+(interfaces?'<h2>Changes to definitions and statements</h2>'+interfaces:'')+(repairs?'<h2>Source issues and repairs</h2>'+repairs:'')
      +history+(state.change_impact?jsonDetails('Separate statement and proof reviews',state.change_impact):'')
      +Object.entries(state.reviews||{}).map(([id,r])=>`<details><summary>${esc(id)} · ${esc(label(r.verdict || 'reviewed'))}</summary><p>${esc(r.reason)}</p>${(r.checks||[]).map(c=>`<article class="review-row"><strong>${esc(c.item)}</strong>${badge(c.decision,label(c.decision))}<span>${esc(c.aspect)}</span><p>${esc(c.reason)}</p>${currentReviewLocation(c)}</article>`).join('')}${r.proof_assessments?.length?jsonDetails('Written proof and Lean route reviewed independently',r.proof_assessments):''}${r.repair_decisions?.length?jsonDetails('Repairs and coverage',r.repair_decisions):''}${r.decisions?jsonDetails('Revision decisions',r.decisions):''}${r.pages?jsonDetails('Page checks',r.pages):''}</details>`).join('')
      +partReferences+localReferences+supportingPremises+jsonDetails('Source dependencies and Lean Observed proof dependencies',state.dependency_comparison||{})+jsonDetails('Step dependencies',state.step_dependency_comparison||{});
  }
  function renderCitation(use, occurrence, external) {
    const span=occurrence?.source;
    const node=state.nodes?.find(row=>row.id===occurrence?.node);
    const locator=use.source_locator||external?.locator;
    const sourceKind=sourceMaterials.get(use.id)?.material;
    const edition=use.edition_access?.selected;
    const sourceLabel=edition==='unavailable'?'Full text unavailable · ':edition==='preprint'?'Preprint · ':edition==='published'?'Published · ':'Source · ';
    const limitation=materialLimit(sourceKind)||'Source pending';
    const unconfirmed=use.source_status==='verified' && !sourceConfirmed(use);
    const sourceBadge=use.source_status==='incorrect'||['invalid','gap','different'].includes(sourceReviews.get(use.id))
      ? badge('failed',sourceLabel+'Incorrect citation')
      : unconfirmed ? badge('pending',sourceLabel+(sourceReviews.has(use.id)?'Unconfirmed':'Source retrieved · Review pending'))
      : sourceConfirmed(use) && !textConfirmed(use) ? badge('pending',sourceLabel+limitation)
      : badge(textConfirmed(use)?'passed':use.source_status,sourceLabel+label(use.source_status));
    const proofStatus=use.conditional_parameters?.length?'Conditional parameters':use.result_declaration?'Bound Lean declaration':use.decision==='background'?'Background':'Pending';
    return `<section data-citation-card="${esc(use.id)}"><strong>${esc(node?nodeTitle(node):use.id)}</strong>
      ${sourceBadge} ${badge(use.decision,'Applicability · '+label(use.decision))} ${badge(use.decision,'External proof · '+proofStatus)}
      ${span?`<button data-citation-use="${esc(use.id)}">Compare this use</button>`:''}
      <small data-citation-locator>${sourceLinksInText(locator)}${use.result_declaration?' · '+esc(use.result_declaration):''}</small><p>${sourceLinksInText(use.reason)}</p>${use.conditional_parameters?.length?`<p class="attention">Outstanding assumptions ${use.conditional_parameters.map(esc).join(', ')}</p>`:''}
      ${use.edition_access?'<small>'+esc(use.edition_access.note)+'</small>':''}
      ${jsonDetails('Premises, consequences and source',{occurrence,external,assessment:use})}</section>`;
  }
  function citationsByLocation(uses, occurrences) {
    const locations=new Map();
    for(const use of uses){
      const occurrence=occurrences.get(use.id), span=occurrence?.source;
      const key=span?JSON.stringify([span.file,span.start_line,span.end_line,span.offsets?.start,span.offsets?.end]):use.id;
      if(!locations.has(key))locations.set(key,{span,entries:[]});
      locations.get(key).entries.push({use,occurrence});
    }
    return [...locations.values()];
  }
  function renderCitationLocation({span,entries},external) {
    const locus=span?span.file+':'+span.start_line+(span.end_line!==span.start_line?'–'+span.end_line:''):'Location needed';
    return `<article data-citation-location>
      <small>Citation · ${esc(locus)}${entries.length>1?' · '+num(entries.length)+'  checks':''}</small>
      ${span?`<pre data-citation-excerpt>${esc(span.excerpt)}</pre>`:''}
      ${entries.map(({use,occurrence})=>renderCitation(use,occurrence,external)).join('')}</article>`;
  }
  function literatureEvidence(title, doc) {
    if(!doc)return '';
    const text=state.literature_sources?.[doc.file];
    const scopes=text?numberedProofScopes(doc.locator):[];
    const split=scopes.length>1&&literatureExcerptRange(text,doc.excerpt).status==='ambiguous'
      &&scopes.every(scope=>literatureHeadingRange(text,doc.excerpt,scope).start!==undefined);
    const buttons=text?(split?scopes:[doc.locator]).map(locator=>`<button
      data-literature-file="${esc(doc.file)}" data-literature-excerpt="${esc(doc.excerpt)}" data-literature-locator="${esc(locator)}">${split?'Locate '+esc(locator):'Open frozen source'}</button>`).join(' '):'';
    return `<section data-literature-evidence-locator="${esc(doc.locator)}"><small>${esc(title)} · ${esc(doc.locator)}</small><pre>${esc(doc.excerpt)}</pre>
      ${buttons}</section>`;
  }
  function literatureSources() {
    const documents=Object.entries(state.literature_sources||{});
    if(!documents.length)return '';
    return `<div class="source-docs"><h3>Archived reference material</h3>
      ${documents.map(([file,text])=>`<button data-literature-file="${esc(file)}">${esc(text.match(/^# ([^\n]+)/)?.[1]||file.split('/').pop())}</button>`).join('')}
      <article id="literature-source-document" hidden></article></div>`;
  }
  function literatureExcerptRange(text, excerpt) {
    const exact=text.indexOf(excerpt);
    if(exact>=0 && text.indexOf(excerpt,exact+1)<0)
      return {status:'exact',start:exact,end:exact+excerpt.length};
    const needle=excerpt.trim().replace(/\s+/gu,' ');
    if(!needle)return {status:'missing'};
    const words=[...text.matchAll(/\S+/gu)];
    const searchable=words.map(word=>word[0]).join(' ');
    const at=searchable.indexOf(needle);
    if(at<0)return {status:'missing'};
    if(searchable.indexOf(needle,at+1)>=0)return {status:'ambiguous'};
    let offset=0, start=null;
    const end=at+needle.length;
    for(const word of words){
      const next=offset+word[0].length;
      if(at>=offset&&at<next)start=word.index+at-offset;
      if(start!==null&&end>offset&&end<=next)return {status:'whitespace',start,end:word.index+end-offset};
      offset=next+1;
    }
    return {status:'missing'};
  }
  function numberedProofScopes(locator) {
    return [...new Set([...String(locator??'').matchAll(/\b(?:proof of|application in)\s+((?:Theorem|Lemma|Proposition|Corollary|Definition)\s+(?:[A-Z]\.)?\d+(?:\.\d+)*)\b/gi)]
      .map(match=>match[1].replace(/\s+/gu,' ')))];
  }
  function literatureHeadingRange(text, excerpt, locator) {
    const reference=locator?.match(/^\s*(Theorem|Lemma|Proposition|Corollary|Definition)\s+((?:[A-Z]\.)?\d+(?:\.\d+)*)\b/i);
    if(!reference)return {status:'ambiguous'};
    // A line-wrapped citation can start with "Theorem 4.6((v) ...)".
    // A numbered heading in the frozen text ends its number with a period.
    const headings=[...text.matchAll(/^[ \t]*(Theorem|Lemma|Proposition|Corollary|Definition)[ \t]+((?:[A-Z]\.)?\d+(?:\.\d+)*)\.(?=[ \t]|$)/gim)];
    const matches=headings.filter(heading=>heading[1].toLowerCase()===reference[1].toLowerCase()&&heading[2]===reference[2]);
    if(matches.length!==1)return {status:'ambiguous'};
    const start=matches[0].index;
    const end=headings[headings.indexOf(matches[0])+1]?.index??text.length;
    const within=literatureExcerptRange(text.slice(start,end),excerpt);
    return within.start===undefined?{status:'ambiguous'}:{status:'numbered_heading',start:start+within.start,end:start+within.end};
  }
  function locateLiteratureExcerpt(text, excerpt, locator) {
    const found=literatureExcerptRange(text,excerpt);
    if(found.status!=='ambiguous')return found;
    const scopes=numberedProofScopes(locator);
    return literatureHeadingRange(text,excerpt,scopes.length===1?scopes[0]:locator);
  }
  function openLiteratureSource(file, excerpt, locator) {
    const pane=$('literature-source-document'), text=state.literature_sources?.[file];
    if(!pane||!text)return;
    const range=excerpt?locateLiteratureExcerpt(text,excerpt,locator):{status:'document'};
    const located=range.start!==undefined;
    const content=located?sourceLinksInText(text.slice(0,range.start))
      +`<mark data-source-offset="${range.start}">${esc(text.slice(range.start,range.end))}</mark>`+sourceLinksInText(text.slice(range.end)):sourceLinksInText(text);
    const notice=range.status==='ambiguous'?'Multiple matching passages. See the source locator above.'
      :range.status==='missing'?'Excerpt not found in this version. Showing full text.':'';
    pane.hidden=false;
    pane.dataset.literatureLocation=range.status;
    pane.innerHTML=`<small>${esc(file)}</small>${notice?`<p class="note">${esc(notice)}</p>`:''}<pre>${content}</pre>`;
    (pane.querySelector('mark')||pane).scrollIntoView({block:'center'});
  }
  function renderContributionNodes(nodes) {
    const rows=nodes.map(node=>{
      const evidence=state.node_progress?.[node.id]||{}, assessed=proofAccount(node.id);
      const original=node.kind==='definition'?'N/A':label(assessed?.original || evidence.proof_semantics);
      const lean=node.kind==='definition'
        ?(evidence.statement_checked?'Definition checked':'Definition pending')
        :(evidence.proof_compiled?'Proof compiled':'Build pending');
      return `<li data-contribution-node="${esc(node.id)}">
        <button data-node="${esc(node.id)}">${esc(nodeTitle(node))}</button>
        <span data-contribution-original>${esc('Written proof · '+original)}</span> ·
        <span data-contribution-lean>${esc('Lean · '+lean)}</span>
        ${assessed?`<small>Lean Proof route · ${esc(label(assessed.route))} · Proof meaning · ${esc(label(evidence.proof_semantics))}</small>`:''}
      </li>`;
    });
    return rows.length?`<details class="contribution-nodes"><summary>Related statements and checks</summary><ul>${rows.join('')}</ul></details>`:'';
  }
  function renderPrior(record) {
    const relations={same_result:'Same result',special_case:'Special case',extension:'Extension',different_method:'Different proof',unclear:'Relation unclear'};
    const statements={matched:'Statement matched',partial:'Partial match',unresolved:'Pending'};
    const proofs={reviewed:'Reviewed',not_available:'No proof available',unresolved:'Proof check incomplete'};
    const question=!record.proof_source&&(state.literature?.problem_reviews||[]).some(({source})=>
      source.file===record.statement_source.file&&source.excerpt===record.statement_source.excerpt);
    return `<details data-prior-record="${esc(record.id)}"><summary>${esc(record.title)} · ${esc(record.publication_date)}</summary>
      <p>${esc(record.edition)} · ${esc(relations[record.relation]||record.relation)}</p>
      <div class="chips">
        <span data-prior-statement-status="${esc(record.statement_status)}">${badge(record.statement_status==='matched','Statement · '+statements[record.statement_status])}</span>
        <span data-prior-proof-status="${esc(record.proof_status)}">${badge(record.proof_status==='reviewed','Proof · '+proofs[record.proof_status])}</span>
      </div>
      ${question?'<small>This source poses a question without a solution.</small>':''}
      ${record.impact?renderHistoricalEffect(record.impact):''}
      ${sourceLink('Original publication',record.url)}${literatureEvidence('Statement',record.statement_source)}
      ${literatureEvidence('Proof',record.proof_source)}${literatureEvidence('Date',record.date_source)}</details>`;
  }
  function renderHistoricalEffect(impact) {
    const effect={unaffected:'Unaffected',material:'Material effect',unresolved:'Pending'};
    return '<article data-historical-effect><strong>Limits of prior work</strong><p>'+esc(impact.limitation)+'</p>'+
      '<p>Correctness · '+esc(effect[impact.correctness])+' Priority · '+esc(effect[impact.priority])+'</p>'+
      '<small>'+esc(impact.reason)+'</small></article>';
  }
  function unresolvedCitations(external) {
    const hold=state.citation_hold;
    if(!hold?.pending?.length)return '';
    const rows=hold.pending.map(row=>{
      const s=row.source;
      const locator=s?.file&&s.start_line?esc(s.file)+' L'+num(s.start_line):esc(row.item);
      const name=external.get(row.external)?.title||row.item;
      return '<details data-pending-source><summary>'+locator+' · '+esc(name)+'</summary>'
        + (row.previous_review?'<small>Returned for review. New evidence pending.</small>':'')
        +'<p>'+sourceLinksInText(row.reason)+'</p><button type="button" data-citation-use="'+esc(row.item)+'">Go to citation</button></details>';
    });
    return '<article id="source-hold" class="prior-hold" tabindex="-1"><strong>Edition pending · '+num(rows.length)+' uses</strong>'
      +'<small>Source unresolved. Recheck the matching edition. Save proposed revisions separately to preserve the original verdict.</small>'
      +rows.join('')+'</article>';
  }
  function unresolvedPrior() {
    const hold=state.literature_hold;
    if(!hold)return '';
    const aspects={prior_statement:'Statement',prior_proof:'Proof',prior_publication:'Publication'};
    const byPrior=new Map();
    for(const row of hold.pending){
      if(!byPrior.has(row.item))byPrior.set(row.item,[]);
      byPrior.get(row.item).push(row);
    }
    const names=new Map();
    for(const c of state.literature?.claims||[])for(const p of c.priors||[])names.set(c.id+'/'+p.id,p.title);
    const items=[...byPrior].map(([key,rows])=>`<h4>${esc(names.get(key)||key)}</h4>`
      +rows.map(r=>`<details><summary>${esc(aspects[r.aspect]||r.aspect)} · Pending</summary><p>${sourceLinksInText(r.reason)}</p></details>`).join('')).join('');
    const sites=new Map();
    for(const f of hold.findings||[]){
      const s=f.source;
      if(s)sites.set([s.file,s.start_line,s.end_line].join('/'),s);
    }
    return `<article id="prior-hold" class="prior-hold" tabindex="-1">
      <strong>Literature pending · ${num(hold.pending.length)} unresolved</strong>
      <small>Independent review recorded ${num(hold.rows)} judgments on ${num(hold.issues)} disputes. Literature and whole-paper review remain open.</small>
      ${items}${[...sites.values()].map(s=>`<details><summary>Location · ${esc(s.file)} L${num(s.start_line)}–${num(s.end_line)}</summary><pre>${esc(s.excerpt)}</pre></details>`).join('')}
      <details><summary>Review notes</summary><p>${sourceLinksInText(hold.reason)}</p></details></article>`;
  }
  function renderLiterature(confirmedIds) {
    const l=state.literature || {};
    const occurrences=new Map((state.registry?.citation_uses||[]).map(row=>[row.id,row]));
    const external=new Map((state.registry?.external_results||[]).map(row=>[row.id,row]));
    const contributions=new Map((state.registry?.contributions||[]).map(row=>[row.id,row]));
    const nodes=new Set([...occurrences.values()].map(row=>row.node));
    for(const claim of contributions.values())for(const node of claim.nodes)nodes.add(node);
    const selected=nodes.has(view.literatureNode)?view.literatureNode:'';
    const choices=(state.nodes||[]).filter(node=>nodes.has(node.id)).slice().sort((a,b)=>a.ordinal-b.ordinal);
    const filter=choices.length?`<label>Filter by result <select id="literature-conclusion"><option value="">All results</option>${choices.map(node=>`<option value="${esc(node.id)}"${node.id===selected?' selected':''}>${esc(nodeTitle(node))}</option>`).join('')}</select></label>`:'';
    const groups=new Map();
    const uses=(state.citations||[]).filter(use=>!selected||occurrences.get(use.id)?.node===selected);
    for(const use of uses){
      if(!groups.has(use.external))groups.set(use.external,[]);
     groups.get(use.external).push(use);
    }
    const citationGroups=[...groups].map(([id,items])=>{
      const result=external.get(id);
      const locations=citationsByLocation(items,occurrences);
      const anchored=locations.filter(row=>row.span).length;
      return `<section data-external-result="${esc(id)}"><h3>${esc(result?.title||id)}</h3><small>${esc(result?.version)}</small>
        <small data-citation-location-count="${anchored}">${anchored} citation sites · ${items.length}  checks</small>
        ${sourceLink('View source',result?.url)}${locations.map(row=>renderCitationLocation(row,result)).join('')}</section>`;
    }).join('');
    const claims=(l.claims||[]).filter(claim=>!selected||contributions.get(claim.id)?.nodes.includes(selected));
    const confirmedKinds = new Set(confirmedIds);
    const coverage=state.citation_materials;
    const rows=(coverage?.rows||[]).filter(row=>!selected||occurrences.get(row.id)?.node===selected);
    const abstracts=rows.filter(r=>r.material==='abstract').length;
    const packet=rows.length?'<details data-source-inventory'+(coverage.stage==='collected'?' open':'')+'><summary>'
      +'Documents '+new Set(rows.filter(r=>r.material!=='access_log').map(r=>r.sha256)).size+' · Citation sites '+rows.filter(r=>r.material!=='access_log').length
      +(rows.some(r=>r.material==='access_log')?' · Retrieval logs only '+rows.filter(r=>r.material==='access_log').length:'')
      +(abstracts?' · '+abstracts+' abstracts':'')+'</summary>'
      +'<p class="note">'+(coverage.stage==='collected'?'Materials collected. Each use still needs review. ':'')+'Saving a document does not verify its contents.</p>'
      +rows.map(r=>'<p><strong>'+esc(external.get(r.external)?.title||r.id)+'</strong> · '
        +esc(({pdf:'PDF',abstract:'Abstract evidence · Full text unchecked',record:'Structured record',document:'Sources',access_log:'Full text unavailable · Retrieval log only'})[r.material])
        +' · '+esc(r.locator)+'<small title="'+esc(r.sha256)+'"> '+esc(r.sha256.slice(0,10))+'</small></p>').join('')
      +'</details>':'';
    $('literature').innerHTML=accessNotice(uses)+unresolvedCitations(external)+unresolvedPrior()+filter+'<h2>Sources and applicability</h2>'+packet+citationGroups
      +(selected&&!uses.length&&!rows.length?'<p class="note">No citation checks for this result yet.</p>':'')
      +(!(state.registry?.citation_uses||[]).length?'<p class="note">No citation sites registered. Completeness requires independent review.</p>':'')
      +'<h2>Contributions and prior work</h2>'+claims.map(c=>{
        const claim=contributions.get(c.id);
        const linked=(claim?.nodes||[]).map(id=>state.nodes.find(row=>row.id===id)).filter(Boolean);
        const source=claim?.source;
        const correction=c.kind_correction, confirmed=confirmedKinds.has(c.id);
        return `<article data-contribution="${esc(c.id)}"><strong>${esc(claim?.claim||c.id)}</strong> ${badge(c.decision,label(c.decision))} ${badge(c.adequacy,label(c.adequacy))}
          <p>${esc(c.reason)}</p><small>${esc(c.limits)}</small>
          ${correction?`<details data-contribution-kind data-registered-kind="${esc(correction.registered_kind)}" data-reviewed-kind="${esc(correction.reviewed_kind)}" data-kind-confirmed="${confirmed}">
            <summary>Reclassification · ${esc(contributionKind[correction.registered_kind])} → ${esc(contributionKind[correction.reviewed_kind])} · ${confirmed?'Confirmed by independent review':'Independent review pending'}</summary>
            <p>${esc(correction.reason)}</p></details>`:''}
          ${source?`<details data-contribution-source><summary>Original passage</summary>
            <small>${esc(source.file)}:${esc(source.start_line)}–${esc(source.end_line)}</small><pre>${esc(source.excerpt)}</pre></details>`:''}
          ${renderContributionNodes(linked)}
          ${(c.priors||[]).map(renderPrior).join('')}</article>`;
      }).join('')
      +(l.problem_reviews||[]).map(r=>`<details><summary>${esc(r.id)} · Open problem coverage</summary><p>${esc(r.version)}</p>
        ${literatureEvidence('Problem statement',r.source)}${jsonDetails('Coverage and limits',r.parts)}</details>`).join('')
      +(state.historical_receipts?((state.historical_receipts.comparisons||[]).length
        ?jsonDetails('Isolated historical Lean Compare',state.historical_receipts.comparisons)
        :'<p class="note" data-historical-comparisons="0">Isolated historical Lean Compare · 0 items. Comparison uses documentary evidence.</p>'):'')
      +literatureSources()+jsonDetails('Search scope and dates',l.searches||[]);
  }
  $('reviews').addEventListener('toggle',showInterfaceEvidence,true);
  $('reviews').addEventListener('toggle',showDependencyEvidence,true);
  $('literature').addEventListener('change',event=>{
    if(event.target.id!=='literature-conclusion')return;
    view.literatureNode=event.target.value;
    render();save();
  });
  document.addEventListener('click',event=>{
    if(overviewClick(event))return;
    const source=event.target.closest('[data-source-view]');
    if(source){view.paperText=source.dataset.sourceView==='text';view.texMode=source.dataset.sourceView;showNode();save();return;}
    const doc=event.target.closest('[data-literature-file]');
    if(doc)openLiteratureSource(doc.dataset.literatureFile,doc.dataset.literatureExcerpt,doc.dataset.literatureLocator);
    const cite=event.target.closest('[data-citation-use]');
    if(cite){
      const use=state.registry?.citation_uses?.find(row=>row.id===cite.dataset.citationUse);
      if(use)selectNode(use.node,use.step?'proof':'statement',use.step||null,use.id);
    }
    const n=event.target.closest('[data-node]');if(n)selectNode(n.dataset.node,n.dataset.part||'statement',n.dataset.step||null);
    if(event.target.closest('[data-show-hold],[data-show-source-hold]')){
      tab('literature');
      const panel=$(event.target.closest('[data-show-source-hold]')?'source-hold':'prior-hold');
      if(panel){panel.focus({preventScroll:true});panel.scrollIntoView({block:'center'});}
      return;
    }
    const t=event.target.closest('[data-tab]');
    if(t){
      tab(t.dataset.tab);
      if(view.tab==='reader'&&!view.file){
        if(view.node && state.nodes.some(n=>n.id===view.node))showNode(false);
        else if(state.nodes.length)selectNode(state.nodes[0].id);
      }
    }
    const g=event.target.closest('[data-graph]');if(g){view.graph=g.dataset.graph;drawGraph();save();}
    const mode=event.target.closest('[data-files]');if(mode){view.files=mode.dataset.files;renderFiles();save();}
    const f=event.target.closest('[data-file]');if(f){const file=f.dataset.file;if(!state.lean_files?.[file])return;view.file=file;tab('reader');markSelection();lines('lean',state.lean_files[file],0,0,file);$('reader-heading').textContent=file+' · Select a linked declaration to locate its source';save();}
    const line=event.target.closest('[data-lean-file][data-line]');
    if(line)reverseLeanLocation(line.dataset.leanFile,Number(line.dataset.line));
  });
  for(const id of ['paper','lean'])$(id).addEventListener('scroll',()=>{view[id+'Top']=$(id).scrollTop;if(id==='lean')view.leanLeft=$(id).scrollLeft;clearTimeout(timer);timer=setTimeout(save,120);},{passive:true});
  document.querySelector('.mobile-panes').onclick=event=>{
    const next=event.target.closest('[data-pane-mode]')?.dataset.paneMode;
    if(!next)return;
    $('reading-panes').dataset.pane=next;
    document.querySelectorAll('[data-pane-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.paneMode===next)));
    const pane=$(next==='paper'?'paper':'lean'), line=pane.querySelector('.highlight,.pdf-box');
    if(line)pane.scrollTop+=line.getBoundingClientRect().top-pane.getBoundingClientRect().top-pane.clientHeight*.2;
  };
  function setSplit(value){view.split=Math.min(78,Math.max(22,value));$('reading-panes').style.setProperty('--split',view.split+'%');save();}
  $('splitter').addEventListener('pointerdown',event=>{event.preventDefault();$('splitter').setPointerCapture(event.pointerId);const move=e=>{const box=$('reading-panes').getBoundingClientRect();setSplit((e.clientX-box.left)/box.width*100);};const stop=()=>{$('splitter').removeEventListener('pointermove',move);$('splitter').removeEventListener('pointerup',stop);};$('splitter').addEventListener('pointermove',move);$('splitter').addEventListener('pointerup',stop);});
  $('splitter').addEventListener('keydown',e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();setSplit(view.split+(e.key==='ArrowLeft'?-2:2));}});
  addEventListener('resize',fit);$('monitor').addEventListener('toggle',fit);setSplit(view.split);
  window.mpvReader={readOnly:!!state.read_only,context:(overview=false)=>{const node=overview?null:state.nodes.find(n=>n.id===view.node);const mappings=(state.mappings||[]).filter(m=>!node||m.node===node.id);return {request_sha256:state.request_sha256,binding:state.reader_binding,node:node?.id||null,source_item:node||null,acceptance:state.acceptance,mappings,lean_fragments:Object.fromEntries(mappings.filter(m=>state.lean_files?.[m.file]).map(m=>[m.file,state.lean_files[m.file].split('\n').slice(Math.max(0,m.start_line-2),Math.min(m.end_line+2,m.start_line+160)).join('\n')]))};}};
  function renderMathReturns(cases) {
    if (!cases.length) return '';
    const nodes=new Map((state.nodes||[]).map(n=>[n.id,n]));
    const categories={statement:'Statement',proof:'Proof',backtranslation:'Back-translation',inventory:'Inventory',citation:'Citations',literature:'Prior work'};
    return '<section data-math-returns><h2>Revision history</h2>'+
      [...cases].reverse().map((r,i)=>{
        const byCategory=r.items_by_category||{};
        const rows=r.mathematical_items.map(id=>{
          const kinds=Object.keys(byCategory).filter(k=>byCategory[k].includes(id));
          const part=kinds.includes('proof')?'proof':'statement';
          const node=nodes.get(id);
          const target=node?'<button data-node="'+esc(id)+'" data-part="'+part+'">'+esc(nodeTitle(node))+' ↗</button>':'';
          return '<li>'+esc(kinds.map(k=>categories[k]||k).join(' / ')||'Verification')+' '+target+' <small>'+esc(id)+'</small></li>';
        }).join('');
        return '<details data-return-seq="'+esc(r.sequence)+'"><summary>Revision '+num(cases.length-i)
          +' · Items '+num(r.mathematical_items.length)+'</summary><ul>'+rows+'</ul>'
          +'<small>Affected '+num(r.affected_tasks)+' scheduled tasks, including queued work. Links refer to this edition.</small></details>';
      }).join('')+'</section>';
  }

  function reworkPanel(timing, seconds) {
    const cost=timing.work_cost, all=cost?.all, again=cost?.repeat_totals;
    const retries=timing.input_counters?.partition_retries||[];
    if(!again || (!again.attempt_count && !retries.length)) return '';
    const count=n=>Number.isFinite(n)?n.toLocaleString('en'):'—';
    const parts=Object.entries(cost.repeat_by_role||{}).filter(([,v])=>v.finished_agent_calls || Number.isFinite(v.output_tokens));
    parts.sort((a,b)=>(b[1].uncached_input_tokens||0)-(a[1].uncached_input_tokens||0));
    const display={graph_review:'Graph review',inventory:'Inventory and revisions',independent_inventory:'Independent inventory',
      literature:'Literature revisions','final_review/literature':'Literature review',statement_review:'Statement review',
      statements:'Statements',proofs:'Proofs',proof_review:'Proof review',backtranslation:'Back-translation'};
    const row=(name,v)=>'<tr><td>'+esc(display[name]||name)+'</td><td>'+count(v.finished_agent_calls)
      +'</td><td>'+seconds(v.agent_occupied_seconds)+'</td><td>'+count(v.uncached_input_tokens)
      +'</td><td>'+count(v.cached_input_tokens)+'</td><td>'+count(v.output_tokens)+'</td></tr>';
    const overview=again.attempt_count ? 'Completed calls '+count(again.finished_agent_calls)
      +' · Uncached input '+count(again.uncached_input_tokens)+' · Output '+count(again.output_tokens)
      : 'Final review rounds '+retries.length;
    return '<details data-rework-cost><summary>Revision cost · '+overview+'</summary>'
      +'<div style="overflow:auto"><table><thead><tr><th>Step</th><th>Calls</th><th>Active</th><th>Uncached input</th><th>Cached input</th><th>Output</th></tr></thead><tbody>'
      +parts.map(([k,v])=>row(k,v)).join('')+row('Revision total',again)+(all?row('All work',all):'')+'</tbody></table></div>'
      +'<small>Recorded revisions only. Overlapping intervals count once. A dash indicates missing data.</small>'
      +(retries.length?'<small>Review rounds charged to the original task: '+retries.length+'. Groups retained: '
      +retries.reduce((n,r)=>n+r.preserved,0)+'.</small>':'')+'</details>';
  }

  function renderTiming(timing) {
    if(!timing)return;
    let block=$('run-timing');
    if(!block){block=document.createElement('div');block.id='run-timing';$('monitor').append(block);}
    const seconds=value=>Number.isFinite(value)?Math.round(value)+' s':'Unobserved';
    const chain=timing.critical_dependency_chain, processes=timing.processes, delays=timing.provider_backoff;
    const lead=delays?.primary_startup, transport=delays?.connections, recovery=timing.recovery_intervals;
    update('run-timing',timing,()=>{
      block.innerHTML=`<small>Elapsed ${seconds(timing.wall_seconds)}${timing.heartbeat_stale?' (heartbeat pending)':''} · Suspended ${seconds(timing.suspension_observed_seconds)}
        · Queue time ${seconds(timing.ready_wait_seconds)} · Peak subprocesses ${processes.peak??'Unobserved'}${timing.configured_processes?' / '+timing.configured_processes:''}</small>`
        + (recovery?`<small data-recovery-timing> · Initial run ${seconds(recovery.before_seconds)} · Recovery gap ${seconds(recovery.between_seconds)} · Resumed ${seconds(recovery.continued_seconds)}</small>`:'')
        + (lead?`<small title="From author launch to first visible tool use or message. Includes startup and reasoning. Backoff may overlap."> · ${lead.observed?'First author action':lead.running?'Author started. Still awaiting first action':'No author action observed over'} ${seconds(lead.seconds)}</small>`:'')
        + (transport?.affected_processes?'<details class="mpv-capacity" data-network-delay><summary>Model connection · Timeout retries '
          +transport.timeout_retries+' · HTTPS fallbacks '+transport.https_fallbacks+'</summary><p>'
          +transport.affected_processes+' / '+transport.tracked+' model sessions with connection issues. First action observed in '
          +transport.actions_observed+'  sessions. Longest startup '+seconds(transport.longest_startup_seconds)
          +', Combined intervals '+seconds(transport.startup_union_seconds)
          +'. Includes initialization and reasoning. Connection retries are excluded from mathematical revisions.</p></details>':'')
        + (delays?.notices?`<details class="mpv-capacity"><summary>Model service busy · ${delays.notices}  backoffs · ${seconds(delays.scheduled_union_seconds)}${delays.workers_waiting?' · '+delays.workers_waiting+' sessions waiting':''}</summary>
        <p>All active model sessions waiting ${seconds(delays.all_active_native_waiting_seconds)}. Wait intervals may overlap with compilation. Do not subtract them from elapsed time.</p>
        ${Object.entries(delays.jobs).map(([job,t])=>`<p>${esc(job)} · ${seconds(t)}</p>`).join('')}</details>`:'')
        + reworkPanel(timing,seconds)
        + (timing.graph_rounds?.length ? '<details><summary>Graph review · Rounds '+timing.graph_rounds.length+'</summary>'
          + timing.graph_rounds.map((r,i)=>'<p>Round '+(i+1)+' · Coverage '+esc(r.required)+' · Reassessed '+esc(r.fresh)
            +' (Independence conflicts '+esc(r.independence)+')'
            +(r.arguments ? ' · Arguments and scope '+esc(r.arguments)
              +' · Grouped responses '+esc(r.joint_answers)+' · Items covered '+esc(r.joint_checks) : '')
            +(Number.isFinite(r.individual_answers) ? ' · Individual responses '+esc(r.individual_answers)
              +' · Total '+esc(r.explicit_answers)+' responses covering '+esc(r.answered_checks)+' items' : '')
            +(Number.isFinite(r.indexed_checks) ? ' · Index '+esc(r.indexed_checks)+' items'
              +' · Previous evidence read '+esc(r.prior_basis_reads)+' items' : '')
            +(Number.isFinite(r.stable_facts) ? ' · Changed arguments '+esc(r.edited_facts)
              +' · Linked '+esc(r.linked_facts)+' · No recorded impact path '+esc(r.stable_facts) : '')
            +(r.impact || r.owner_bound ? ' · Check impact '+esc(r.impact)+' · Review with parent '+esc(r.owner_bound)
              +' · Reused directly '+esc(r.direct_reuse) : ' · Reused '+esc(r.retained))
            +' · Feedback '+esc(r.findings)
            +' (Same content '+esc(r.repeated)+', Same location, unresolved '+esc(r.same_site_only)+')</p>').join('')
          + '<small>One location can involve different issues. Counts include returned reviews only.</small></details>' : '')
        + (timing.graph_adjudications?.length ? '<details><summary>Adjudication · '+timing.graph_adjudications.length+' assignments</summary>'
          + timing.graph_adjudications.map((r,i)=>'<p>Review '+(i+1)+' · Disputes '+esc(r.issues)+' records · Rechecked '+esc(r.fresh)
            +' · Also checked '+esc(r.impact_groups)+' argument groups ('+esc(r.impact)+' items)'
            +(r.local?' · Within theorem '+esc(r.local)+' items':'')
            +(r.linked?' · With statement and proof '+esc(r.linked)+' items':'')+'</p>').join('')
          + (timing.graph_assemblies||[]).map(r=>'<p>Assembly '+esc(r.checks)+' items · Rechecked '+esc(r.fresh)
            +' · Impact confirmed '+esc(r.confirmed)+(r.reordered?' (Reordered only '+esc(r.reordered)+')':'')
            +(r.reselected?' · Witnesses checked separately '+esc(r.reselected):'')
            +' · Reassessed separately '+esc(r.reassessed)+' · Reused directly '+esc(r.retained)
            +(r.linked?' · Reused after impact check '+esc(r.linked):'')
            +(r.local?' · Reused within theorem '+esc(r.local)+' items':'')
            +(r.linked!=null?' · Explicit reply '+esc(r.checks-r.retained-r.linked-(r.local||0))+' items':'')
            +(r.boundaries?' · Also checked '+esc(r.boundaries)+' impact scopes':'')
            +(r.page_reviews?' · Also confirmed '+esc(r.page_reviews)+' page disputes':'')+'</p>').join('')
          + '<small>Dispatch and assembly do not imply acceptance. Refer to the final assessment.</small></details>' : '')
        + (timing.proof_windows?.length ? '<p>Core proof capacity '+esc(timing.proof_windows.at(-1).protected)
          +' slots · Started '+esc(timing.author_flow?.native_launches?.core_proof??0)+' times</p>' : '')
        + (timing.handoffs?.length ? '<details><summary>Author handoff · Peak concurrent proofs '
          +esc(Math.max(...timing.handoffs.map(h=>h.core.peak)))+' workers</summary>'
          +timing.handoffs.map(h=>'<p>Parallel proofs '+seconds(h.core.parallel_seconds)
            +' · Overlap with lead author '+seconds(h.local_during_lead)
            +' · Time to merge '+seconds(h.lead_to_join_seconds)
            +' · Longest queue time '+seconds(h.longest_slot_wait)+'</p>').join('')
          +'<small>Only processes with recorded start and end times count. Candidate handoff is provisional.</small></details>' : '')
        + (chain?.bound_attempts?`<details><summary>Observed dependencies · ${seconds(chain.seconds)} · ${chain.bound_attempts}/${chain.observed_attempts}  attempts with dependencies</summary>
        ${chain.attempts.map(row=>`<p>${esc(row.job)} · Execution ${seconds(row.worker_seconds)} · Queue ${seconds(row.ready_wait_seconds)}</p>`).join('')}</details>`:'')
        + (timing.phases?.length?jsonDetails('Build, report and delivery times',timing.phases):'');
    });
  }
  render();renderTiming(state.timing);if(view.node&&state.lean_files)showNode(false);
  async function enrich(next,signal){
    if(!next.reader_binding)return next;
    if(readerBinding!==next.reader_binding){
      const response=await fetch('/api/reader?media=lazy&binding='+encodeURIComponent(next.reader_binding),{cache:'no-store',signal});
      if(!response.ok)throw Error('Evidence changed during refresh');
      const result=await response.json();
      if(result.binding!==next.reader_binding)throw Error('Evidence binding changed');
      loadedData=result.data;readerBinding=result.binding;
    }
    return {...next,...(readerBinding===next.reader_binding?loadedData||{}:{})};
  }
  if(document.body.dataset.live==='true'){
    let refreshing=false,tag=null;
    const notice=document.createElement('small');
    notice.setAttribute('role','status');notice.hidden=true;
    $('title').after(notice);
    const refresh=async()=>{
      if(refreshing)return;
      refreshing=true;
      const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),60000);
      try{
        const {signal}=controller;
        const headers=tag?{'If-None-Match':tag}:{};
        const response=await fetch('/api/status',{cache:'no-store',headers,signal});
        if(response.status===304){notice.hidden=true;return;}
        if(!response.ok)throw Error('Status unavailable');
        const next=await response.json();
        if(next.sequence<state.sequence)throw Error('Outdated status');
        const prior=state.nodes?.find(n=>n.id===view.node);
        state=await enrich(next,signal);
        if(prior&&!state.nodes?.some(n=>n.id===prior.id)){
          const candidates=state.nodes?.filter(n=>prior.tex_label?n.tex_label===prior.tex_label:
            n.source?.file===prior.source?.file&&n.source?.start_line===prior.source?.start_line);
          if(candidates?.length===1){
            view.node=candidates[0].id;view.step=null;view.citation=null;
          }
        }
        render();
        window.dispatchEvent(new CustomEvent("mpv-status",{detail:state}));
        // A failed evidence fetch must retry even if status has not changed.
        tag=response.headers.get('ETag');
        notice.hidden=true;
      }catch{
        notice.textContent='Sync interrupted. Showing the last update. Retrying…';notice.hidden=false;
      }finally{clearTimeout(timeout);refreshing=false;}
    };
    async function resources(){
      if(!$('monitor').open)return;
      fetch('/api/timing',{cache:'no-store'}).then(response=>response.ok?response.json():null).then(renderTiming).catch(()=>{});
      try { const response=await fetch('/api/resources',{cache:'no-store'});if(!response.ok)return;const r=await response.json(),m=r.machine||{},cores=m.environment?.logical_cpus||m.environment?.cpu_count||1;
        const gib=x=>Number.isFinite(x)?(x/1073741824).toFixed(2)+' GiB':'Unreported';
        const bar=(name,total,used,own,text)=>{const p=Number.isFinite(own)&&total>0?Math.max(0,Math.min(100,own/total*100)):0,o=Number.isFinite(used)&&total>0?Math.max(0,Math.min(100-p,(used-(own||0))/total*100)):0;return `<div class="resource"><small>${name} · ${text}</small><div class="resource-bar"><span style="width:${o}%"></span><i style="width:${p}%;${p>0&&p<.3?'min-width:2px;':''}"></i></div></div>`;};
        let block=$('resource-bars');if(!block){block=document.createElement('div');block.id='resource-bars';$('monitor').append(block);}
        block.innerHTML=bar('CPU',100,m.cpu_percent,r.project_cpu_percent===null?null:r.project_cpu_percent/cores,(m.cpu_percent??'Unreported')+'% / Project '+(r.project_cpu_percent===null?'Unreported':(r.project_cpu_percent/cores).toFixed(1)+'%'))+bar('Memory',m.memory?.total_bytes,m.memory?.used_bytes,r.project_memory_bytes,gib(m.memory?.used_bytes)+' / Project RSS '+gib(r.project_memory_bytes))+bar('Workspace storage',r.workspace?.total_bytes,r.workspace?.used_bytes,r.workspace?.project_bytes,gib(r.workspace?.used_bytes)+' / Project '+gib(r.workspace?.project_bytes))+'<small>Green indicates other usage · Yellow indicates project usage (RSS shared pages may be counted twice) · Unreported if no project process was observed</small>';
      }catch{}
    }
    $('monitor').addEventListener('toggle',resources);
    let events=null,lastFeed=0;
    if(location.protocol!=='file:'&&window.EventSource){
      events=new EventSource('/api/events');
      events.onmessage=()=>{lastFeed=Date.now();if(!document.hidden)refresh();};
      events.onerror=()=>{lastFeed=0;};
    }
    refresh();
    setInterval(()=>{if(!document.hidden&&(!events||!lastFeed||!notice.hidden||Date.now()-lastFeed>15000))refresh();},3000);
    setInterval(()=>{if(!document.hidden)resources();},3500);
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
    window.addEventListener('pagehide',()=>events?.close());
  }
})();
