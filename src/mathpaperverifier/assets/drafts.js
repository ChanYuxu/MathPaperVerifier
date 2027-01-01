
;(() => {
  'use strict';
  if (location.protocol!=='http:' || document.body.dataset.live!=='true')return;
  const panel=document.createElement("details");
  panel.id="author-preview";
  panel.hidden=true;
  panel.innerHTML='<summary>Writing Lean · View draft</summary><small>Unreviewed drafts are excluded from progress and delivery. Compiler feedback may predate recent edits.</small>'
      +'<label hidden data-writer>Draft branch <select aria-label="View branch"></select></label>'
      +'<div class="draft-layout"><div class="draft-list"></div><div class="draft-text"><small role="status"></small><pre tabindex="0"></pre></div></div>';
  const style=document.createElement("style");
  style.textContent='#author-preview{background:#fff;border:1px solid #d8e1ed;border-radius:10px;margin:8px 0;padding:9px 14px;color:#27435f}'
    +'#author-preview summary{font-size:13px;font-weight:650;cursor:pointer}#author-preview small{display:block;margin:6px 0;color:#546983}'
    +'.draft-layout{display:grid;grid-template-columns:minmax(200px,24%) minmax(0,1fr);gap:12px;margin-top:8px}'
    +'.draft-list,.draft-text pre{max-height:48vh;overflow:auto}.draft-list button{width:100%;display:block;text-align:left;overflow-wrap:anywhere;margin-bottom:3px}'
    +'.draft-list button[aria-current=true]{background:#ebf4ff;border-color:#6798d3}.draft-list button span{display:block;font-size:11px;color:#536980}'
    +'.draft-text pre{font:13px/1.65 ui-monospace,monospace;padding:10px;color:#152f4a;background:#f4f7fb;white-space:pre;margin:0}'
    +'@media(max-width:760px){.draft-layout{grid-template-columns:100%}.draft-list{max-height:16vh}}';
  document.head.append(style);
  document.getElementById("monitor").after(panel);
  const list=panel.querySelector('.draft-list'), code=panel.querySelector('pre'), note=panel.querySelector('[role=status]');
  const chooser=panel.querySelector('select');
  let ids='', writers=new Map();
  let attempt=null, selection='', shown='', catalogue='', pending=null, tick=0;
  function reset(next) {
    pending?.abort();
    pending=null; attempt=next; shown=selection=catalogue='';
    list.replaceChildren(); code.textContent=note.textContent='';
    delete code.dataset.file; delete code.dataset.hash;
    panel.hidden=!next;
    if(!next)panel.open=false;
    panel.querySelector('summary').textContent='Writing Lean · View draft';
  }
  function activate(id){
    if(id===attempt)return;
    reset(id);
    if(id){chooser.value=id;refresh();}
  }
  chooser.addEventListener('change',()=>{if(writers.has(chooser.value))activate(chooser.value);});
  function status(s) {
    const rows=s.executor_alive && s.control==='running' ?
      (s.jobs||[]).filter(j=>j.state==='running'&&j.attempt&&
        (['primary_draft','working_draft'].includes(j.id)||['statements','proofs'].includes(j.role))) : [];
    const labels={primary_draft:'Lead author',working_draft:'Lead author continued',statements:'Statements and local checks',proofs:'Proofs'};
    writers=new Map(rows.map(j=>[j.attempt,{id:j.id,label:labels[j.id]||labels[j.role],
      scope:(j.batch_sections||[]).join(', ')||j.node||j.target_nodes?.[0]||''}]));
    const signature=JSON.stringify([...writers.keys()]);
    if(ids!==signature){
      ids=signature;
      chooser.replaceChildren();
      let index=0;
      for(const [key,w] of writers)chooser.add(new Option((++index)+' · '+w.label+' '+w.scope,key));
      chooser.closest('label').hidden=writers.size<2;
      if(writers.has(attempt))chooser.value=attempt;
    }
    activate(writers.has(attempt)?attempt:rows[0]?.attempt||null);
  }
  function feedback(file) {
    const record=file.last_feedback;
    if(!record)return 'No compiler feedback yet';
    const classes={syntax:'Syntax',name:'Name',tactic:'Unknown tactic',module:'Module not found',type:'Type',instance:'Instance',cases:'Implicit arguments',rewrite:'Rewrite',goals:'Goals',limit:'Simplification or heartbeat limit',other:'Other'};
    const reason=record.family ? ' · '+(classes[record.family]||'Pending'):'';
    const failed=record.failed_file&&record.failed_file!==file.file?' · Prerequisites '+record.failed_file:'';
    const via=record.via?(record.reused?' · Imports reused':' · Built with parent'):'';
    return ({ok:'Last check passed',failed:'Last check failed',waiting:'Waiting for imports',changed:'Recheck after edits',checks:'Compiled · Later checks failed'}[record.outcome]||'Pending')+via+failed+reason+(record.line?' L'+record.line:'');
  }
  async function refresh() {
    if(!attempt||pending||document.hidden)return;
    const controller=new AbortController(), a=attempt;
    pending=controller;
    const get=async k=>{
      const q=new URLSearchParams({attempt:a});
      if(k)q.set('key',k);
      const r=await fetch('/api/draft?'+q,{signal:controller.signal,cache:'no-store'});
      if(!r.ok)throw Error('Unavailable');
      const item=await r.json();
      if(a!==attempt||controller!==pending||item.attempt!==a||item.job!==writers.get(a)?.id||!item.advisory_only)throw Error('Stale');
      return item;
    };
    const timer=setTimeout(()=>controller.abort(),10000);
    try {
      tick=Date.now();
      const {files,recent}=await get('');
      const results={ok:'Last check passed',failed:'Last check failed',waiting:'Waiting for imports',checks:'Compiled, later checks failed',
        changed:'Recheck after edits',observed:'Latest module build'};
      const last=recent?' · '+(results[recent.outcome]||'Last check')+' '+recent.module:'';
      const title=writers.get(a).label+(writers.size>1?' · '+writers.size+'  branches':'');
      const line=title+' · '+files.length+'   Lean Files · View draft'+last;
      const summary=panel.querySelector('summary');
      if(summary.textContent!==line)summary.textContent=line;
      if(!panel.open)return;
      let current=files.find(f=>f.file===selection)||[...files].sort((a,b)=>b.size-a.size)[0];
      if(!current) {list.replaceChildren();code.textContent='';note.textContent='Waiting for source files.';catalogue=shown='';return;}
      selection=current.file;
      const key=JSON.stringify([files,selection]);
      if(key!==catalogue){
        const scroll=list.scrollTop;
        list.replaceChildren();
        for(const file of files){
          const b=document.createElement('button'), h=document.createElement('span');
          b.textContent=file.file; b.type='button'; b.setAttribute('aria-current',String(file.file===selection));
          h.textContent=feedback(file);
          b.append(h);
          b.onclick=()=>{selection=file.file;pending?.abort();pending=null;refresh();};
          list.append(b);
        }
        list.scrollTop=scroll;catalogue=key;
      }
      function caption(hash) {
        const prior=current.last_feedback?.source_sha256;
        return selection+' · Unreviewed'+(prior&&prior!==hash?' · Changed since last check':'');
      }
      if(shown===current.key) {note.textContent=caption(code.dataset.hash);return;}
      const previous=code.dataset.file===current.file;
      if(!previous){code.textContent='';shown='';}
      note.textContent=selection+' · Loading…';
      const {source}=await get(current.key);
      if(source.key!==current.key || source.file!==selection || !panel.open)return;
      const y=previous?code.scrollTop:0,x=previous?code.scrollLeft:0;
      code.textContent=source.text;code.dataset.file=source.file;
      code.scrollTop=y;code.scrollLeft=x;shown=source.key;
      code.dataset.hash=source.sha256;note.textContent=caption(source.sha256);
    }catch{
      if(pending===controller)note.textContent='The draft is changing. Retrying…';
    }finally{clearTimeout(timer);if(pending===controller)pending=null;}
  }
  panel.addEventListener('toggle',()=>{if(panel.open){pending?.abort();pending=null;refresh();}});
  window.addEventListener('mpv-status',e=>status(e.detail));
  status(JSON.parse(document.getElementById('initial').textContent));
  setInterval(()=>{if(attempt && (panel.open || Date.now()-tick>14000))refresh();},3000);
})();
