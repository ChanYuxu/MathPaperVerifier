import * as h from './common.js';
import {mountGraph} from './graph.js';
import {nodeName, sourceTexOptions, textValue} from './research-view.js';
import {phaseName} from './node-model.js';
import {mountNodeCode, originalStatementText, statementHTML, verificationCards} from './verifier-source.js';
import {fileTree} from './run-files.js';
import {reviewCard} from './run-reviews.js';
import {continuousPDF} from './verifier-pdf.js';
import {mountComparisonSplit} from './verifier-split.js';
import {contractReportHTML,manuscriptFindingsHTML,originalProofFocus,registeredDetails,spanLocation} from './verifier-evidence.js';
import {renderLiterature} from './verifier-literature.js';
import {reviewNoteHTML} from './verifier-annotations.js';
import {sourceEditButton} from './verifier-source-edits.js';
import {reportChecks} from './verifier-overview.js';

const modulesFor = data => data.presentation?.lean_project?.modules || [];
const button = (label,key,value='') => '<button type="button" class="button secondary small" data-'+key+
  '="'+h.esc(value)+'">'+h.esc(label)+'</button>';
const fileDownload = (data,path) => '<a class="button secondary small" href="'+h.esc(h.fileUrl(data,path,true))+
  '" download="'+h.esc(path.split('/').at(-1))+'">下载源码</a>';
const paperRoles={statement:'陈述',proof:'证明'};
const positiveInteger=value=>Number.isSafeInteger(value)&&value>0;
const validRange=(start,end)=>positiveInteger(start)&&positiveInteger(end)&&end>=start;
const nonblank=value=>typeof value==='string'&&value.trim();
const archivedFile=(data,path,sha)=>path&&sha&&data.files.find(file=>file.path===path&&file.sha256===sha&&file.group!=='working');

export function paperLayoutFor(data,nodes){
  const layout=data.role_data?.report?.paper_layout;
  if(layout?.schema_version!=='pmr-paper-order/1'||!Array.isArray(layout.sections))return null;
  // Resolve every target in the selected project snapshot. The layout cannot address other files.
  const modules=new Map(modulesFor(data).map(module=>[module.file,module]));
  const nodesById=new Map(nodes.map(node=>[node.id,node])),sectionIds=new Set(),sectionFiles=new Set();
  const sections=[],positions=new Map(),seenPositions=new Set();
  for(const item of layout.sections){
    const module=modules.get(item?.file);
    if(!module||!nonblank(item.id)||sectionIds.has(item.id)||sectionFiles.has(module.file)||
      typeof item.number!=='string'||!nonblank(item.title)||!nonblank(item.source_file)||
      !validRange(item.source_line,item.source_end_line))continue;
    const section={id:item.id,number:item.number,title:item.title,module,sourceFile:item.source_file};
    sectionIds.add(section.id);
    sectionFiles.add(module.file);
    sections.push(section);
    for(const entry of Array.isArray(item.entries)?item.entries:[]){
      const file=entry?.file==null?module:modules.get(entry.file);
      const node=nodesById.get(entry?.node);
      if(!file||!node||typeof entry.role!=='string'||!Object.hasOwn(paperRoles,entry.role)||
        !validRange(entry.start_line,entry.end_line)||!validRange(entry.source_line,entry.source_end_line)||
        (entry.declaration!=null&&!nonblank(entry.declaration)))continue;
      const binding=entry.declaration&&node.lean_sources?.[entry.declaration];
      if(nonblank(binding?.file)&&nonblank(binding.sha256)&&
        (!file.path.endsWith('/'+binding.file)||file.sha256!==binding.sha256))continue;
      if(entry.file_sha256!=null&&entry.file_sha256!==file.sha256)continue;
      const key=JSON.stringify([section.id,entry.node,entry.role,file.file,entry.start_line,entry.end_line,entry.source_line]);
      if(seenPositions.has(key))continue;
      seenPositions.add(key);
      if(!positions.has(entry.node))positions.set(entry.node,[]);
      const page=positiveInteger(entry.page)?entry.page:null;
      const pageOffset=page&&Number.isFinite(entry.page_offset)&&entry.page_offset>=0&&entry.page_offset<1?entry.page_offset:null;
      const token=entry.identifier;
      const identifier=nonblank(token?.text)&&Number.isSafeInteger(token.column)&&token.column>=0
        ?{text:token.text,column:token.column}:null;
      const declarationLine=positiveInteger(entry.declaration_line)?entry.declaration_line:null;
      positions.get(entry.node).push({section,file,role:entry.role,declaration:entry.declaration||null,page,pageOffset,
        declarationLine,identifier,
        lines:[entry.start_line,entry.end_line],sourceLines:[entry.source_line,entry.source_end_line]});
    }
  }
  const main=modules.get(layout.main_results);
  return sections.length?{sections,main,positions}:null;
}

export function moduleForSnippet(data,snippet){
  const relative=snippet.path.split('/lean-project/').at(1);
  return modulesFor(data).find(module=>module.sha256===snippet.sha256
    &&(module.path===snippet.path||module.file===relative));
}

export function sourceJump(data,snippet){
  return moduleForSnippet(data,snippet)
    ?button('定位完整源码','reader-snippet',snippet.declaration):h.fileButton(snippet.path,'源文件');
}

export function bindSourceJumps(host,node,openSource){
  const snippets=[...(node.display?.snippets||[]),...(node.display?.supporting_snippets||[])];
  host.querySelectorAll('[data-reader-snippet]').forEach(control=>control.addEventListener('click',()=>{
    const snippet=snippets.find(s=>s.declaration===control.dataset.readerSnippet);
    if(snippet)openSource(snippet);
  }));
}

export function importGraphModel(modules){
  const names=new Map(),external=new Map();
  for(const module of modules){
    if(!names.has(module.name))names.set(module.name,[]);
    names.get(module.name).push(module);
  }
  const nodes=modules.map(module=>{
    const dependencies=module.imports.map(name=>{
      const candidates=names.get(name)||[], samePackage=candidates.filter(candidate=>candidate.package===module.package);
      if(samePackage.length===1)return samePackage[0].file;
      if(candidates.length===1)return candidates[0].file;
      const id='import:'+name;
      if(!external.has(id))external.set(id,{id,title:name,kind:'imported',external:true,
        statement:candidates.length?'此导入无法唯一对应归档中的同名模块':'当前归档没有此模块的源码',state_label:'仅导入记录'});
      return id;
    });
    return {id:module.file,title:module.name,kind:'module',dependencies:[...new Set(dependencies)],
      statement:module.imports.length+' 项源码直接导入',state_label:module.package==='.'?'当前工程':'随项目归档'};
  });
  return [...nodes,...external.values()];
}

function selectedModule(modules,key,fallback){
  const candidates=modules.filter(m=>m.name===key);
  return modules.find(m=>m.file===key)||(candidates.length===1?candidates[0]:null)
    ||fallback
    ||modules.find(m=>m.package==='.'&&!m.name.includes('.'))
    ||modules.find(m=>!m.name.includes('.'))||modules[0];
}

const leanKeywords=/(\b(?:theorem|lemma|def|abbrev|axiom|structure|class|inductive|import|namespace|end|private|public|by|where|sorry|admit|exact|apply|have|show)\b)/g;
function codeLine(raw){
  if(/^\s*(?:--|\/-|\*|-\/)/.test(raw))return '<span class="reader-code-comment">'+h.esc(raw)+'</span>';
  return raw.split(leanKeywords).map((part,index)=>index%2?'<span class="reader-code-keyword">'+part+'</span>':h.esc(part)).join('');
}

function comparisonHref(data,node,source){
  return h.readerHref(data,{view:'mapping',node:node.id,decl:source.declaration,
    mod:source.file.file,line:source.lines[0],end:source.lines[1],part:source.role,section:source.section?.id,
    map:null,check:null,step:null,jump:'1'});
}

function linkedCodeLine(data,raw,targets){
  if(!targets?.length)return codeLine(raw);
  const {identifier}=targets[0].source, chars=[...raw], end=identifier.column+[...identifier.text].length;
  if(chars.slice(identifier.column,end).join('')!==identifier.text)return codeLine(raw);
  const name=h.esc(identifier.text),target=targets[0];
  const link=targets.length===1
    ?'<a class="reader-declaration-link" href="'+h.esc(comparisonHref(data,target.node,target.source))+
      '" title="'+h.esc('跳到论文 · '+titleFor(target.node))+'">'+name+'</a>'
    :'<select class="reader-declaration-link reader-declaration-select" aria-label="'+
      h.esc(identifier.text+' 的论文对应条目')+'" style="width:'+([...identifier.text].length+3)+'ch">'+
      '<option value="" selected disabled>'+name+'</option>'+targets.map(({node,source})=>
        '<option value="'+h.esc(comparisonHref(data,node,source))+'">'+h.esc(titleFor(node))+'</option>').join('')+'</select>';
  return codeLine(chars.slice(0,identifier.column).join(''))+link+codeLine(chars.slice(end).join(''));
}

function renderLeanFile(host,data,file,section,{paperLinks,position}={}){
  host.innerHTML='<div class="reader-source-path"><code>'+h.esc(file.file)+'</code>'+
    '<span class="note" role="status">正在读取…</span></div>'+
    '<div class="reader-code" role="region" tabindex="0" aria-label="Lean 源码 '+h.esc(file.name)+'" aria-busy="true"></div>';
  const code=host.querySelector('.reader-code'),status=host.querySelector('[role="status"]');
  fetch(h.fileUrl(data,file.path),{cache:'no-store'}).then(response=>{
    if(!response.ok)throw new Error('无法读取已归档的源码。');
    return response.text();
  }).then(text=>{
    if(!code.isConnected)return;
    const lines=text.split(/\r?\n/),requested=section?.[0];
    const start=Number.isInteger(requested)&&requested>=1&&requested<=lines.length?requested:null;
    const end=start&&Math.min(lines.length,section[1]||start);
    code.innerHTML='<pre>'+lines.map((value,index)=>{
      const number=index+1, focused=number>=start&&number<=end;
      return '<code class="reader-code-line'+(focused?' reader-code-selected':'')+'" data-line="'+number+
        '"><span class="reader-line-number" aria-hidden="true">'+number+'</span><span>'+linkedCodeLine(data,value,paperLinks?.get(number))+'</span></code>';
    }).join('')+'</pre>';
    status.textContent=lines.length+' 行'+(start?' · 定位至 L'+start+(end!==start?'–'+end:''):'');
    code.removeAttribute('aria-busy');
    const target=code.querySelector('.reader-code-selected');
    if(Number.isFinite(position?.top)&&Number.isFinite(position.left)){
      code.scrollTop=position.top;
      code.scrollLeft=position.left;
    }else if(target)code.scrollTop=target.offsetTop-24;
  }).catch(error=>{
    if(!code.isConnected)return;
    status.textContent='读取失败';
    code.removeAttribute('aria-busy');
    code.innerHTML=h.empty(error.message);
  });
  if(paperLinks?.size)code.addEventListener('change',event=>{
    if(event.target.matches('.reader-declaration-select')&&event.target.value)location.assign(event.target.value);
  });
  return ()=>code.isConnected&&code.querySelector('pre')?{top:code.scrollTop,left:code.scrollLeft}:null;
}

function sourceFileButton(path,label,selected,extraClass=''){
  const name=h.esc(path);
  return '<button type="button" class="reader-source-file'+extraClass+'" data-lean-file="'+name+'" title="'+name+'"'+
    (path===selected?' aria-current="true"':'')+'><span>'+h.esc(label)+'</span></button>';
}

function sourceDirectory(folder,selected,expanded){
  const directories=[...folder.directories.values()].map(child=>{
    const path=h.esc(child.path);
    const open=expanded.has(child.path)||selected.startsWith(child.path+'/');
    return '<details class="file-directory" data-lean-folder="'+path+'"'+(open?' open':'')+'>'+
      '<summary title="'+path+'"><span class="file-directory-name">'+h.esc(child.name)+'</span></summary>'+
      '<div class="file-directory-contents">'+sourceDirectory(child,selected,expanded)+'</div></details>';
  });
  const files=folder.files.map(file=>sourceFileButton(file.path,file.name,selected));
  return directories.join('')+files.join('');
}

const sectionLabel=section=>[section.number,section.title].filter(Boolean).join(' ');

function paperDirectory(layout,files,selected,expanded){
  const paperFiles=new Set(layout.sections.map(section=>section.module.file));
  if(layout.main)paperFiles.add(layout.main.file);
  const support=files.filter(file=>!paperFiles.has(file.path));
  const supportOpen=expanded.has('@paper-support')||support.some(file=>file.path===selected);
  return (layout.main?sourceFileButton(layout.main.file,'主要结果',selected,' reader-source-section'):'')+
    layout.sections.filter(section=>section.module!==layout.main).map(section=>
      sourceFileButton(section.module.file,sectionLabel(section),selected,
        ' reader-source-section')).join('')+
    (support.length?`<details class="file-directory" data-lean-folder="@paper-support"${supportOpen?' open':''}>
      <summary><span class="file-directory-name">其他模块</span></summary>
      <div class="file-directory-contents">${sourceDirectory(fileTree(support),selected,expanded)}</div></details>`:'');
}

function renderSource(host,{data,nodes,reader,paperLayout,setModule,setImports,setSourceOrder}){
  const modules=modulesFor(data);
  if(!modules.length){host.innerHTML=h.empty('当前版本没有可读取的冻结 Lean 源码。');return;}
  const graphNodes=importGraphModel(modules),byId=new Map(graphNodes.map(node=>[node.id,node]));
  const byFile=new Map(modules.map(module=>[module.file,module])),importers=new Map();
  for(const node of graphNodes){
    for(const id of node.dependencies||[]){
      if(!importers.has(id))importers.set(id,[]);
      importers.get(id).push(node.id);
    }
  }
  const paperOrder=paperLayout&&reader.order==='paper';
  const preferred=paperOrder?(paperLayout.main||paperLayout.sections[0].module):null;
  const paperTitles=new Map(paperOrder?paperLayout.sections.map(section=>[section.module.file,sectionLabel(section)]):[]);
  if(paperOrder&&paperLayout.main)paperTitles.set(paperLayout.main.file,'主要结果');
  const initial=(!paperOrder&&byId.get(reader.module)?.id)||selectedModule(modules,reader.module,preferred).file;
  const initialFile=byFile.get(initial);
  const lines=initialFile&&(reader.module===initial||reader.module===initialFile.name)?reader.lines:null;
  const files=modules.map(module=>({path:module.file,name:module.file.split('/').at(-1)}));
  const expanded=reader.sourceFolders??=new Set();
  const directoryOpen=reader.sourceDirectoryOpen??matchMedia('(min-width:681px)').matches;
  const missing=data.presentation.lean_project.unavailable||[];
  const directoryLabel=paperOrder?'论文分节':'Lean 文件目录';
  host.innerHTML=`<div class="reader-source-layout">
    <aside class="panel reader-source-sidebar">
      ${paperLayout?`<div class="reader-source-orders" role="group" aria-label="Lean 源码阅读顺序">
        <button type="button" data-source-order="paper" aria-pressed="${paperOrder}">按论文顺序</button>
        <button type="button" data-source-order="dependencies" aria-pressed="${!paperOrder}">按实际依赖</button>
      </div>`:''}
      <details class="reader-source-folders"${directoryOpen?' open':''}>
        <summary><span>${paperOrder?directoryLabel:'文件目录'}</span><small>${files.length} 个文件</small></summary>
        <nav class="reader-source-tree" aria-label="${directoryLabel}" tabindex="0">${paperOrder?
          paperDirectory(paperLayout,files,initial,expanded):sourceDirectory(fileTree(files),initial,expanded)}</nav>
      </details>
    </aside>
    <section class="panel reader-source-panel">
      <div class="panel-head">
        <h2 data-source-title tabindex="-1"></h2>
        <div class="flex">
          ${paperOrder?'':'<button type="button" class="button secondary small" data-imports-toggle aria-expanded="false" aria-controls="reader-import-dock">导入图</button>'}
          <div data-source-download></div>
        </div>
      </div>
      <div class="panel-body">
        ${paperOrder?'':'<div class="reader-module-relations" data-module-relations></div>'}
        <div data-reader-lean-file></div>
        <section class="reader-import-dock" id="reader-import-dock" aria-labelledby="reader-import-title" hidden>
          <div class="reader-import-heading"><div><h3 id="reader-import-title">模块导入图</h3>
            <p class="note">箭头从被导入模块指向导入者。</p></div>
            ${button('回到源码','return-source')}
          </div>
          <div id="reader-import-graph"></div>
        </section>
        ${missing.length?h.technical('未能读取的归档源码（'+missing.length+'）',
          '<ul>'+missing.map(path=>'<li>'+h.esc(path)+'</li>').join('')+'</ul>'):''}
      </div>
    </section></div>`;
  const directory=host.querySelector('.reader-source-tree'),folderPanel=host.querySelector('.reader-source-folders');
  const fileButtons=new Map([...directory.querySelectorAll('[data-lean-file]')].map(control=>[control.dataset.leanFile,control]));
  const title=host.querySelector('[data-source-title]'),download=host.querySelector('[data-source-download]');
  const relations=host.querySelector('[data-module-relations]'),code=host.querySelector('[data-reader-lean-file]');
  const toggle=host.querySelector('[data-imports-toggle]'),dock=host.querySelector('#reader-import-dock');
  const graph=host.querySelector('#reader-import-graph');
  let selected,controller,captureCode;
  for(const control of host.querySelectorAll('[data-source-order]'))control.addEventListener('click',()=>{
    if(control.dataset.sourceOrder!==reader.order)setSourceOrder(control.dataset.sourceOrder);
  });
  folderPanel.addEventListener('toggle',()=>{
    if(folderPanel.isConnected)reader.sourceDirectoryOpen=folderPanel.open;
  });
  directory.querySelectorAll('[data-lean-folder]').forEach(folder=>folder.addEventListener('toggle',()=>{
    if(!folder.isConnected)return;
    if(folder.open)expanded.add(folder.dataset.leanFolder);
    else expanded.delete(folder.dataset.leanFolder);
  }));
  function showDirectorySelection(id){
    directory.querySelector('[aria-current]')?.removeAttribute('aria-current');
    const active=fileButtons.get(id);
    if(!active)return;
    active.setAttribute('aria-current','true');
    for(let folder=active.closest('[data-lean-folder]');folder;folder=folder.parentElement.closest('[data-lean-folder]')){
      folder.open=true;
    }
    if(!folderPanel.open)return;
    const file=active.getBoundingClientRect(),tree=directory.getBoundingClientRect();
    if(file.bottom>tree.bottom)directory.scrollTop+=file.bottom-tree.bottom+6;
    if(file.top<tree.top)directory.scrollTop+=file.top-tree.top-6;
  }
  function relation(key,label,ids){
    const isOpen=relations.querySelector('[data-module-relation="'+key+'"]')?.open;
    return `<details class="reader-module-relation" data-module-relation="${key}"${isOpen?' open':''}>
      <summary>${label} <small>${ids.length}</small></summary>${
        ids.length?'<ul class="reader-module-list">'+ids.map(id=>'<li>'+
          button(byId.get(id).title,'import-module',id)+(byId.get(id).external?'<small>归档外</small>':'')+'</li>').join('')+'</ul>':
          '<p class="note">无</p>'}</details>`;
  }
  function show(id,section=null){
    const node=byId.get(id);
    if(!node||id===selected)return;
    const module=byFile.get(id);
    selected=id;
    setModule(id,section);
    showDirectorySelection(id);
    title.textContent=paperTitles.get(id)||node.title;
    download.innerHTML=module?fileDownload(data,module.path):'';
    if(relations)relations.innerHTML=(module?relation('imports','直接导入',node.dependencies):'')+
      relation('importers','被直接导入',importers.get(id)||[]);
    captureCode=null;
    if(!module){
      code.innerHTML=h.empty(node.statement+'。可查看引用它的归档模块。');
      return;
    }
    const binding=JSON.stringify([module.path,module.sha256,section]);
    const position=reader.sourceReading?.binding===binding?reader.sourceReading.position:null;
    const snapshot=renderLeanFile(code,data,module,section,{position,paperLinks:sourcePaperTargets(data,nodes,module,paperLayout)});
    captureCode=()=>{
      const value=snapshot();
      if(value)reader.sourceReading={binding,position:value};
    };
  }
  function select(id){
    if(controller)controller.select(id,true);
    else show(id);
  }
  function showGraph(visible){
    dock.hidden=!visible;
    toggle.setAttribute('aria-expanded',String(visible));
    if(visible){
      controller=mountGraph(graph,graphNodes,{key:'verifier-imports/'+data.run.key,id:'verifier-imports',
        kind:'imports',selected,filename:'lean-module-imports.svg',onSelect:id=>show(id)});
    }else{
      controller=null;
      graph.replaceChildren();
    }
  }
  directory.addEventListener('click',event=>{
    const control=event.target.closest('[data-lean-file]');
    if(control)select(control.dataset.leanFile);
  });
  relations?.addEventListener('click',event=>{
    const control=event.target.closest('[data-import-module]');
    if(!control)return;
    select(control.dataset.importModule);
    if(!control.isConnected)title.focus({preventScroll:true});
  });
  toggle?.addEventListener('click',()=>{
    const visible=dock.hidden;
    setImports(visible);
    showGraph(visible);
    if(visible)dock.scrollIntoView({block:'nearest'});
  });
  dock.querySelector('[data-return-source]').addEventListener('click',()=>{
    title.scrollIntoView({block:'nearest'});
    title.focus({preventScroll:true});
  });
  show(initial,lines);
  if(toggle)showGraph(reader.imports);
  return ()=>captureCode?.();
}

export function comparisonSources(data,node){
  const {snippets=[],supporting_snippets:supporting=[],supplemental_snippets:checked=[]}=node.display||{};
  function resolve(entries,auxiliary,supplemental=false){
    return entries.flatMap(snippet=>{
      if(!snippet.path?.endsWith('.lean')||!snippet.sha256
        ||!Number.isSafeInteger(snippet.start_line)||!Number.isSafeInteger(snippet.end_line)
        ||snippet.start_line<1||snippet.end_line<snippet.start_line)return [];
      const module=moduleForSnippet(data,snippet);
      const archived=data.files.find(file=>file.path===snippet.path&&file.sha256===snippet.sha256&&file.group!=='working');
      if(!module&&!archived)return [];
      const file=module||{file:archived.path,path:archived.path,name:archived.name||archived.path,sha256:archived.sha256};
      return [{declaration:snippet.declaration,file,lines:[snippet.start_line,snippet.end_line],
        identifier:snippet.identifier,auxiliary,supplemental}];
    });
  }
  const direct=resolve(snippets,false);
  const primary=direct.findIndex(entry=>entry.declaration===node.owning_declaration);
  if(primary>0)direct.unshift(...direct.splice(primary,1));
  return resolve(checked,true,true).concat(direct,resolve(supporting,true));
}

function matchesPosition(source,position){
  return source.file.path===position.file.path&&
    (position.declaration?position.declaration===source.declaration:position.lines[0]===source.lines[0])&&
    source.lines[0]<=position.lines[1]&&position.lines[0]<=source.lines[1];
}

function comparisonPositions(data,node,paperLayout){
  const positions=paperLayout?.positions.get(node.id)||[];
  const rows=(data.role_data?.reviewed_source_mappings||[]).filter(row=>row.node===node.id);
  if(!rows.length)return positions;
  const modules=new Map(modulesFor(data).map(module=>[module.file,module]));
  const corrected=rows.flatMap(row=>{
    const {pdf,lean}=row.mapping;
    const file=modules.get(lean.file);
    if(!file||file.sha256!==lean.file_sha256)return [];
    const pdfFile=data.files.find(record=>record.path===pdf.path&&record.sha256===pdf.sha256);
    if(!pdfFile)return [];
    const sourceLines=row.source.line?[row.source.line,
      row.source.line+Math.max(0,(row.source.text||'').trimEnd().split('\n').length-1)]:null;
    return [{section:{id:row.id,title:'独立复核定位',sourceFile:row.source.file}, file,role:row.part,
      label:'已复核 · '+(row.step||paperRoles[row.part]),step:row.step,pdfFile,page:pdf.page,
      lines:[lean.start_line,lean.end_line],sourceLines,declaration:lean.declaration,
      declarationLine:lean.declaration_line,identifier:lean.identifier}];
  });
  return corrected.concat(positions.filter(position=>!corrected.some(row=>!row.step&&row.role===position.role)));
}

export function sourcePaperTargets(data,nodes,file,paperLayout){
  const targets=new Map();
  function add(line,node,source){
    if(!targets.has(line))targets.set(line,[]);
    const entries=targets.get(line);
    if(!entries.some(entry=>entry.node.id===node.id))entries.push({node,source});
  }
  for(const node of nodes){
    if(!node.display?.paper_item)continue;
    const positions=comparisonPositions(data,node,paperLayout);
    for(const position of positions){
      if(position.file.path===file.path&&position.declarationLine&&position.identifier){
        add(position.declarationLine,node,position);
      }
    }
    for(const source of comparisonSources(data,node)){
      if(source.file.path!==file.path||!source.identifier?.text||!Number.isSafeInteger(source.identifier.column)
        ||source.identifier.column<0)continue;
      const position=positions.find(position=>matchesPosition(source,position));
      add(source.lines[0],node,position?{...source,...position,identifier:position.identifier||source.identifier}:source);
    }
  }
  for(const [line,entries] of targets){
    const direct=entries.filter(({source})=>!source.auxiliary);
    if(direct.length)targets.set(line,direct);
  }
  return targets;
}

function positionLabel(position){
  if(position.label)return position.label;
  const {number,title}=position.section;
  return paperRoles[position.role]+(number?' · §'+number:' · '+title);
}

function proofStepPosition(data,node,sid){
  const step=sid&&data.role_data.source_evidence?.proofs?.[node.id]?.steps?.[sid];
  if(!step)return null;
  for(const fragment of step.lean||[]){
    const source=fragment.source;
    if(!positiveInteger(source?.line)||!nonblank(source.text))continue;
    const archive=archivedFile(data,source.path,source.file_sha256);
    if(!archive)continue;
    const file=modulesFor(data).find(row=>row.path===archive.path&&row.sha256===archive.sha256)||
      {...archive,file:source.file};
    const paper=step.source;
    const pdfFile=paper.page?archivedFile(data,paper.path,paper.file_sha256):null;
    return {section:{id:'step:'+sid,title:step.claim,sourceFile:paper.file},role:'proof',step:sid,
      label:'原文步骤 · '+sid,file,declaration:fragment.name,pdfFile,page:pdfFile?paper.page:null,
      lines:[source.line,source.line+source.text.trimEnd().split('\n').length-1],
      sourceLines:paper.line?[paper.line,paper.line+paper.text.trimEnd().split('\n').length-1]:null};
  }
  return null;
}

function renderComparisonSource(host,tools,item,{data,nodes,reader,paperLayout,setDeclaration},saved,showPosition){
  const layoutPositions=comparisonPositions(data,item,paperLayout);
  const step=proofStepPosition(data,item,reader.step);
  const positions=step?[step,...layoutPositions]:layoutPositions;
  const otherSources=comparisonSources(data,item).filter(source=>!positions.some(position=>matchesPosition(source,position)));
  const sources=positions.concat(otherSources);
  const positionButtons=positions.length?'<div class="reader-comparison-positions" role="group" aria-label="陈述和证明位置">'+
    positions.map((position,index)=>'<button type="button" class="button secondary small" data-comparison-position="'+index+
      '" aria-pressed="false" title="'+h.esc(position.section.title+' · '+position.file.file)+
      '">'+h.esc(positionLabel(position))+'</button>').join('')+'</div>':'';
  const sourceName=source=>source.declaration+(source.supplemental?' · 补充 Lean 已编译':source.auxiliary?' · 辅助':'');
  const options=otherSources.map((source,index)=>'<option value="'+(index+positions.length)+'">'+
    h.esc(sourceName(source))+'</option>').join('');
  const declarations=positions.length?(options?'<select aria-label="选择其他 Lean 声明">'+
    '<option value="" disabled>其他 Lean 声明</option>'+options+'</select>':''):
    otherSources.length===1?'<code>'+h.esc(sourceName(otherSources[0]))+'</code>':
      options?'<select aria-label="选择对应的 Lean 声明">'+options+'</select>':'';
  tools.hidden=!sources.length;
  tools.innerHTML=sources.length?positionButtons+declarations+'<div data-reader-download></div>':'';
  host.innerHTML=(sources.length?'<div data-reader-lean-file></div>'
    :h.empty(item.display?.snippets?.length?'当前条目的完整 Lean 文件无法从归档读取。':'当前条目尚无可定位的 Lean 声明。'))+
    '<details class="details reader-comparison-checks"><summary>条目核验</summary>'+verificationCards(data,item)+'</details>';
  if(!sources.length){setDeclaration(null);showPosition(null,true);return;}
  const picker=tools.querySelector('select'),controls=[...tools.querySelectorAll('[data-comparison-position]')];
  let capture;
  function show(index,initial=false){
    const {declaration,file,lines,role,section}=sources[index];
    const paperPosition=role?sources[index]:null;
    const binding=JSON.stringify([item.id,file.path,file.sha256,declaration,lines,...(role?[role,section.id]:[])]);
    const position=initial&&saved?.binding===binding?saved.position:null;
    controls.forEach((control,i)=>control.setAttribute('aria-pressed',String(i===index)));
    if(picker)picker.value=role?'':String(index);
    setDeclaration(declaration,file.file,lines,paperPosition);
    showPosition(paperPosition,initial);
    tools.querySelector('[data-reader-download]').innerHTML=fileDownload(data,file.path);
    const snapshot=renderLeanFile(host.querySelector('[data-reader-lean-file]'),data,file,lines,
      {position,paperLinks:sourcePaperTargets(data,nodes,file,paperLayout)});
    capture=()=>{
      const value=snapshot();
      return value&&{binding,position:value};
    };
  }
  const matchesPart=source=>(!reader.part||reader.part===source.role)&&(!reader.section||reader.section===source.section?.id);
  const index=[
    (reader.part||reader.declaration)?sources.findIndex(source=>matchesPart(source)&&
      (!reader.declaration||reader.declaration===source.declaration)&&reader.module===source.file.file&&
      reader.lines?.[0]===source.lines[0]&&reader.lines?.[1]===source.lines[1]):-1,
    reader.part?sources.findIndex(matchesPart):-1,
    reader.declaration?sources.findIndex(source=>source.declaration===reader.declaration):-1,
    step?0:-1,
    sources.findIndex(source=>source.supplemental),
    positions.findIndex(position=>position.role==='statement'),0
  ].find(index=>index>=0);
  controls.forEach((control,index)=>control.addEventListener('click',()=>show(index)));
  picker?.addEventListener('change',()=>{if(picker.value)show(Number(picker.value));});
  show(index,true);
  return ()=>capture?.();
}

function titleFor(node){
  if(node.display?.number&&node.display?.title)return node.display.title;
  return nodeName(node);
}

export function paperMarks(nodes, file, page, selected, sha256){
  return nodes.flatMap(node=>{
    const display=node.display;
    if(display?.pdf_file!==file||(sha256&&display.pdf_sha256!==sha256))return [];
    const regions=(display.regions||[]).filter(region=>region.page===page&&region.page_size);
    if(!regions.length&&display.pdf_heading?.page===page)regions.push(display.pdf_heading);
    return regions.flatMap(region=>{
      const [width,height]=region.page_size,[x,y,w,h]=region.box;
      if(![width,height,x,y,w,h].every(Number.isFinite)||width<=0||height<=0||w<=0||h<=0)return [];
      const left=Math.max(0,100*x/width),top=Math.max(0,100*y/height);
      if(left>=100||top>=100)return [];
      return [{id:node.id,label:titleFor(node),active:node.id===selected,
        rect:{left,top,width:Math.min(100-left,100*w/width),height:Math.min(100-top,100*h/height)}}];
    });
  });
}

function renderReportFocus(host,{data,nodes,reader,selected,open,returnToOverview}){
  const item=nodes.find(node=>node.id===selected);
  const check=item&&[...item.verification.subject,...item.verification.proof].find(row=>row.key===reader.check);
  if(!check)return false;
  const evidence=data.role_data.source_evidence;
  const part=item.verification.proof.includes(check)?'proof':'statement';
  const routeCheck=check.key==='proof-semantic';
  const {step,sid,clause,judgment,route}=routeCheck?originalProofFocus(data,item.id,reader.step):{};
  const span=part==='proof'?step?.source||evidence?.proofs?.[item.id]?.spans?.[0]:evidence?.statements?.[item.id]?.[0];
  const display=item.display||{};
  const statement=part==='statement'?display.tex:null;
  const sourceFile=span?archivedFile(data,span.path,span.file_sha256):archivedFile(data,display.source_file,display.source_sha256);
  const reviewId=data.assessment?.step5?.review;
  const receipt=reviewId&&data.files.find(file=>file.group==='review'&&file.path.startsWith('reviews/'+reviewId+'/'));
  const reason=judgment?.reason||route?.reason||check.reason;
  const alternative=routeCheck&&check.outcome==='alternate';
  const reasonTitle=alternative?'路线差异':check.state==='failed'?'差异依据':check.state==='pending'?'待核原因':'核查依据';
  const status=(label,row)=>'<span class="review-focus-status report-outcome-'+h.esc(row.outcome)+'"><b>'+
    h.esc(label)+'</b>'+h.esc(row.value)+'</span>';
  const proofData=item.verification.proof;
  const semantic=item.verification.subject.find(row=>row.key==='semantic');
  const compile=proofData.find(row=>row.key==='compile');
  const statementProved=item.formal_status==='proved'&&item.formal_evidence_complete&&semantic.state==='passed'&&compile?.state==='passed';
  const badges=[statementProved?status('原陈述',{...semantic,value:'Lean 已证，语义一致'}):status('命题语义',semantic),
    ...(proofData.length?[status('Lean 编译',compile),
      status('原证路线',proofData.find(row=>row.key==='proof-semantic'))]:[])].join('');
  const fragments=(step?.lean||[]).filter(fragment=>fragment.source?.text);
  const lean=fragments.map(({name,source})=>{
    const file=archivedFile(data,source.path,source.file_sha256);
    const lines=source.text.trimEnd().split('\n');
    return '<section class="review-focus-fragment"><div class="review-focus-binding"><code>'+h.esc(name)+'</code>'+
      '<p class="note">'+h.esc([source.file,spanLocation(source)].filter(Boolean).join(' · '))+'</p>'+
      (file?h.fileButton(file.path,'Lean 源文件'):'')+'</div><pre tabindex="0" aria-label="Lean 证据 '+h.esc(name)+'">'+
      lines.map((line,index)=>'<code class="reader-code-line">'+
        '<span class="reader-line-number" aria-hidden="true">'+(source.line?source.line+index:'')+'</span>'+
        '<span>'+codeLine(line)+'</span></code>').join('')+'</pre></section>';
  }).join('');
  host.innerHTML='<article class="review-focus" aria-labelledby="review-focus-title">'+
    '<div class="review-focus-nav">'+button('← 返回整稿概览','review-overview')+
      button('打开 PDF–Lean 对照','review-comparison')+'</div>'+
    '<header class="review-focus-header"><div><p class="review-focus-kind">'+
      h.esc(reportChecks.get(check.key)+' · '+check.value)+'</p><h2 id="review-focus-title" tabindex="-1">'+
      h.esc(titleFor(item)+(clause||''))+'</h2>'+
      (sid?'<p class="note"><code>'+h.esc(sid)+'</code></p>':'')+'</div><div class="review-focus-badges">'+badges+'</div></header>'+
    '<section class="review-focus-reason" aria-label="'+reasonTitle+'"><h3>'+reasonTitle+'</h3>'+
      '<p>'+h.esc(reason)+'</p>'+
      (receipt&&route?h.fileButton(receipt.path,'独立审查回执'):'')+'</section>'+
    '<div class="review-focus-pair"><section class="review-focus-card" aria-labelledby="review-focus-original">'+
    '<header><h3 id="review-focus-original">'+(part==='proof'?'原文证明':'原文陈述')+'</h3>'+
      sourceEditButton(data,item.id,{part,step:sid,label:sid?'审查此步':'审查编辑'})+'</header>'+
    '<div class="review-focus-binding"><p class="note">'+
      h.esc(span?[span.file,spanLocation(span)].filter(Boolean).join(' · '):sourceFile?.name||'')+'</p>'+
      (sourceFile?h.fileButton(sourceFile.path,span?.file?.endsWith('.pdf')?'原 PDF':'原稿文件'):'')+'</div>'+
    (span?.text||statement?'<div class="review-focus-excerpt" data-review-excerpt></div>':
      h.empty(part==='proof'?'目前没有登记原文证明摘录。':'目前没有可读取的原文陈述。'))+'</section>'+
    '<section class="review-focus-card" aria-labelledby="review-focus-lean"><header><h3 id="review-focus-lean">Lean 证据</h3>'+
      (alternative?'<span class="note">本步的另证</span>':'')+'</header>'+
      (lean||'<div class="review-focus-bound-code" data-review-node-code></div>')+'</section></div></article>';
  const excerpt=host.querySelector('[data-review-excerpt]');
  if(excerpt)h.rich(excerpt,span?.text??statement,sourceTexOptions(data,item));
  const codeHost=host.querySelector('[data-review-node-code]'),request=new AbortController();
  if(codeHost)mountNodeCode(codeHost,data,item,snippet=>sourceJump(data,snippet),request.signal);
  host.querySelector('[data-review-overview]').addEventListener('click',returnToOverview);
  host.querySelector('[data-review-comparison]').addEventListener('click',()=>open('mapping','compare',sid??null));
  return ()=>request.abort();
}

function renderMapping(host,context){
  const {data,nodes,reader,selected,setNode,open,annotations,refreshReviewNotes}=context;
  let item=nodes.find(n=>n.id===selected)||nodes[0];
  if(!item){host.innerHTML=h.empty('当前版本尚无可读的论文条目。');return;}
  host.innerHTML='<div class="reader-map-toolbar">'+
    '<input type="search" id="reader-map-search" class="search" aria-label="搜索论文对照" placeholder="搜索论文条目…">'+
    '<select id="reader-paper-entry" aria-label="选择论文条目"></select>'+button('对应表','map-table')+'</div>'+
    (annotations?reviewNoteHTML(item.id):'')+
    '<div class="reader-mapping">'+
    '<section class="panel reader-paper-panel" id="reader-paper-pane" aria-label="论文原文"><div class="panel-head">'+
    '<div class="reader-paper-location" aria-live="polite"></div><div data-paper-open></div></div>'+
    '<div data-paper-excerpt></div><div data-paper-content></div></section>'+
    '<div class="reader-splitter" role="separator" tabindex="0" aria-controls="reader-paper-pane"></div>'+
    '<section class="panel reader-lean-panel" aria-label="对应 Lean 源码"><div class="panel-head reader-comparison-tools"></div>'+
    '<div class="panel-body" data-comparison-source></div></section></div>';
  const search=host.querySelector('input'),picker=host.querySelector('select');
  const note=host.querySelector('[data-verifier-review-note]');
  const pdfOpen=host.querySelector('[data-paper-open]'), location=host.querySelector('.reader-paper-location'),
    paper=host.querySelector('[data-paper-content]'), excerpt=host.querySelector('[data-paper-excerpt]'),
    code=host.querySelector('[data-comparison-source]'),tools=host.querySelector('.reader-comparison-tools');
  const storageKey='pmr-verifier-reading/'+data.run.key;
  if(!reader.reading){
    reader.reading={};
    const navigation=performance.getEntriesByType('navigation')[0]?.type;
    if(navigation==='reload'||navigation==='back_forward'){
      try{reader.reading=JSON.parse(sessionStorage.getItem(storageKey))||{};}catch{}
    }
  }
  const reading=reader.reading;
  let mountedPDF,captureLean;
  search.value=reader.mapSearch||'';
  function options(){
    reader.mapSearch=search.value;
    const query=search.value.trim().toLocaleLowerCase();
    const visible=nodes.filter(node=>!query||[titleFor(node),node.id,...(node.display?.source_labels||[]),
      ...(Array.isArray(node.lean_declarations)?node.lean_declarations:[])].join(' ').toLocaleLowerCase().includes(query));
    picker.innerHTML=visible.length?visible.map(n=>'<option value="'+h.esc(n.id)+'">'+h.esc(titleFor(n))+'</option>').join('')
      :'<option value="">没有匹配的论文条目</option>';
    picker.disabled=!visible.length;
    if(visible.some(n=>n.id===item.id))picker.value=item.id;
    else if(visible.length)picker.insertAdjacentHTML('afterbegin','<option value="" selected>选择匹配条目</option>');
  }
  function showPaper(requestedPage,restore,position){
    const display=item.display||{}, labels=display.source_labels||[];
    const pdfFile=position?.pdfFile||data.files.find(file=>file.path===display.pdf_file&&file.sha256===display.pdf_sha256);
    const path=pdfFile?.path;
    const hasPages=!data.offline||Boolean(data.offline.pdfs[pdfFile?.sha256]);
    const statementPage=positiveInteger(display.page)?display.page:null;
    const page=requestedPage||position?.page||(position?.role==='proof'?null:statementPage);
    const pageOffset=requestedPage?null:position?.pageOffset;
    const located=pdfFile&&hasPages&&(page||statementPage);
    const sourceLocation=position?position.section.sourceFile+(position.sourceLines?':L'+position.sourceLines[0]+
      (position.sourceLines[0]===position.sourceLines[1]?'':'–'+position.sourceLines[1]):''):'';
    pdfOpen.innerHTML=(pdfFile?h.fileButton(path,'原 PDF'):
      display.source_file?h.fileButton(display.source_file,'TeX 原稿'):'')+
      (data.offline&&data.role_data.subject_sha256?'<button type="button" class="button secondary small" data-offline-annotation-node="'+
        h.esc(item.id)+'">条目批注</button>':'')+
      (item.context?'':sourceEditButton(data,item.id,{part:position?.role,step:position?.step}));
    location.innerHTML='<strong>'+h.esc(titleFor(item))+'</strong><span class="note">'+
      (labels.length?'原稿标签 '+labels.map(label=>'<code>'+h.esc(label)+'</code>').join(' · '):'无已核实的原稿标签')+
      (display.context_excerpt?' · 选区含同一印刷行的上下文':'')+
      (pdfFile&&!located?' · PDF 位置待核对':'')+'</span>'+
      (position?'<span class="note">'+h.esc(positionLabel(position))+' · <code>'+h.esc(sourceLocation)+'</code>'+
        (pdfFile&&position.role==='proof'&&!position.page?' · 证明的 PDF 页待核对':'')+'</span>':'');
    excerpt.innerHTML=located?'':'<div class="panel-body reader-paper-excerpt">'+
      statementHTML(data,{...item,display:{...display,regions:[]}})+'</div>';
    if(!located)h.rich(excerpt.querySelector('#node-statement'),originalStatementText(item),sourceTexOptions(data,item));
    if(!pdfFile){
      mountedPDF=null;
      if(data.offline)paper.innerHTML=h.empty('当前导出没有与此条目绑定的 PDF。');
      else paper.replaceChildren();
      return;
    }
    const binding=JSON.stringify([item.id,pdfFile.path,pdfFile.sha256,
      ...(position?[position.role,position.section.id,position.sourceLines,position.page,position.pageOffset]:[])]);
    const saved=restore&&reading.pdf?.binding===binding?reading.pdf.position:null;
    if(mountedPDF?.file===pdfFile){
      mountedPDF.binding=binding;
      mountedPDF.page=page;
      mountedPDF.pageOffset=pageOffset;
      mountedPDF.fallback=statementPage||1;
      mountedPDF.saved=saved;
      mountedPDF.controller?.select(item.id,page,saved,pageOffset);
      return;
    }
    paper.innerHTML='<div class="reader-paper-pdf"></div>';
    const pending={file:pdfFile,page,pageOffset,fallback:statementPage||1,binding,saved};
    mountedPDF=pending;
    continuousPDF(paper.firstElementChild,data,pdfFile,{
      marks:page=>paperMarks(nodes,path,page,null,pdfFile.sha256),
      onMarkSelect:choose
    }).then(controller=>{
      if(mountedPDF!==pending)return;
      if(!controller){mountedPDF=null;return;}
      pending.controller=controller;
      controller.select(item.id,pending.page||pending.fallback,pending.saved,pending.pageOffset);
    });
  }
  function showItem(requestedPage=null,restore=false){
    if(note){
      note.dataset.verifierReviewNote=item.id;
      refreshReviewNotes();
    }
    let previous=null;
    captureLean=renderComparisonSource(code,tools,item,context,restore?reading.lean:null,(position,initial)=>{
      if(initial||position||previous)showPaper(initial?requestedPage:null,initial&&restore,position);
      previous=position;
    });
  }
  function choose(id,page=null){
    const next=nodes.find(node=>node.id===id);
    if(!next)return;
    item=next;
    setNode(id,Boolean(page&&context.paperLayout?.positions.has(id)));
    options();
    showItem(page);
  }
  search.addEventListener('input',options);picker.addEventListener('change',()=>{if(picker.value)choose(picker.value);});
  host.querySelector('[data-map-table]').addEventListener('click',()=>open('mapping','table'));
  search.addEventListener('keydown',event=>{
    if(event.key!=='Enter'||!reader.mapSearch)return;
    const match=[...picker.options].find(option=>option.value);
    if(match){event.preventDefault();choose(match.value);}
  });
  mountComparisonSplit(host.querySelector('.reader-mapping'));
  options();
  showItem(null,true);
  return ()=>{
    const pdf=mountedPDF?.controller?.snapshot();
    const lean=captureLean?.();
    if(pdf)reading.pdf={binding:mountedPDF.binding,position:pdf};
    if(lean)reading.lean=lean;
    try{sessionStorage.setItem(storageKey,JSON.stringify(reading));}catch{}
  };
}

const checkNames={
  'lean-project-build':'工程构建','lean-clean-build':'干净重建','lean-build':'定向构建',
  'lean-type':'类型核对','lean-axioms':'公理核查','lean-dependency-audit':'声明与依赖审计',
  'lean-placeholder-scan':'占位符扫描','lean-kernel-replay':'内核回放'
};

const workflowTitles={
  'source-graph':'冻结原文清单和依赖图','graph-review':'独立复核原文清单和依赖图',
  statement:'形式化主干','statement-review':'独立复核主干',
  proof:'形式化证明','proof-handoff':'核对原文证明与 Lean 并交接',
  'check-draft':'确认全项目核验草稿','check-plan':'生成 Lean 核验计划',
  'check-run':'执行构建、审计和内核重放','check-review':'复核检查结果',
  'final-review':'独立审查本版完整报告',acceptance:'保存本版验收结论',delivery:'导出交付文件'
};
const workflowStates={ready:'可开始',held:'已领取',waiting_input:'待准备',blocked:'待前置'};
const workflowStages={2:'原文清点',3:'主干',4:'证明',5:'Lean 检查',6:'验收',7:'交付'};

export function workflowNextLabel(workflow,nodes){
  if(!workflow)return '';
  const next=workflow.jobs?.[0];
  const item=nodes.find(node=>node.id===next?.node);
  if(next)return workflowTitles[next.kind]+(item?' · '+titleFor(item):'');
  if(Object.values(workflow.totals||{}).some(row=>row.blocked))return '等待前置证据';
  return workflow.acceptance_status==='interim'?'查看阶段性验收的待补证据':'当前无待派工事项';
}

function workflowEvidence(workflow,nodes){
  if(!workflow)return '';
  const byId=new Map(nodes.map(node=>[node.id,node]));
  const jobs=(workflow.jobs||[]).map(job=>{
    const node=byId.get(job.node);
    const target=node?button(titleFor(node),'workflow-node',node.id):'';
    return '<li><span>'+h.esc(workflowTitles[job.kind])+'</span>'+target+
      '<span class="workflow-state" data-state="'+h.esc(job.state)+'">'+h.esc(workflowStates[job.state])+'</span></li>';
  }).join('');
  const pending=Object.entries(workflow.totals||{}).filter(([,counts])=>counts.blocked);
  const waiting=pending.map(([step,counts])=>h.esc(workflowStages[step]+' '+counts.blocked+' 项')).join('、');
  return h.panel('下一步','',
    (jobs?'<ul class="workflow-jobs" aria-label="可开始或准备中的核验工作">'+jobs+'</ul>':
      '<p class="note">'+h.esc(workflowNextLabel(workflow,nodes))+'</p>')+
    (waiting?'<p class="note workflow-waiting">'+waiting+'等待前置证据。</p>':''));
}

function renderEvidence(host,{data,selected,nodes,open,setNode,setLiterature}){
  const role=data.role_data, report=role.report||{}, current=role.current_artifact;
  const node=nodes.find(n=>n.id===selected), reviews=data.reviews.filter(r=>
    (current&&r.subject_id===current)||r.id===report.step5_review_id);
  const commands=new Map(data.commands.map(c=>[c.id,c])), existing=new Set(data.files.map(file=>file.path));
  const downloadable=role.current_is_exported===true&&data.files.some(file=>
    file.path===role.html&&file.group==='export'&&file.sha256);
  const download=data.offline?'':downloadable
    ?'<a class="button small" data-offline-report-download href="'+h.esc(h.fileUrl(data,role.html,true)+'&offline=1')+'" download="report.html">下载离线报告</a>'
    :'<button type="button" class="button secondary small" title="当前版本暂无可下载的报告" disabled>下载离线报告</button>';
  const label=kind=>checkNames[kind]||phaseName(kind);
  function rows(bindings){
    return Object.entries(bindings||{}).map(([kind,id])=>{
      const receipt=commands.get(id),prefix='commands/'+id+'/';
      return '<tr><td>'+h.esc(label(kind))+'</td><td>'+
        (receipt?'<span class="gate-value '+(receipt.exit_code===0?'good':'bad')+'">'+
          (receipt.exit_code===0?'成功':'失败')+'</span>':'<span class="note">未找到保存的回执</span>')+
        '</td><td>'+h.esc(receipt?h.date(receipt.started_at):'—')+'</td><td><div class="flex">'+
        (existing.has(prefix+'stdout.txt')?h.fileButton(prefix+'stdout.txt','输出'):'')+
        (existing.has(prefix+'receipt.json')?h.fileButton(prefix+'receipt.json','回执'):'')+'</div></td></tr>';
    }).join('');
  }
  function checks(dataRows){
    return dataRows?'<div class="table-wrap"><table><thead><tr><th>检查</th><th>执行结果</th><th>时间</th><th>证据</th></tr></thead><tbody>'+
      dataRows+'</tbody></table></div>':h.empty('当前版本尚未登记此范围的检查回执。');
  }
  const items=role.current_is_exported
    ?[['核验报告',role.html],['原文—Lean 索引',role.correspondence],['源文核查证据',role.source_evidence_path],['改动影响',role.change_impact_path]]
    :[['历史核验报告',role.html],['历史原文—Lean 索引',role.correspondence]];
  const artifacts=items.filter(([,path])=>existing.has(path)).map(([title,path])=>h.fileButton(path,title));
  function currentExportFile(path,name){
    if(path)return path;
    if(!role.current_is_exported||!role.html?.endsWith('/report.html'))return null;
    const sibling=role.html.slice(0,-'report.html'.length)+name;
    return data.files.find(file=>file.path===sibling&&file.group==='export'&&file.sha256)?.path;
  }
  for(const [title,path] of [['验收回执',currentExportFile(role.acceptance_path,'acceptance.json')],
    ['复现入口',currentExportFile(role.reproduction_path,'reproduction.json')],
    ['隔离重建与重放已通过',currentExportFile(role.reproduction_check_path,'reproduction-check.json')]]){
    if(existing.has(path))artifacts.push(h.fileButton(path,title));
  }
  const leanZip=currentExportFile(role.lean_zip,'lean-project.zip');
  if(role.current_is_exported&&existing.has(leanZip)){
    artifacts.push('<a class="button secondary small" href="'+h.esc(h.fileUrl(data,leanZip,true))+
      '" download="lean-project.zip">下载 Lean 源码 ZIP</a>');
  }
  if(typeof report.declaration_catalog_artifact==='string'){
    const prefix='artifacts/'+report.declaration_catalog_artifact+'/';
    const catalogue=data.files.find(file=>file.path.startsWith(prefix)&&file.name.endsWith('.json'));
    if(catalogue)artifacts.push(data.offline?h.fileButton(catalogue.path,'声明目录'):
      '<a class="button secondary small" href="'+h.esc(h.fileUrl(data,catalogue.path,true))+'" download>声明目录</a>');
  }
  const toolchain=data.presentation?.lean_project?.toolchain;
  const acceptance=role.acceptance_status||role.delivery?.status;
  const outcome=data.assessment?.manuscript_review||role.manuscript_review;
  const unresolved=role.acceptance_blockers??data.assessment?.formalization_blockers??data.assessment?.blockers;
  const formalBlockers=(Array.isArray(unresolved)?unresolved:[unresolved]).map(textValue).filter(Boolean);
  const paperBlockers=[...new Set([...(data.assessment?.paper_proof_blockers||[]),
    ...(data.assessment?.required_original_proof_blockers||[])].map(textValue))];
  const contextUses=Object.entries(role.source_evidence?.uses||{}).filter(([,use])=>use.role==='context')
    .map(([id,use])=>use.node+'/'+id+':');
  const proofBlockers=paperBlockers.filter(reason=>!contextUses.some(key=>reason.startsWith(key)));
  const task=role.verification_task;
  const proofTargets=(task?.required_proof_ids||[]).map(id=>{
    const target=nodes.find(n=>n.id===id);
    return target?titleFor(target):id;
  });
  const relocation=report.layout_revision||{};
  const relocationFiles=[
    ['独立重组复核',relocation.independent_review_artifact],
    ['新版覆盖与重放',relocation.recheck_artifact],
    ['重组前后声明对照',relocation.comparison_artifact]
  ].flatMap(([title,id])=>{
    if(typeof id!=='string')return [];
    const file=data.files.find(row=>row.path.startsWith('artifacts/'+id+'/')&&row.name.endsWith('.json'));
    return file?[h.fileButton(file.path,title)]:[];
  });
  host.innerHTML=h.panel('当前版本','',
    '<div class="reader-evidence-status">'+h.detail('核验交付',role.current_is_exported?'已保存当前版本导出':'当前版本尚未导出')+
    (acceptance?h.detail('验收结论',acceptance==='accepted'?'本次核验通过':
      acceptance==='completed_with_findings'?'核验完成，原稿有确证问题':'阶段性结果'):'')+
    (role.delivery?.reproduction_status==='pending'?h.detail('归档复现','待隔离重建与重放'):'')+
    (role.delivery?.reproduction_status==='passed'?h.detail('归档复现','隔离重建与内核重放通过'):'')+
    (task?h.detail('核验范围',task.scope==='whole-paper'?'整篇论文':'指定范围')+
      h.detail('证明路线',task.proof_route==='required'?'须复现原文证明':'允许经复核的替代证明'):'')+
    (proofTargets.length?h.detail('须复现的条目',proofTargets.join('、')):'')+
    h.detail('人工审查',h.label(data.run.human_review))+(toolchain?h.detail('Lean 工具链',toolchain):'')+'</div>'+
    (task?.target?'<p class="note">'+h.esc(task.target)+'</p>':'')+
    (outcome?.pending?.length?h.disclosure('结案待核查（'+outcome.pending.length+'）',
      '<ul>'+outcome.pending.map(row=>'<li>Step '+h.esc(row.step)+' · '+h.esc(row.reason)+'</li>').join('')+'</ul>'+
      (contextUses.length?button('查看引用核查','open-citation-report'):''),
      'verifier-manuscript-pending'):'')+
    (artifacts.length?'<div class="flex reader-evidence-files">'+artifacts.join('')+'</div>':'')+
    (formalBlockers.length?h.disclosure('形式化验收待核查（'+formalBlockers.length+'）',
      '<ul>'+formalBlockers.map(reason=>'<li>'+h.esc(reason)+'</li>').join('')+'</ul>','verifier-acceptance-blockers'):'')+
    (proofBlockers.length?h.technical('原文证明核查说明（'+proofBlockers.length+'）',
      '<ul>'+proofBlockers.map(reason=>'<li>'+h.esc(reason)+'</li>').join('')+'</ul>'):'')+
    contractReportHTML(data,nodes)+manuscriptFindingsHTML(data,nodes),download)+
    (data.offline?'':workflowEvidence(role.workflow,nodes))+
    h.panel('工程检查','',checks(rows(report.project_commands)))+
    (relocationFiles.length?h.panel('源码重组复核','',
      '<p class="note">核对分节位置、迁移代码和本版机器检查。</p><div class="flex reader-evidence-files">'+
      relocationFiles.join('')+'</div>'):'')+
    (node?h.panel('条目核查','', '<div class="inspector-section-head"><h4>'+h.esc(titleFor(node))+'</h4>'+
      button('查看论文对照','show-mapping')+'</div>'+verificationCards(data,node)+registeredDetails(data,node.id)+
      checks(rows(node.commands))):'')+
    h.panel('当前版本的独立审查','',reviews.length?[...reviews].reverse().map(review=>{
      const phase=review.id===report.step5_review_id?'数学与形式化复核':review.subject_id===current?'整份报告审查':null;
      return reviewCard(review,data,true,phase);
    }).join(''):h.empty(relocationFiles.length?'当前版本的逐项语义、证明路线及整体验收仍待正式复核。':'当前版本尚未保存独立审查。'));
  host.querySelector('[data-show-mapping]')?.addEventListener('click',()=>open('mapping'));
  host.querySelector('[data-open-citation-report]')?.addEventListener('click',()=>{
    setLiterature('citations');
    open('literature');
  });
  for(const control of host.querySelectorAll('[data-workflow-node]'))control.addEventListener('click',()=>{
    setNode(control.dataset.workflowNode,true);
    open('mapping','compare');
  });
  host.querySelector('[data-offline-report-download]')?.addEventListener('click',event=>{
    const requestedRun=h.readerParams(data).get('run');
    if(requestedRun&&requestedRun!==data.run.key)event.preventDefault();
  });
}

export function mountReader(host,context){
  const render={source:renderSource,mapping:renderMapping,literature:renderLiterature,evidence:renderEvidence};
  if(context.reader.check){
    const focus=renderReportFocus(host,context);
    if(focus)return focus;
  }
  return render[context.reader.view](host,context);
}
