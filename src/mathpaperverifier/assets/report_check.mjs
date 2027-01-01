import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';

const [report, playwright, archive] = process.argv.slice(2);
const {chromium} = createRequire(import.meta.url)(playwright);
let browser;
try {
  browser = await chromium.launch({channel:'chrome'});
} catch (error) {
  console.log(JSON.stringify({status:'unavailable', reason:String(error.message).split('\n', 1)[0]}));
}
if (browser) {
  try {
    const session = await browser.newContext({offline:true, acceptDownloads:true});
    const page = await session.newPage();
    const errors=[], requests=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.on('request',request=>{ if (/^https?:/.test(request.url())) requests.push(request.url()); });
    await page.goto(pathToFileURL(report).href);
    const coverage = await page.evaluate(() => {
      const state = JSON.parse(document.getElementById('initial').textContent);
      function check(ok, message) { if(!ok)throw Error(message); }
      function selector(id) { return CSS.escape(id); }
      const click = expression => document.querySelector(expression)?.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      const source = document.querySelector('#summary [data-verification-scope]');
      const route = document.querySelector('#summary [data-proof-route]');
      check(source?.textContent && route?.textContent,'The verification scope or route is missing.');
      const nodes = new Map(state.nodes.map(node=>[node.id,node]));
      const count = (tab, query) => tab.querySelectorAll(query).length;
      const metrics = {graph_nodes:0, statement_links:0, proof_links:0, proof_step_links:0,
                       citation_links:0, citation_locations:0, citation_multi_use_locations:0,
                       exact_citation_links:0, contribution_passages:0, prior_statuses:0,
                       machine_receipts:0, archive_reproduction:0, equation_titles:0, pdf_highlight_boxes:0,
                       pdf_verified_anchor_indicators:0, pdf_unresolved_anchor_indicators:0, pdf_source_fallbacks:0,
                       tex_rendered:0, tex_verified_ranges:0, tex_reading_pdf:0};
      const graph = document.getElementById('graph');
      check(count(graph,'.node')===nodes.size, 'The overview graph has incomplete coverage.');
      metrics.graph_nodes=nodes.size;
      function leanLocation(file, first, last, label) {
        const lines=[...document.querySelectorAll('#lean .highlight')];
        const start=lines.at(0)?.dataset, end=lines.at(-1)?.dataset;
        check(start?.leanFile===file && Number(start.line)===first && Number(end?.line)===last, label+' opens the wrong Lean fragment.');
      }
      const displayEnvironments=new Set(['equation','align','alignat','flalign','gather','multline','eqnarray']);
      const labelPositions=new Map();
      for(const [file,source] of Object.entries(state.source_files||{})){
        if(!file.endsWith('.tex'))continue;
        const open=[];
        const commands=source.replace(/(?<!\\)%[^\n]*/g,'').matchAll(/\\(begin|end|label)\s*\{([^}]+)\}/g);
        for(const [,command,argument] of commands){
          if(command==='begin')open.push(argument);
          if(command==='end'&&open.at(-1)===argument)open.pop();
          if(command==='label'){
            const enclosing=open.some(environment=>displayEnvironments.has(environment.replace(/\*$/,'')));
            labelPositions.set(argument,[...(labelPositions.get(argument)||[]),enclosing]);
          }
        }
      }
      for(const node of nodes.values()){
        const positions=labelPositions.get(node.tex_label);
        if(!node.printed_number||positions?.length!==1||!positions[0])continue;
        const id=selector(node.id), recorded=String(node.printed_number).trim();
        const title='Equation '+(/^\(.*\)$/u.test(recorded)?recorded:'('+recorded+')');
        click('#graph [data-node="'+id+'"] text');
        for(const target of ['#graph [data-node="'+id+'"] text','#node-list [data-node="'+id+'"]','#reader-heading strong']){
          const text=document.querySelector(target)?.textContent.split(' ★')[0];
          check(text===title,node.id+' does not show its printed equation category and number.');
        }
        check(document.querySelector('#reader-heading [data-source-label]')?.textContent==='TeX label · '+node.tex_label,
              node.id+' does not retain its exact separate TeX label.');
        metrics.equation_titles++;
      }
      function pdfHighlight(source, locator, label) {
        const pageExcerpt=source.file.match(/^(.*\.pdf)\.pages\/(\d+)\.txt$/);
        const file=pageExcerpt?.[1]??locator?.file, page=pageExcerpt?Number(pageExcerpt[2]):locator?.page;
        const expected=state.pdf_pages?.[file]?.[page-1]&&locator?.file===file&&locator.page===page?locator.box:null;
        const boxes=[...document.querySelectorAll('#paper .pdf-box')];
        check(boxes.length===(expected?1:0),label+' loses a bound PDF box or shows an unrelated one.');
        if(!expected)return;
        const [left,top,right,bottom]=expected;
        check(Number(boxes[0].parentElement.dataset.page)===page,label+' highlights a different PDF page.');
        const style=boxes[0].style;
        const geometry=[style.left,style.top,style.width,style.height];
        check([left,top,right-left,bottom-top].every((ratio,i)=>Math.abs(Number.parseFloat(geometry[i])-100*ratio)<0.001),
              label+' highlights a different PDF rectangle.');
        metrics.pdf_highlight_boxes++;
      }
      function pdfNavigation(node, part) {
        const span=part==='proof'?node.proof_source||node.source:node.source;
        if(state.source_mode==='tex' && span.file.endsWith('.tex')){
          const view=k=>document.querySelector('#reader-heading [data-source-view="'+k+'"]');
          check(view('text')&&view('rendered'),node.id+' lacks TeX navigation.');
          view('rendered').click();
          check(document.querySelector('#paper .tex-panel')?.textContent.trim(),node.id+' has no readable TeX excerpt.');
          metrics.tex_rendered++;
          view('text').click();
          const rows=[...document.querySelectorAll('#paper .highlight')];
          check(Number(rows.at(0)?.dataset.line)===span.start_line&&Number(rows.at(-1)?.dataset.line)===span.end_line,
                node.id+' opens an incorrect TeX range.');
          metrics.tex_verified_ranges++;
          const pdf=view('pdf');
          if(pdf){
            const page=Number(pdf.textContent.match(/PDF p\.\s*(\d+)\b/)?.[1]);
            pdf.click();
            check(count(document.querySelector('#paper'),'.pdf-page')===state.pdf_pages['reading-copy.pdf']?.length &&
                  document.querySelector('#paper [data-page="'+page+'"] img'),node.id+' reading PDF omits the selected page.');
            metrics.tex_reading_pdf++;
          }
          view('rendered').click();
          return;
        }
        const location=part==='proof'?node.proof_pdf_location:node.pdf_location;
        const anchor=state.pdf_anchors?.[node.id]?.[part];
        const sourcePage=span.file.match(/^(.*\.pdf)\.pages\/(\d+)\.txt$/);
        const file=sourcePage?.[1]??location?.file, page=sourcePage?Number(sourcePage[2]):location?.page;
        if(!file&&!anchor)return;
        const status=document.querySelector('#reader-heading [data-pdf-anchor]');
        const verified=anchor?.status==='verified'&&anchor.file===file&&anchor.start_page===page;
        if(verified){
          const range=anchor.start_page===anchor.end_page?String(anchor.start_page):anchor.start_page+'–'+anchor.end_page;
          check(status?.dataset.pdfAnchor==='verified'&&status.textContent.includes(range),node.id+' omits the verified PDF range.');
          metrics.pdf_verified_anchor_indicators++;
          return;
        }
        check(status?.dataset.pdfAnchor==='unresolved'&&status.textContent.includes('Unverified'),node.id+' hides uncertain PDF positioning.');
        if(page)check(status.textContent.includes('PDF p. '+page+' ·'),node.id+' mislabels the available PDF page.');
        metrics.pdf_unresolved_anchor_indicators++;
        if(!state.pdf_pages?.[file]?.length)return;
        const fallback=status.querySelector('[data-source-view="text"]');
        check(fallback?.textContent.includes(span.file+':'+span.start_line),node.id+' has no link to the bound source lines.');
        fallback.click();
        const selected=[...document.querySelectorAll('#paper .highlight')];
        check(Number(selected[0]?.dataset.line)===span.start_line&&Number(selected.at(-1)?.dataset.line)===span.end_line,
              node.id+' opens a different source range in the fallback.');
        const returnToPdf=document.querySelector('#reader-heading [data-source-view="pdf"]');
        check(Boolean(returnToPdf),node.id+' cannot return to the rendered manuscript.');
        returnToPdf.click();
        check(Boolean(document.querySelector('#paper .pdf-page[data-page="'+page+'"]')),node.id+' does not return to its PDF page.');
        metrics.pdf_source_fallbacks++;
      }
      for(const mapping of state.mappings||[]){
        const id=selector(mapping.node), node=nodes.get(mapping.node);
        click('#graph [data-node="'+id+'"] text');
        pdfHighlight(node.source,node.pdf_location,mapping.node+' statement');
        pdfNavigation(node,'statement');
        if(mapping.file&&mapping.start_line&&mapping.end_line){
          leanLocation(mapping.file,mapping.start_line,mapping.end_line,mapping.node+' statement');
          metrics.statement_links++;
        }
        if(mapping.proof_file&&mapping.proof_start_line&&mapping.proof_end_line){
          click('#reader-heading [data-node="'+id+'"][data-part="proof"]:not([data-step])');
          leanLocation(mapping.proof_file,mapping.proof_start_line,mapping.proof_end_line,mapping.node+' proof');
          pdfHighlight(node.proof_source||node.source,node.proof_pdf_location,mapping.node+' proof');
          pdfNavigation(node,'proof');
          metrics.proof_links++;
        }
      }
      for(const step of state.proof_steps||[]){
        if(!step.file||!step.start_line||!step.end_line)continue;
        click('#files [data-node="'+selector(step.node)+'"]');
        click('#reader-heading [data-step="'+selector(step.step)+'"]');
        leanLocation(step.file,step.start_line,step.end_line,step.step);
        check(!document.querySelector('#paper .pdf-box'),step.step+' shows an unrelated proof-level PDF box.');
        metrics.proof_step_links++;
      }
      click('[data-tab="literature"]');
      const occurrences = new Map((state.registry.citation_uses||[]).map(use=>[use.id,use]));
      const groups=new Map();
      for(const use of state.citations||[]){
        const occurrence = occurrences.get(use.id);
        const group=document.querySelector('[data-external-result="'+selector(use.external)+'"]');
        const card=group?.querySelector('[data-citation-card="'+selector(use.id)+'"]');
        const location=card?.closest('[data-citation-location]');
        const span=occurrence?.source;
        check(location&&span&&location.querySelector('[data-citation-excerpt]')?.textContent===span.excerpt,
              use.id+' lacks its occurrence or result grouping.');
        if(!groups.has(use.external))groups.set(use.external,new Map());
        const bySpan=groups.get(use.external);
        const point=JSON.stringify([span.file,span.start_line,span.end_line,span.offsets?.start,span.offsets?.end]);
        if(!bySpan.has(point))bySpan.set(point,{location,count:0});
        const expected=bySpan.get(point);
        check(expected.location===location,use.id+' repeats the same physical citation as a separate location.');
        expected.count++;
        const button=card.querySelector('[data-citation-use]');
        check(Boolean(button),use.id+' has no source link.');
        const locator=use.source_locator||state.registry.external_results?.find(row=>row.id===use.external)?.locator||'';
        for(const match of locator.matchAll(/\]\((https?:\/\/[^\s<>]+?)\)(?=\s|$|[.,;:!?])/gi)){
          const anchors=[...card.querySelectorAll('[data-citation-locator] a')];
          check(anchors.some(link=>link.getAttribute('href')===match[1]),use.id+' lacks its exact external occurrence link.');
          metrics.exact_citation_links++;
        }
        button.click();
        check(document.querySelector('#reader-heading').textContent.includes(occurrence.bibliographic_source)&&
              window.mpvReader.context().node===occurrence.node,use.id+' does not open its bound citation and node.');
        check(!document.querySelector('#paper .pdf-box'),use.id+' shows an unrelated statement-level PDF box.');
        metrics.citation_links++;
      }
      for(const [external,bySpan] of groups){
        const group=document.querySelector('[data-external-result="'+selector(external)+'"]');
        const count=group.querySelector('[data-citation-location-count]');
        const rendered=new Set([...bySpan.values()].map(row=>row.location));
        check(Number(count?.dataset.citationLocationCount)===bySpan.size&&count.textContent.startsWith(bySpan.size+' citation sites')&&
              group.querySelectorAll('[data-citation-location]').length===bySpan.size&&rendered.size===bySpan.size,
              external+' does not report the distinct manuscript citation locations.');
        metrics.citation_locations+=bySpan.size;
        metrics.citation_multi_use_locations+=[...bySpan.values()].filter(row=>row.count>1).length;
      }
      click('[data-tab="literature"]');
      for(const claim of state.literature.claims||[]){
        const registered=state.registry.contributions.find(record=>record.id===claim.id);
        const card=document.querySelector('[data-contribution="'+selector(claim.id)+'"]');
        check(card?.querySelector('[data-contribution-source] pre')?.textContent===registered?.source.excerpt,claim.id+' lacks the author passage.');
        if(claim.kind_correction){
          const correction=card.querySelector('[data-contribution-kind]');
          const confirmed=state.reviews?.final_review?.checks?.some(row=>row.item===claim.id&&row.aspect==='contribution'&&row.decision==='consistent') ?? false;
          check(correction?.dataset.registeredKind===claim.kind_correction.registered_kind&&
                correction?.dataset.reviewedKind===claim.kind_correction.reviewed_kind&&
                correction?.dataset.kindConfirmed===String(confirmed)&&
                correction?.querySelector('p')?.textContent===claim.kind_correction.reason,claim.id+' lacks its bound classification correction.');
        }
        check(count(card,'[data-contribution-original]')===registered.nodes.length,claim.id+' lacks original-proof statuses.');
        check(count(card,'[data-contribution-lean]')===registered.nodes.length,claim.id+' lacks Lean statuses.');
        metrics.contribution_passages++;
        for(const prior of claim.priors||[]){
          const row=card.querySelector('[data-prior-record="'+selector(prior.id)+'"]');
          check(row?.querySelector('[data-prior-statement-status]')?.dataset.priorStatementStatus===prior.statement_status &&
                row?.querySelector('[data-prior-proof-status]')?.dataset.priorProofStatus===prior.proof_status,
                prior.id+' lacks its bound prior-work statuses.');
          metrics.prior_statuses++;
        }
      }
      if(state.historical_receipts&&!state.historical_receipts.comparisons.length)
        check(document.querySelector('[data-historical-comparisons="0"]'),'Zero historical Lean comparisons are not identified.');
      click('[data-tab="reviews"]');
      if(state.machine_checks?.kernel_replay){
        check(document.querySelector('[data-kernel-replay]'),'The actual kernel replay is omitted.');
        if(state.evidence_bindings?.citation_checks&&(state.report_kind||state.snapshot?.kind==='final')){
          for(const name of ['full-build','isolated-build','scan','audit','replay']){
            const receipt=state.machine_checks.processes?.[name];
            const card=document.querySelector('[data-machine-check="'+name+'"]');
            check(receipt?.state==='passed'&&receipt.sha256===card?.dataset.receiptSha,'Missing bound machine check '+name);
            metrics.machine_receipts++;
          }
          const archive=state.machine_checks.archive;
          check(archive?.ok&&archive?.clean_extraction&&archive.archive_sha256===
              document.querySelector('[data-archive-reproduction]')?.dataset.archiveSha,'Missing actual extracted-archive reproduction record.');
          metrics.archive_reproduction=1;
        }
      }
      return metrics;
    });
    const revisions = await page.evaluate(async () => {
      const state=JSON.parse(document.getElementById('initial').textContent);
      const cards=[...document.querySelectorAll('#reviews [data-interface-revision]')];
      const expected=state.interface_revisions||[];
      if(cards.length!==expected.length)throw Error('The report omits interface revision cards.');
      let localGoals=0;
      for(const [index,row] of expected.entries()){
        const card=cards[index];
        const details=card.querySelector('details[data-interface-evidence]');
        if(card.dataset.interfaceRevision!==row.id||!details||details.open||card.querySelector('[data-interface-type]'))
          throw Error('A revision card is missing its collapsed exact Lean evidence: '+row.id);
        for(const preview of card.querySelectorAll('.interface-source-code')){
          if(preview.textContent.length>881)throw Error('The default revision preview is too large: '+row.id);
        }
        const toggle = open => new Promise(resolve=>{
          details.addEventListener('toggle',resolve,{once:true});
          details.open=open;
        });
        await toggle(true);
        const root=details.querySelector('[data-interface-root-comparison]');
        const types=[...(root?.querySelectorAll('[data-interface-type]')??[])];
        if(types.length!==2||types[0].textContent!==String(row.before.type??'')||
            types[1].textContent!==String(row.after.type??''))
          throw Error('An expanded revision loses exact before/after types: '+row.id);
        const snapshots=[...root.querySelectorAll('[data-interface-snapshot]')].map(element=>element.dataset.interfaceSnapshot);
        if(snapshots[0]!==row.before.attempt||snapshots[1]!==row.after.attempt)
          throw Error('An expanded revision labels the wrong historical build: '+row.id);
        if(types.some(type=>type.getBoundingClientRect().height>Number.parseFloat(getComputedStyle(type).maxHeight)+1))
          throw Error('An expanded type is not kept in a readable scroll region: '+row.id);
        const goals=[...details.querySelectorAll('[data-interface-local-goal]')];
        if(goals.length!==(row.local_goals?.length??0))
          throw Error('A revision card omits a changed local Lean goal: '+row.id);
        for(const [goalIndex,goal] of (row.local_goals||[]).entries()){
          const section=goals[goalIndex];
          if(section.dataset.interfaceLocalGoal!==goal.id)
            throw Error('A revision card labels the wrong local Lean goal: '+goal.id);
          for(const [column,bound] of [goal.before,goal.after].entries()){
            const rendered=section.querySelector('.source-comparison').children[column];
            if(!bound){
              if(rendered.dataset.interfaceSnapshot)throw Error('An absent historical target has a rendered snapshot: '+goal.id);
              continue;
            }
            const at=bound.location;
            const location=at&&at.file+':'+at.start_line+'–'+at.end_line;
            if(rendered.dataset.interfaceSnapshot!==bound.attempt||
                rendered.querySelector('.interface-source-code')?.textContent!==String(bound.code??'')||
                rendered.querySelector('[data-interface-type]')?.textContent!==String(bound.type??'')||
                (rendered.querySelector('[data-interface-definition-body]')?.textContent??'')!==String(bound.definition_body??'')||
                (location&&rendered.querySelector('[data-interface-location]')?.textContent!==location))
              throw Error('A local goal loses exact historical compiler evidence: '+goal.id);
          }
          localGoals++;
        }
        await toggle(false);
        if(card.querySelector('[data-interface-type]'))throw Error('A closed revision kept its large expanded type: '+row.id);
        const mapping=state.mappings.find(item=>item.node===row.node&&item.file&&item.start_line);
        const current=card.querySelector('[data-current-interface]');
        if(mapping){
          if(!current)throw Error('A historical revision has no separate current Lean link: '+row.id);
          current.click();
          await new Promise(requestAnimationFrame);
          const first=document.querySelector('#lean .highlight')?.dataset;
          if(first?.leanFile!==mapping.file||Number(first.line)!==mapping.start_line)
            throw Error('A revision opens a historical source instead of the current Lean declaration: '+row.id);
          document.querySelector('[data-tab="reviews"]').click();
        }
      }
      return {interface_revision_cards:expected.length,interface_revision_local_goals:localGoals};
    });
    Object.assign(coverage,revisions);
    const literature = await page.evaluate(() => {
      const state=JSON.parse(document.getElementById('initial').textContent);
      document.querySelector('[data-tab="literature"]').click();
      const normalize=value=>value.trim().replace(/\s+/gu,' ');
      const once=(text,part)=>{
        const at=text.indexOf(part);
        return part.length>0&&at>=0&&text.indexOf(part,at+1)<0;
      };
      const totals={literature_passages:0,normalized_literature_passages:0,split_literature_proof_links:0,
                    numbered_heading_literature_passages:0,ambiguous_or_missing_passages:0};
      const headingPattern=/^[ \t]*(Theorem|Lemma|Proposition|Corollary|Definition)[ \t]+((?:[A-Z]\.)?\d+(?:\.\d+)*)\.(?=[ \t]|$)/gim;
      const headingTitle=heading=>heading[1]+' '+heading[2];
      for(const claim of state.literature?.claims||[]){
        for(const prior of claim.priors||[]){
          const proof=prior.proof_source, source=proof&&state.literature_sources[proof.file];
          if(!source)continue;
          const scopes=[...new Set([...proof.locator.matchAll(/\b(?:proof of|application in)\s+((?:Theorem|Lemma|Proposition|Corollary|Definition)\s+(?:[A-Z]\.)?\d+(?:\.\d+)*)\b/gi)]
            .map(match=>normalize(match[1])))];
          const needle=normalize(proof.excerpt);
          if(scopes.length<2||!needle||once(source,proof.excerpt)||once(normalize(source),needle))continue;
          const boundaries=[...source.matchAll(headingPattern)];
          const uniqueWithin=scope=>{
            const indices=boundaries.flatMap((heading,index)=>headingTitle(heading).toLowerCase()===scope.toLowerCase()?[index]:[]);
            if(indices.length!==1)return false;
            const index=indices[0];
            return once(normalize(source.slice(boundaries[index].index,boundaries[index+1]?.index)),needle);
          };
          if(!scopes.every(uniqueWithin))continue;
          const card=document.querySelector('[data-contribution="'+CSS.escape(claim.id)+'"] [data-prior-record="'+CSS.escape(prior.id)+'"]');
          const sections=[...(card?.querySelectorAll('[data-literature-evidence-locator]')??[])];
          const section=sections.find(row=>row.dataset.literatureEvidenceLocator===proof.locator);
          const actual=[...(section?.querySelectorAll('[data-literature-excerpt]')??[])]
            .filter(button=>button.dataset.literatureFile===proof.file&&button.dataset.literatureExcerpt===proof.excerpt)
            .map(button=>button.dataset.literatureLocator);
          if(JSON.stringify(actual)!==JSON.stringify(scopes))
            throw Error('Distinct verified proof locations lack separate report links: '+prior.id);
          totals.split_literature_proof_links+=actual.length;
        }
      }
      for(const button of document.querySelectorAll('[data-literature-excerpt]')){
        const original=state.literature_sources[button.dataset.literatureFile];
        const excerpt=button.dataset.literatureExcerpt;
        const exact=once(original,excerpt);
        const normalized=normalize(excerpt);
        const expected=exact||once(normalize(original),normalized);
        button.click();
        const pane=document.getElementById('literature-source-document');
        const marked=pane.querySelector('mark');
        const byHeading=pane.dataset.literatureLocation==='numbered_heading';
        if(expected||byHeading){
          if(!marked||normalize(marked.textContent)!==normalized||!original.includes(marked.textContent))
            throw Error('A literature link loses its exact frozen passage: '+button.dataset.literatureFile);
          totals.literature_passages++;
          if(byHeading){
            const prefix=original.slice(0,Number(marked.dataset.sourceOffset));
            const heading=[...prefix.matchAll(headingPattern)].at(-1);
            const explicit=normalize(button.dataset.literatureLocator??'').matchAll(/\b(Theorem|Lemma|Proposition|Corollary|Definition)\s+((?:[A-Z]\.)?\d+(?:\.\d+)*)\b/gi);
            if(!heading||![...explicit].some(item=>headingTitle(item).toLowerCase()===headingTitle(heading).toLowerCase()))
              throw Error('A duplicate literature passage is outside its registered heading: '+button.dataset.literatureFile);
            totals.numbered_heading_literature_passages++;
          }else if(!exact)totals.normalized_literature_passages++;
        }else{
          if(marked||!['ambiguous','missing'].includes(pane.dataset.literatureLocation))
            throw Error('A literature link guesses an unbound passage: '+button.dataset.literatureFile);
          totals.ambiguous_or_missing_passages++;
        }
      }
      return totals;
    });
    Object.assign(coverage,literature);
    const target=await page.evaluate(() => {
      const state=JSON.parse(document.getElementById('initial').textContent);
      const eligible=state.nodes.filter(node=>node.pdf_location&&state.pdf_pages?.[node.pdf_location.file]?.length&&
        state.mappings.some(row=>row.node===node.id&&row.file&&row.start_line));
      const node=eligible.find(row=>row.main_result)||eligible[0];
      if(!node)return null;
      const mapping=state.mappings.find(row=>row.node===node.id);
      return {node:CSS.escape(node.id), file:CSS.escape(mapping.file), line:mapping.start_line,
        page:node.pdf_location.page, pages:state.pdf_pages[node.pdf_location.file].length};
    });
    if(target){
      const waitForPage=()=>page.waitForFunction(pageNumber=>{
        const pane=document.querySelector('#paper'), box=pane.querySelector('[data-page="'+pageNumber+'"]');
        if(!box)return false;
        const offset=pane.scrollTop+box.getBoundingClientRect().top-pane.getBoundingClientRect().top;
        const expected=Math.max(0,Math.min(offset,pane.scrollHeight-pane.clientHeight));
        return Math.abs(pane.scrollTop-expected)<90;
      },target.page);
      await page.locator('#graph [data-node="'+target.node+'"] text').first().evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
      await page.locator('#paper [data-page="'+target.page+'"] img').waitFor({state:'visible'});
      await waitForPage();
      if(await page.locator('#paper .pdf-page').count()!==target.pages)throw Error('The matched PDF pages are not continuous.');
      coverage.continuous_pdf_pages=target.pages;
      await page.locator('#files [data-files="tree"]').click();
      await page.locator('#files [data-file="'+target.file+'"]').first().click();
      await page.locator('#paper').evaluate(el=>{el.scrollTop=el.scrollHeight;});
      const source=page.locator('#lean [data-lean-file="'+target.file+'"][data-line="'+target.line+'"]');
      await source.evaluate(el=>el.dispatchEvent(new MouseEvent('click',{bubbles:true})));
      await waitForPage();
      if(await page.locator('#lean .highlight[data-lean-file="'+target.file+'"][data-line="'+target.line+'"]').count()!==1)
        throw Error('The full Lean source did not navigate back to the matched statement.');
      coverage.bidirectional_pdf_lean=true;
    }
    if(archive){
      const pendingDownload=page.waitForEvent('download');
      await page.locator('a[download="lean-project.zip"]').first().evaluate(el=>el.click());
      const download=await pendingDownload;
      const hash=content=>createHash('sha256').update(content).digest('hex');
      if(hash(await readFile(await download.path()))!==hash(await readFile(archive)))
        throw Error('The browser downloaded different Lean archive bytes.');
      coverage.offline_archive_download=true;
    }
    if(errors.length||requests.length)throw Error(JSON.stringify({errors,requests}));
    console.log(JSON.stringify({status:'passed', coverage}));
  } catch (error) {
    console.log(JSON.stringify({status:'failed', reason:String(error.message)}));
  } finally {
    await browser.close();
  }
}
