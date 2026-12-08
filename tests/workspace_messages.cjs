// Exercise the actual composer across a run switch, uncertain receipt and reload.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('src/research_agent/static/dashboard.js', 'utf8');
const script = source.slice(0, source.indexOf('async function fetchJSON'));
const storage = new Map();
let ids = 0;
function browser() {
  const nodes = {}, pending = [];
  const context = vm.createContext({
    document: {getElementById: id => nodes[id] ||= {value: '', textContent: ''}},
    localStorage: {getItem: key => storage.get(key) || null, setItem: (key,value) => storage.set(key,value), removeItem: key => storage.delete(key)},
    crypto: {randomUUID: () => `message-${++ids}`},
    fetch: (url, options) => new Promise((resolve,reject) => pending.push({url, options, resolve, reject})),
    encodeURIComponent,
  });
  vm.runInContext(script, context);
  return {nodes, pending, context};
}
(async () => {
  let b = browser();
  vm.runInContext("run='A'", b.context);
  b.nodes.message.value = 'Question for A';
  const send = b.nodes.composer.onsubmit({preventDefault(){}});
  assert.equal(b.pending[0].url, '/api/message?run=A');
  const first = JSON.parse(b.pending[0].options.body);
  vm.runInContext("run='B';resetConversation()", b.context);
  b.nodes.message.value = 'Draft for B';b.nodes.message.oninput();
  b.pending.shift().reject(Error('receipt unknown'));await send;
  assert.equal(b.nodes.message.value, 'Draft for B');
  b = browser(); // A reload keeps the original idempotency key and per-run draft.
  vm.runInContext("run='B';resetConversation()", b.context);
  assert.equal(b.nodes.message.value, 'Draft for B');
  vm.runInContext("run='A'", b.context);b.nodes.message.value='Question for A';
  const retry = b.nodes.composer.onsubmit({preventDefault(){}});
  assert.deepEqual(JSON.parse(b.pending[0].options.body), first);
  b.pending.shift().resolve({ok:true,status:204});await retry;
  assert.equal(b.nodes.message.value, '');
  assert.equal(storage.get('research-draft:B'), 'Draft for B');
  console.log('Workspace message regression passed: run attribution, draft retention, retry identity and reload.');
})().catch(error => {console.error(error);process.exitCode=1;});
