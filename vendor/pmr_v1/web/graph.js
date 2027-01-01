import * as h from './common.js';
import {nodeName} from './research-view.js';
import {graphData, layoutGraph, relations, nodeStates, activityLabel, phaseName} from './node-model.js';

export function graphState(key) {
  h.viewState.graphs ??= {};
  return h.viewState.graphs[key] ??= {direction: 'LR', highlight: 'both', follow: false};
}
const truncate = (text, length) => String(text || '').length > length ? String(text).slice(0, length - 1) + '…' : String(text || '');
function moduleTitle(name){
  if(name.length<=23)return name;
  const start=name.length-22;
  return '…'+name.slice(Math.max(start,name.indexOf('.',start-1)+1));
}
const kindName = n => n.display?.kind || (n.is_main ? '主定理' : ({definition:'定义',lemma:'引理',theorem:'定理',proposition:'命题',corollary:'推论',assertion:'正文断言',example:'例子',background:'背景',external:'外部',module:'工程模块',imported:'归档外'})[n.kind] || '');
export function graphSearchNode(nodes,query){
  const q=query.trim().toLowerCase();if(!q)return undefined;
  return nodes.find(n=>n.id.toLowerCase()===q)||nodes.find(n=>nodeName(n).toLowerCase()===q)||
    nodes.find(n=>nodeName(n).toLowerCase().includes(q))||
    nodes.find(n=>(n.id+' '+n.statement).toLowerCase().includes(q));
}

export function mountGraph(container, rawNodes, options = {}) {
  const state = graphState(options.key || 'graph'), graph = graphData(rawNodes);
  const imports=options.kind==='imports', item=imports?'模块':'节点', selectedLabel=imports?'当前模块':'当前结论';
  let selected = graph.byId.has(options.selected) ? options.selected : graph.byId.has(state.selected) ? state.selected : graph.nodes[0]?.id;
  let layout, drag = null, camera, origin, suppressBlankClick=false;
  const prefix = (options.id || 'research-graph').replace(/[^a-zA-Z0-9_-]/g, '');
  container.innerHTML = `<div class="research-graph ${state.expanded?'graph-expanded':''}" data-graph-key="${h.esc(options.key)}">
    <div class="graph-toolbar">
      <div class="graph-find"><input id="${prefix}-search" aria-label="${imports?'搜索并定位 Lean 模块':'搜索并定位依赖图节点'}" placeholder="${imports?'搜索模块名，按 Enter 定位':'输入结论关键词，按 Enter 定位'}" list="${prefix}-options"><datalist id="${prefix}-options">${graph.nodes.map(n => `<option value="${h.esc(nodeName(n))}">${h.esc(kindName(n))}</option>`).join('')}</datalist></div>
      <div class="graph-selects"><select aria-label="依赖图方向"><option value="LR">从左到右</option><option value="TB">从上到下</option></select>
        <select aria-label="依赖路径高亮"><option value="both">上下游路径</option><option value="upstream">${imports?'导入了谁':'仅前置依赖'}</option><option value="downstream">${imports?'被谁导入':'仅后续结论'}</option><option value="all">全部连线</option></select></div>
    </div>
    <div class="graph-diagnostics" hidden></div>
    <div class="graph-viewport">
      <div class="graph-pan" role="region" aria-label="${imports?'模块导入滚动区域':'依赖图滚动区域'}" aria-describedby="${prefix}-navigation" tabindex="0"><svg class="dag-canvas" xmlns="http://www.w3.org/2000/svg" role="group" aria-label="${imports?'模块导入图':'节点依赖图'}"></svg></div>
      <div class="graph-tools"><button type="button" aria-label="放大依赖图" title="放大">+</button><button type="button" aria-label="缩小依赖图" title="缩小">−</button><span class="graph-zoom" aria-live="polite"></span><button type="button" data-fit title="适合全图">适合全图</button><button type="button" data-focus>聚焦${item}</button><button type="button" data-expand aria-label="展开依赖图工作区">展开</button><button type="button" data-export>导出 SVG</button></div>
      <svg class="graph-minimap" xmlns="http://www.w3.org/2000/svg" aria-label="依赖图缩略图，点击定位" role="img"></svg>
      <div class="graph-view-caption"></div>
    </div>
    <div class="graph-foot"><span id="${prefix}-navigation">滚轮上下 · Shift + 滚轮左右 · Ctrl/⌘ + 滚轮缩放</span>${imports||options.offline?'':'<label><input type="checkbox" data-follow> 跟随最新节点进度</label>'}</div>
  </div>`;
  const root = container.querySelector('.research-graph'), pane = root.querySelector('.graph-pan'), svg = pane.querySelector('.dag-canvas'),
    minimap = root.querySelector('.graph-minimap'), direction = root.querySelector('[aria-label="依赖图方向"]'),
    highlight = root.querySelector('[aria-label="依赖路径高亮"]'), search = root.querySelector('input[list]'), follow = root.querySelector('[data-follow]');
  direction.value = state.direction; highlight.value = state.highlight; if(follow)follow.checked = state.follow;
  const size = () => ({width: Math.max(1, pane.clientWidth), height: Math.max(1, pane.clientHeight)});
  function saveCamera() {
    const box = size();
    camera.x = origin.x + pane.scrollLeft / camera.zoom;
    camera.y = origin.y + pane.scrollTop / camera.zoom;
    root.querySelector('.graph-zoom').textContent = Math.round(camera.zoom * 100) + '%';
    const viewport = minimap.querySelector('.minimap-viewport');
    if (viewport) {
      for (const [key, value] of Object.entries({x:camera.x,y:camera.y,width:box.width/camera.zoom,height:box.height/camera.zoom})) viewport.setAttribute(key, value);
    }
    state.camera = {...camera};
  }
  function resizeCanvas(box) {
    const {zoom} = camera;
    const width = Math.max(box.width, Math.ceil((layout.width + 40) * zoom));
    const height = Math.max(box.height, Math.ceil((layout.height + 40) * zoom));
    origin = {x:(layout.width - width / zoom) / 2, y:(layout.height - height / zoom) / 2};
    svg.setAttribute('width', width);
    svg.setAttribute('height', height);
    svg.setAttribute('viewBox', `${origin.x} ${origin.y} ${width / zoom} ${height / zoom}`);
  }
  function updateCamera() {
    const box = size();
    resizeCanvas(box);
    const visible = size();
    // Scrollbars can change the available space on either axis.
    if (visible.width !== box.width || visible.height !== box.height) resizeCanvas(visible);
    pane.scrollLeft = (camera.x - origin.x) * camera.zoom;
    pane.scrollTop = (camera.y - origin.y) * camera.zoom;
    saveCamera();
  }
  function fit() {
    const box = {width:Math.max(1, pane.offsetWidth), height:Math.max(1, pane.offsetHeight)};
    const zoom = Math.min(1.2, box.width / (layout.width + 40), box.height / (layout.height + 40));
    state.cameraMode='fit';camera = {zoom, x: (layout.width - box.width / zoom) / 2, y: (layout.height - box.height / zoom) / 2}; updateCamera();
  }
  function focus(id = selected) {
    const p = layout.positions.get(id); if (!p) return;
    const box = size(), zoom = Math.min(1.1, Math.max(.78, camera?.zoom || .85));
    state.cameraMode='focus';camera = {zoom, x:p.x + p.w/2 - box.width/zoom * (state.direction === 'LR' ? .72 : .5),
      y:p.y + p.h/2 - box.height/zoom * (state.direction === 'TB' ? .68 : .5)}; updateCamera();
  }
  function zoom(factor, point = null) {
    saveCamera();
    state.cameraMode='manual';
    const box = size(), next = Math.min(2.5, Math.max(.08, camera.zoom * factor)),
      px = point?.x ?? box.width / 2, py = point?.y ?? box.height / 2;
    camera.x += px / camera.zoom - px / next; camera.y += py / camera.zoom - py / next; camera.zoom = next; updateCamera();
  }
  function pick(id, move = false) {
    if (!graph.byId.has(id)) return;
    selected = state.selected = id;state.overview=false;
    const related = relations(graph, id), mode = state.highlight;
    const hot = nodeId => mode === 'all' || nodeId === id ||
      (mode !== 'downstream' && related.ancestors.has(nodeId)) || (mode !== 'upstream' && related.descendants.has(nodeId));
    svg.querySelectorAll('[data-node-id]').forEach(el => {
      el.classList.toggle('selected', el.dataset.nodeId === id); el.classList.toggle('dimmed', !hot(el.dataset.nodeId));
      el.setAttribute('aria-pressed', el.dataset.nodeId === id ? 'true' : 'false');
    });
    svg.querySelectorAll('[data-edge-from]').forEach(el => {
      const relevant = hot(el.dataset.edgeFrom) && hot(el.dataset.edgeTo);
      el.classList.toggle('highlighted', relevant && mode !== 'all'); el.classList.toggle('dimmed', !relevant);
    });
    minimap.querySelectorAll('[data-mini-id]').forEach(el => el.classList.toggle('selected', el.dataset.miniId === id));
    root.querySelector('.graph-view-caption').textContent = `${selectedLabel}：${nodeName(graph.byId.get(id))} · ${graph.nodes.length} 个${item} · ${graph.edges.filter(e=>e.kind==='proof').length} 条${imports?'直接导入':'证明依赖'}`;
    if (move) focus(id);
    options.onSelect?.(id, graph.byId.get(id));
  }
  function clearHighlight(notify=true){
    state.overview=true;
    svg.querySelectorAll('.dimmed,.highlighted,.selected').forEach(el=>el.classList.remove('dimmed','highlighted','selected'));
    svg.querySelectorAll('[data-node-id]').forEach(el=>el.setAttribute('aria-pressed','false'));
    minimap.querySelectorAll('.selected').forEach(el=>el.classList.remove('selected'));
    root.querySelector('.graph-view-caption').textContent=`全部 ${graph.nodes.length} 个${item} · 点选查看详情`;
    if(notify)options.onBlank?.();
  }
  function followLatest(move=true,onlyChanges=false){
    if(!state.follow)return false;
    const latest=graph.nodes.filter(n=>n.activity&&!n.activity.stale&&typeof n.activity.updated_at==='string')
      .sort((a,b)=>b.activity.updated_at.localeCompare(a.activity.updated_at))[0];
    if(!latest||onlyChanges&&latest.id===selected)return false;
    pick(latest.id,move&&latest.id!==selected);
    return true;
  }
  function edgePath(edge) {
    const from = layout.positions.get(edge.from), to = layout.positions.get(edge.to);
    if(edge.from===edge.to)return `M${from.x+from.w*.7},${from.y} C${from.x+from.w+45},${from.y-65} ${from.x-45},${from.y-65} ${from.x+from.w*.3},${from.y}`;
    if (state.direction === 'TB') {
      const x = from.x+from.w/2, y = from.y+from.h, tx = to.x+to.w/2, ty = to.y, mid = (y+ty)/2;
      return `M${x},${y} C${x},${mid} ${tx},${mid} ${tx},${ty}`;
    }
    const x = from.x+from.w, y = from.y+from.h/2, tx = to.x, ty = to.y+to.h/2, mid = (x+tx)/2;
    return `M${x},${y} C${mid},${y} ${mid},${ty} ${tx},${ty}`;
  }
  function nodeLabels(n){
    const status=n.display_status||n.state_label||(nodeStates[n.state_key]||nodeStates.pending)[0], live=n.activity;
    const name=nodeName(n), activity=live?[activityLabel(live),phaseName(live.phase)]:[];
    return {
      tooltip:[...(imports?[name]:[]),n.id,n.statement,status,...(live?[activity.join(' · ')]:[])].join('\n'),
      accessible:[name,n.id,status,...activity].join('，'),
      status:live&&!live.stale&&['running','waiting','failed'].includes(live.state)?
        activity[0]+' · '+truncate(activity[1],13):status,
      pulse:Boolean(live?.executing&&!live.stale)
    };
  }
  function updateActivity(activities){
    for(const element of svg.querySelectorAll('[data-node-id]')){
      const n=graph.byId.get(element.dataset.nodeId);
      n.activity=activities[n.id];
      const {tooltip,accessible,status,pulse}=nodeLabels(n);
      const title=element.querySelector('title'),label=element.querySelector('.dag-state');
      if(title.textContent!==tooltip)title.textContent=tooltip;
      if(label.textContent!==status)label.textContent=status;
      if(element.getAttribute('aria-label')!==accessible)element.setAttribute('aria-label',accessible);
      if(element.classList.contains('is-executing')!==pulse){
        element.classList.toggle('is-executing',pulse);
        element.querySelector('.dag-pulse').setAttribute('visibility',pulse?'visible':'hidden');
      }
    }
    followLatest(true,true);
  }
  function draw() {
    layout = layoutGraph(graph, state.direction);
    const diagnostic = root.querySelector('.graph-diagnostics'), problems = [];
    if (layout.cyclic.size) problems.push('依赖存在环：' + [...layout.cyclic].join(', '));
    if (graph.nodes.some(n => n.external)) problems.push(imports?'虚线框表示当前归档中没有唯一对应源码的模块。':'虚线框标出当前报告未提供的依赖，不能算作已验证节点。');
    if (graph.duplicates.length) problems.push('重复'+item+'标识：' + graph.duplicates.join(', '));
    diagnostic.hidden = !problems.length; diagnostic.textContent = problems.join(' ');
    svg.innerHTML = `<defs><marker id="${prefix}-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#91a7b4"/></marker></defs><g class="dag-world">` +
      graph.edges.map(e => `<path class="dag-edge ${e.kind==='context'?'context-edge':''} ${e.indirect?'via-auxiliary':''} ${e.kind==='proof'&&layout.cyclic.has(e.from)&&layout.components.get(e.from)===layout.components.get(e.to)?'cycle-edge':''}" data-edge-from="${h.esc(e.from)}" data-edge-to="${h.esc(e.to)}" d="${edgePath(e)}" marker-end="url(#${prefix}-arrow)"><title>${h.esc(e.from+' → '+e.to+(e.kind==='context'?'（背景联系，不作证明前提）':e.indirect?'（经过隐藏的辅助节点）':''))}</title></path>`).join('') +
      graph.nodes.map(n => {
        const p=layout.positions.get(n.id), name=nodeName(n), title=imports?moduleTitle(name):truncate(name,23),
          color=n.display_color||(nodeStates[n.state_key]||nodeStates.pending)[1],
          {tooltip,accessible,status,pulse}=nodeLabels(n);
        return `<g class="dag-node ${n.external?'external-node':''} ${layout.cyclic.has(n.id)?'cycle-node':''} ${pulse?'is-executing':''}" style="--node-color:${color}" transform="translate(${p.x},${p.y})" data-node-id="${h.esc(n.id)}" role="button" tabindex="0" aria-label="${h.esc(accessible)}">
          <title>${h.esc(tooltip)}</title>
          <rect class="dag-node-face" width="${p.w}" height="${p.h}" rx="10"/><rect class="dag-node-bar" x="0" y="12" width="3" height="58" rx="1"/>
          <text class="dag-title" x="13" y="24">${h.esc(title)}</text><text class="dag-kind" x="211" y="23" text-anchor="end">${h.esc(n.display?.number?'p.'+n.display.page:kindName(n))}</text>
          <text class="dag-description" x="13" y="44">${h.esc(truncate(n.display?(n.display.number?(n.dependencies||[]).length+' 项证明前提':n.display.paper_item?(n.display.numbered?'PDF 编号待定位':'当前论文 · 未编号正文'):'原始候选 · 无独立 PDF 编号'):String(n.statement||'').includes('\\begin')?kindName(n)+' · '+(n.dependencies||[]).length+' 项证明前提':n.statement,32))}</text><circle class="dag-state-dot" cx="16" cy="63" r="3"/>
          <text class="dag-state" x="25" y="67">${h.esc(status)}</text>
          <circle class="dag-pulse" cx="206" cy="62" r="5" visibility="${pulse?'visible':'hidden'}"/></g>`;
      }).join('') + '</g>';
    minimap.setAttribute('viewBox',`0 0 ${layout.width} ${layout.height}`);
    minimap.innerHTML = graph.edges.map(e=>`<path d="${edgePath(e)}" class="minimap-edge"/>`).join('') +
      graph.nodes.map(n=>{const p=layout.positions.get(n.id);return `<rect data-mini-id="${h.esc(n.id)}" x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="8" fill="${n.display_color||(nodeStates[n.state_key]||nodeStates.pending)[1]}"/>`;}).join('') + '<rect class="minimap-viewport"/>';
    const layoutKey=state.direction+'|'+graph.nodes.map(n=>n.id).join(',')+'|'+graph.edges.map(e=>e.from+'>'+e.to+e.kind).join(',');
    if (state.layoutKey===layoutKey && state.camera) {camera={...state.camera};updateCamera();}
    else {state.layoutKey=layoutKey;camera={zoom:.85,x:0,y:0};if(options.fitInitial||layout.width<1200&&layout.height<650)fit();else focus();}
    const overview=state.overview;
    if(!followLatest()){pick(selected);if(overview&&options.clearOnBlank)clearHighlight(false);}
  }
  svg.addEventListener('click',e=>{const n=e.target.closest('[data-node-id]');if(n)pick(n.dataset.nodeId);else if(options.clearOnBlank&&!suppressBlankClick)clearHighlight();suppressBlankClick=false;});
  pane.addEventListener('scroll',saveCamera,{passive:true});
  svg.addEventListener('pointerdown',e=>{
    if(e.button!==0||e.target.closest('[data-node-id]'))return;
    drag={x:e.clientX,y:e.clientY,left:pane.scrollLeft,top:pane.scrollTop,moved:false};
    svg.setPointerCapture(e.pointerId);svg.classList.add('dragging');
  });
  svg.addEventListener('pointermove',e=>{
    if(!drag)return;
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    if(Math.hypot(dx,dy)>4)drag.moved=true;
    if(!drag.moved)return;
    state.cameraMode='manual';pane.scrollLeft=drag.left-dx;pane.scrollTop=drag.top-dy;
  });
  const stop=()=>{suppressBlankClick=Boolean(drag?.moved);drag=null;svg.classList.remove('dragging');};svg.addEventListener('pointerup',stop);svg.addEventListener('pointercancel',stop);
  pane.addEventListener('wheel',e=>{
    const unit=e.deltaMode===1?18:e.deltaMode===2?pane.clientWidth:1;
    if(e.ctrlKey||e.metaKey){
      e.preventDefault();
      const rect=pane.getBoundingClientRect();
      zoom(Math.exp(-e.deltaY*unit*.003),{x:e.clientX-rect.left,y:e.clientY-rect.top});
    }else if(e.shiftKey&&e.deltaY&&!e.deltaX&&pane.scrollWidth>pane.clientWidth){
      e.preventDefault();state.cameraMode='manual';pane.scrollLeft+=e.deltaY*unit;
    }else if(pane.scrollWidth>pane.clientWidth||pane.scrollHeight>pane.clientHeight){
      state.cameraMode='manual';
    }
  },{passive:false});
  pane.addEventListener('keydown',e=>{const node=e.target.closest('[data-node-id]');if(node&&['Enter',' '].includes(e.key)){e.preventDefault();pick(node.dataset.nodeId);return;}if(e.target!==pane)return;const steps={ArrowLeft:[-60,0],ArrowRight:[60,0],ArrowUp:[0,-60],ArrowDown:[0,60]};if(steps[e.key]){e.preventDefault();state.cameraMode='manual';pane.scrollBy(...steps[e.key]);}else if(e.key==='Escape'&&options.clearOnBlank&&!state.expanded)clearHighlight();else if(e.key==='0')fit();else if(e.key==='+')zoom(1.25);else if(e.key==='-')zoom(.8);});
  minimap.addEventListener('click',e=>{const matrix=minimap.getScreenCTM();if(!matrix)return;const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse()),box=size();state.cameraMode='manual';camera.x=p.x-box.width/camera.zoom/2;camera.y=p.y-box.height/camera.zoom/2;updateCamera();});
  root.querySelector('[aria-label="放大依赖图"]').addEventListener('click',()=>zoom(1.25));
  root.querySelector('[aria-label="缩小依赖图"]').addEventListener('click',()=>zoom(.8));
  root.querySelector('[data-fit]').addEventListener('click',fit);root.querySelector('[data-focus]').addEventListener('click',()=>focus());
  const expand=root.querySelector('[data-expand]');
  function expandedLabel(value){expand.textContent=value?'收起':'展开';expand.setAttribute('aria-expanded',String(value));expand.setAttribute('aria-label',value?'收起依赖图工作区':'展开依赖图工作区');}
  function setExpanded(value){state.expanded=value;root.classList.toggle('graph-expanded',value);expandedLabel(value);fit();}
  expandedLabel(Boolean(state.expanded));expand.addEventListener('click',()=>setExpanded(!root.classList.contains('graph-expanded')));
  root.addEventListener('keydown',e=>{if(e.key==='Escape'&&root.classList.contains('graph-expanded')){setExpanded(false);expand.focus();}});
  direction.addEventListener('change',()=>{state.direction=direction.value;state.camera=null;draw();});
  highlight.addEventListener('change',()=>{state.highlight=highlight.value;pick(selected);});follow?.addEventListener('change',()=>{state.follow=follow.checked;if(state.follow)followLatest();});
  search.value=state.search||'';search.addEventListener('input',()=>{state.search=search.value;});
  search.addEventListener('keydown',e=>{if(e.key!=='Enter')return;e.preventDefault();const match=graphSearchNode(graph.nodes,search.value);if(match)pick(match.id,true);else root.querySelector('.graph-view-caption').textContent='没有匹配的节点；可从节点清单选择。';});
  root.querySelector('[data-export]').addEventListener('click',()=>{
    const styles=`.dag-edge{fill:none;stroke:#a8bbc6;stroke-width:1.5}.context-edge{stroke-dasharray:5 5}.via-auxiliary{stroke-dasharray:3 4}.cycle-edge{stroke:#c35361}.dag-node-face{fill:white;stroke:#d6e2e9}.external-node .dag-node-face{stroke-dasharray:5 4}.dag-node-bar,.dag-state-dot{fill:var(--node-color)}text{font-family:Arial,sans-serif;fill:#40516b}.dag-title{font-size:11px;font-weight:bold}.dag-kind{font-size:9px}.dag-description{font-size:10px}.dag-state{font-size:10px}.dag-pulse{fill:#488bd3}`;
    const exported=`<svg xmlns="http://www.w3.org/2000/svg" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}"><title>${imports?'Lean 源码模块的直接导入':'研究节点依赖与已有状态'}</title><style>${styles}</style>${svg.innerHTML}</svg>`;
    const url=URL.createObjectURL(new Blob([exported],{type:'image/svg+xml;charset=utf-8'})),link=document.createElement('a');link.href=url;link.download=options.filename||'research-dependencies.svg';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  draw();
  let previousWidth=pane.offsetWidth,previousHeight=pane.offsetHeight;
  const observer=new ResizeObserver(()=>{
    if(!root.isConnected){observer.disconnect();return;}
    const width=pane.offsetWidth,height=pane.offsetHeight;
    if(width===previousWidth&&height===previousHeight)return;
    if(state.cameraMode==='fit')fit();
    else{camera.x+=(previousWidth-width)/camera.zoom/2;camera.y+=(previousHeight-height)/camera.zoom/2;updateCamera();}
    previousWidth=width;previousHeight=height;
  });
  observer.observe(pane);
  return {select:(id,move=false)=>pick(id,move),fit,focus,graph,updateActivity,get selected(){return selected;}};
}
