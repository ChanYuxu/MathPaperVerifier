const preferenceKey='pmr-verifier-comparison-split';
const defaultShare={columns:.51,rows:.5};

export function mountComparisonSplit(layout){
  const handle=layout.querySelector('.reader-splitter'),preferences={};
  try{Object.assign(preferences,JSON.parse(localStorage.getItem(preferenceKey)));}catch{}
  let axis,available,minimum,share,drag;

  function resize(value){
    share=Math.min(1-minimum,Math.max(minimum,value));
    layout.style.setProperty('--paper-track',share+'fr');
    layout.style.setProperty('--lean-track',(1-share)+'fr');
    const percent=Math.round(share*100);
    handle.setAttribute('aria-valuenow',percent);
    handle.setAttribute('aria-valuetext','论文 '+percent+'%，Lean '+(100-percent)+'%');
  }
  function save(){
    preferences[axis]=share;
    try{localStorage.setItem(preferenceKey,JSON.stringify(preferences));}catch{}
  }
  function configure(){
    axis=getComputedStyle(layout).getPropertyValue('--split-axis').trim()==='rows'?'rows':'columns';
    const stacked=axis==='rows';
    available=Math.max(1,stacked?layout.clientHeight-handle.offsetHeight:layout.clientWidth-handle.offsetWidth);
    minimum=Math.min(.45,(stacked?190:220)/available);
    handle.setAttribute('aria-orientation',stacked?'horizontal':'vertical');
    handle.setAttribute('aria-label',stacked?'调整论文和 Lean 栏高':'调整论文和 Lean 栏宽');
    handle.setAttribute('aria-valuemin',Math.round(minimum*100));
    handle.setAttribute('aria-valuemax',Math.round((1-minimum)*100));
    handle.title=(stacked?'上下':'左右')+'拖动调整分栏，双击恢复默认';
    resize(Number.isFinite(preferences[axis])?preferences[axis]:defaultShare[axis]);
  }
  const position=event=>axis==='rows'?event.clientY:event.clientX;
  handle.addEventListener('pointerdown',event=>{
    if(event.button!==0||drag)return;
    event.preventDefault();
    handle.focus({preventScroll:true});
    handle.setPointerCapture(event.pointerId);
    drag={id:event.pointerId,axis,start:position(event),share};
    layout.classList.add('resizing-split');
  });
  handle.addEventListener('pointermove',event=>{
    if(!drag||drag.id!==event.pointerId||drag.axis!==axis)return;
    resize(drag.share+(position(event)-drag.start)/available);
  });
  function finish(event){
    if(!drag||drag.id!==event.pointerId)return;
    if(drag.axis===axis&&drag.share!==share)save();
    drag=null;
    layout.classList.remove('resizing-split');
  }
  for(const event of ['pointerup','pointercancel','lostpointercapture'])handle.addEventListener(event,finish);
  handle.addEventListener('dblclick',()=>{resize(defaultShare[axis]);save();});
  handle.addEventListener('keydown',event=>{
    const [less,more]=axis==='rows'?['ArrowUp','ArrowDown']:['ArrowLeft','ArrowRight'];
    const value={Home:minimum,End:1-minimum,[less]:share-.04,[more]:share+.04}[event.key];
    if(!Number.isFinite(value))return;
    event.preventDefault();
    resize(value);
    save();
  });
  configure();
  const observer=new ResizeObserver(()=>{
    if(!layout.isConnected){observer.disconnect();return;}
    if(!drag)configure();
  });
  observer.observe(layout);
}
