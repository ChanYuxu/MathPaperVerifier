import * as h from './common.js';
import {phaseName} from './node-model.js';
import {problemForRun,chooseStage,stageHref,summaryLabel,contextHTML,renderLibrary,renderUnstarted} from './problem-hub.js';
import {bindWriterMemory,writerMemoryPanel} from './writer-memory.js';
const current=location.pathname.split('/').filter(Boolean)[0];
const role=h.roles[current]?current:null;
const params=new URL(location.href).searchParams;
const taskTabs={research:'研究内容',files:'成果文件',reviews:'审查意见',logs:'运行详情'};
let overview=null,catalog=null,focusedProblem=null,data=null,tab=Object.hasOwn(taskTabs,params.get('tab'))?params.get('tab'):'research',stream=null,paused=false,poll=null,fetching=null,refreshQueued=null,renderVersion=0,researchModule=null,loadError='';
let verifierContextReadAt=0,verifierContextRequest=null;
const selected={};
try{Object.assign(selected,JSON.parse(localStorage.getItem('pmr-selected-runs')||'{}'));}catch{}
let requestedRun=role?params.get('run'):null;
const requestedTopic=params.get('topic');
let previewSelection=null;
let previewRequest=null;
if(requestedRun)selected[role]=requestedRun;
const main=document.getElementById('main');
const $=s=>document.querySelector(s);
const captureReading=()=>$('#tab-content')?.pmrCaptureReading?.();
window.addEventListener('pagehide',captureReading);
const read=async (url,options={})=>{const r=await fetch(url,{cache:'no-store',...options});if(!r.ok){let message='请求失败：'+r.status;try{message=(await r.json()).error||message;}catch{}throw new Error(message);}return r.json();};
const readRun=(key,view)=>read('/api/runs/'+encodeURIComponent(key)+'?view='+view);
function invalidatePreview(){previewRequest?.controller.abort();previewRequest=null;previewSelection=null;}
function closePreview(){invalidatePreview();$('#preview').close();}
function toast(text){const box=$('#toast');box.textContent=text;box.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>box.hidden=true,3200);}
function connection(text,offline=false){
  const el=$('#connection'),changed=el.textContent!==text||el.classList.contains('offline')!==offline;
  if(changed){el.textContent=text;el.classList.toggle('offline',offline);}
  if(offline&&data&&role==='verifier'&&tab==='research')researchModule?.updateExecution?.($('#tab-content'),data,{unavailable:true,paused});
  if(paused&&role==='verifier'&&tab==='logs'&&data)$('#tab-content')?.pmrUpdateMonitor?.(data);
  return changed;
}
function saveSelected(){try{localStorage.setItem('pmr-selected-runs',JSON.stringify(selected));}catch{}}
function remember(){const values={};main.querySelectorAll('[data-remember]').forEach(e=>values[e.id]=e.type==='checkbox'?e.checked:e.value);return values;}
function restore(values){Object.entries(values).forEach(([id,value])=>{const e=document.getElementById(id);if(!e)return;if(e.type==='checkbox')e.checked=value;else e.value=value;e.dispatchEvent(new Event(e.tagName==='SELECT'?'change':'input'));});}
function contentSignature(d){
  const specific={...d.role_data};
  if(specific.node_activity)specific.node_activity={...specific.node_activity,nodes:Object.fromEntries(Object.entries(specific.node_activity.nodes||{}).map(([id,value])=>{const {updated_at,age_seconds,...semantic}=value;return [id,semantic];}))};
  return JSON.stringify({key:d.run.key,role_data:specific,presentation:d.presentation,assessment:d.assessment,reviews:d.reviews,commands:d.commands,events:d.events,budget:d.run.budget,counts:d.run.counts,human:d.run.human_review,files:d.files.filter(f=>f.group!=='live'&&f.group!=='command')});
}
function catalogSignature(value){
  if(!value)return '';
  const {revision,...view}=value;
  return JSON.stringify({...view,problems:view.problems.map(p=>({...p,stages:Object.fromEntries(Object.entries(p.stages).map(([role,rows])=>[role,rows.map(s=>{const {age_seconds,updated_at,...activity}=s.activity||{};return {...s,activity};})]))}))});
}
function verifierViewSignature(detail,problem){
  const run=detail.run, versions=problem?.stages.verifier||[];
  const shell=[run.key,problem?.title,run.display_title,run.title,run.synthetic,run.human_review,
    detail.warnings,Boolean(detail.resume_prompt),versions.map(version=>[version.run,version.target_linked])];
  if(tab==='logs')return JSON.stringify(shell);
  if(tab==='files')return JSON.stringify([shell,detail.files]);
  if(tab==='reviews')return JSON.stringify([shell,detail.reviews,detail.role_data.current_artifact]);
  const {node_activity,phase_metrics,phase_clock,phase_metrics_path,workflow,...evidence}=detail.role_data;
  const files=detail.files.filter(file=>!['working','live','command'].includes(file.group));
  const records=h.readerParams(detail).get('view')==='evidence';
  const nodes=Array.isArray(evidence.report?.nodes)?evidence.report.nodes:[];
  const boundCommands=new Set([...Object.values(evidence.report?.project_commands||{}),
    ...nodes.flatMap(node=>Object.values(node?.commands||{}))]);
  return JSON.stringify([shell,evidence,detail.presentation,detail.assessment,files,detail.reviews,
    detail.commands.filter(command=>boundCommands.has(command.id)),
    ...(records?[workflow?.jobs?.map(job=>[
      job.kind,job.node,job.state]),workflow?.totals,workflow?.acceptance_status]:[])]);
}
function runOptions(versions,key){
  return versions.map(version=>'<option value="'+h.esc(version.run)+'" '+(version.run===key?'selected':'')+'>'+
    h.esc(version.title)+' · '+h.date(version.updated_at)+'</option>').join('');
}
function runPickerHTML(options){
  return '<div class="run-picker"><label for="run-select">此阶段的研究记录</label><select id="run-select" aria-label="选择此问题的研究记录">'+options+'</select></div>';
}
function taskTitle(){
  return focusedProblem?.title||data.run.display_title||data.run.title||h.roles[role].title;
}
function updateTaskHeader(){
  nav();
  const title=main.querySelector('.verifier-task-header h1'),versions=focusedProblem?.stages[role]||[];
  const canResume=versions.find(version=>version.run===data.run.key)?.target_linked!==false;
  if(title&&title.textContent!==taskTitle())title.textContent=taskTitle();
  let el=main.querySelector('.activity');
  if(el){
    const markup=activity(data.run);
    if(el.pmrMarkup!==markup){
      el.outerHTML=markup;
      el=main.querySelector('.activity');
      el.pmrMarkup=markup;
    }
  }
  if(title){
    el?.toggleAttribute('hidden',!canResume);
    $('#copy-resume')?.toggleAttribute('hidden',!canResume);
  }
  const slot=main.querySelector('[data-verifier-run-picker]');
  const markup=versions.length>1?runOptions(versions,data.run.key):'';
  let picker=$('#run-select');
  if(slot){
    slot.toggleAttribute('hidden',!markup);
    if(markup&&!picker){
      slot.innerHTML=runPickerHTML(markup);
      picker=$('#run-select');
      picker.pmrMarkup=markup;
      bindRunSelect();
    }
  }
  if(picker){
    if(markup&&picker.pmrMarkup!==markup){
      picker.innerHTML=markup;
      picker.pmrMarkup=markup;
    }
  }
}
function refreshVerifierContext(force){
  if(verifierContextRequest||!force&&verifierContextReadAt&&performance.now()-verifierContextReadAt<10000)return;
  verifierContextReadAt=performance.now();
  verifierContextRequest=Promise.all([read('/api/overview'),read('/api/problems')]).then(([nextOverview,nextCatalog])=>{
    overview=nextOverview;
    catalog=nextCatalog;
    if(data&&data.run.key===requestedRun&&!paused){
      focusedProblem=problemForRun(catalog,requestedRun);
      updateTaskHeader();
    }
  }).catch(()=>{ /* The selected run is still available when its library context cannot be read. */ })
    .finally(()=>{verifierContextRequest=null;});
}
function bindRunSelect(){
  const picker=$('#run-select');
  if(!picker)return;
  picker.onchange=event=>{
    requestedRun=selected[role]=event.target.value;
    saveSelected();
    const url=new URL(location.href);
    url.searchParams.set('run',requestedRun);
    url.searchParams.delete('node');
    if(role==='verifier')for(const key of ['decl','mod','line','end'])url.searchParams.delete(key);
    if(role==='collector')for(const key of ['problem','record','q','status','category','rating'])url.searchParams.delete(key);
    history.replaceState(null,'',url);
    data=null;
    closePreview();
    refresh(true);
  };
}
async function refresh(force=false){
  if(fetching){
    refreshQueued=Boolean(refreshQueued||force);
    return fetching;
  }
  const directVerifier=role==='verifier'&&!requestedTopic?requestedRun:null;
  fetching=(async()=>{
    try{
      const previous=data,previousProblem=focusedProblem,compareCatalog=role!=='verifier';
      const oldCatalog=compareCatalog?catalogSignature(catalog):'',oldRuns=overview?.roles[role]?.runs.map(r=>r.key).join(',');
      loadError='';
      if(directVerifier){
        const detail=await readRun(directVerifier,'workbench');
        if(requestedRun!==directVerifier){refreshQueued=true;return;}
        if(detail.run.role!==role||detail.run.key!==directVerifier)throw new Error('指定的研究任务未接入或已不可读取：'+directVerifier);
        data=detail;
        focusedProblem=catalog?problemForRun(catalog,directVerifier):null;
        selected[role]=directVerifier;
        saveSelected();
      }else{
        if(role!=='verifier'||!requestedRun||!previous||force||performance.now()-verifierContextReadAt>=10000){
          [overview,catalog]=await Promise.all([read('/api/overview'),read('/api/problems')]);
          if(role==='verifier'&&requestedRun)verifierContextReadAt=performance.now();
        }
        focusedProblem=null;
      }
      if(role&&!directVerifier){
        const runs=overview.roles[role].runs,legacyID=new URL(location.href).searchParams.get('problem');
        if(requestedTopic){focusedProblem=catalog.problems.find(p=>p.key===requestedTopic);if(!focusedProblem)loadError='指定的问题不可用；请返回问题库选择。';}
        let key=requestedRun;
        if(key){
          if(!runs.some(r=>r.key===key)){loadError='指定的研究任务未接入或已不可读取：'+key;key=null;}
          else if(requestedTopic&&!focusedProblem?.stages[role]?.some(s=>s.run===key)){loadError='指定运行记录不属于此问题的当前阶段。';key=null;}
          else if(!focusedProblem)focusedProblem=problemForRun(catalog,key,role==='collector'?legacyID:'');
        }else if(!loadError&&focusedProblem)key=chooseStage(focusedProblem,role)?.run;
        else if(!loadError&&legacyID){const matches=catalog.problems.filter(p=>p.id===legacyID);if(matches.length===1){focusedProblem=matches[0];key=chooseStage(focusedProblem,role)?.run;}else loadError='指定的问题记录不可用；请返回问题库选择。';}
        if(key&&!loadError){
          selected[role]=key;saveSelected();
          const detail=await readRun(key,'workbench');
          if(requestedRun&&requestedRun!==key){refreshQueued=true;return;}
          data=detail;
        }else data=null;
      }
      const host=$('#tab-content');
      if(!force&&role==='verifier'&&host&&previous&&data&&
          verifierViewSignature(previous,previousProblem)===verifierViewSignature(data,focusedProblem)){
        updateTaskHeader();
        if(tab==='research')researchModule?.update?.(host,data,{paused});
        if(tab==='logs')host.pmrUpdateMonitor?.(data);
      }else if(!force&&compareCatalog&&role&&tab==='research'&&previous&&data&&oldCatalog===catalogSignature(catalog)&&oldRuns===overview.roles[role].runs.map(r=>r.key).join(',')&&contentSignature(previous)===contentSignature(data)){
        updateTaskHeader();
        researchModule?.update?.(host,data,{paused});
      }else await render();
      if(directVerifier)refreshVerifierContext(force);
      await updatePreviewLog();
      $('#last-update').textContent='最近同步 '+new Date().toLocaleTimeString('zh-CN',{hour12:false});
    }catch(error){const changed=connection('连接中断',true);if(!overview&&!directVerifier)main.innerHTML=h.panel('无法读取工作区','请确认本地服务仍在运行。','<div class="notice">'+h.esc(error.message)+'</div>');else if(!data){loadError=error.message;await render();}else if(changed)toast('同步失败，页面保留上次读取的内容。'+error.message);}
    finally{
      const nextRefresh=refreshQueued;
      refreshQueued=null;
      fetching=null;
      main.setAttribute('aria-busy','false');
      if(nextRefresh!==null)queueMicrotask(()=>refresh(nextRefresh));
    }
  })();return fetching;
}
function connect(){
  if(paused)return;
  if(stream)stream.close();
  stream=new EventSource('/api/events');
  stream.onopen=()=>{if(paused)return;connection('实时同步已连接');clearInterval(poll);poll=null;};
  stream.addEventListener('revision',()=>{if(!paused)refresh();});
  stream.onerror=()=>{if(paused)return;connection('连接中断，正在重试',true);if(!poll)poll=setInterval(()=>refresh(),3000);};
}
function nav(){
  const compact=role==='verifier'&&Boolean(data);
  document.body.classList.toggle('verifier-task-page',compact);
  const nav=$('#role-nav'),markup=Object.entries(h.roles).map(([key,item])=>{
    const active=role===key,run=compact&&active?data.run.key:'';
    let stage=focusedProblem&&(focusedProblem.stages[key]?.find(s=>s.run===run)||chooseStage(focusedProblem,key));
    if(run&&stage?.run===run)stage={...stage,activity:data.run.activity};
    const caption=compact?(focusedProblem?summaryLabel(focusedProblem,key,stage):''):item.title;
    const activity=stage?.activity;
    const showCaption=caption&&(!compact||!active||activity?.executing||activity?.state==='failed'
      ||activity?.state==='running'&&!activity.stale);
    const href=focusedProblem?stageHref(focusedProblem,key,run):'/'+key+'/'+(run?'?run='+encodeURIComponent(run):'');
    const label=[item.name,caption].filter(Boolean).join(' · ');
    return `<a href="${h.esc(href)}" class="nav-item ${active?'active':''}" ${active?'aria-current="page"':''}
      ${compact?'aria-label="'+h.esc(label)+'" title="'+h.esc(label)+'"':''}><span class="nav-symbol" aria-hidden="true">${item.symbol}</span>
      <span>${item.name}${showCaption?'<small>'+h.esc(caption)+'</small>':''}</span></a>`;
  }).join('');
  if(nav.pmrMarkup!==markup){nav.innerHTML=markup;nav.pmrMarkup=markup;}
  const breadcrumb=$('#breadcrumb-role'),label=role?h.roles[role].name:'总览';
  if(breadcrumb.textContent!==label)breadcrumb.textContent=label;
  if(role){document.documentElement.style.setProperty('--accent',h.roles[role].color);document.documentElement.style.setProperty('--tint',h.roles[role].tint);}
  document.title=(role?h.roles[role].name:'总览')+' · PersonalMathResearch';
}
function activity(run){
  const a=run.activity||{};
  const title=a.executing?'正在执行 · '+phaseName(a.phase):a.stale?'暂无新的活动报告':a.state==='running'?'最近报告 · '+phaseName(a.phase):a.state==='unobserved'?'已有研究成果':a.state==='completed'?'本阶段已结束':h.label(a.state)+' · '+phaseName(a.phase);
  const message=a.state==='unobserved'?'已有成果可查看；尚无可确认的实时执行信号。':a.message;
  const progress=a.total?'<progress value="'+h.esc(a.completed)+'" max="'+h.esc(a.total)+'" aria-label="当前步骤的已报告进度"></progress>':'';
  return '<section class="activity task-activity" aria-label="当前活动" title="'+h.esc([title,message].filter(Boolean).join(' · '))+'"><span class="activity-icon" aria-hidden="true">'+(a.executing?'◉':'◷')+'</span><div class="activity-content"><div class="activity-title">'+h.esc(title)+'</div><div class="activity-message">'+h.esc(message)+'</div>'+(a.executing?progress:'')+'</div></section>';
}
async function render(){
  captureReading();
  $('#tab-content')?.pmrStopMonitor?.();
  const ticket=++renderVersion,values=remember(),active=document.activeElement;
  const focus=active?.id,selection=active?.selectionStart,scroll=window.scrollY;
  nav();
  if(!role){renderHome();return;}
  const info=h.roles[role];
  const finish=()=>{restore(values);if(focus&&document.getElementById(focus)){const el=document.getElementById(focus);el.focus({preventScroll:true});if(typeof selection==='number'&&el.setSelectionRange)el.setSelectionRange(selection,selection);}if(scroll)window.scrollTo(0,scroll);};
  if(!focusedProblem&&!requestedRun&&!requestedTopic&&!loadError){
    const memory=role==='writer'?'<div class="compact-workbench writer-workbench">'+writerMemoryPanel()+'</div>':'';
    main.innerHTML=memory+'<div id="problem-library"></div>';
    if(role==='writer'){
      const state=h.viewState.writerMemoryLibrary??={};
      h.bindDisclosures(main,state);
      const panel=$('#writer-author-memory');
      if(params.get('memory')==='1'&&!Object.hasOwn(state.disclosures,'writer-author-memory'))panel.open=true;
      bindWriterMemory(main);
    }
    renderLibrary($('#problem-library'),catalog,role);finish();return;
  }
  const versions=focusedProblem?.stages[role]||[];
  const canResume=versions.find(s=>s.run===data?.run.key)?.target_linked!==false;
  const options=versions.length>1?runOptions(versions,data?.run.key):'';
  const runPicker=options?runPickerHTML(options):'';
  const compact=role==='verifier'&&Boolean(data);
  const activityPanel=data&&(canResume||compact)?activity(data.run):'';
  const buttons=Object.entries(taskTabs).map(([key,title])=>`<button id="tab-${key}" role="tab" aria-selected="${tab===key}"
    aria-controls="tab-content" data-tab="${key}" class="tab ${tab===key?'active':''}">${title}</button>`).join('');
  const resume=(canResume||compact)&&data?.resume_prompt?'<button type="button" class="tab" id="copy-resume"'+
    (canResume?'':' hidden')+'>复制继续指令 ↗</button>':'';
  const header=compact?`<section class="verifier-task-header">
    <a class="problem-back" href="/verifier/">← 问题库</a>
    <h1>${h.esc(taskTitle())}</h1>
    <details class="verifier-task-menu"><summary>${tab==='research'?'任务':taskTabs[tab]}</summary>
      <div class="verifier-task-menu-body">
        <div class="verifier-task-choices" role="tablist" aria-label="任务内容">${buttons}</div>
        ${resume}<div data-verifier-run-picker${runPicker?'':' hidden'}>${runPicker}</div>${activityPanel}
      </div>
    </details>
  </section>`:
    '<div class="page-head role-page-head"><h1>'+info.title+'</h1>'+activityPanel+runPicker+'</div>'+
    (focusedProblem?contextHTML(focusedProblem,role,data?.run.key):'<a class="problem-back" href="/'+role+'/">← 全部问题</a>');
  if(!data){main.innerHTML=header+(loadError?'<div class="notice">'+h.esc(loadError)+'</div>':'<div id="unstarted-stage"></div>');if(focusedProblem&&!loadError)renderUnstarted($('#unstarted-stage'),focusedProblem,role);bindRunSelect();finish();return;}
  const run=data.run;
  const warnings=(run.synthetic?'<div class="notice">此任务明确标记为测试数据，不代表数学研究成果。</div>':'')+data.warnings.map(w=>'<div class="notice">'+h.esc(w)+'</div>').join('');
  main.innerHTML=header+warnings+(compact?'':'<div class="tabs" role="tablist" aria-label="任务内容">'+buttons+resume+'</div>')+
    '<div id="tab-content" role="tabpanel" aria-labelledby="tab-'+tab+'"></div>';
  const activityElement=main.querySelector('.activity');
  if(activityElement){activityElement.pmrMarkup=activityPanel;activityElement.hidden=!canResume;}
  const picker=$('#run-select');
  if(picker)picker.pmrMarkup=options;
  const content=$('#tab-content');
  if(tab==='research'){
    try{const module=await import('/assets/'+role+'.js');if(ticket!==renderVersion)return;researchModule=module;module.render(content,data,role==='collector'&&focusedProblem?{problem:focusedProblem.problem,record:focusedProblem.record,backHref:'/collector/',embedded:true}:{});if(paused)module.updateExecution?.(content,data,{paused:true});}catch(error){content.innerHTML=h.panel('页面模块暂不可用','',h.empty(error.message));}
  }else if(tab==='logs'&&role==='verifier'){
    await renderLogs(content,data);
  }else{
    const view=tab,snapshot=data;
    content.innerHTML=h.empty('正在读取'+taskTabs[view]+'…');
    try{
      const section=await readRun(snapshot.run.key,view);
      if(ticket!==renderVersion)return;
      if(section.snapshot!==snapshot.snapshot){refresh();return;}
      const page={...snapshot,...section};
      if(view==='logs')await renderLogs(content,page);
      else{
        const module=await import(view==='reviews'?'./run-reviews.js':'./run-files.js');
        if(ticket!==renderVersion)return;
        if(view==='reviews')module.renderReviews(content,page);
        else module.renderFiles(content,page);
      }
    }catch(error){if(ticket===renderVersion)content.innerHTML=h.panel('暂时无法读取'+taskTabs[view],'',h.empty(error.message));}
  }
  if(ticket!==renderVersion)return;
  finish();
  bindRunSelect();
  $('#copy-resume')?.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(data.resume_prompt);toast('已复制，可粘贴到 Codex 继续同一任务。');}catch{await previewText('继续研究指令',data.resume_prompt);}});
}
function renderHome(){
  const total=catalog.summary.total;
  main.innerHTML=`<div class="page-head"><div><span class="eyebrow">PERSONAL MATHEMATICS / LIVE WORKBENCHES</span><h1>从同一个问题，走到完整成果。</h1><p>当前问题库有 ${total} 个问题，可在四个阶段之间继续查看。</p></div></div><div class="overview-cards">${Object.entries(h.roles).map(([key,r])=>{
    const tasks=overview.roles[key].runs,latest=tasks[0],active=tasks.filter(t=>t.activity.executing).length;
    return `<a class="overview-card" href="/${key}/" style="--accent:${r.color};--tint:${r.tint}"><span class="eyebrow">${r.name}</span><span class="arrow">↗</span><h2>${r.title}</h2><p>${r.caption}</p>${latest?`<div class="overview-latest"><span>最近研究任务</span><strong>${h.esc(latest.display_title||latest.title)}${latest.synthetic?' · 测试数据':''}</strong><small>${h.esc(latest.display_status)} · ${h.date(latest.updated_at)}</small></div>`:'<div class="overview-latest"><span>尚未接入研究任务</span></div>'}<div class="overview-meta"><span>${catalog.summary.stages[key]} 个问题有记录</span><span>${active?'有近期实际执行信号':'暂无实际执行信号'}</span></div></a>`;
  }).join('')}</div>${h.panel('继续原来的研究','页面直接读取当前任务的实际记录。','<p>进入相应工作台，可复制该任务的继续指令，在 Codex 中续接原始目标与当前检查点。节点进度、独立审查、命令输出和交付会自动同步。</p><div class="flex" style="margin-top:15px"><button class="button secondary" data-workspaces>工作区与接入方式 ↗</button></div>')}`;
}
async function renderLogs(container,snapshot){
  if(role==='verifier'){
    const {mountRuntimeMonitor}=await import('./verifier-monitor.js');
    if(container.isConnected)mountRuntimeMonitor(container,snapshot,read,()=>paused);
    return;
  }
  const activity=snapshot.run.activity,live=activity.command;
  const items=snapshot.commands.slice().reverse();
  const timeline='<ol class="timeline">'+snapshot.events.slice().reverse().map(e=>'<li><time>'+h.date(e.time)+'</time><h3>'+h.esc(({created:'创建任务',checkpoint_saved:'保存研究检查点',round_saved:'完成研究轮次',review_saved:'保存独立审查',exported:'导出交付包',command_finished:'命令执行完成',collector_committed:'问题入库',continued:'继续同一任务',live_progress:'阶段进展'})[e.action]||e.action)+'</h3><p>'+h.esc(e.action==='live_progress'?e.details.phase+' · '+e.details.message:JSON.stringify(e.details))+'</p></li>').join('')+'</ol>';
  container.innerHTML='<div class="grid-two"><div>'+h.panel('命令输出','来自实际进程的输出，新的文本会自动出现。',(live?'<div class="command-head"><code>'+h.esc((live.argv||[]).join(' '))+'</code>'+h.pill(activity.executing?'running':activity.state)+'</div><div id="live-log" class="log-box"><pre>正在读取输出…</pre></div><div class="note">当前命令的最终证据以完成后保存的回执为准。</div>':h.empty('当前没有可确认正在执行的命令。')))+h.panel('执行记录','退出码与实际输出分别保留。',items.length?items.map(c=>'<div class="command"><div class="command-head"><span>'+h.esc(c.kind)+'</span>'+h.pill(c.exit_code===0?'passed':'failed')+'</div><code>'+h.esc((c.argv||[]).join(' '))+'</code><div class="review-meta"><span>'+h.date(c.started_at)+'</span><span>退出码 '+h.esc(c.exit_code)+'</span></div><div class="flex" style="margin-top:10px">'+h.fileButton('commands/'+c.id+'/stdout.txt','标准输出')+h.fileButton('commands/'+c.id+'/stderr.txt','错误输出')+h.fileButton('commands/'+c.id+'/receipt.json','执行回执')+'</div></div>').join(''):h.empty('尚无命令执行回执。'))+'</div>'+h.panel('研究时间线','实际保存的事件与阶段进展。',timeline||h.empty())+'</div>';
  if(live){
    try{const [out,err]=await Promise.all([read('/api/runs/'+snapshot.run.key+'/text?tail=1&path='+encodeURIComponent(live.path+'/stdout.txt')),read('/api/runs/'+snapshot.run.key+'/text?tail=1&path='+encodeURIComponent(live.path+'/stderr.txt'))]);const pre=container.querySelector('#live-log pre');if(pre){pre.textContent=out.text+(err.text?'\n[stderr]\n'+err.text:'')||'进程尚未输出文本。';if(out.truncated||err.truncated)pre.textContent='[仅预览最新输出；完整日志保留在文件中]\n'+pre.textContent;}}catch(error){const pre=container.querySelector('#live-log pre');if(pre)pre.textContent=error.message;}
  }
}
async function previewText(title,text){
  invalidatePreview();
  $('#preview-title').textContent=title;$('#preview-content').innerHTML='<pre></pre>';$('#preview-content pre').textContent=text;$('#preview-open').hidden=true;$('#preview-download').hidden=true;$('#preview').showModal();
}
async function preview(path){
  if(!data)return;
  const snapshot=data,file=snapshot.files.find(f=>f.path===path);if(!file){toast('该文件没有出现在当前任务清单中。');return;}
  invalidatePreview();const request={key:snapshot.run.key,path,controller:new AbortController()};previewRequest=request;
  const active=()=>previewRequest===request&&$('#preview').open&&data?.run.key===request.key;
  previewSelection=file.group==='live'?request:null;
  const url=h.fileUrl(snapshot,path);$('#preview-title').textContent=file.name;
  $('#preview-open').href=url;$('#preview-open').hidden=false;$('#preview-download').href=h.fileUrl(snapshot,path,true);$('#preview-download').hidden=false;
  const box=document.createElement('div');$('#preview-content').replaceChildren(box);box.innerHTML='<div class="empty">正在读取文件…</div>';if(!$('#preview').open)$('#preview').showModal();
  if(/\.pdf$/i.test(path)){await h.pdfReader(box,snapshot,path,file.name,1,{signal:request.controller.signal,isCurrent:active});return;}
  if(/\.png$/i.test(path)){
    box.innerHTML='<img class="frozen-page-preview" alt="'+h.esc(file.name)+'" src="'+h.esc(url)+'">';
    return;
  }
  if(/\.html$/i.test(path)){box.innerHTML='<iframe title="'+h.esc(file.name)+'" sandbox="allow-scripts" src="'+h.esc(url)+'"></iframe>';return;}
  try{const result=await read('/api/runs/'+request.key+'/text?'+(previewSelection?'tail=1&':'')+'path='+encodeURIComponent(path),{signal:request.controller.signal});if(!active())return;box.innerHTML=path.endsWith('.diff')?'<pre>'+h.diffHTML(result.text)+'</pre>':'<pre></pre>';if(!path.endsWith('.diff'))box.querySelector('pre').textContent=result.text;if(result.truncated)box.insertAdjacentHTML('afterbegin','<div class="notice">预览已截断；下载可读取完整文件。</div>');}catch(error){if(active())box.textContent=error.message;}
}
async function updatePreviewLog(){
  const chosen=previewSelection;if(!chosen||!$('#preview').open||chosen.key!==data?.run.key)return;
  try{const result=await read('/api/runs/'+chosen.key+'/text?tail=1&path='+encodeURIComponent(chosen.path),{signal:chosen.controller.signal});if(previewSelection!==chosen||previewRequest!==chosen||!$('#preview').open)return;const pre=$('#preview-content pre');if(pre)pre.textContent=(result.truncated?'[仅预览最新输出；完整日志保留在文件中]\n':'')+result.text;const f=data.files.find(f=>f.path===chosen.path);if(f?.group==='command')previewSelection=null;}catch{ /* Preserve the last visible output; obsolete requests are aborted. */ }
}
function workspaces(){
  const content=$('#workspace-content');
  content.innerHTML='<p>页面自动观察已接入工作区。研究继续在 Codex 中执行，阶段、命令、审查与导出记录会同步到这里。</p>'+Object.entries(overview?.roles||{}).map(([key,r])=>'<div class="detail-row"><h3>'+h.roles[key].name+'</h3>'+r.workspaces.map(p=>'<code>'+h.esc(p)+'</code>').join('')+r.warnings.map(w=>'<div class="notice">'+h.esc(w.message)+'</div>').join('')+'</div>').join('')+'<details class="details"><summary>接入其他工作区与运行方式</summary><div><p>在项目根目录启动，并按需附加工作区：</p><code>./dashboard --workspace collector=/absolute/workspace</code><p>一次接入已有四阶段案例：</p><code>./dashboard --case /absolute/path/stage-record.json</code><p>默认地址：http://127.0.0.1:8790/。新任务仍通过对应 skill 或 ./start 启动。</p></div></details>';
  $('#workspace-dialog').showModal();
}
document.addEventListener('click',e=>{
  const menu=$('.verifier-task-menu[open]');
  if(menu&&!menu.contains(e.target))menu.open=false;
  const file=e.target.closest('[data-file]');if(file){preview(file.dataset.file);return;}
  const tabs=e.target.closest('[data-tab]');if(tabs){tab=tabs.dataset.tab;const url=new URL(location.href);url.searchParams.set('tab',tab);history.replaceState(null,'',url);render().then(()=>$('.verifier-task-menu>summary')?.focus({preventScroll:true}));return;}
  if(e.target.closest('[data-workspaces]'))workspaces();
});
document.addEventListener('keydown',e=>{
  const menu=e.target.closest('.verifier-task-menu[open]');
  if(menu&&e.key==='Escape'){menu.open=false;menu.querySelector('summary').focus({preventScroll:true});return;}
  const node=e.target.closest('[data-node-id]');if(node&&(e.key==='Enter'||e.key===' ')){e.preventDefault();node.dispatchEvent(new MouseEvent('click',{bubbles:true}));}
});
$('#refresh').addEventListener('click',()=>refresh(true));
$('#pause').addEventListener('click',()=>{paused=!paused;$('#pause').textContent=paused?'恢复同步':'暂停同步';if(paused){stream?.close();clearInterval(poll);poll=null;connection('已暂停同步',true);}else{connect();refresh();}});
$('#preview-close').addEventListener('click',closePreview);
$('#preview').addEventListener('cancel',invalidatePreview);
$('#preview').addEventListener('close',()=>{if(!$('#preview').open)invalidatePreview();});
$('#workspace-button').addEventListener('click',workspaces);
$('#workspace-close').addEventListener('click',()=>$('#workspace-dialog').close());
await refresh();
connect();
