// Preview only. The unmodified source passage is always a separate view.
(() => {
  const displayed = /\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$\$[\s\S]*?\$\$|(?<!\\)\$(?:\\.|[^$\\])+\$|\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}[\s\S]*?\\end\{\1\}/g;
  const clean = s => s.replace(/(?<!\\)%[^\n]*/g,'').replace(/\\label\s*\{[^{}]*\}/g,'');
  function macros(files) {
    const result=Object.create(null);
    for(const [name,s] of Object.entries(files||{})){
      if(!name.match(/\.(tex|sty|cls)$/))continue;
      const source=s.split('\\begin{document}')[0].slice(0,60000);
      for(const m of source.matchAll(/\\(?:newcommand|providecommand|renewcommand)\*?\s*\{(\\[a-zA-Z]+)\}\s*(?:\[\d\])?\s*\{((?:[^{}]|\{[^{}]*\}){1,320})\}/g))result[m[1]]=m[2];
      for(const m of source.matchAll(/\\DeclareMathOperator\*?\s*\{(\\[a-zA-Z]+)\}\s*\{([^{}]{1,120})\}/g))result[m[1]]='\\operatorname{'+m[2]+'}';
    }
    return result;
  }
  function refs(s,state){
    return s.replace(/\\(eqref|ref)\{([^{}]+)\}/g,(v,command,id)=>{
      const num=state.tex_preview?.labels?.[id]?.number;
      return num?(command==='eqref'?'('+num+')':num):v;
    });
  }
  function prose(s,state){
    return refs(s,state).replace(/\\(?:begin|end)\{[a-zA-Z*._-]+\}(?:\[[^\]]*\])?/g,'')
      .replace(/---/g,'—').replace(/--/g,'–')
      .replace(/\\(?:emph|textit|textbf|textnormal|texttt)\{([^{}]+)\}/g,'$1')
      .replace(/\s*\n\s*\n\s*/g,'\n\n').replace(/(?<!\n)\n(?!\n)/g,' ').replace(/~/g,' ');
  }
  window.mpvTypeset=(source,state,title)=>{
    const section=document.createElement('section');section.className='tex-panel';
    const h=document.createElement('h3');h.textContent=title;section.append(h);
    const ref=document.createElement('small');ref.textContent=source.file+' · '+source.start_line+'–'+source.end_line;section.append(ref);
    const article=document.createElement('article');article.className='tex-prose';section.append(article);
    const raw=clean(source.excerpt??state.source_files?.[source.file]?.split('\n').slice(source.start_line-1,source.end_line).join('\n')??'');
    const local=macros(state.source_files), text=s=>article.append(document.createTextNode(prose(s,state)));
    let offset=0,errors=0;
    for(const m of raw.matchAll(displayed)){
      text(raw.slice(offset,m.index));offset=m.index+m[0].length;
      let expr=m[0],display=Boolean(m[1])||expr.startsWith('\\[')||expr.startsWith('$$');
      if(m[1]){
        expr=expr.slice(m[1].length+8,-m[1].length-6).trim();
        if(!m[1].startsWith('equation'))expr='\\begin{aligned}'+expr.replace(/\\(?:nonumber|notag)\b/g,'')+'\\end{aligned}';
      }else expr=expr.startsWith('$')&&!display?expr.slice(1,-1):expr.slice(2,-2);
      expr=refs(expr,state);
      const box=document.createElement(display?'div':'span');
      box.className=display?'math-display':'math-inline';
      try{
        if(expr.length>9500)throw Error('Long expression');
        katex.render(expr,box,{output:'mathml',displayMode:display,strict:'ignore',throwOnError:true,
          macros:{...local},maxExpand:300,maxSize:18,trust:false});
      }catch{
        errors++;box.classList.add('formula-fallback');box.textContent=m[0];
      }
      article.append(box);
    }
    text(raw.slice(offset));
    const note=document.createElement('small');
    if(errors){note.textContent=errors+' formula'+(errors===1?'':'s')+' shown as TeX';section.append(note);}
    return section;
  };
})();
