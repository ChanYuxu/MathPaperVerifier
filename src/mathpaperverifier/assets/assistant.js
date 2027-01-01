(() => {
 'use strict';
 const $=id=>document.getElementById(id);let active=null,messages=[];
 const live=document.body.dataset.live==='true'&&!window.mpvReader.readOnly;let proposalContext=null;
 const packet=()=>window.mpvReader.context($('qa-scope').value==='overview');
 function status(text){$('qa-status').textContent=text;}
 function context(){const p=packet();$('qa-context').textContent=(p.node?p.source_item?.label||p.node:'Entire paper')+' · '+(live?'Local assistant. Answers do not affect the verdict.':'Offline. Copy the question with its evidence.');return p;}
 function noteKey(p){return 'mpv-note:'+p.request_sha256+':'+p.binding+':'+p.node;}
 function add(role,text){const article=document.createElement('article'),title=document.createElement('strong'),body=document.createElement('p');title.textContent=role==='user'?'You':'Agent';body.textContent=text;article.append(title,body);$('qa-log').append(article);}
 $('qa-toggle').onclick=()=>{$('qa-panel').hidden=!$('qa-panel').hidden;if(!$('qa-panel').hidden){const p=context();try{$('qa-note').value=localStorage.getItem(noteKey(p))||'';}catch{}}};
 $('qa-close').onclick=()=>$('qa-panel').hidden=true;
 $('qa-scope').onchange=context;
 $('qa-import-button').onclick=()=>{try{const row=JSON.parse($('qa-import-note').value),p=context();if(row.request_sha256!==p.request_sha256||row.binding!==p.binding||row.node!==p.node||typeof row.text!=='string')throw Error('This note belongs to a different version or item.');$('qa-proposed-note').textContent=row.text;proposalContext=p;$('qa-proposal').hidden=false;status('Preview only. Save to keep these notes.');}catch(e){status(e.message);}};
 $('qa-copy-button').onclick=async()=>{const value=JSON.stringify({...context(),question:$('qa-question').value},null,2);$('qa-copy').value=value;$('qa-copy').hidden=false;try{await navigator.clipboard.writeText(value);status('Question and evidence copied.');}catch{status('Question and evidence ready to copy.');}};
 $('qa-save-note').onclick=async()=>{try{const p=context(),row={binding:p.binding,node:p.node,text:$('qa-note').value,state:'open',changes_acceptance:false};localStorage.setItem(noteKey(p),row.text);if(live){const response=await fetch('/api/annotations',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({binding:row.binding,node:row.node,text:row.text,state:row.state})});const result=await response.json();if(!response.ok)throw Error(result.error);status('Note saved for this version. The verdict is unchanged.');}else status('Saved in this browser. Export as JSON.');}catch(e){status(e.message);}};
 $('qa-export-note').onclick=()=>{const p=context(),row={schema:'mpv-reader-note/1',request_sha256:p.request_sha256,binding:p.binding,node:p.node,text:$('qa-note').value,state:'open',changes_acceptance:false};const a=document.createElement('a');a.download='review-note.json';a.href='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(row,null,2));a.click();};
 $('qa-apply').onclick=()=>{const p=context();if(proposalContext&&(p.binding!==proposalContext.binding||p.node!==proposalContext.node)){status('This suggestion belongs to a different version or item.');return;}$('qa-note').value=$('qa-proposed-note').textContent;$('qa-proposal').hidden=true;status('Suggestion added. Save the note to keep it. The verdict is unchanged.');};
 $('qa-stop').onclick=async()=>{await fetch('/api/assistant/cancel',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});status('Stopping the assistant…');};
 $('qa-send').hidden=!live;$('qa-stop').hidden=!live;
 $('qa-form').onsubmit=async e=>{e.preventDefault();if(!live){$('qa-copy-button').click();return;}if(active)return;const question=$('qa-question').value.trim();if(!question)return;
  try{const p=context();$('qa-send').disabled=true;status('Starting assistant…');const response=await fetch('/api/assistant',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({binding:p.binding,node:p.node,question,messages:messages.slice(-10)})});const value=await response.json();if(!response.ok)throw Error(value.error);active=value.id;add('user',question);messages.push({role:'user',text:question});
   while(active){await new Promise(resolve=>setTimeout(resolve,700));const reply=await fetch('/api/assistant/'+active);if(!reply.ok)throw Error('Could not load the response status');const result=await reply.json();if(result.state==='running')continue;active=null;if(result.state!=='done')throw Error(result.error||result.state);add('assistant',result.answer.answer);messages.push({role:'assistant',text:result.answer.answer});
    for(const source of result.answer.sources||[]){if(source.node){const button=document.createElement('button');button.dataset.node=source.node;button.textContent=source.label;$('qa-log').append(button);}}
    if(result.answer.note){$('qa-proposed-note').textContent=result.answer.note;proposalContext=p;$('qa-proposal').hidden=false;}
    status((context().binding!==result.binding?'Based on an earlier snapshot · ':'')+(result.synthetic?'Test response · ':'')+'Answered · Input '+(result.usage?.input_tokens??'Unreported')+' / Cached '+(result.usage?.cached_input_tokens??'Unreported')+' / Output '+(result.usage?.output_tokens??'Unreported')+' token');
   }
  }catch(error){active=null;status(error.message);}finally{$('qa-send').disabled=false;}
 };
})();
