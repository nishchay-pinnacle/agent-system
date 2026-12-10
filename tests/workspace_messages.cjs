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
  // Send is the sole start action in every executable state; Stop is active-only.
  b = browser(); b.chat.selectRun('A');
  assert.equal(b.nodes.resume, undefined, 'no separate Resume/Follow up control');
  for (const status of ['idle', 'waiting', 'stopped', 'complete', 'incomplete']) {
    b.chat.render({ run: { version: 4, status }, active: false, stopping: status === 'stopped' });
    assert.equal(b.nodes.send.disabled, false);
    assert.equal(b.nodes.message.disabled, false);
    assert.equal(b.nodes.stop.hidden, true);
    assert.ok(!b.nodes.delivery.textContent.includes('Choose Resume'));
    b.nodes.message.value = 'Send from ' + status;
    b.nodes.message.oninput();
    const sent = b.nodes.composer.onsubmit({ preventDefault() {} });
    assert.equal(b.pending[0].url, '/api/message?run=A');
    b.pending.shift().resolve({ status: 204 }); await sent;
  }
  b.chat.render({ run: { version: 4, status: 'incomplete' }, active: true });
  assert.equal(b.nodes.send.disabled, false);
  assert.equal(b.nodes.stop.hidden, false);
  assert.equal(b.nodes.stop.disabled, false);
  assert.ok(b.nodes.delivery.textContent.includes('next model request'));
  const stopping = b.nodes.stop.onclick();
  assert.equal(b.pending[0].url, '/api/stop?run=A');
  b.pending.shift().resolve({ status: 204 }); await stopping;
  b.chat.render({ run: { version: 4, status: 'stopped' }, active: true, stopping: true });
  assert.equal(b.nodes.stop.disabled, true);
  assert.equal(b.nodes.send.disabled, false, 'new post-Stop message requests a restart');
  b.chat.render({ run: { version: 4, status: 'incomplete', error: 'Provider unavailable' } });
  assert.ok(b.nodes.delivery.textContent.includes('Provider unavailable'));
  b.chat.render({ run: { version: 4, status: 'incomplete', continuation: { status: 'pending' } } });
  assert.equal(b.nodes.send.disabled, false);
  assert.ok(b.nodes.delivery.textContent.includes('does not approve'));
  b.chat.render({ run: { version: 3, status: 'complete' }, execution_compatible: false });
  assert.equal(b.nodes.send.disabled, true);
  assert.equal(b.nodes.message.disabled, true);
  assert.equal(b.nodes.stop.hidden, true);
  b = browser(); b.chat.selectRun('A');
  await new Promise(resolve => setImmediate(resolve));
  b.nodes['attachment-files'].files = [{ name: 'interview.txt', size: 12, arrayBuffer: async () => new TextEncoder().encode('Speaker: Hi').buffer }];
  await b.nodes['attachment-files'].onchange();
  assert.equal(b.pending.length, 0, 'selection must not send');
  assert.equal(b.nodes.attachments.children.length, 1);
  b.nodes.message.value = '';
  const uploadSend = b.nodes.composer.onsubmit({preventDefault(){}});
  const upload = JSON.parse(b.pending[0].options.body);
  assert.equal(upload.attachments[0].filename, 'interview.txt');
  assert.equal(upload.text, '');
  b.chat.selectRun('B');
  b.pending.shift().reject(Error('Unreadable file')); await uploadSend;
  assert.equal(b.nodes.error.textContent, 'Unreadable file');
  b.chat.selectRun('A'); await new Promise(resolve => setImmediate(resolve));
  assert.equal(b.nodes.attachments.children.length, 1);
  const uploadRetry = b.nodes.composer.onsubmit({preventDefault(){}});
  assert.deepEqual(JSON.parse(b.pending[0].options.body), upload);
  b.pending.shift().resolve({ok:true,status:204}); await uploadRetry;
  assert.equal(b.nodes.attachments.children.length, 0);
  console.log('Workspace message regression passed: run attribution, draft retention, retry identity and reload.');
})().catch(error => {console.error(error);process.exitCode=1;});
