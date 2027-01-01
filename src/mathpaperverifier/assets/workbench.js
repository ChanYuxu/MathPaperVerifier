(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const esc=s=>String(s??'').replace(/[&<>"']/g,k=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[k]));
  const mode={pipelined:'Parallel',sequential:'Sequential',external:'External project',legacy:'Local or revision'};
  const status={ready:'Ready',paused:'Paused',running:'Running',complete:'Finished',blocked:'Blocked',unavailable:'Unavailable',
    reworking:'Revising',failed:'Failed',interrupted:'Interrupted',pause_requested:'Pausing',skipped:'Skipped',done:'Complete',
    needs_revision:'Needs revision',pending:'Waiting',partial:'Incomplete',build_passed:'Built',candidate_complete:'Ready'};
  const verdict={interim:'Interim',completed_with_findings:'Closed with findings',accepted:'Passed',verified:'Passed',not_accepted:'Failed',incomplete:'Incomplete',
    rejected:'Failed',conditional:'Conditional',unresolved:'Unverified',disputed:'Disputed',refuted:'Error'};
  const phases={formalization:'Formalization',verification:'Verification',delivery:'Delivery'};
  const steps=['Intake','Inventory','Statements','Proofs and citations','Checks and reviews','Assessment','Delivery and replay'];
  const time=n=>Number.isFinite(n)?[Math.floor(n/3600),Math.floor(n/60)%60,Math.floor(n)%60].map(x=>String(x).padStart(2,'0')).join(':'):'—';
  const tokens=u=>Number.isFinite(u?.input_tokens)&&Number.isFinite(u?.output_tokens)&&u?.observed_turns
    ? mpvUI.compact.format(u.input_tokens+u.output_tokens)+' tokens'+(u.unreported_sessions?' (partial)':''):'Usage pending';
  let rows=[],secret,loading=false,selected=new URLSearchParams(location.search).get('task'),planned=null,review=null;
  const live=r=>['running','reworking','pause_requested'].includes(r.state);
  const group=r=>live(r)?'live':r.state==='complete'?'complete':'waiting';
  // A small mathematical contour drawing, generated once and never used as task data.
  const wave=$('wave');
  const curves=Array.from({length:32},(_,i)=>{
    const t=i/31;
    return `<path d="M0 ${62+70*t} C165 ${-84+212*t} 196 ${222-t*184} 331 ${118-t*53}
      S494 ${-50+222*t} 605 ${61+41*t} S724 ${190-t*220} 790 ${49+t*16}"/>`;
  });
  wave.innerHTML='<defs><linearGradient id="flow"><stop stop-color="#4079ff" stop-opacity="0"/><stop offset=".32" stop-color="#598bff"/><stop offset=".6" stop-color="#3786f3"/><stop offset=".85" stop-color="#1acfb2"/><stop offset="1" stop-color="#07aada" stop-opacity="0"/></linearGradient></defs>'+
    '<g fill="none" stroke="url(#flow)" stroke-width="1">'+curves.join('')+'</g>';
  function report(text,ok=false){
    const dialog=document.querySelector('dialog[open]');
    let target=$('alert');
    if(dialog&&!ok){
      target=dialog.querySelector('.message')||document.createElement('p');target.className='message';dialog.prepend(target);dialog.scrollTop=0;
    }
    target.textContent=text;target.hidden=!text;target.classList.toggle('ok',ok);
  }
  async function api(path,body){
    const response=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Task-Key':secret},body:JSON.stringify(body)}:{cache:'no-store'});
    const result=await response.json();if(!response.ok)throw Error(result.error||response.statusText);
    return result;
  }
  async function run(btn,action){
    if(btn.disabled)return;
    btn.disabled=true;
    try{report('');await action();}
    catch(e){report(e.message||String(e));}
    finally{btn.disabled=false;}
  }
  const button=(id,action,text,primary=false)=>`<button type="button" class="${primary?'primary':''}" data-id="${esc(id)}" data-action="${action}">${text}</button>`;
  function card(r){
    const functions=[button(r.id,'open','Open '+mpvUI.icon('arrow'),true)];
    const held=r.held_comparisons;
    const locked=held?.only_blocker||r.other_controller;
    if(live(r)){if(r.state!=='pause_requested')functions.push(button(r.id,'pause','Save and pause'));}
    else if(!locked&&r.state==='ready'&&!r.seconds)functions.push(button(r.id,'plan','Review plan'));
    else if(!locked&&!['complete','unavailable'].includes(r.state))functions.push(button(r.id,'resume','Resume'));
    if(!locked&&r.state==='paused'&&r.verdict!=='interim')functions.push(button(r.id,'publish','Publish'));
    if(r.nodes)functions.push(button(r.id,'review','Recheck'));
    if(held?.node&&r.nodes&&!live(r))functions.push(button(r.id,'supplement','Add sources'));
    functions.push(button(r.id,r.delivery?'export':'snapshot',r.delivery?'Export':'Save snapshot'));
    if(r.read_only)functions.splice(1);
    const label=r.state==='complete'&&['accepted','verified'].includes(r.verdict)?'good':live(r)?'active':['failed','blocked','interrupted'].includes(r.state)?'warn':'';
    let note='';
    if(held){
      const topics={prior_statement:'Original statement',prior_proof:'Proof',prior_publication:'Publication'};
      const parts=held.aspects.map(a=>topics[a]).filter(Boolean).join(', ');
      const target=held.citation?' · '+esc(held.citation):'';
      note+='<p class="waiting-note">Literature checks pending: '+held.open+target+(parts?' · '+parts:'')+
          (live(r)?' · Other checks continue':held.only_blocker?' · New evidence needed to close':'')+'</p>';
    }
    if(!live(r)&&r.other_controller&&!r.read_only&&r.state!=='complete'){
      note+='<small class="version-note">View or save existing evidence. Resuming requires the original program version.</small>';
    }
    const conclusion=verdict[r.verdict]||r.verdict;
    return `<article data-task="${esc(r.id)}" class="surface ${selected===r.id?'selected':''}">
      <div class="topline">
        <span class="paper-icon">${mpvUI.icon('file')}</span>
        <div class="paper-info">
          <button class="link" data-id="${esc(r.id)}" data-action="open">${esc(mpvUI.paperTitle(r.title))}</button>
          <small class="meta" title="${esc(r.title)}"><span>${esc(r.edition)}</span><span>${esc(r.read_only?'Archive · Read only':mode[r.mode]||r.mode)}</span><span>${r.nodes??0} items</span></small>
        </div>
        <span class="pill ${label}">${esc(status[r.state]||r.state)}</span>
      </div>
      <div class="phases">${Object.entries(phases).map(([k,title],i)=>{
        const p=r.phases?.[k]||{},running=live(r)&&p.running?.length;
        const text=p.state==='running'&&!live(r)?status[r.state]:status[p.state]||'Waiting';
        const ratio=p.jobs&&p.state!=='done'&&p.state!=='skipped'?' · '+p.done+'/'+p.jobs:'';
        return `<div class="phase ${esc(p.state)}">
          <div><span class="with-ico">${mpvUI.icon(['layers','shield','box'][i])}<b>${title}</b></span><small>${esc(running?'Running':text)}${ratio}</small></div>
          <progress aria-label="${title}" value="${p.done||0}" max="${p.jobs||1}"></progress>
          <small class="duration">${p.seconds||running?time(p.seconds):''}</small></div>`;
      }).join('')}</div>
      ${note}<div class="bottom">
        <div class="facts"><b>${esc(conclusion)}</b>
          <span class="with-ico" title="Active time">${mpvUI.icon('clock')}${time(r.seconds)}</span>
          <span class="with-ico" title="${esc([r.model,r.effort].filter(Boolean).join(' · '))}">${mpvUI.icon('pulse')}${tokens(r.usage)}</span></div>
        <div class="actions">${functions.reverse().join('')}</div>
      </div></article>`;
  }
  let filter='all';
  $('groups').onclick=e=>{
    const b=e.target.closest('[data-group]');if(!b)return;
    filter=b.dataset.group;render();
  };
  function render(){
    const list=$('tasks'),q=$('search').value.trim().toLowerCase();
    const results=rows.filter(r=>[r.title,r.edition,r.model].join(' ').toLowerCase().includes(q));
    const visible=results.filter(r=>filter==='all'||group(r)===filter);
    for(const btn of $('groups').querySelectorAll('button')){
      const k=btn.dataset.group;
      btn.setAttribute('aria-pressed',String(k===filter));
      btn.querySelector('span').textContent=k==='all'?results.length:results.filter(r=>group(r)===k).length;
    }
    $('counts').innerHTML=rows.length?`<strong>${rows.length}</strong> ${rows.length===1?'version':'versions'} <i></i> <strong>${rows.filter(live).length}</strong> running <i></i> <strong>${rows.filter(r=>r.delivery).length}</strong> delivered`:'Manage papers';
    const wanted=new Set(visible.map(r=>r.id));
    [...list.children].forEach(el=>{if(!wanted.has(el.dataset.task))el.remove();});
    if(!visible.length){
      list.innerHTML=rows.length?'<div class="empty">No matching tasks</div>':
        '<div class="empty"><h2>Start with a paper</h2><p>Upload a paper or verify an existing Lean project.</p><button class="primary" data-action="new">Choose paper</button></div>';
    }
    visible.forEach((r,i)=>{
      const prev=list.querySelector('[data-task="'+r.id+'"]'),html=card(r);
      if(prev?._html===html&&prev===list.children[i])return;
      const t=document.createElement('template');t.innerHTML=html;
      const next=t.content.firstElementChild;next._html=html;
      if(prev){
        const focus=prev.contains(document.activeElement)?document.activeElement:null;
        if(focus?.disabled)return;
        prev.replaceWith(next);
        if(focus)next.querySelector(focus.classList.contains('link')?'.link':'[data-action="'+focus.dataset.action+'"]')?.focus({preventScroll:true});
      }
      if(list.children[i]!==next)list.insertBefore(next,list.children[i]||null);
    });
  }
  async function refresh(){
    if(loading)return;
    loading=true;
    try{
      const s=await api('tasks');rows=s.tasks;secret=s.token;
      $('signal').textContent='Connected';$('signal').className='local';render();
    }catch(e){$('signal').textContent='Disconnected · Retrying';$('signal').className='local error';}
    finally{loading=false;}
  }
  function showPlan(v){
    planned=v;selected=v.id;filter='all';$('search').value='';
    document.querySelectorAll('dialog[open]').forEach(d=>d.close());
    $('plan').innerHTML=`<h3>${esc(v.title)}</h3><p>${esc(v.source)} · ${esc(v.model)} ${esc(v.effort)}</p>
      <p>${esc(mode[v.execution])} · ${v.nodes} statements · ${v.plan.initial_tasks} initial tasks</p>
      <ol>${steps.map((s,i)=>`<li>${s}<span>${v.plan.steps[i+1]?.length||0} items</span></li>`).join('')}</ol>
      <p>Stop after ${phases[v.until]}</p><p class="muted">Review the graph before starting. This uses your local Codex CLI account.</p>`;
    $('confirm').showModal();refresh();
  }
  async function packet(file){
    if(!file)return undefined;
    if(!file.size||file.size>33554432)throw Error('Choose a nonempty file of at most 32 MiB.');
    const data=await new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>res(String(r.result).split(',')[1]);r.onerror=rej;r.readAsDataURL(file);});
    return {name:file.name,data};
  }
  function create(){$('prepare').reset();sync();$('create').showModal();}
  // Keep the native picker, drag-and-drop and keyboard behavior. Browser chrome
  // otherwise paints a translated caption even when the document language is English.
  for(const input of document.querySelectorAll('input[type=file]')){
    const box=document.createElement('span'),name=document.createElement('span');
    box.className='file-input';
    box.innerHTML='<b aria-hidden="true">Choose file</b>';
    name.setAttribute('aria-live','polite');
    input.before(box);box.append(name,input);
    const display=()=>{name.textContent=input.title=input.files[0]?.name||'No file selected';};
    input.addEventListener('change',display);
    input.form.addEventListener('reset',()=>queueMicrotask(display));
    display();
  }
  const fields=$('prepare').elements;
  function sync(){
    const ext=fields.mode.value==='external',scoped=fields.mode.value==='scoped';
    $('extern').hidden=!ext;fields.lean.required=fields.trust.required=ext;
    $('scoped').hidden=!scoped;fields.targets.required=scoped;
    fields.until.options[1].disabled=ext||scoped;
    if(fields.until.selectedOptions[0]?.disabled)fields.until.selectedIndex=0;
  }
  fields.mode.onchange=sync;
  fields.manuscript.onchange=()=>{if(!fields.title.value)fields.title.value=fields.manuscript.files[0]?.name.replace(/\.[^.]+$/,'')||'';};
  $('new').onclick=create;$('search').oninput=render;
  document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
  document.querySelectorAll('dialog').forEach(d=>d.onclose=()=>d.querySelector('.message')?.remove());
  $('prepare').onsubmit=e=>{
    e.preventDefault();run(e.submitter,async()=>{
      const f=fields;
      showPlan(await api('prepare',{title:f.title.value,manuscript:await packet(f.manuscript.files[0]),mode:f.mode.value,until:f.until.value,
        entrypoint:f.entrypoint.value.trim(),pdf:await packet(f.pdf.files[0]),edition:f.edition.checked,workers:f.workers.value?+f.workers.value:null,
        model:f.model.value,effort:f.effort.value,novelty_mode:f.novelty.value==='formal'?'formal':'research',check_novelty:f.novelty.value!=='off',
        targets:f.mode.value==='scoped'?f.targets.value.split('\n').map(x=>x.trim()).filter(Boolean):[],
        lean:f.mode.value==='external'?await packet(f.lean.files[0]):undefined,trust:f.trust.checked}));
    });
  };
  $('launch').onclick=e=>run(e.currentTarget,async()=>{
    await api('control',{action:'start',id:planned.id,until:planned.until});$('confirm').close();
    report('Verification queued. Open the task to follow progress.',true);await refresh();
  });
  async function challenge(id,held){
    const c=await api('items?id='+encodeURIComponent(id));if(!c.eligible)throw Error('Rechecks require a verified statement. You can save a note now.');
    review={id,binding:c.binding};const f=$('issue');f.reset();
    f.elements.node.replaceChildren(...c.items.map(n=>new Option([n.printed_number,n.label||n.tex_label,n.id].filter(Boolean).join(' · '),n.id)));
    const node=new URLSearchParams(location.search).get('node');if(node&&c.items.some(n=>n.id===node))f.elements.node.value=node;
    if(held){
      if(!c.items.some(n=>n.id===held.node))throw Error('Source links changed. Select an item again.');
      f.elements.node.value=held.node;
      f.elements.intent.value='supplement';
      f.elements.question.value='Please check the edition and location of '+(held.citation||'the cited source')+' and explain the effect on this result and the original argument.';
    }
    $('review').showModal();
  }
  $('issue').onsubmit=e=>{
    e.preventDefault();run(e.submitter,async()=>{
      const f=e.target.elements;
      showPlan(await api('recheck',{...review,node:f.node.value,intent:f.intent.value,question:f.question.value,supplement:await packet(f.supplement.files[0])}));
    });
  };
  $('tasks').onclick=e=>{
    const b=e.target.closest('[data-action]');if(!b)return;
    run(b,async()=>{
      const {id,action}=b.dataset;
      if(action==='new')return create();
      if(action==='review')return challenge(id);
      if(action==='supplement')return challenge(id,rows.find(r=>r.id===id)?.held_comparisons);
      const result=await api('control',{id,action});
      if(action==='plan')return showPlan(result);
      if(result.url){location.href=result.url;return;}
      if(result.path)report('Saved to '+result.path,true);
      else report(action==='pause'?'Saving and pausing.':'Sent to the local runner.',true);
      await refresh();
    });
  };
  refresh().then(async()=>{
    if(!selected)return;
    document.querySelector('article.selected')?.scrollIntoView({block:'center'});
    if(new URLSearchParams(location.search).get('review')==='1'&&rows.some(r=>r.id===selected)){
      history.replaceState(null,'','?task='+encodeURIComponent(selected)+'&node='+encodeURIComponent(new URLSearchParams(location.search).get('node')||''));
      try{await challenge(selected);}catch(e){report(e.message);}
    }
  });
  setInterval(()=>{if(!document.hidden)refresh();},3000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
})();
