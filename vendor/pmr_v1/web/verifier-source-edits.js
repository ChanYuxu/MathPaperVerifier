import * as h from './common.js';
import {nodeName} from './research-view.js';

const schema = 'pmr-verifier-source-edit/1';
const kinds = {comment:'批注',mapping:'更正 PDF–Lean 对应',dependency:'补登记依赖',revision:'修订建议'};
const judgments = {anchor:'原文位置与编辑范围',statement:'原文陈述与 Lean 接口',proof:'原文推理与 Lean 证明对应',
  mapping:'原文、PDF 页和 Lean 行的对应',dependency:'依赖的数学角色与受影响路径',repair:'修订原文及其 Lean 证据',
  lean:'当前版本的 Lean 回执与覆盖范围'};
const partLabel = part => part === 'proof' ? '证明' : '陈述';
const sourceLabel = span => span ? [span.file, span.page ? 'PDF 第 '+span.page+' 页' : span.line ? '第 '+span.line+' 行' : null,
  span.sha256?.slice(0,12)].filter(Boolean).join(' · ') : '';

export function sourceEditButton(data, node, {part, step, label = '审查编辑'} = {}) {
  if (!data.role_data.subject_sha256 || !node) return '';
  return '<button type="button" class="button secondary small" data-source-edit="'+h.esc(node)+'"'+
    (part ? ' data-edit-part="'+h.esc(part)+'"':'')+(step ? ' data-edit-step="'+h.esc(step)+'"':'')+'>'+h.esc(label)+'</button>';
}

function download(value, filename) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'}));
  Object.assign(document.createElement('a'), {href:url,download:filename}).click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
}

function recordStatus(row) {
  const result = row.outcome;
  if (!result) return '待复核';
  if (result.status === 'interim') return '新版本待验收';
  return result.resolution === 'dismissed' ? '已独立复核 · 保留原记录' : '已独立复核 · 已采纳';
}

function recordHTML(row) {
  const value = row.request, plan = row.review_plan;
  const scope = [partLabel(value.part),value.step].filter(Boolean).join(' · ');
  const changes = value.kind === 'mapping' ? 'PDF 第 '+row.mapping.pdf.page+' 页 · '+row.mapping.lean.declaration+
    ' · '+row.mapping.lean.file+' L'+row.mapping.lean.start_line+'–'+row.mapping.lean.end_line
    : value.kind === 'dependency' ? partLabel(value.part)+'依赖 '+value.change.requires
      : value.kind === 'revision' ? value.change.replacement : '';
  return `<details class="details source-edit-record" open><summary>${h.esc(kinds[value.kind]+' · '+scope+' · '+recordStatus(row))}</summary>
    <p class="note">${h.esc(row.id+' · '+value.subject_id)}</p><p class="note">${h.esc(sourceLabel(row.source))}</p>
    <p class="source-edit-text">${h.esc(value.reason)}</p>
    ${changes?'<p class="source-edit-text">'+h.esc(changes)+'</p>':''}
    <p class="note">复核入口第 ${h.esc(plan.return_to)} 步 · 涉及 ${plan.affected.length} 项陈述或证明</p>
    <ul>${Object.keys(plan.judgments).map(key=>'<li>'+h.esc(judgments[key]||plan.judgments[key])+'</li>').join('')}</ul>
    <details class="details"><summary>受影响条目与路径</summary>
    ${plan.conservative?'<p class="note">原图的依赖类型或覆盖不完整，按保守范围复核。</p>':''}
    <ul>${plan.affected.map(item=>'<li>'+h.esc(item.node+' · '+partLabel(item.dimension))+
      (item.path?.length>1?' <small>'+h.esc(item.path.map(([node,part])=>node+' '+partLabel(part)).join(' → '))+'</small>':'')+'</li>').join('')}</ul></details>
    ${row.outcome?.issue?'<p class="note">'+h.esc(row.outcome.issue)+'</p>':''}
    ${row.outcome?.receipt?'<p class="note">验收回执 '+h.esc(row.outcome.receipt)+'</p>':''}
    <div class="flex">${row.path?h.fileButton(row.path,'记录 JSON'):''}
    ${row.outcome?.receipt_path?h.fileButton(row.outcome.receipt_path,'验收回执'):''}
    ${row.path&&!row.offline?'<button type="button" class="button secondary small" data-source-edit-draft="'+h.esc(row.id)+'">下载复核草稿</button>':''}</div></details>`;
}

async function jsonResponse(url, options) {
  const response = await fetch(url,options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || '审查编辑服务暂不可用。');
  return value;
}

function openEditor(context, selection) {
  const {data,nodes,reader} = context;
  const node = nodes.find(item=>item.id===selection.node);
  if (!node || node.context || document.getElementById('verifier-source-edit')) return;
  const role = data.role_data, display = node.display || {};
  const evidence = role.source_evidence, proof = evidence?.proofs?.[node.id];
  const locations = [{part:'statement',label:'原文陈述',span:evidence?.statements?.[node.id]?.[0]}];
  if (proof?.status === 'written' && proof.spans?.length || node.source_proof_byte_span) locations.push({
    part:'proof',label:'原文证明',span:proof?.spans?.[0]});
  for (const [step, item] of Object.entries(proof?.steps||{})) locations.push({
    part:'proof',step,label:step+' · '+item.claim,span:item.source,lean:item.lean?.[0]});
  const target = Math.max(0,locations.findIndex(item=>selection.step?item.step===selection.step:
    item.part===(selection.part || reader.part) && !item.step));
  const modules = data.presentation?.lean_project?.modules||[];
  const options = nodes.filter(item=>!item.context&&item.id!==node.id);
  const api = '/api/runs/'+encodeURIComponent(data.run.key);
  const offline = Boolean(data.offline);
  const dialog = document.createElement('dialog');
  dialog.id = 'verifier-source-edit';
  dialog.setAttribute('aria-labelledby','verifier-source-edit-heading');
  dialog.innerHTML = `<div class="dialog-head"><div><h2 id="verifier-source-edit-heading">审查编辑</h2>
    <p class="note">${h.esc(nodeName(node)+' · '+node.id)}</p></div>
    <button type="button" class="button secondary small" data-edit-close>关闭</button></div>
    <div class="source-edit-body"><form>
    <div class="source-edit-grid"><label>原文位置<select data-edit-location>${locations.map((item,index)=>
      '<option value="'+index+'">'+h.esc(item.label)+'</option>').join('')}</select></label>
    <label>编辑类型<select data-edit-kind>${Object.entries(kinds).map(([kind,label])=>
      '<option value="'+kind+'">'+label+'</option>').join('')}</select></label></div>
    <p class="note" data-edit-anchor></p><blockquote data-edit-excerpt></blockquote>
    <fieldset data-edit-fields="mapping" hidden><legend>拟更正的对应</legend>
      <div class="source-edit-grid"><label>PDF 物理页<input data-edit-page type="number" min="1" required></label>
      <label>Lean 文件<input data-edit-file list="verifier-edit-modules" required></label>
      <label>Lean 声明<input data-edit-declaration required></label>
      <label>Lean 起始行<input data-edit-start type="number" min="1" required></label>
      <label>Lean 结束行<input data-edit-end type="number" min="1" required></label></div>
      <datalist id="verifier-edit-modules">${modules.map(module=>'<option value="'+h.esc(module.file)+'"></option>').join('')}</datalist>
    </fieldset>
    <fieldset data-edit-fields="dependency" hidden><legend>拟补充的前置条目</legend><label>依赖条目
      <select data-edit-dependency required><option value="">选择条目</option>${options.map(item=>'<option value="'+
        h.esc(item.id)+'">'+h.esc(nodeName(item)+' · '+item.id)+'</option>').join('')}</select></label></fieldset>
    <fieldset data-edit-fields="revision" hidden><legend>拟修订的原文</legend>
      <label>替换文本<textarea rows="4" data-edit-replacement required></textarea></label></fieldset>
    <label class="source-edit-reason">批注或修改依据<textarea rows="3" data-edit-reason required></textarea></label>
    <div class="flex"><button class="button small" type="submit">${offline?'下载审查编辑 JSON':'提交审查编辑'}</button>
    ${offline?'':'<button class="button secondary small" type="button" data-edit-import>导入离线编辑</button><input type="file" accept=".json,application/json" data-edit-upload hidden>'}</div>
    <p class="note" role="status" data-edit-status></p></form>
    <section data-edit-history aria-label="本条目的审查记录"></section></div>`;
  const field = name => dialog.querySelector('[data-edit-'+name+']');
  const form = dialog.querySelector('form'), location = field('location'), kind = field('kind');
  const status = field('status'), history = field('history'), submit = form.querySelector('[type="submit"]');
  location.value = String(target);
  field('reason').value = selection.reason || '';
  let previous, requestId, saving = false, rows = [];

  function showLocation() {
    const selected = locations[Number(location.value)];
    const source = selected.span;
    field('anchor').textContent = sourceLabel(source) || node.source_locator || partLabel(selected.part);
    const excerpt = source?.text || (selected.part==='statement' ? display.tex : node.source_proof_excerpt_tex);
    field('excerpt').textContent = excerpt || '提交时将从冻结报告读取原文范围。';
    const snippet = display.snippets?.find(item=>item.declaration===reader.declaration) || display.snippets?.[0];
    const declaration = selected.lean?.name || reader.declaration || snippet?.declaration || '';
    field('declaration').value = declaration;
    field('file').value = selected.lean?.source?.file || node.lean_sources?.[declaration]?.file || reader.module || '';
    const line = selected.lean?.source?.line;
    const currentLines = reader.lines || [snippet?.start_line,snippet?.end_line];
    field('start').value = line || currentLines[0] || '';
    field('end').value = line ? line+Math.max(0,(selected.lean.source.text||'').trimEnd().split('\n').length-1) : currentLines[1] || '';
    field('page').value = (source?.page || (context.pdfPage && locations[Number(location.value)]?.part===reader.part
      ? context.pdfPage : display.page)) || '';
  }
  function showKind() {
    for (const group of dialog.querySelectorAll('[data-edit-fields]')) {
      group.hidden = group.dataset.editFields !== kind.value;
      group.disabled = group.hidden;
    }
  }
  function showHistory() {
    history.innerHTML = rows.map(recordHTML).join('');
  }
  function payload() {
    const selected = locations[Number(location.value)];
    const value = {schema_version:schema,run_id:data.run.id??data.run.key,subject_id:role.current_artifact,
      subject_sha256:role.subject_sha256,node:node.id,part:selected.part,step:selected.step??null,
      kind:kind.value,reason:field('reason').value.trim(),change:{}};
    if (kind.value === 'mapping') {
      const pdf = selected.span?.page ? selected.span.file_sha256 : display.pdf_sha256;
      if (!pdf) throw new Error('当前条目没有绑定的 PDF。');
      value.change = {pdf_sha256:pdf,page:field('page').valueAsNumber,file:field('file').value.trim(),
        declaration:field('declaration').value.trim(),start_line:field('start').valueAsNumber,end_line:field('end').valueAsNumber};
    } else if (kind.value === 'dependency') {
      value.change = {requires:field('dependency').value};
    } else if (kind.value === 'revision') {
      value.change = {replacement:field('replacement').value};
    }
    const fingerprint = JSON.stringify(value);
    if (fingerprint !== previous) {
      previous = fingerprint;
      requestId = crypto.randomUUID();
    }
    return {...value,request_id:requestId};
  }
  async function send(value) {
    if (saving) return;
    if (offline) {
      download(value,'verifier-source-edit.json');
      status.textContent = '已下载带版本和条目绑定的提案。可在对应工作台导入。';
      return;
    }
    if (value?.node !== node.id) throw new Error('请在编辑所绑定的条目下导入。');
    saving = submit.disabled = true;
    try {
      const row = await jsonResponse(api+'/source-edits',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(value)});
      rows = [{...row,path:'artifacts/'+row.id+'/source-edit.json'},...rows.filter(item=>item.id!==row.id)];
      showHistory();
      status.textContent = '已提交 '+row.id+' · 待复核';
    } finally {
      saving = submit.disabled = false;
    }
  }
  location.addEventListener('change',showLocation);
  kind.addEventListener('change',showKind);
  field('close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    try { await send(payload()); } catch(error) { status.textContent = error.message; }
  });
  const upload = field('upload');
  field('import')?.addEventListener('click',()=>upload.click());
  upload?.addEventListener('change',async ()=>{
    const file = upload.files[0];
    upload.value = '';
    if (!file) return;
    try { await send(JSON.parse(await file.text())); } catch(error) { status.textContent = error.message; }
  });
  history.addEventListener('click',async event=>{
    const control = event.target.closest('[data-source-edit-draft]');
    if (!control) return;
    try {
      const edit = control.dataset.sourceEditDraft;
      download(await jsonResponse(api+'/source-edit-draft?'+new URLSearchParams({edit})), edit+'-report-draft.json');
    } catch(error) { status.textContent = error.message; }
  });
  showLocation();
  showKind();
  document.body.append(dialog);
  dialog.showModal();
  if (offline) {
    rows = (role.source_edit_records||[]).filter(row=>row.request.node===node.id).map(row=>({...row,offline:true}));
    showHistory();
  } else {
    jsonResponse(api+'/source-edits?'+new URLSearchParams({node:node.id})).then(value=>{
      if (!dialog.isConnected) return;
      rows = [...rows,...value.edits.filter(row=>!rows.some(saved=>saved.id===row.id))];
      showHistory();
    }).catch(error=>{if(dialog.isConnected&&!status.textContent)status.textContent=error.message;});
  }
}

export function mountSourceEditControls(container,getContext) {
  container.pmrSourceEditContext = getContext;
  if (!container.pmrSourceEditBound) {
    container.pmrSourceEditBound = true;
    container.addEventListener('click',event=>{
      const button = event.target.closest('[data-source-edit]');
      if (button) openEditor(container.pmrSourceEditContext(),{node:button.dataset.sourceEdit,
        part:button.dataset.editPart,step:button.dataset.editStep});
    });
  }
  return selection => openEditor(container.pmrSourceEditContext(),selection);
}
