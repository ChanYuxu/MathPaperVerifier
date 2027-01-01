import * as h from './common.js';

const roots = new Map([
  ['exports','导出包'], ['work','工作稿（未验收）'], ['input','原始输入'],
  ['reviews','审查记录'], ['artifacts','冻结证据'], ['commands','命令与回执']
]);
const rootOrder = [...roots.keys()];
const deliveryName = /^(?:report\.html|correspondence\.json|assessment\.json|source-evidence\.json|change-impact\.json|manifest\.json|main\.tex|candidate\.json|active-target-evidence\.md|report\.md|changes\.diff|changes\.md|REPRODUCE\.md)$/;

export function filterRunFiles(files, group, query) {
  const term=query.trim().toLocaleLowerCase();
  return files.filter(file=>{
    if(group==='deliveries'){
      const delivered=file.group==='export'
        ? /^exports\/[^/]+\/(?:[^/]+$|(?:lean-project|input|subject)\/)/.test(file.path)
        : file.group!=='working'&&(deliveryName.test(file.name)||/\/(?:clean|marked|review)\/.*\.pdf$/i.test(file.path));
      if(!delivered)return false;
    }else if(group&&file.group!==group)return false;
    return !term||file.path.toLocaleLowerCase().includes(term)||file.name.toLocaleLowerCase().includes(term);
  });
}

export function fileTree(files) {
  const root={path:'',directories:new Map(),files:[],count:0};
  for(const file of files){
    const segments=file.path.split('/');
    segments.pop();
    let folder=root;
    folder.count++;
    for(const name of segments){
      if(!folder.directories.has(name)){
        const path=folder.path?folder.path+'/'+name:name;
        folder.directories.set(name,{name,path,directories:new Map(),files:[],count:0});
      }
      folder=folder.directories.get(name);
      folder.count++;
    }
    folder.files.push(file);
  }
  return root;
}

function compareNames(left,right){
  return left.localeCompare(right,'zh-CN',{numeric:true,sensitivity:'base'})||left.localeCompare(right);
}

function fileRow(data,file){
  const attributes=h.esc(file.path), size=typeof file.bytes==='number'?h.size(file.bytes):'';
  const information='<code>'+attributes+'</code>'+(file.sha256?'<code>'+h.esc(file.sha256)+'</code>':'');
  return '<div class="tree-file"><button type="button" class="tree-file-name" data-file="'+attributes+
    '" title="'+attributes+'">'+h.esc(file.name)+'</button><div class="tree-file-actions"><span>'+h.esc(size)+
    '</span>'+h.technical('文件信息',information)+'<a class="button secondary small" href="'+
    h.esc(h.fileUrl(data,file.path,true))+'" download>下载</a></div></div>';
}

function fillFolder(element,folder,data,openPaths,searching){
  const children=[...folder.directories.values()];
  children.sort((a,b)=>{
    if(!folder.path){
      const index=name=>rootOrder.includes(name)?rootOrder.indexOf(name):rootOrder.length;
      const priority=index(a.name)-index(b.name);
      if(priority)return priority;
    }
    return compareNames(a.name,b.name);
  });
  for(const child of children){
    const details=document.createElement('details');
    details.className='file-directory';
    details.dataset.directory=child.path;
    const label=!folder.path&&roots.get(child.name);
    details.innerHTML='<summary><span class="file-directory-name">'+h.esc(label||child.name)+'</span>'+
      (label?'<code class="file-directory-physical">'+h.esc(child.name)+'</code>':'')+
      '<span class="file-directory-count">'+child.count+' 项</span></summary><div class="file-directory-contents"></div>';
    const body=details.lastElementChild;
    const populate=()=>{if(!body.hasChildNodes())fillFolder(body,child,data,openPaths,searching);};
    details.open=searching||openPaths.has(child.path);
    if(details.open)populate();
    details.addEventListener('toggle',()=>{
      if(!details.isConnected)return;
      if(details.open)populate();
      if(!searching){
        if(details.open)openPaths.add(child.path);
        else openPaths.delete(child.path);
      }
    });
    element.append(details);
  }
  const rows=[...folder.files].sort((a,b)=>compareNames(a.name,b.name));
  if(rows.length)element.insertAdjacentHTML('beforeend',rows.map(file=>fileRow(data,file)).join(''));
}

export function renderFiles(container,data){
  h.viewState.fileBrowsers??=new Map();
  const browsers=h.viewState.fileBrowsers;
  if(!browsers.has(data.run.key))browsers.set(data.run.key,{query:'',group:'',open:new Set(['exports'])});
  const state=browsers.get(data.run.key);
  const toolbar='<div class="toolbar file-tree-toolbar"><input id="file-search" class="search" type="search" placeholder="搜索文件名或路径…" aria-label="搜索成果文件">'+
    '<select id="file-group" aria-label="选择文件类型"><option value="">所有文件</option><option value="deliveries">交付与报告</option>'+
    '<option value="export">导出包</option><option value="working">工作稿</option><option value="evidence">冻结证据</option>'+
    '<option value="command">命令回执与输出</option></select><span id="file-count" class="note" aria-live="polite"></span></div>'+
    '<div id="file-list" class="file-tree"></div>';
  container.innerHTML=h.panel('成果与研究文件','',toolbar);
  const input=container.querySelector('#file-search'),group=container.querySelector('#file-group'),
    list=container.querySelector('#file-list'),count=container.querySelector('#file-count');
  input.value=state.query;group.value=state.group;
  function update(){
    state.query=input.value;state.group=group.value;
    const files=filterRunFiles(data.files,state.group,state.query);
    count.textContent=files.length+' 个文件';
    list.replaceChildren();
    if(files.length)fillFolder(list,fileTree(files),data,state.open,Boolean(state.query.trim()));
    else list.innerHTML=h.empty('没有匹配的文件。');
  }
  input.addEventListener('input',update);group.addEventListener('change',update);update();
}
