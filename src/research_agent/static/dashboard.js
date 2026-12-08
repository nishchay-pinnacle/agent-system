'use strict';
const $=id=>document.getElementById(id);
function el(tag,text){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  return node
}
let run='',generation=0,offset=0,last='',data={
}
,tab='chat',documentGeneration=0;
const expanded=new Set();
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
  $('document').textContent='Open an artifact or source.'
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
        b.onclick=()=>openSource(part.slice(1,-1));
        frag.append(b)
      }
      else frag.append(document.createTextNode(part))
    }
    text.replaceWith(frag)
  }
}
function activityEntry(event){
  if(event.kind==='Assistant'){
    const n=el('div');
    n.className='message assistant';
    n.append(el('small','Agent'),el('p',event.name),el('time',event.time));
    citations(n);
    place(n,event.time);
    return
  }
  const d=el('details');
  d.append(el('summary',`${event.kind} · ${event.name}`),el('time',event.time),el('pre',JSON.stringify(event.details,null,2)));
  if(['update_profile','update_questions','finish_research'].includes(event.name)){
    const b=el('button','View Knowledge');
    b.onclick=()=>{
      tab='knowledge';
      render()
    }
    ;
    d.append(b)
  }
  place(d,event.time)
}
function render(){
  $('chat').hidden=tab!=='chat';
  $('knowledge').hidden=tab!=='knowledge';
  if(!data.run){
    $('title').textContent='Select a run';
    return
  }
  const r=data.run;
  $('title').textContent=r.inputs?.company+' · '+r.inputs?.product;
  $('status').textContent=data.active?(data.stopping?'Stopping after current external call…':'Running'):r.status==='incomplete'?'Paused / interrupted — Resume explicitly':r.status;
  $('resume').disabled=!!data.active;
  $('stop').disabled=!data.active;
  const usage=(data.calls||[]).filter(Boolean);
  $('metrics').textContent=`${r.stage} · Calls ${r.model_calls}/${r.settings?.max_model_calls} · Pages ${r.research_page_attempts}/${r.research_page_budget} · Reported tokens ${usage.reduce((n,u)=>n+(u.input_tokens||0)+(u.output_tokens||0),0).toLocaleString()}`;
  for(const m of data.messages||[]){
    let node=$('message-'+m.id);
    if(!node){
      node=el('div');
      node.id='message-'+m.id;
      node.className='message operator';
      node.append(el('small'),el('p',m.text),el('time',m.time));
      place(node,m.time)
    }
    node.firstChild.textContent=m.request===null?'You · pending':'You · included in request '+m.request
  }
  const signature=JSON.stringify([data.artifacts,data.sources]);
  if($('documents').dataset.signature!==signature){
    $('documents').dataset.signature=signature;
    $('documents').replaceChildren(el('h3','Artifacts'));
    for(const name of data.artifacts||[]){
      if(name.startsWith('sources/'))continue;
      const b=el('button',name);
      b.onclick=()=>openDocument(name);
      $('documents').append(b)
    }
    $('documents').append(el('h3','Sources'));
    for(const source of data.sources||[]){
      const b=el('button',`${source.id} · ${source.title||"Source"} — ${source.url}`);
      b.onclick=()=>openSource(source.id);
      $('documents').append(b)
    }
  }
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
  if(name)openDocument(name)
}
async function openDocument(name,refresh=false){
  const scroll=$('document').scrollTop;
  const g=generation,d=++documentGeneration;
  const result=await fetchJSON('/api/document?run='+encodeURIComponent(run)+'&name='+encodeURIComponent(name));
  if(g!==generation||d!==documentGeneration)return;
  openedDocument=name;
  openedRevision=data.revisions?.[name];
  if(!refresh)tab='knowledge';
  render();
  $('document').replaceChildren(el('h2',name));
  if(result.html){
    const body=el('div');
    body.innerHTML=result.html;
    citations(body);
    $('document').append(body)
  }
  else if (name === 'questions.json') {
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
  if(refresh)$('document').scrollTop=scroll
}
function showError(error){
  $('error').textContent=error.message
}
async function post(action,body={
}
,selected=run){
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
    localStorage.removeItem('research-draft:'+selected);
    if(run===selected&&$('message').value===text)$('message').value=''
  }
  catch(e){
    showError(e)
  }
  finally{
    submitting=false
  }
};
$('resume').onclick=()=>post('resume').catch(showError);
$('stop').onclick=()=>post('stop').catch(showError);
$('new').onclick=()=>$('start').showModal();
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
    const option=el('option',result.run_id);
    option.value=result.run_id;
    $('runs').append(option);
    $('runs').value=result.run_id;
    $('runs').onchange();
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
  const pane=$('activity'),follow=pane.scrollHeight-pane.scrollTop-pane.clientHeight<45;
  const signature=JSON.stringify(s);
  data=s;
  if(signature!==last){
    last=signature;
    render()
  }
  for(const event of e.events)activityEntry(event);
  offset=e.offset;
  if(follow)pane.scrollTop=pane.scrollHeight;
}
$('runs').onchange=()=>{
  generation++;
  run=$('runs').value;
  offset=0;
  last='';
  data={
  }
  ;
  expanded.clear();
  $('events').replaceChildren();
  resetConversation();
  render();
};
$('filter').onchange=render;
document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{
  tab=b.dataset.tab;
  render()
}
);
async function refreshRuns(){
  const d=await fetchJSON('/api/runs');
  for(const id of d.runs)if(![...$('runs').options].some(o=>o.value===id)){
    const o=el('option',id);
    o.value=id;
    $('runs').append(o);
  }
  if(!run&&d.runs.length){
    $('runs').value=d.selected||(d.runs.includes(localStorage.getItem('research-selected'))?localStorage.getItem('research-selected'):d.runs.at(-1));
    $('runs').onchange()
  }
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
