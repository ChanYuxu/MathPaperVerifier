import * as h from './common.js';
import {requirementTopic,textValue,writerVerificationSummary} from './research-view.js';
import {renderWriterEvidence} from './writer-evidence.js';
import {bindWriterMemory,writerMemoryPanel} from './writer-memory.js';
export function render(container,data){
  h.viewState.writerPages??={};
  const page=h.viewState.writerPages[data.run.key]??={mode:null,sync:false,search:'',status:'',owner:''};
  const d=data.role_data.delivery||{},files=data.role_data.delivered||{},requirements=d.requirements||[];
  const verification=typeof d.verification==='object'&&d.verification?
    '<div id="writer-verification-summary">'+h.detail('形式化核验',writerVerificationSummary(data))+'</div>'+
    '<details class="details"><summary>查看绑定的数学核验依据</summary><pre>'+h.esc(JSON.stringify(d.verification,null,2))+'</pre></details>':h.detail('数学核验',d.verification||'未记录');
  const passed=requirements.filter(i=>i.status==='passed').length,na=requirements.filter(i=>i.status==='not_applicable').length,pending=requirements.filter(i=>['unresolved','failed'].includes(i.status)).length;
  const pickWorking=type=>data.files.filter(f=>f.group==='working'&&f.path.endsWith('.pdf')&&f.path.includes('/'+type+'/')).sort((a,b)=>b.modified_ns-a.modified_ns)[0]?.path;
  const working={clean:pickWorking('clean'),marked:pickWorking('marked')};
  const mode=page.mode||(files['clean/main.pdf']?'delivery':'working');
  const clean=mode==='working'?working.clean:files['clean/main.pdf'],marked=mode==='working'?working.marked:files['marked/main.pdf'];
  const doc=(path,title)=>'<div class="pdf-card"><div class="pdf-card-head"><strong>'+h.esc(title)+'</strong>'+(path?h.fileButton(path,'放大查看'):'')+'</div>'+(path?'<div data-pdf-reader="'+h.esc(path)+'" data-pdf-title="'+h.esc(title)+'"></div>':h.empty('尚未生成对应 PDF。'))+'</div>';
  container.className='compact-workbench writer-workbench';
  const pendingItems=requirements.filter(i=>['unresolved','failed'].includes(i.status));
  const pendingHTML=pendingItems.map(i=>'<article class="research-action"><strong>'+h.esc(requirementTopic(i))+'</strong><p>'+h.esc(i.id==='W38'?(data.reviews.some(r=>r.subject_id===data.role_data.current_artifact&&r.verdict==='passed')?'当前稿件的独立交付审查已通过；作者批准仍待确认。':'尚待当前稿件的独立验收和作者批准。'):(textValue(i.remaining_action)||textValue(i.finding)||textValue(i.evidence)||'尚待核实').split('Remaining:').at(-1))+'</p></article>').join('');
  const diff=mode==='working'?data.files.filter(f=>f.group==='working'&&f.name==='changes.diff').sort((a,b)=>b.modified_ns-a.modified_ns)[0]?.path:files['changes.diff'];
  const fileActions=(files['clean/main.tex']?h.fileButton(files['clean/main.tex'],'清稿源码'):'')+(files['marked/main.tex']?h.fileButton(files['marked/main.tex'],'标注源码'):'')+(files['review/report.pdf']?h.fileButton(files['review/report.pdf'],'审查报告'):'');
  container.innerHTML='<section class="compact-manuscript"><h2>'+h.esc(d.title||'当前论文')+'</h2><div class="compact-status"><span>'+ (mode==='working'?'工作稿预览 · 未验收':'交付稿')+'</span><span>交付稿贡献核查：'+h.esc(d.priority?.status==='unresolved'?'待核实':h.label(d.priority?.status||'pending'))+'</span><span>交付稿作者批准：'+h.esc(h.label(d.author_approval||'pending'))+'</span></div></section>'+
    (pendingItems.length?h.disclosure('待处理事项（'+pendingItems.length+'）',pendingHTML,'writer-pending-details',pendingItems.some(i=>i.status==='failed')):'')+
    '<section class="panel" aria-label="稿件对照"><div class="panel-body"><div class="toolbar"><div class="filters"><select id="writer-preview-mode" aria-label="选择稿件预览版本"><option value="delivery" '+(mode==='delivery'?'selected':'')+'>已冻结稿件版本</option><option value="working" '+(mode==='working'?'selected':'')+'>最新工作稿 · 未验收</option></select><label class="sync-pages"><input type="checkbox" id="writer-sync-pages" '+(page.sync?'checked':'')+'> 同页号联动</label></div>'+(fileActions?'<details class="inline-file-details"><summary>文件与报告</summary><div class="flex">'+fileActions+'</div></details>':'')+'</div>'+(mode==='working'?'<div class="notice">当前显示可变工作稿。独立审查与最终交付只适用于其各自绑定的文件版本。</div>':data.role_data.current_is_exported===false?'<div class="notice">当前是新冻结检查点，尚未交付验收；旧版审查不自动适用。</div>':'')+(clean||marked?'<div class="pdf-grid">'+(clean?doc(clean,'论文清稿'):'')+(marked?doc(marked,'修改标注稿'):'')+'</div>'+(!clean?'<p class="note">此版本尚未生成清稿。</p>':!marked?'<p class="note">此版本尚未生成标注稿。</p>':''):h.empty('此版本尚未生成稿件 PDF。'))+'</div></section>'+
    h.disclosure('交付稿的文章结论与证明依据','<div id="writer-claim-evidence"></div>','writer-evidence-details')+
    writerMemoryPanel()+
    (diff?h.disclosure('当前修改','<div id="writer-diff"><div class="empty">正在读取修改差异…</div></div>','writer-diff-details'):'')+
    h.disclosure('交付与审查范围',h.detail('数学范围',textValue(d.mathematical_scope)||'未记录')+h.detail('贡献判断',d.priority?.evidence||'暂无完整贡献核查记录。')+verification+'<div class="pill-row">'+h.pill(d.author_approval||'pending')+'<span class="pill">投稿状态：'+(d.submission_ready===true?'已记录就绪':'尚未就绪')+'</span></div>'+(d.typos?.length?'<details class="details"><summary>文字与排版意见</summary><div class="prose small">'+h.esc(JSON.stringify(d.typos,null,2))+'</div></details>':''),'writer-boundary-details')+
    h.disclosure('完整写作检查（'+passed+' / '+requirements.length+' 通过 · '+na+' 不适用）','<div class="requirement-quick-links"><strong>待处理 '+pending+' 项</strong>'+pendingItems.map(i=>'<button class="button secondary small" data-requirement-jump="'+h.esc(i.id)+'">'+h.esc(requirementTopic(i))+'</button>').join('')+'</div><div class="toolbar"><input id="requirement-search" class="search" placeholder="搜索要求、证据或编号…" aria-label="搜索写作要求"><div class="filters"><select id="requirement-status" aria-label="筛选写作要求状态"><option value="">全部状态</option><option value="passed">已通过</option><option value="unresolved">待确认</option><option value="failed">未通过</option><option value="not_applicable">不适用</option></select><select id="requirement-owner" aria-label="筛选写作要求范围"><option value="">全部范围</option><option value="manuscript">稿件</option><option value="host">执行记录</option><option value="delivery">交付</option></select><button id="clear-requirement-filters" class="button secondary small">清除筛选</button></div></div><div id="requirement-match-count" class="result-summary"></div>'+
      (requirements.length?'<div class="table-wrap"><table><thead><tr><th>要求</th><th>内容</th><th>状态</th><th>证据</th></tr></thead><tbody>'+requirements.map(i=>'<tr data-requirement-row data-id="'+h.esc(i.id)+'" data-status="'+h.esc(i.status)+'" data-owner="'+h.esc(i.owner)+'"><td><strong>'+h.esc(i.id)+'</strong><div class="muted">'+h.esc(({manuscript:'稿件',host:'执行记录',delivery:'交付'})[i.owner]||i.owner)+'</div></td><td>'+h.esc(i.source_requirement||i.requirement||i.topic)+'</td><td>'+h.pill(i.status)+'</td><td>'+h.esc(textValue(i.evidence))+'</td></tr>').join('')+'</tbody></table></div>':h.empty('尚未保存写作要求评估。')),'writer-requirement-details');
  h.bindDisclosures(container,page);
  bindWriterMemory(container);
  document.getElementById('writer-preview-mode').addEventListener('change',e=>{page.mode=e.target.value;render(container,data);});
  const readers=[];let linkedPage=null;
  const synchronize=(number,source)=>{linkedPage=number;if(page.sync)readers.forEach(r=>{if(r.element!==source)r.controller.show(number);});};
  container.querySelectorAll('[data-pdf-reader]').forEach(async el=>{const controller=await h.pdfReader(el,data,el.dataset.pdfReader,el.dataset.pdfTitle,1,{onPageChange:n=>synchronize(n,el)});if(!controller||!el.isConnected)return;readers.push({element:el,controller});if(page.sync){if(linkedPage===null)linkedPage=controller.page;else controller.show(linkedPage);}});
  document.getElementById('writer-sync-pages').addEventListener('change',e=>{page.sync=e.target.checked;if(page.sync&&readers.length)synchronize(readers[0].controller.page,readers[0].element);});
  const search=document.getElementById('requirement-search'),status=document.getElementById('requirement-status'),owner=document.getElementById('requirement-owner');
  search.value=page.search;status.value=page.status;owner.value=page.owner;
  const filter=()=>{Object.assign(page,{search:search.value,status:status.value,owner:owner.value});const q=search.value.toLowerCase();let count=0;container.querySelectorAll('[data-requirement-row]').forEach(row=>{row.hidden=!(row.textContent.toLowerCase().includes(q)&&(!status.value||row.dataset.status===status.value)&&(!owner.value||row.dataset.owner===owner.value));if(!row.hidden)count++;});container.querySelector('#requirement-match-count').textContent=count+' / '+requirements.length+' 项要求匹配';};
  search.addEventListener('input',filter);status.addEventListener('change',filter);owner.addEventListener('change',filter);
  container.querySelector('#clear-requirement-filters').addEventListener('click',()=>{search.value='';status.value='';owner.value='';filter();});
  container.querySelectorAll('[data-requirement-jump]').forEach(b=>b.addEventListener('click',()=>{container.querySelector('#writer-requirement-details').open=true;search.value=b.dataset.requirementJump;status.value='';owner.value='';filter();const row=[...container.querySelectorAll('[data-requirement-row]')].find(r=>r.dataset.id===b.dataset.requirementJump);row?.scrollIntoView({block:'center',behavior:'instant'});}));filter();
  renderWriterEvidence(container.querySelector('#writer-claim-evidence'),data,{onAssessment:evidence=>{
    const summary=container.querySelector('#writer-verification-summary');
    if(summary?.isConnected)summary.innerHTML=h.detail('形式化核验',writerVerificationSummary(data,evidence));
  }});

  const diffBox=container.querySelector('#writer-diff');
  if(diff)fetch('/api/runs/'+data.run.key+'/text?path='+encodeURIComponent(diff)).then(r=>r.json()).then(j=>{if(!diffBox.isConnected)return;const lines=(j.text||'').split('\n'),added=lines.filter(l=>l.startsWith('+')&&!l.startsWith('+++')).length,removed=lines.filter(l=>l.startsWith('-')&&!l.startsWith('---')).length;diffBox.innerHTML='<div class="diff-summary"><span>'+ (mode==='working'?'工作稿差异 · 未验收':'冻结版本的实际差异')+'</span><strong class="added">+'+added+'</strong><strong class="removed">−'+removed+'</strong></div>'+(j.truncated?'<div class="notice">当前差异预览已截断，行数只统计显示部分。完整内容见原始文件。</div>':'')+h.fileButton(diff,'查看完整差异')+h.technical('展开逐行差异','<pre>'+h.diffHTML(j.text||j.error||'暂无差异内容。')+'</pre>');}).catch(e=>{if(diffBox.isConnected)diffBox.textContent=e.message;});
  else if(diffBox)diffBox.innerHTML=h.empty('尚未保存修改差异。');
}

export function update(container){
  container?.querySelector('#writer-author-memory')?.refreshAuthorMemory?.();
}
