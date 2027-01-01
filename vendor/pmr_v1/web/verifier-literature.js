import * as h from './common.js';
import {nodeName} from './research-view.js';
import {applicability, attribution, certificateHTML, citationEvidenceHTML, citedSourceHTML, sourceReview, spanHTML, spanLocation} from './verifier-evidence.js';

const panels={
  novelty:{title:'结论新颖性',unit:'项',states:{issue:'表述有问题',pending:'待核对',
    bounded:'范围内未找到同等结果',related:'已明确先行关系',no_claim:'无新颖性主张'}},
  citations:{title:'引用核查',unit:'处',states:{confirmed:'核对通过',issue:'有问题',pending:'待核对'}}
};
const contributions={precedent:'已确认先例',reduction:'已核实归约',extension:'相对于先行结果的扩展',
  distinct_proof:'实质证明差异已复核',not_found:'已查范围内未找到同等结果',no_claim:'无新颖性主张',unresolved:'待核对'};
const relations={same_statement:'同一结论',special_case:'特例',reduction:'归约',strict_extension:'严格扩展',
  different_proof:'不同证明',different_model:'不同模型',partial_solution:'部分解答',
  does_not_cover:'未覆盖本文范围',unresolved:'关系待核对'};
const comparisonVerdicts={supported:'比较依据已复核',different:'比较依据不成立',unresolved:'比较待复核'};
const priorProof={proved:'先行证明已登记',stated_only:'已定位先行陈述',unresolved:'先行证明待核对'};
const rank={issue:0,pending:1};

function badge(text,state){
  return '<span class="literature-badge" data-state="'+h.esc(state)+'">'+h.esc(text)+'</span>';
}

function paperButton(id,label){
  return '<button type="button" class="button secondary small" data-select-dependency="'+h.esc(id)+'">'+h.esc(label)+'</button>';
}

function comparisonHTML(result,comparison,verdict){
  const state=verdict?.decision==='supported'?'related':verdict?.decision==='different'?'issue':'pending';
  const history=comparison.history;
  const historical=history?'<p class="note">隔离构建与重放通过 · '+h.esc(history.toolchain)+'</p>'+
    '<p class="note">先行结果 '+h.esc(history.prior)+' · 历史模块 '+h.esc(history.prior_modules.join('、'))+
    (history.background_modules.length?' · 背景模块 '+h.esc(history.background_modules.join('、')):'')+'</p>'+
    Object.entries(history.results).map(([role,row])=>'<details class="details"><summary>'+
      h.esc((role==='bridge'?'归约桥接':'范围差异见证')+' · '+row.proof)+'</summary><pre>'+h.esc(row.type)+'</pre>'+
      (row.historical_path.length?'<p class="note">'+h.esc(row.historical_path.join(' → '))+'</p>':'')+
      (row.used_baseline_proofs?.length?'<p class="note">实用的历史声明 · '+h.esc(row.used_baseline_proofs.join('、'))+'</p>':'')+
      (row.comparison_helpers?.length?'<p class="note">本比较中的辅助证明 · '+h.esc(row.comparison_helpers.join('、'))+'</p>':'')+
      (verdict?.roles?.[role]?'<p>'+h.esc(verdict.roles[role])+'</p>':'')+'</details>').join('')+
    (verdict?.prior_fidelity?'<p>'+h.esc(verdict.prior_fidelity)+'</p><p>'+h.esc(verdict.background)+'</p>':'')+
    (history.path?h.fileButton(history.path,'历史比较回执'):''):
    comparison.history_required?'<p class="note">待补隔离历史比较回执</p>':'';
  return '<article class="literature-comparison"><div class="literature-comparison-head"><strong>'+
    h.esc([result.bib_key,result.locator].filter(Boolean).join(' · '))+'</strong>'+
    '<div class="literature-verdicts">'+badge(relations[comparison.relation]||relations.unresolved,'neutral')+
    badge(comparisonVerdicts[verdict?.decision]||comparisonVerdicts.unresolved,state)+'</div></div>'+
    '<p>'+h.esc(comparison.reason)+'</p><details><summary>原文与比较依据</summary>'+
    (verdict?.reason?'<p>'+h.esc(verdict.reason)+'</p>':'')+
    citedSourceHTML(result)+
    (comparison.publication?spanHTML(comparison.publication.source,'公开时间 '+comparison.publication.date):'')+
    (comparison.prior_proof?'<p class="note">'+h.esc(priorProof[comparison.prior_proof])+'</p>':'')+
    (comparison.proof_source?spanHTML(comparison.proof_source,'先行证明'):'')+
    historical+(comparison.lean||[]).map(certificateHTML).join('')+'</details></article>';
}

function problemHTML(problem,review,links) {
  const coverage={solved:'已解决',partial:'部分解决',open:'仍开放',unresolved:'待核对'};
  const claimed={full:'声称完整解决',partial:'声称部分解决',none:'未声称解决'};
  return '<details class="literature-detail"><summary>公开问题与各子问题</summary>'+
    '<p class="note">'+h.esc(problem.locator+' · '+problem.version)+'</p>'+
    Object.entries(problem.parts).map(([id,part])=>{
      const verdict=review?.problem_parts?.[id];
      return '<details class="details"><summary>'+h.esc(id+' · '+claimed[part.claimed]+' · '+
        (coverage[verdict?.decision]||coverage.unresolved))+'</summary>'+
        spanHTML(part.source,'公开问题原文')+links(part.nodes)+
        (verdict?.reason?'<p>'+h.esc(verdict.reason)+'</p>':'')+'</details>';
    }).join('')+'</details>';
}

function contributionBody(row,review,results,linkTargets){
  const search=row.search||{},comparisons=Object.entries(row.comparisons||{});
  const wording=review?.claim_supported;
  const links=linkTargets(row.nodes);
  return (review?.reason?'<p class="literature-reason">'+h.esc(review.reason)+'</p>':'')+
    (typeof wording==='boolean'?'<p class="note">'+
      (wording?'原稿贡献表述获支持':'原稿贡献表述未获支持')+'</p>':'')+
    (links?'<div class="flex literature-actions">'+links+'</div>':'')+
    (row.claim?'<details class="literature-detail"><summary>原稿贡献表述</summary>'+spanHTML(row.claim)+'</details>':'')+
    (row.problem?problemHTML(row.problem,review,linkTargets):'')+
    (comparisons.length?'<h4>先行结果对照</h4><div class="literature-comparisons">'+comparisons.map(([id,comparison])=>
      comparisonHTML(results[id]||{locator:id},comparison,review?.comparisons?.[id])).join('')+'</div>':'')+
    (search.as_of?'<details class="literature-detail"><summary>检索范围与限制 · '+h.esc(search.as_of)+'</summary>'+
      '<p>'+h.esc(search.limits)+'</p>'+
      (row.manuscript_publication?spanHTML(row.manuscript_publication.source,'稿件公开时间 '+row.manuscript_publication.date):'')+
      (search.queries?.length?'<ul>'+search.queries.map(q=>'<li>'+h.esc(q.source+' · '+q.query)+'</li>').join('')+'</ul>':'')+
      (search.followups?.length?'<p><strong>待查</strong> '+h.esc(search.followups.join('；'))+'</p>':'')+'</details>':'');
}

function evidenceRows(data,nodes){
  const evidence=data.role_data.source_evidence||{}, review=sourceReview(data), results=evidence.results||{};
  const originals=new Map((data.role_data.report?.nodes||[]).map(node=>[node.id,node]));
  const presented=new Map(nodes.map(node=>[node.id,node]));
  const label=id=>nodeName(presented.get(id)||{id});
  const title=id=>originals.get(id)?.title||label(id);
  const links=ids=>ids.filter(id=>presented.get(id)?.display?.paper_item)
    .map(id=>paperButton(id,'论文对照 · '+label(id))).join('');
  const registered=new Set();
  const novelty=Object.entries(evidence.contributions||{}).map(([id,row])=>{
    row.nodes.forEach(node=>registered.add(node));
    const verdict=review.contributions?.[id],decision=verdict?.decision;
    const relation=decision==='not_found'?'bounded':decision==='no_claim'?'no_claim':
      ['precedent','reduction','extension','distinct_proof'].includes(decision)?'related':'pending';
    const state=verdict?.claim_supported===false?'issue':relation;
    const heading=row.nodes.map(title).join('、');
    const meta=[...new Set(row.nodes.map(label).filter(value=>value!==heading))].join(' · ');
    const labels=Object.keys(row.comparisons||{}).map(key=>results[key]?.bib_key);
    return {id,heading,meta,state,order:originals.get(row.nodes[0])?.source_line,
      search:labels.join(' '),
      badges:badge(contributions[decision]||contributions.unresolved,relation)+
        (state==='issue'?badge('贡献表述未获支持','issue'):''),
      body:()=>contributionBody(row,verdict,results,links)};
  });
  const missing=new Set([...Object.keys(evidence.main_results||{}),...(evidence.unregistered_main_nodes||[])]);
  for(const id of missing){
    if(registered.has(id))continue;
    const main=evidence.main_results?.[id];
    novelty.push({id:'main:'+id,heading:title(id),meta:label(id)!==title(id)?label(id):'',state:'pending',
      order:originals.get(id)?.source_line,badges:badge('贡献证据待登记','pending'),
      body:()=>(main?.reason?'<p>'+h.esc(main.reason)+'</p>':'')+links([id])+
        (main?.source?spanHTML(main.source,'主要结果登记依据'):'')});
  }
  const citations=Object.entries(evidence.uses||{}).map(([id,use])=>{
    const record=results[use.result]||{locator:use.result},verdict=review.uses?.[id];
    const att=verdict?.attribution==='correct'&&!record.source?'unresolved':verdict?.attribution;
    const proof=use.role==='proof',decision=verdict?.decision;
    const state=att==='incorrect'||(proof&&decision==='not_applicable')?'issue':
      att==='correct'&&(!proof||decision==='applicable')?'confirmed':'pending';
    return {id,state,proof,heading:[record.bib_key,record.locator].filter(Boolean).join(' · '),
      meta:[label(use.node),spanLocation(use.source)].filter(Boolean).join(' · '),
      order:use.source?.line??use.source?.page,search:[title(use.node),record.version,use.source?.text].filter(Boolean).join(' '),
      badges:badge(attribution[att]||attribution.unresolved,
        att==='correct'?'confirmed':att==='incorrect'?'issue':'pending')+
        (proof?badge(applicability[decision]||applicability.unresolved,
          decision==='applicable'?'confirmed':decision==='not_applicable'?'issue':'pending'):badge('背景引用','neutral')),
      body:()=>'<div class="flex literature-actions">'+links([use.node])+'</div>'+citationEvidenceHTML(data,id,use,record)};
  });
  const ordered=rows=>rows.sort((a,b)=>(rank[a.state]??2)-(rank[b.state]??2)||
    (a.order??Infinity)-(b.order??Infinity)||a.heading.localeCompare(b.heading));
  return {novelty:ordered(novelty),citations:ordered(citations)};
}

function counts(rows,states){
  return Object.keys(states).map(state=>[state,rows.filter(row=>row.state===state).length]);
}

export function renderLiterature(host,{data,nodes,reader,open,setNode,setLiterature}){
  const rows=evidenceRows(data,nodes),version=data.role_data.current_artifact;
  if(!reader.literatureState||reader.literatureState.version!==version)reader.literatureState={version,panels:{}};
  const state=reader.literatureState;
  const summaries=Object.entries(panels).map(([mode,panel])=>{
    const total=rows[mode].length;
    const active=counts(rows[mode],panel.states).filter(([,count])=>count);
    return '<button type="button" class="literature-overview-card" data-literature-mode="'+mode+'">'+
      '<span class="literature-overview-title"><strong>'+panel.title+'</strong>'+
      '<span><b>'+total+'</b> '+panel.unit+'</span></span>'+
      '<span class="literature-meter" aria-hidden="true">'+active.map(([status,count])=>
        '<i data-state="'+status+'" style="flex:'+count+'"></i>').join('')+'</span>'+
      '<span class="literature-legend">'+(active.length?active.map(([status,count])=>
        '<span><i data-state="'+status+'" aria-hidden="true"></i>'+panel.states[status]+' <b>'+count+'</b></span>').join(''):
        '<span>暂无记录</span>')+'</span></button>';
  }).join('');
  host.innerHTML='<div class="literature-report"><div class="literature-overview" role="group" aria-label="文献核查类型">'+
    summaries+'</div><section class="literature-results" aria-label="文献核查结果"></section></div>';
  const pane=host.querySelector('.literature-results');

  function show(mode){
    const model=panels[mode],items=rows[mode],store=state.panels[mode]??={filter:'all',query:'',open:new Set()};
    for(const button of host.querySelectorAll('[data-literature-mode]')){
      button.setAttribute('aria-pressed',String(button.dataset.literatureMode===mode));
    }
    if(!items.length){
      const legacy=mode==='novelty'&&data.role_data.report?.novelty?.summary;
      pane.innerHTML=legacy?'<div class="literature-legacy"><h3>文献说明</h3><p>'+h.esc(legacy)+'</p></div>':
        h.empty(mode==='novelty'?'当前版本尚未登记贡献核查。':'当前版本尚未登记引用使用处。');
      return;
    }
    const filters=counts(items,model.states).filter(([,count])=>count);
    if(!filters.some(([id])=>id===store.filter))store.filter='all';
    const filterOptions=[['all',items.length],...filters].map(([id,count])=>
      '<button type="button" data-literature-filter="'+id+'">'+(model.states[id]||'全部')+' <b>'+count+'</b></button>').join('');
    const scope=mode==='citations'?'<p class="literature-scope">背景引用 '+items.filter(row=>!row.proof).length+
      ' 处 <span>证明引用 '+items.filter(row=>row.proof).length+' 处</span></p>':'';
    pane.innerHTML=scope+'<div class="literature-toolbar"><div role="group" aria-label="筛选核查结果" class="literature-filters">'+
      filterOptions+'</div><input id="literature-search" type="search" aria-label="搜索'+model.title+'" placeholder="'+
      (mode==='novelty'?'搜索条目或先行文献':'搜索文献、条目或行号')+'"></div>'+
      '<div class="literature-list">'+items.map(item=>'<details class="literature-item" data-state="'+item.state+'">'+
      '<summary><span class="literature-item-title"><strong>'+h.esc(item.heading)+'</strong>'+
      (item.meta?'<small>'+h.esc(item.meta)+'</small>':'')+'</span>'+
      '<span class="literature-verdicts">'+item.badges+'</span></summary><div class="literature-item-body"></div></details>').join('')+
      '</div><p class="empty" data-literature-empty hidden>没有符合条件的条目。</p>';
    const details=[...pane.querySelectorAll('.literature-item')],query=pane.querySelector('input');
    query.value=store.query;
    for(const [index,element] of details.entries()){
      const item=items[index],body=element.querySelector('.literature-item-body');
      const load=()=>{if(!body.childNodes.length)body.innerHTML=item.body();};
      if(store.open.has(item.id)){load();element.open=true;}
      element.addEventListener('toggle',()=>{
        if(!element.isConnected)return;
        if(element.open){load();store.open.add(item.id);}
        else store.open.delete(item.id);
      });
    }
    function filter(){
      const term=store.query.trim().toLowerCase();
      let visible=0;
      for(const [index,item] of items.entries()){
        const text=[item.heading,item.meta,item.search,model.states[item.state]].join(' ').toLowerCase();
        const selected=(store.filter==='all'||item.state===store.filter)&&text.includes(term);
        details[index].hidden=!selected;
        if(selected)visible++;
      }
      pane.querySelector('[data-literature-empty]').hidden=Boolean(visible);
      for(const button of pane.querySelectorAll('[data-literature-filter]')){
        button.setAttribute('aria-pressed',String(button.dataset.literatureFilter===store.filter));
      }
    }
    query.addEventListener('input',()=>{store.query=query.value;filter();});
    pane.querySelector('.literature-filters').addEventListener('click',event=>{
      const button=event.target.closest('[data-literature-filter]');
      if(button){store.filter=button.dataset.literatureFilter;filter();}
    });
    filter();
  }

  host.addEventListener('click',event=>{
    const mode=event.target.closest('[data-literature-mode]')?.dataset.literatureMode;
    if(mode&&mode!==reader.literatureMode){
      setLiterature(mode);
      show(mode);
    }
    const dependency=event.target.closest('[data-select-dependency]')?.dataset.selectDependency;
    if(dependency){
      setNode(dependency,true);
      open('mapping','compare');
    }
  });
  show(reader.literatureMode);
}
