'use strict';
const $=id=>document.getElementById(id);
function el(tag,text){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  return node
}
let run='', generation=0, offset=0, last='', data={}, tab='chat', documentGeneration=0;
const expanded=new Set();
let navigation=[], navigationSignature='', restorePosition=null;
let openedDocument='',openedRevision='',submitting=false;
function draftKey(){
  return 'research-draft:'+run
}
function resetConversation(){
  documentGeneration++;
  openedDocument='';
  openedRevision='';
  localStorage.setItem('research-selected',run);
  $('message').value=localStorage.getItem(draftKey())||'';
  $('document').replaceChildren();
  const empty=el('div');empty.className='empty-document';
  empty.append(el('small','KNOWLEDGE'),el('h2','Open a document'),el('p','Choose an artifact or saved source. New research will appear here as it is saved.'));
  $('document').append(empty);
  $('documents').dataset.signature='';
  $('continuation').dataset.signature='';
  $('document-filter').value=''
}
function place(node,time){
  node.dataset.time=time||'';
  const next=[...$('events').children].find(n=>n.dataset.time>node.dataset.time);
  $('events').insertBefore(node,next||null)
}
function citations(node){
  const walker=document.createTreeWalker(node,NodeFilter.SHOW_TEXT);
  const texts=[];
  while(walker.nextNode())texts.push(walker.currentNode);
  for(const text of texts){
    if(text.parentElement.closest('button,a,code,pre'))continue;
    const parts=text.textContent.split(/(\[S[1-9][0-9]*\])/g);
    if(parts.length<2)continue;
    const frag=document.createDocumentFragment();
    for(const part of parts){
      if(/^\[S/.test(part)){
        const b=el('button',part);
        b.className='citation';
        b.onclick=()=>openSource(part.slice(1,-1));
        frag.append(b)
      }
      else frag.append(document.createTextNode(part))
    }
    text.replaceWith(frag)
  }
}
function displayTime(value){
  const date=new Date(value);
  return Number.isNaN(date.getTime())?value:date.toLocaleTimeString([], {hour:'numeric',minute:'2-digit'});
}
function versionOriginal(name){
  const original=name.split('/')[1];
  return original==='research_completion.json'?'research/completion.json':original;
}
function artifactTitle(name){
  const titles={'profile.md':'Product profile','questions.json':'Research questions','research/interview.md':'Interview questions','research/completion.json':'Research completion'};
  if(name.startsWith('versions/'))return artifactTitle(versionOriginal(name))+' · earlier version';
  if(titles[name])return titles[name];
  const base=name.split('/').at(-1).replace(/\.(md|json|txt)$/, '').replace(/[_-]/g,' ');
  return base.charAt(0).toUpperCase()+base.slice(1);
}
function domain(url){
  try{return new URL(url).hostname.replace(/^www\./,'')}catch{return ''}
}
function statusLabel(status){
  return ({complete:'Completed',waiting:'Waiting for you',incomplete:'Paused / interrupted',stopped:'Stopped',failed:'Failed'})[status]||status||'Saved';
}
function activityEntry(event){
  $('chat-empty').hidden=true;
  if(event.kind==='Assistant'){
    const n=el('div'),body=el('div');
    n.className='message assistant';
    body.className='markdown';
    if(event.html)body.innerHTML=event.html; // Sanitized by the local Markdown renderer.
    else body.textContent=event.name;
    n.append(el('small','RESEARCH AGENT'),body,el('time',displayTime(event.time)));
    citations(n);
    place(n,event.time);
    return;
  }
  const d=el('details'),summary=el('summary');
  d.className='activity-entry';
  summary.append(el('strong',event.kind),document.createTextNode(' · '+event.name));
  d.append(summary,el('time',event.time),el('pre',JSON.stringify(event.details||{},null,2)));
  const key=JSON.stringify([event.time,event.kind,event.name]);
  d.open=expanded.has(key);
  const selected=run;
  d.ontoggle=()=>{
    if(run!==selected)return;
    if(d.open)expanded.add(key);else expanded.delete(key);
    localStorage.setItem('research-expanded:'+selected,JSON.stringify([...expanded]));
  };
  if(['update_profile','update_questions','finish_research'].includes(event.name)){
    const b=el('button','Open updated artifact ↗');
    b.onclick=()=>openDocument(event.name==='update_questions'?'questions.json':'profile.md').catch(showError);
    d.append(b);
  }
  place(d,event.time);
}
function startResearch(company='',url=''){
  const form=$('start-form');
  form.elements.company.value=company;
  form.elements.company_url.value=url;
  $('start').showModal();
}
function renderNavigation(){
  const signature=JSON.stringify([navigation,run]);
  if(signature===navigationSignature)return;
  navigationSignature=signature;
  $('campaigns').replaceChildren();
  const groups=new Map();
  for(const entry of navigation){
    const name=entry.company||'Older research';
    if(!groups.has(name))groups.set(name,[]);
    groups.get(name).push(entry);
  }
  for(const [company,entries] of groups){
    const group=el('section'),heading=el('div');
    group.className='campaign';heading.className='company-heading';
    heading.title=company;
    heading.append(el('span',company),el('small',String(entries.length)));
    group.append(heading);
    entries.sort((a,b)=>(b.created||0)-(a.created||0));
    for(const entry of entries){
      const button=el('button');button.className='run-link';
      button.setAttribute('aria-current',String(entry.id===run));
      button.title=company+' · '+(entry.product||'Research')+' · '+entry.id;
      const date=entry.created?new Date(entry.created*1000).toLocaleDateString([], {month:'short',day:'numeric',year:'numeric'}):'Saved run';
      button.append(el('strong',entry.product||'Research run'),el('small',date+' · '+statusLabel(entry.status)));
      button.onclick=()=>selectRun(entry.id);
      group.append(button);
    }
    const add=el('button','＋ Research this company');add.className='campaign-new';
    add.onclick=()=>startResearch(company,entries[0].company_url||'');
    group.append(add);$('campaigns').append(group);
  }
  if(!navigation.length)$('campaigns').append(el('p','No campaigns yet. Start your first research run.'));
}
function renderDocuments(){
  const filter=$('document-filter').value.trim().toLowerCase();
  const signature=JSON.stringify([data.artifacts,data.sources,openedDocument,filter]);
  if($('documents').dataset.signature===signature)return;
  $('documents').dataset.signature=signature;
  $('documents').replaceChildren();
  let count=0;
  function add(name,title,secondary){
    if(!(title+' '+secondary+' '+name).toLowerCase().includes(filter))return;
    const b=el('button');b.className='document-link';
    b.setAttribute('aria-current',String(openedDocument===name));b.title=title+' · '+name;
    b.append(el('strong',title),el('small',secondary));
    b.onclick=()=>openDocument(name).catch(showError);
    $('documents').append(b);count++;
  }
  $('documents').append(el('h3','Artifacts'));
  for(const name of data.artifacts||[]){
    if(name.startsWith('sources/'))continue;
    const version=name.startsWith('versions/');
    if(version&&(data.artifacts||[]).includes(versionOriginal(name)))continue;
    add(name,artifactTitle(name),version?'Saved version · '+name.split('/').at(-1).slice(0,12):'Research artifact');
  }
  $('documents').append(el('h3','Sources'));
  for(const source of data.sources||[]){
    add(source.reference,source.title||'Untitled source',source.id+' · '+domain(source.url));
  }
  if(!count){const empty=el('p',filter?'No matching documents.':'No documents saved yet.');empty.className='empty';$('documents').append(empty)}
}
function render(){
  $('chat').hidden=tab!=='chat';
  $('knowledge').hidden=tab!=='knowledge';
  document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.tab===tab)));
  $('message').disabled=!run;
  $('send').disabled=!run||submitting;
  $('chat-empty').hidden=!!$('events').children.length;
  if(!data.run){
    $('title').textContent=run?'Loading research…':'Research workspace';
    $('scope').textContent=run?'Opening saved conversation':'Select a campaign or start new research';
    $('status').textContent=run?'Loading':'No run selected';
    $('metrics').textContent='';
    $('resume').hidden=$('stop').hidden=true;
    $('continuation').replaceChildren();
    renderDocuments();
    return;
  }
  const r=data.run;
  $('title').textContent=r.inputs?.company||'Saved research';
  $('scope').textContent=(r.inputs?.product||'Research run')+' · '+run;
  $('scope').title=run;
  $('status').textContent=data.active?(data.stopping?'Stopping…':'Running'):statusLabel(r.status);
  $('resume').hidden=!!data.active;
  $('stop').hidden=!data.active;
  $('stop').disabled=!!data.stopping;
  $('resume').disabled=r.version!==3||r.continuation?.status==='pending';
  $('resume').textContent=r.status==='complete'?'Follow up':'Resume';
  $('delivery').textContent=data.active?(data.stopping?'Stopping after the current call. Progress is saved.':'Queued messages reach the next model request, not the call in progress.'):
    r.status==='waiting'?'Reply to continue. Your answer is saved before execution resumes.':
    r.status==='complete'?'Send your message, then choose Follow up to continue.':
    'Messages are saved. Choose Resume when you are ready to continue.';
  const usage=(data.calls||[]).filter(Boolean);
  const pages=r.stage==='research'?` · Pages ${r.research_page_attempts}/${r.research_page_budget}`:'';
  $('metrics').textContent=`${r.stage} · Calls ${r.model_calls}/${r.settings?.max_model_calls}${pages} · ${usage.reduce((n,u)=>n+(u.input_tokens||0)+(u.output_tokens||0),0).toLocaleString()} reported tokens`;
  for(const m of data.messages||[]){
    let node=$('message-'+m.id);
    if(!node){
      node=el('div');
      node.id='message-'+m.id;
      node.className='message operator';
      node.append(el('small'),el('p',m.text),el('time',displayTime(m.time)));
      place(node,m.time)
    }
    node.firstChild.textContent=m.request===null?'You · queued':'You · included in request '+m.request;
    $('chat-empty').hidden=true
  }
  renderDocuments();
  if(openedDocument && data.revisions?.[openedDocument]!==openedRevision){
    openedRevision=data.revisions?.[openedDocument];
    openDocument(openedDocument,true).catch(showError)
  }
  const c=r.continuation;
  const signatureC=JSON.stringify(c);
  if($('continuation').dataset.signature!==signatureC){
    $('continuation').dataset.signature=signatureC;
    $('continuation').replaceChildren();
    if(c?.status==='pending'){
      const calls=el('input'),pages=el('input');
      calls.type=pages.type='number';
      calls.setAttribute('aria-label','Additional model calls');
      pages.setAttribute('aria-label','Additional page attempts');
      calls.value=c.additional_calls;
      pages.value=c.additional_pages;
      $('continuation').append(el('p',c.reason),el('p',c.next_steps),el('span','Calls '),calls,el('span',' Pages '),pages);
      for(const approve of [true,false]){
        const b=el('button',approve?'Approve allowance':'Keep paused');
        b.onclick=()=>post('continuation',{
          request_id:c.request_id,approve,additional_calls:Number(calls.value),additional_pages:Number(pages.value)
        }
        ).catch(showError);
        $('continuation').append(b)
      }
    }
  }
}
function openSource(id){
  const source=(data.sources||[]).find(s=>s.id===id);
  if(!source)return;
  const name=source.reference;
  if(name)openDocument(name).catch(showError)
}
async function openDocument(name,refresh=false){
  const scroll=$('document').scrollTop;
  const g=generation,d=++documentGeneration;
  if(!refresh){
    tab='knowledge';openedDocument=name;openedRevision=data.revisions?.[name];
    render();$('document').textContent='Loading document…';
  }
  let result;
  try{result=await fetchJSON('/api/document?run='+encodeURIComponent(run)+'&name='+encodeURIComponent(name))}
  catch(error){if(g===generation&&d===documentGeneration)$('document').textContent='Could not open this document. Select it to try again.';throw error}
  if(g!==generation||d!==documentGeneration)return;
  openedDocument=name;
  openedRevision=data.revisions?.[name];
  const source=(data.sources||[]).find(s=>s.reference===name);
  $('document').replaceChildren(el('h2',source?.title||artifactTitle(name)));
  const meta=el('p',source?source.id+' · '+domain(source.url):name);meta.className='document-meta';
  if(source && /^https?:\/\//i.test(source.url)){const a=el('a',source.url);a.href=source.url;a.target='_blank';a.rel='noopener noreferrer';meta.append(a)}
  $('document').append(meta);
  const original=name.startsWith('versions/')?versionOriginal(name):name;
  if(original!==name&&(data.artifacts||[]).includes(original)){
    const current=el('button','← Current '+artifactTitle(original).toLowerCase());
    current.onclick=()=>openDocument(original).catch(showError);meta.append(current);
  }
  const versions=(data.artifacts||[]).filter(n=>n.startsWith('versions/'+name.replaceAll('/','_')+'/'));
  if(versions.length){
    const history=el('details');history.className='history-list';history.append(el('summary',versions.length+' prior version'+(versions.length===1?'':'s')));
    for(const [index,version] of versions.entries()){
      const b=el('button','Saved version '+(index+1)+' · '+version.split('/').at(-1).slice(0,12));
      b.title=version;b.onclick=()=>openDocument(version).catch(showError);history.append(b);
    }
    $('document').append(history);
  }
  if(result.html){
    const body=el('div');
    body.className='markdown';
    body.innerHTML=result.html;
    const first=body.firstElementChild;
    if(first?.tagName==='H1'&&first.textContent.trim().toLowerCase()===artifactTitle(name).toLowerCase())first.remove();
    citations(body);
    $('document').append(body)
  }
  else if (original === 'questions.json') {
    const index = JSON.parse(result.content);
    for (const question of index.questions || []) {
      const card = el('section');
      card.append(el('h3', question.id + ' · ' + question.question));
      card.append(el('small', question.status === 'needs_interview' ? 'Interview question' : question.status));
      card.append(el('p', question.answer || question.closure_reason || 'Unresolved'));
      citations(card);
      $('document').append(card);
    }
  } else $('document').append(el('pre', result.content));
  $('document').scrollTop=refresh?scroll:0;
  renderDocuments()
}
function showError(error){
  $('error').textContent=error.message
}
async function post(action,body={},selected=run){
  const response=await fetch('/api/'+action+'?run='+encodeURIComponent(selected),{
    method:'POST',headers:{
      'Content-Type':'application/json'
    }
    ,body:JSON.stringify(body)
  });
  if(!response.ok)throw Error('Request rejected ('+response.status+'). Check run status and configuration.');
  return response.status===204?null:response.json()
}
$('message').oninput=()=>localStorage.setItem(draftKey(),$('message').value);
$('composer').onsubmit=async event=>{
  event.preventDefault();
  if(!run||submitting)return;
  submitting=true;
  $('send').disabled=true;
  $('send').textContent='Sending…';
  const selected=run,text=$('message').value,key='research-submit:'+selected;
  let message=JSON.parse(localStorage.getItem(key)||'null');
  if(!message||message.text!==text)message={
    id:crypto.randomUUID(),text
  }
  ;
  localStorage.setItem(key,JSON.stringify(message));
  try{
    await post('message',message,selected);
    localStorage.removeItem(key);
    if(localStorage.getItem('research-draft:'+selected)===text)localStorage.removeItem('research-draft:'+selected);
    if(run===selected&&$('message').value===text)$('message').value=''
  }
  catch(e){
    showError(e)
  }
  finally{
    submitting=false;
    $('send').disabled=!run;
    $('send').textContent='Send ↑';
  }
};
$('resume').onclick=()=>post('resume').catch(showError);
$('stop').onclick=()=>post('stop').catch(showError);
$('new').onclick=()=>startResearch(data.run?.inputs?.company||'',data.run?.inputs?.company_url||'');
$('document-filter').oninput=renderDocuments;
$('cancel').onclick=()=>$('start').close();
$('start-form').onsubmit=async event=>{
  event.preventDefault();
  const f=new FormData(event.target),n=k=>Number(f.get(k));
  try{
    const result=await post('start',{
      inputs:Object.fromEntries(['company','product','company_url','product_url','instructions'].map(k=>[k,f.get(k)])),settings:{
        model:f.get('model'),max_model_calls:n('orientation_calls'),max_input_bytes:n('max_input_bytes'),output_tokens:n('output_tokens'),timeout_seconds:n('timeout_seconds'),map_limit:n('map_limit'),index_result_limit:n('index_result_limit')
      }, workflow:{
        full_workflow:!f.has('orientation_only'),model_calls:n('model_calls'),page_budget:n('page_budget'),max_input_bytes:n('max_input_bytes'),index_result_limit:n('index_result_limit')
      }
    });
    selectRun(result.run_id);
    $('start').close()
  }
  catch(e){
    showError(e)
  }
};
async function fetchJSON(url){
  const response=await fetch(url,{
    signal:AbortSignal.timeout(15000)
  });
  if(!response.ok) throw Error('Run artifacts unavailable');
  return response.json();
}
async function poll(){
  if(!run)return;
  const current=generation, selected=run;
  // Sequential fetches also ensure failure cannot leave a sibling fetch pending.
  const s=await fetchJSON('/api/state?run='+encodeURIComponent(selected));
  if(current!==generation)return;
  const e=await fetchJSON(`/api/events?run=${encodeURIComponent(selected)}&offset=${offset}`);
  if(current!==generation)return;
  const pane=$('activity'),follow=tab==='chat'&&pane.scrollHeight-pane.scrollTop-pane.clientHeight<45;
  const signature=JSON.stringify(s);
  data=s;
  if(signature!==last){
    last=signature;
    render()
  }
  for(const event of e.events)activityEntry(event);
  offset=e.offset;
  if(restorePosition&&tab==='chat'){
    pane.scrollTop=restorePosition.follow?pane.scrollHeight:restorePosition.top;
    restorePosition=null;
  }else if(follow)pane.scrollTop=pane.scrollHeight;
}
function selectRun(id){
  if(run&&tab==='chat'){
    const pane=$('activity');
    localStorage.setItem('research-position:'+run,JSON.stringify({top:pane.scrollTop,follow:pane.scrollHeight-pane.scrollTop-pane.clientHeight<45}));
  }
  generation++;
  run=id;
  offset=0;last='';data={};
  restorePosition=JSON.parse(localStorage.getItem('research-position:'+run)||'null');
  expanded.clear();
  for(const key of JSON.parse(localStorage.getItem('research-expanded:'+run)||'[]'))expanded.add(key);
  $('events').replaceChildren();
  resetConversation();renderNavigation();render();
}
$('activity').onscroll=()=>{
  if(!run||restorePosition||tab!=='chat')return;
  const pane=$('activity');
  localStorage.setItem('research-position:'+run,JSON.stringify({top:pane.scrollTop,follow:pane.scrollHeight-pane.scrollTop-pane.clientHeight<45}));
};
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{
  tab=b.dataset.tab;
  render()
}
);
async function refreshRuns(){
  const d=await fetchJSON('/api/runs');
  navigation=d.metadata||d.runs.map(id=>({id,company:'Saved research',product:'Research run'}));
  renderNavigation();
  if(!run&&d.runs.length){
    selectRun(d.selected||(d.runs.includes(localStorage.getItem('research-selected'))?localStorage.getItem('research-selected'):d.runs.at(-1)));
  }else if(!run)render();
}
async function tick(){
  try{
    await refreshRuns();
    await poll();
    $('error').textContent=''
  }
  catch(error){
    $('error').textContent=error.message
  }
  finally{
    setTimeout(tick,1000)
  }
}
tick();
