import * as h from './common.js';
import {sourceReview} from './verifier-evidence.js';

export function nodeVerification(data,node){
  const structured=Boolean(data.role_data.report?.source_registry),agent=sourceReview(data);
  const workflow=data.role_data.interface_workflow===true, phase=data.role_data.interfaces?.[node.id];
  const definitionReview=agent.definitions?.[node.id];
  const display=node.display||{},snippets=display.snippets||[],definition=node.kind==='definition',
    code=display.declarations_complete===true&&snippets.length>0&&snippets.every(s=>!s.placeholders),
    complete=code&&['proved','defined'].includes(node.formal_status),
    mainComplete=complete||['awaiting_review','needs_review','accepted'].includes(phase?.statement),
    semantic=workflow?phase?.statement==='accepted':complete&&node.formal_evidence_complete&&node.statement_fidelity==='passed'&&node.model_fidelity==='passed'&&
      (!structured||!definition||node.numbered!==false||definitionReview?.decision==='consistent'),
    badSemantic=workflow?[phase?.direct,phase?.round_trip].includes('different'):definitionReview?.decision==='different'||
      ['failed','rejected','invalid'].some(s=>[node.statement_fidelity,node.model_fidelity].includes(s));
  const proofSnippets=snippets.filter(s=>['theorem','lemma'].includes(s.kind));
  const refuted=phase?.proof==='refuted'||(data.assessment?.refuted_nodes||[]).includes(node.id);
  const proofComplete=phase?.proof==='complete'||refuted||
    complete&&proofSnippets.length>0&&proofSnippets.every(s=>s.has_proof??Boolean(s.proof?.trim()));
  const ids=new Set(Object.values(node.commands||{}));
  const compiledPath=snippet=>{
    if(snippet.path.includes('lean-project/'))return snippet.path.split('lean-project/').at(-1);
    const binding=node.lean_sources?.[snippet.declaration];
    if(binding?.sha256===snippet.sha256&&typeof binding.file==='string'&&snippet.path.endsWith('/'+binding.file))
      return binding.file;
    const file=node.proof_file;
    return typeof file==='string'&&!file.startsWith('/')&&!file.split('/').some(p=>!p||p==='.'||p==='..')&&
      snippet.sha256===node.proof_sha256&&(snippet.path===file||snippet.path.endsWith('/'+file))?file:null;
  };
  const compiled=data.role_data.compiled_project_sources||{};
  const built=phase?.proof==='complete'||refuted||code&&snippets.every(snippet=>{
    if(Object.hasOwn(compiled,snippet.path)&&compiled[snippet.path]===snippet.sha256)return true;
    if(workflow)return false;
    const file=compiledPath(snippet);
    return file&&data.commands.some(c=>ids.has(c.id)&&c.exit_code===0&&
      ['lean-build','lean-clean-build','lean-project-build','lean-kernel-replay'].includes(c.kind)&&
      Object.entries(c.unchanged_sources||c.after||{}).some(([path,hash])=>
        hash===snippet.sha256&&path.endsWith('/'+file)&&(c.unchanged_sources||c.before?.[path]===hash)));
  });
  const record=node.lean_proof_fidelity,review=record&&data.reviews.find(r=>r.id===record.review_id&&r.subject_id===data.role_data.current_artifact&&r.verdict==='passed');
  const names=node.lean_declarations,types=node.expanded_type_fingerprints||{};
  const legacyTypesComplete=Array.isArray(names)&&names.length>0&&new Set(names).size===names.length&&
    Object.keys(types).length===names.length&&snippets.every(s=>names.includes(s.declaration))&&
    names.every(name=>typeof name==='string'&&name.trim()&&typeof types[name]==='string'&&types[name].trim()&&
      record?.type_fingerprints?.[name]===types[name]);
  const proofReviewed=proofComplete&&node.formal_evidence_complete&&review&&
    Array.isArray(review.checked_items)&&review.checked_items.includes(node.id+':lean-proof-correspondence')&&
    record.source_sha256===node.source_sha256&&record.proof_sha256===node.proof_sha256&&
    snippets.every(s=>record.lean_sources?.[s.path]===s.sha256)&&
    legacyTypesComplete;
  const semanticReview=data.reviews.find(r=>r.id===node.review_id&&r.subject_id===node.packet_id&&r.verdict==='passed');
  const rows=semanticReview?.proof_correspondence?.filter(r=>r.id===node.id)||[];
  const correspondence=rows.length===1&&rows.find(r=>
    r.source_sha256===node.source_sha256&&r.source_excerpt_sha256===node.source_excerpt_sha256&&
    Array.isArray(r.declarations)&&r.declarations.length===(node.lean_declarations||[]).length&&
    new Set(r.declarations.map(d=>d.lean_name)).size===r.declarations.length&&
    r.declarations.every(d=>(node.lean_declarations||[]).includes(d.lean_name)&&
      typeof d.expanded_type_fingerprint==='string'&&d.expanded_type_fingerprint.trim()&&
      node.expanded_type_fingerprints?.[d.lean_name]===d.expanded_type_fingerprint)&&
    snippets.every(s=>r.declarations.some(d=>d.lean_name===s.declaration&&d.source_sha256===s.sha256&&
      typeof d.source_file==='string'&&!d.source_file.startsWith('/')&&!d.source_file.split('/').some(p=>!p||p==='.'||p==='..')&&
      (s.path===d.source_file||s.path.endsWith('/'+d.source_file)))));
  const registryRoute=agent.proofs?.[node.id];
  const reviewedRoute=proofComplete&&(node.formal_evidence_complete||structured&&built)&&
    (structured?registryRoute?.decision:correspondence?.status);
  const legacyReviewed=!structured&&rows.length===0&&proofReviewed;
  const faithful=reviewedRoute==='faithful'||legacyReviewed&&record.status==='passed';
  const differentRoute=reviewedRoute==='different_valid_route';
  const noWrittenProof=reviewedRoute==='not_in_manuscript';
  const routeDiff=reviewedRoute==='failed'||legacyReviewed&&record.status==='failed';
  const knownProofError=['invalid','major_gap'].includes(node.proof_state);
  const routeState=refuted||routeDiff||knownProofError&&!differentRoute?'failed':faithful?'passed':'pending';
  const routeOutcome=refuted?'refuted':routeState==='pending'&&differentRoute?'alternate':
    routeState==='pending'&&noWrittenProof?'no-original':routeState;
  const item=(key,label,state,value,reason,outcome=state)=>({key,label,state,value,reason,outcome});
  return {
    subject:[item('code','形式化代码',mainComplete?'passed':'pending',mainComplete?'已完成':phase?.statement==='stale'?'待核对版本':'待完成','读取当前绑定的实际 Lean 声明，检查是否齐全及有无占位。'),
      item('semantic','语义一致性',badSemantic?'failed':semantic?'passed':'pending',badSemantic?'存在差异':semantic?'已审查一致':'待审查',
        workflow?'独立审查包括原文对照 Lean，以及原文对照 Lean 反译。':definitionReview?.reason||'合并检查数学对象、定义、假设与结论是否与对应原文一致。')],
    proof:definition||node.context?[]:[item('proof-code',refuted?'反驳代码':'证明代码',proofComplete?'passed':'pending',proofComplete?'已完成':'待完成','显示实际证明体及其映射声明。',refuted?'refuted':undefined),
      item('compile','编译',built?'passed':'pending',built?'已通过':'待验证','构建回执必须绑定这里显示的全部 Lean 源文件哈希。'),
      item('proof-semantic','与原文证明语义',routeState,
        refuted?'有 Lean 反驳':differentRoute?'不同有效路线':noWrittenProof?'原文未展开证明':routeDiff?'存在差异':knownProofError?'原证明需修复':faithful?'已审查一致':'待核对',
        (structured?registryRoute?.reason:correspondence?.reason)||'原文证明正确性和 Lean 证明的对应情况分别审查。',routeOutcome)]
  };
}

export function originalStatementText(node){
  const tex=node.display?.tex;
  return typeof tex==='string'&&tex.trim()?tex:'尚无可读取的原文摘录。';
}

export function verificationCards(data,node){
  if(node.context)return '<p class="note">背景材料，不作为待证明的命题。</p>';
  const sections=node.verification||nodeVerification(data,node),group=(title,items)=>'<section class="formal-check-group"><h4>'+title+'</h4><div class="formal-check-grid" style="--check-count:'+items.length+'">'+items.map(c=>'<div class="formal-check '+c.state+'" data-formal-check="'+c.key+'" title="'+h.esc(c.reason)+'"><span>'+h.esc(c.label)+'</span><strong><i aria-hidden="true">'+(c.state==='passed'?'✓':c.state==='failed'?'×':'◷')+'</i>'+h.esc(c.value)+'</strong></div>').join('')+'</div></section>';
  const evidence=data.role_data.interfaces?.[node.id];
  const verdict=value=>({consistent:'一致',different:'存在差异',unresolved:'待确定'})[value]||'待审查';
  const review=evidence?.review_path
    ? '<details class="details"><summary>主干反译与复核</summary><p class="note">原文与 Lean '+verdict(evidence.direct)+' · 原文与反译 '+verdict(evidence.round_trip)+'</p>'+
      h.fileButton(evidence.translation_path,'查看自然语言反译')+h.fileButton(evidence.review_path,'查看独立审查')+'</details>'
    : '';
  return '<div class="node-verification-cards">'+group(node.kind==='definition'?'定义':'命题主干',sections.subject)+(sections.proof.length?group('证明',sections.proof):'')+review+'</div>';
}

export function leanCode(node, sourceButton = snippet=>h.fileButton(snippet.path,'源文件')){
  const view=node.display||{},snippets=view.snippets||[];
  const block=(s,body,label)=>'<article class="lean-snippet"><div class="lean-snippet-head"><code>'+h.esc(s.declaration)+'</code><span>'+label+' · L'+s.start_line+'–'+s.end_line+'</span>'+sourceButton(s)+'</div><pre tabindex="0" aria-label="'+h.esc(s.declaration+' '+label)+'"><code>'+h.esc(body)+'</code></pre></article>';
  const supporting=view.supporting_snippets||[],checked=view.supplemental_snippets||[],
    checkedCode=checked.length?'<details class="details" open><summary>补充 Lean 已编译（'+checked.length+'）</summary>'+
      checked.map(s=>block(s,s.code,'补充 Lean 声明')).join('')+'</details>':'',
    extra=supporting.length?
    '<details class="details"><summary>对应的辅助声明（'+supporting.length+'）</summary>'+supporting.map(s=>block(s,s.code,'辅助声明')).join('')+'</details>':'';
  if(!snippets.length)return checkedCode||h.empty('尚无与当前节点绑定的 Lean 源码片段。');
  if(node.kind==='definition')return checkedCode+snippets.map(s=>block(s,s.code,'定义代码')).join('')+extra;
  const statements=snippets.map(s=>block(s,s.statement,'命题主干')).join(''),proofs=snippets.filter(s=>s.proof).map(s=>block(s,s.proof,'证明代码')).join('');
  return checkedCode+'<div class="lean-code-part"><h5>命题主干</h5>'+statements+'</div>'+(proofs?'<div class="lean-code-part"><h5>证明</h5>'+proofs+'</div>':'')+extra;
}

export async function mountNodeCode(container,data,node,jump,signal){
  const version=node.display?.snippet_version;
  if(data.offline||!version||!(node.display.snippets?.length||node.display.supplemental_snippets?.length)){container.innerHTML=leanCode(node,jump);return;}
  container.innerHTML=h.empty('正在读取当前节点的 Lean 代码…');
  try{
    const query=new URLSearchParams({node:node.id,version});
    const response=await fetch('/api/runs/'+encodeURIComponent(data.run.key)+'/node-source?'+query,{cache:'no-store',signal});
    const result=await response.json();
    if(!container.isConnected||signal.aborted)return;
    if(!response.ok||result.version!==version)throw new Error(result.error||'Lean 源码版本已变化。');
    container.innerHTML=leanCode({...node,display:{...node.display,...result}},jump);
  }catch(error){
    if(container.isConnected&&!signal.aborted)container.innerHTML=h.empty('无法读取此版本的 Lean 代码。'+error.message);
  }
}

export function statementHTML(data,node){
  const view=node.display||{};
  const excerpt=()=>'<div class="prose" id="node-statement"></div>'+(view.paper_item?'<p class="note">此条为未编号正文，或尚无可定位的 PDF 片段；下方保留对应原文内容。</p>':'<p class="note">原始候选中的辅助项，无独立的论文 PDF 编号。</p>');
  if(!view.regions?.length)return excerpt();
  if(data.offline){
    const images=view.regions.map(region=>{
      const [width,height]=region.page_size||[],[x,y,cropWidth,cropHeight]=region.box||[];
      const src=h.pdfPageUrl(data,view.pdf_file,region.page,view.pdf_sha256);
      if(!src||![width,height,x,y,cropWidth,cropHeight].every(Number.isFinite)||
        width<=0||height<=0||cropWidth<=0||cropHeight<=0)return '';
      return '<svg viewBox="'+[x,y,cropWidth,cropHeight].join(' ')+'" role="img" aria-label="'+
        h.esc(view.title+' · PDF 第 '+region.page+' 页原文')+'"><image href="'+
        src+'" width="'+width+'" height="'+height+'" preserveAspectRatio="none"/></svg>';
    });
    return images.every(Boolean)?'<div id="node-statement" class="pdf-statement">'+images.join('')+'</div>':excerpt();
  }
  const base='/api/runs/'+encodeURIComponent(data.run.key)+'/node-statement-image?node='+encodeURIComponent(node.id)+'&version='+encodeURIComponent(view.pdf_sha256);
  return '<div id="node-statement" class="pdf-statement" aria-label="'+h.esc(view.title+' PDF 原文陈述')+'">'+view.regions.map((r,i)=>'<img src="'+base+'&part='+i+'" alt="'+h.esc(view.title+' · PDF 第 '+r.page+' 页原文')+'">').join('')+'</div>';
}
