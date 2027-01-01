import {textValue} from './research-view.js';
export const roles = {
  collector:{name:'Collector',title:'文献与问题',caption:'追溯来源，厘清已知与未知。',symbol:'⌕',color:'#3569ce',tint:'#edf3ff'},
  prover:{name:'Prover',title:'证明研究',caption:'沿着真正的数学瓶颈推进。',symbol:'⊢',color:'#7456b4',tint:'#f2eef9'},
  verifier:{name:'Verifier',title:'严格核验',caption:'每项结论，都有明确的验证依据。',symbol:'✓',color:'#167a6b',tint:'#eaf6f2'},
  writer:{name:'Writer',title:'论文写作',caption:'让完整论证成为清晰的学术文章。',symbol:'¶',color:'#a6662d',tint:'#fcf3e8'}
};
export const viewState = {};
export function esc(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
export function label(value){return ({open_obligation:'未解决义务',candidate_complete:'完整候选',integrated:'已整合',parked:'暂缓',conjecture:'待证猜想',defined:'已定义',main:'主定理',complete_candidate:'完整候选',parked_alternative_complete_candidate:'保留备选路线',context_only:'仅背景',passed:'已通过',ready_for_verifier:'可交核验',needs_work:'需修订',rejected:'未通过',quarantined:'已隔离',unresolved:'待确认',inconclusive:'未定',pending:'待审查',pending_independent_review:'独立审查中',proved:'已证明',candidate:'候选',complete:'已完成',not_applicable:'不适用',failed:'失败',resolved:'已解决义务',open:'检索范围内未确认解决',solved:'已发表解答',preprint_solved:'预印本已有解答',source_verified:'来源已核实',researcher_defined:'研究者提出',agent_derived:'自主提出的精确命题',not_started:'尚未开始',faithful:'对应一致',minor_completion:'已补齐小缺口',major_gap:'存在实质缺口',invalid:'原证明无效',unavailable:'原证明不可获取',dependency_blocked:'依赖阻塞',out_of_scope:'范围外',refuted:'已反驳',not_required:'无需证明',context:'背景材料',definition:'定义',theorem:'定理',lemma:'引理',proposition:'命题',corollary:'推论',assertion:'正文断言',running:'进行中',waiting:'等待',completed:'步骤结束',success:'成功',bounded:'有范围限制',historical:'历史记录'})[value]||String(value??'待确认');}
export function pill(value,kind){const good=['passed','ready_for_verifier','proved','resolved','faithful','source_verified','success'].includes(value);const bad=['failed','rejected','invalid','major_gap'].includes(value);return '<span class="pill '+esc(kind||(good?'good':bad?'bad':['pending','needs_work','unresolved','inconclusive','open'].includes(value)?'warn':''))+'">'+esc(label(value))+'</span>';}
export function date(value){if(!value)return '未记录';const d=new Date(value);return Number.isNaN(d.getTime())?'日期无效':d.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});}
export function metric(value,title,detail=''){return '<div class="stat"><div class="stat-value">'+esc(value)+'</div><div class="stat-label">'+esc(title)+'</div>'+(detail?'<div class="stat-detail">'+esc(detail)+'</div>':'')+'</div>';}
export function panel(title,subtitle,body,actions=''){return '<section class="panel"><div class="panel-head"><div><h2>'+esc(title)+'</h2>'+(subtitle?'<p>'+esc(subtitle)+'</p>':'')+'</div>'+actions+'</div><div class="panel-body">'+body+'</div></section>';}
export function disclosure(title,body,id,open=false){return '<details class="compact-details" id="'+esc(id)+'" data-disclosure'+(open?' open':'')+'><summary>'+esc(title)+'</summary><div class="compact-details-body">'+body+'</div></details>';}
export function bindDisclosures(container,page){
  page.disclosures??={};
  container.querySelectorAll('details[data-disclosure][id]').forEach(element=>{
    if(Object.hasOwn(page.disclosures,element.id))element.open=page.disclosures[element.id];
    element.addEventListener('toggle',()=>{if(element.isConnected)page.disclosures[element.id]=element.open;});
  });
}
export function empty(text='还没有对应记录。研究产生新的记录后，这里会自动更新。'){return '<div class="empty">'+esc(text)+'</div>';}
export function detail(labelText,value){return '<div class="detail-row"><div class="detail-label">'+esc(labelText)+'</div><div class="detail-value">'+esc(textValue(value)||'未记录')+'</div></div>';}
export function safeLink(url,text){try{const u=new URL(url);if(!['http:','https:'].includes(u.protocol))return esc(text||url);return '<a href="'+esc(u.href)+'" target="_blank" rel="noopener noreferrer">'+esc(text||url)+' ↗</a>';}catch{return esc(text||url);}}
const offlineUrls=new WeakMap();
export function offlineFile(data,path){
  const files=data.offline?.files;
  return files&&Object.hasOwn(files,path)?files[path]:null;
}
export function fileUrl(data,path,download=false){
  if(data.offline){
    const file=offlineFile(data,path);
    if(!file||file.gzip||file.deferred)return '';
    if(!offlineUrls.has(file)){
      const bytes=file.base64===undefined?file.text:Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0));
      offlineUrls.set(file,URL.createObjectURL(new Blob([bytes],{type:file.type||'text/plain;charset=utf-8'})));
    }
    return offlineUrls.get(file);
  }
  return '/files/'+encodeURIComponent(data.run.key)+'/'+path.split('/').map(encodeURIComponent).join('/')+(download?'?download=1':'');
}
const executionLabels = {
  running:['命令执行中','收到正在执行的命令心跳'],
  reported:['Agent 近期活动','收到本任务的 Agent 阶段报告'],
  waiting:['等待中','任务已报告正在等待'],
  idle:['无运行信号','当前未收到正在执行的命令或近期阶段报告'],
  failed:['最近执行失败','最近的运行记录报告失败'],
  loading:['正在读取','正在获取当前运行状态'],
  paused:['同步已暂停','恢复同步后刷新运行状态'],
  unavailable:['状态暂不可读','当前连接无法确认运行状态'],
};
export function executionStatus(activity,{
  commandRunning=activity?.executing&&!activity.stale, loading=false, paused=false, unavailable=false
}={}){
  const state = paused ? 'paused' : unavailable ? 'unavailable' : loading ? 'loading' :
    commandRunning ? 'running' : activity?.state==='failed' ? 'failed' :
    activity?.state==='waiting' ? 'waiting' :
    activity?.state==='running' && activity.source==='agent' && !activity.stale ? 'reported' : 'idle';
  const [label,description] = executionLabels[state];
  const detail = ['reported','waiting','failed'].includes(state) && activity?.updated_at
    ? description+' · '+date(activity.updated_at) : description;
  return {state,label,detail};
}
export function executionIndicator(activity,options){
  const {state,label,detail}=executionStatus(activity,options);
  return '<span class="run-execution-indicator" data-run-execution="'+state+'" role="status" title="'+esc(detail)+'">'+
    '<i aria-hidden="true"></i><span>'+label+'</span></span>';
}
export function readerParams(data,url=new URL(location.href)){
  return data.offline?new URLSearchParams(url.hash.slice(1)):url.searchParams;
}
export function readerHref(data,changes){
  const url=new URL(location.href),params=readerParams(data,url);
  for(const [key,value] of Object.entries(changes)){
    if(value==null)params.delete(key);
    else params.set(key,value);
  }
  return data.offline?'#'+params.toString():url.pathname+url.search;
}
export function fileButton(path,text='查看',cls='secondary small'){return '<button class="button '+cls+'" data-file="'+esc(path)+'">'+esc(text)+'</button>';}
export function technical(labelText,body){return '<details class="technical-details"><summary>'+esc(labelText)+'</summary><div>'+body+'</div></details>';}
export function outcome(title,message,actions=''){return '<section class="research-outcome"><div><span class="eyebrow">当前研究结果</span><h2>'+esc(title)+'</h2><p>'+esc(message)+'</p></div>'+(actions?'<div class="flex">'+actions+'</div>':'')+'</section>';}

export function size(n){return n>=1048576?(n/1048576).toFixed(1)+' MB':n>=1024?(n/1024).toFixed(1)+' KB':n+' B';}
export function rich(element,text,options={}){
  let value=String(text||'');
  if(value.includes('\\\\(')||value.includes('\\\\['))value=value.replaceAll('\\\\','\\');
  if(options.tex){
    value=value.replace(/\\label\{[^}]*\}/g,'')
      .replace(/\\(?:begin|end)\{(?:theorem|lemma|proposition|definition|corollary|example)\}(?:\[[^\n]*\])?/g,'')
      .replace(/\\begin\{equation\*?\}/g,'\\[').replace(/\\end\{equation\*?\}/g,'\\]')
      .replace(/\\begin\{align\*?\}/g,'\\[\\begin{aligned}').replace(/\\end\{align\*?\}/g,'\\end{aligned}\\]');
  }
  element.textContent=value;
  if(window.renderMathInElement)window.renderMathInElement(element,{delimiters:[{left:'$$',right:'$$',display:true},{left:'\\[',right:'\\]',display:true},{left:'\\(',right:'\\)',display:false},{left:'$',right:'$',display:false}],macros:options.macros||{},throwOnError:false,strict:'ignore',trust:false,maxSize:20,maxExpand:500});
}

export function array(value){return Array.isArray(value)?value:value&&typeof value==='object'?Object.entries(value).map(([id,v])=>typeof v==='object'?{id,...v}:{id,summary:v}):[];}
export function filterRows(input,selector,filterInput,statusKey='status'){const apply=()=>{const q=input.value.toLocaleLowerCase();const status=filterInput?.value||'';document.querySelectorAll(selector).forEach(row=>{row.hidden=!(row.textContent.toLocaleLowerCase().includes(q)&&(!status||row.dataset[statusKey]===status));});};input.addEventListener('input',apply);filterInput?.addEventListener('change',apply);apply();}
export function diffHTML(text){return text.split('\n').map(line=>'<span class="'+(line.startsWith('+++')||line.startsWith('---')||line.startsWith('@@')?'diff-meta':line.startsWith('+')?'diff-added':line.startsWith('-')?'diff-removed':'diff-text')+'">'+esc(line||' ')+'</span>').join('');}
const pdfEndpoint=(data,kind,path)=>'/api/runs/'+encodeURIComponent(data.run.key)+'/'+kind+'?path='+encodeURIComponent(path);
export async function pdfInfo(data,path,{signal,sha256}={}){
  if(data.offline){
    const file=data.files.find(row=>row.path===path), pdf=data.offline.pdfs[file?.sha256];
    if(sha256&&file?.sha256!==sha256)throw new Error('PDF 与当前论文记录的版本不一致。');
    if(!pdf)throw new Error('当前导出没有可读取的 PDF 页图。');
    return {pages:pdf.images.length,page_sizes:pdf.page_sizes,sha256:file.sha256};
  }
  const response=await fetch(pdfEndpoint(data,'pdf-info',path),{signal});
  const info=await response.json();
  if(!response.ok)throw new Error(info.error||'PDF 预览不可用');
  if(sha256&&info.sha256!==sha256)throw new Error('PDF 与当前论文记录的版本不一致。');
  return info;
}
export function pdfPageUrl(data,path,page,sha256){
  if(data.offline){
    const image=data.offline.pdfs[sha256]?.images[page-1];
    return image?'data:image/jpeg;base64,'+image:'';
  }
  return pdfEndpoint(data,'pdf-page',path)+'&page='+page+'&version='+encodeURIComponent(sha256);
}
export function showPDFError(element,data,path,error){
  element.innerHTML='<div class="notice">'+esc(error.message)+'</div>'+
    (data.offline?fileButton(path,'下载原 PDF'):
      '<a class="button secondary" target="_blank" rel="noopener" href="'+fileUrl(data,path)+'">打开原 PDF ↗</a>');
}
export async function pdfReader(element,data,path,title='PDF',initialPage=1,options={}){
  const current=()=>element.isConnected&&(!options.isCurrent||options.isCurrent());
  element.innerHTML='<div class="empty">正在读取 PDF 页数…</div>';
  try{
    const info=await pdfInfo(data,path,options);
    if(!current())return;
    const memoryKey=data.run.key+'/'+path;
    viewState.pdfPages??={};
    let page=Math.min(info.pages,Math.max(1,viewState.pdfPages[memoryKey]||initialPage));
    const img='<img alt="'+esc(title)+'第 '+page+' 页" loading="eager">';
    element.innerHTML='<div class="pdf-controls"><button class="button secondary small" data-page-previous aria-label="'+esc(title)+'上一页">←</button><label>第 <input type="number" min="1" max="'+info.pages+'" value="'+page+'" aria-label="'+esc(title)+'页码"> / '+info.pages+' 页</label><button class="button secondary small" data-page-next aria-label="'+esc(title)+'下一页">→</button><select aria-label="'+esc(title)+'缩放"><option value="100">适合宽度</option><option value="125">125%</option><option value="150">150%</option><option value="200">200%</option></select></div><div class="pdf-page" tabindex="0" aria-label="'+esc(title)+'页面">'+img+'<p class="notice" hidden>此页未能显示。可打开原 PDF 核对。</p></div>';
    const frame=element.querySelector('.pdf-page'),image=frame.querySelector('img'),input=element.querySelector('input');
    const failure=frame.querySelector('.notice');
    image.addEventListener('load',()=>{
      if(current())frame.removeAttribute('aria-busy');
    });
    image.addEventListener('error',()=>{
      if(!current())return;
      image.hidden=true;
      failure.hidden=false;
      frame.removeAttribute('aria-busy');
    });
    function show(n,silent=false){
      page=Math.min(info.pages,Math.max(1,Math.round(Number(n)||1)));viewState.pdfPages[memoryKey]=page;input.value=page;
      image.alt=title+'第 '+page+' 页（共 '+info.pages+' 页）';
      const url=pdfPageUrl(data,path,page,info.sha256);
      element.querySelector('[data-page-previous]').disabled=page===1;
      element.querySelector('[data-page-next]').disabled=page===info.pages;
      if(image.getAttribute('src')!==url||!failure.hidden){
        frame.scrollTop=0;
        frame.setAttribute('aria-busy','true');
        failure.hidden=true;
        image.hidden=false;
        image.src=url;
      }
      if(!silent)options.onPageChange?.(page);
    }
    input.addEventListener('change',()=>show(input.value));element.querySelector('[data-page-previous]').addEventListener('click',()=>show(page-1));element.querySelector('[data-page-next]').addEventListener('click',()=>show(page+1));
    viewState.pdfZoom??={};const zoom=element.querySelector('select');
    const resize=()=>{viewState.pdfZoom[memoryKey]=zoom.value;image.style.width=zoom.value+'%';image.style.maxWidth=zoom.value==='100'?'':'none';};zoom.value=viewState.pdfZoom[memoryKey]||'100';zoom.addEventListener('change',resize);resize();
    show(page,true);
    return {show:n=>show(n,true),get page(){return page;},pages:info.pages};
  }catch(error){if(current())showPDFError(element,data,path,error);}
}
