// Exercise the actual composer across a run switch, uncertain receipt and reload.
const assert = require('node:assert/strict');
const { createDOM, createStorage } = require('./frontend_dom.cjs');
const storage = new Map();
let ids = 0;
let createChat;
function browser() {
  const { document, nodes } = createDOM();
  const pending = [];
  const chat = createChat({
    document, storage: createStorage(storage), uuid: () => `message-${++ids}`,
    post: (action, message, selected) => new Promise((resolve, reject) => pending.push({
      url: '/api/' + action + '?run=' + selected,
      options: { body: JSON.stringify(message) }, resolve, reject,
    })),
    showError: error => { nodes.error.textContent = error.message; },
    isVisible: () => true, citations: () => {}, openDocument: async () => {},
  });
  return { nodes, pending, chat };
}
(async () => {
  ({ createChat } = await import('../src/research_agent/static/chat.js'));
  let b = browser();
  b.chat.selectRun('A');
  b.nodes.message.value = 'Question for A';
  const send = b.nodes.composer.onsubmit({preventDefault(){}});
  assert.equal(b.pending[0].url, '/api/message?run=A');
  const first = JSON.parse(b.pending[0].options.body);
  b.chat.selectRun('B');
  b.nodes.message.value = 'Draft for B';b.nodes.message.oninput();
  b.pending.shift().reject(Error('receipt unknown'));await send;
  assert.equal(b.nodes.message.value, 'Draft for B');
  b = browser(); // A reload keeps the original idempotency key and per-run draft.
  b.chat.selectRun('B');
  assert.equal(b.nodes.message.value, 'Draft for B');
  b.chat.selectRun('A');b.nodes.message.value='Question for A';
  const retry = b.nodes.composer.onsubmit({preventDefault(){}});
  assert.deepEqual(JSON.parse(b.pending[0].options.body), first);
  b.pending.shift().resolve({ok:true,status:204});await retry;
  assert.equal(b.nodes.message.value, '');
  assert.equal(storage.get('research-draft:B'), 'Draft for B');
  b.nodes.message.value='First draft';b.nodes.message.oninput();
  const sending=b.nodes.composer.onsubmit({preventDefault(){}});
  b.nodes.message.value='New draft while sending';b.nodes.message.oninput();
  b.pending.shift().resolve({ok:true,status:204});await sending;
  assert.equal(b.nodes.message.value,'New draft while sending');
  assert.equal(storage.get('research-draft:A'),'New draft while sending');
  b=browser();b.chat.selectRun('A');
  assert.equal(b.nodes.message.value,'New draft while sending');
  const next=b.nodes.composer.onsubmit({preventDefault(){}});
  b.chat.selectRun('B');
  storage.set('research-draft:A','Even newer draft in another tab');
  b.pending.shift().resolve({ok:true,status:204});await next;
  assert.equal(storage.get('research-draft:A'),'Even newer draft in another tab');
  assert.equal(b.nodes.message.value,'Draft for B');
  console.log('Workspace message regression passed: run attribution, draft retention, retry identity and reload.');
})().catch(error => {console.error(error);process.exitCode=1;});
