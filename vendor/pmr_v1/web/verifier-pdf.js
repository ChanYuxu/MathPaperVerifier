import * as h from './common.js';

export async function continuousPDF(host,data,file,{marks,onMarkSelect}){
  host.innerHTML=h.empty('正在读取论文 PDF…');
  try{
    const info=await h.pdfInfo(data,file.path,{sha256:file.sha256});
    if(!host.isConnected)return;
    if(!Number.isSafeInteger(info.pages)||info.pages<1)throw new Error('无法读取论文 PDF 页数。');
    host.innerHTML=`<div class="pdf-controls">
      <label>第 <input type="number" min="1" max="${info.pages}" value="1" aria-label="论文 PDF页码"> / ${info.pages} 页</label>
      <select aria-label="论文 PDF缩放"><option value="100">适合宽度</option><option value="125">125%</option><option value="150">150%</option><option value="200">200%</option></select>
      </div><div class="reader-pdf-scroll" role="region" tabindex="0" aria-label="论文 PDF 连续滚动"><div class="reader-pdf-pages"></div></div>`;
    const frame=host.querySelector('.reader-pdf-scroll'),stack=frame.firstElementChild,
      input=host.querySelector('input'),zoom=host.querySelector('select');
    const surfaces=[],byNode=new Map(),fragment=document.createDocumentFragment();
    for(let page=1;page<=info.pages;page++){
      const surface=document.createElement('div');
      surface.className='reader-pdf-surface';
      surface.dataset.pdfPage=String(page);
      const [width,height]=info.page_sizes?.[page-1]||info.page_sizes?.[0]||[210,297];
      surface.style.aspectRatio=width+' / '+height;
      surface.innerHTML='<img decoding="async" alt="论文 PDF 第 '+page+' 页">'+
        '<div class="reader-pdf-marks" hidden></div><p class="notice reader-pdf-failure" hidden>此页未能显示。可打开原 PDF 核对。</p>';
      const image=surface.firstElementChild,overlay=surface.querySelector('.reader-pdf-marks'),
        failure=surface.querySelector('.reader-pdf-failure');
      image.addEventListener('load',()=>{overlay.hidden=false;});
      image.addEventListener('error',()=>{image.hidden=true;failure.hidden=false;});
      for(const mark of marks(page)){
        const control=document.createElement('button');
        control.type='button';
        control.className='reader-pdf-mark';
        control.dataset.paperNode=mark.id;
        control.title=mark.label;
        control.setAttribute('aria-label',mark.label);
        control.setAttribute('aria-pressed','false');
        for(const [key,value] of Object.entries(mark.rect))control.style[key]=value+'%';
        control.addEventListener('click',()=>onMarkSelect(mark.id,page));
        overlay.append(control);
        if(!byNode.has(mark.id))byNode.set(mark.id,[]);
        byNode.get(mark.id).push({page,control,rect:mark.rect});
      }
      surfaces.push(surface);
      fragment.append(surface);
    }
    stack.append(fragment);
    const nearViewport=new IntersectionObserver(entries=>{
      if(!frame.isConnected){nearViewport.disconnect();return;}
      for(const entry of entries)if(entry.isIntersecting)loadPage(entry.target);
    },{root:frame,rootMargin:'240px 0px'});
    function loadPage(surface){
      nearViewport.unobserve(surface);
      const image=surface.firstElementChild;
      if(!image.hasAttribute('src'))image.src=h.pdfPageUrl(data,file.path,Number(surface.dataset.pdfPage),info.sha256);
    }
    surfaces.forEach(surface=>nearViewport.observe(surface));
    let selected,currentPage=1,scheduled=0,position,pageEdited=false;
    const inset=()=>Math.min(60,frame.clientHeight/4);
    function visiblePage(){
      const top=frame.scrollTop+inset();
      let first=0,last=surfaces.length;
      while(last-first>1){
        const middle=Math.floor((first+last)/2);
        if(surfaces[middle].offsetTop<=top)first=middle;
        else last=middle;
      }
      return first+1;
    }
    function report(page){
      currentPage=page;
      if(!pageEdited)input.value=String(page);
    }
    function rememberPosition(){
      const page=visiblePage(),surface=surfaces[page-1],width=stack.clientWidth;
      position={page,width,height:frame.clientHeight,
        top:(frame.scrollTop+inset()-surface.offsetTop)/surface.offsetHeight,
        left:frame.scrollLeft/Math.max(1,width)};
      return page;
    }
    function updatePosition(){
      const width=stack.clientWidth;
      if(width!==position.width||frame.clientHeight!==position.height){
        const surface=surfaces[position.page-1];
        frame.scrollTop=surface.offsetTop+position.top*surface.offsetHeight-inset();
        if(width!==position.width)frame.scrollLeft=position.left*width;
      }
      const page=rememberPosition();
      if(page!==currentPage)report(page);
    }
    function move(page,node,pageOffset){
      pageEdited=false;
      const number=Math.min(info.pages,Math.max(1,Math.round(Number(page)||1)));
      const offset=number===page&&Number.isFinite(pageOffset)&&pageOffset>=0&&pageOffset<1?pageOffset:null;
      const surface=surfaces[number-1],mark=offset===null?byNode.get(node)?.find(item=>item.page===number):null;
      loadPage(surface);
      // The destination has a stable page box before its image or marks appear.
      const bounds=surface.getBoundingClientRect(),viewport=frame.getBoundingClientRect();
      const top=bounds.top+bounds.height*(offset??(mark?mark.rect.top/100:0));
      const left=bounds.left+(mark?bounds.width*mark.rect.left/100:0);
      frame.scrollTop+=top-viewport.top-(mark||offset!==null?inset():8);
      if(mark&&(left<viewport.left||left>viewport.right-16))
        frame.scrollLeft+=left-viewport.left-12;
      input.value=String(number);
      report(number);
      rememberPosition();
    }
    function restore(saved){
      if(!Number.isInteger(saved?.page)||saved.page<1||saved.page>surfaces.length||
        !Number.isFinite(saved.top)||!Number.isFinite(saved.left))return false;
      if([...zoom.options].some(option=>option.value===saved.zoom)){
        zoom.value=saved.zoom;
        stack.style.width=saved.zoom+'%';
        h.viewState.pdfZoom[key]=saved.zoom;
      }
      const surface=surfaces[saved.page-1];
      loadPage(surface);
      frame.scrollTop=surface.offsetTop+saved.top*surface.offsetHeight-inset();
      frame.scrollLeft=saved.left*stack.clientWidth;
      report(rememberPosition());
      return true;
    }
    frame.addEventListener('scroll',()=>{
      if(scheduled)return;
      scheduled=requestAnimationFrame(()=>{
        scheduled=0;
        if(frame.isConnected)updatePosition();
      });
    },{passive:true});
    function commitPage(){if(pageEdited)move(input.value);}
    input.addEventListener('input',()=>{pageEdited=true;});
    input.addEventListener('change',commitPage);
    input.addEventListener('keydown',event=>{
      if(event.key==='Enter'){
        event.preventDefault();
        commitPage();
      }
    });
    h.viewState.pdfZoom??={};
    const key=data.run.key+'/'+file.path;
    zoom.value=h.viewState.pdfZoom[key]||'100';
    stack.style.width=zoom.value+'%';
    rememberPosition();
    zoom.addEventListener('change',()=>{
      updatePosition();
      h.viewState.pdfZoom[key]=zoom.value;
      stack.style.width=zoom.value+'%';
      updatePosition();
    });
    const observer=new ResizeObserver(()=>{
      if(!frame.isConnected){observer.disconnect();return;}
      updatePosition();
    });
    observer.observe(frame);
    observer.observe(stack);
    return {
      select(node,page,saved,pageOffset){
        for(const {control} of byNode.get(selected)||[])control.setAttribute('aria-pressed','false');
        selected=node;
        for(const {control} of byNode.get(node)||[])control.setAttribute('aria-pressed','true');
        if(!restore(saved)&&page)move(page,node,pageOffset);
      },
      snapshot(){
        updatePosition();
        return {page:position.page,top:position.top,left:position.left,zoom:zoom.value};
      }
    };
  }catch(error){if(host.isConnected)h.showPDFError(host,data,file.path,error);}
}
