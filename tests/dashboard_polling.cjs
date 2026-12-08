// Run with node tests/dashboard_polling.cjs; no packages or browser needed.
// Exercise the actual scheduler against delayed fetches and run switches.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const js = fs.readFileSync('src/research_agent/static/dashboard.js', 'utf8');
const script = js.slice(js.indexOf('async function fetchJSON'));
const pending = [], timers = [], renders = [];
const nodes = {
  events: {rows: [], append(item) { this.rows.push(item); }, replaceChildren() { this.rows = []; }},
  activity: {scrollHeight: 100, scrollTop: 0, clientHeight: 100},
  error: {textContent: ''},
};
const context = vm.createContext({
  tab: 'chat', restorePosition: null, navigation: [], renderNavigation: () => {}, run: 'A', generation: 0, offset: 0, last: '', data: {}, expanded: new Set(),
  $: id => nodes[id],
  el: (tag, text) => ({tag, text, append(...children) {this.children = children;}}),
  resetConversation: () => {},
  activityEntry: event => nodes.events.append(event),
  render: () => renders.push(vm.runInContext('data', context)),
  document: {querySelectorAll: () => []},
  fetch: url => new Promise((resolve, reject) => pending.push({url, resolve, reject})),
  AbortSignal: {timeout: () => undefined},
  setTimeout: (callback, delay) => {assert.equal(delay, 1000);timers.push(callback);},
  encodeURIComponent,
  localStorage: {getItem: () => null, setItem: () => {}},
});
const flush = () => new Promise(resolve => setImmediate(resolve));
async function respond(path, value) {
  assert.equal(pending.length, 1, 'only one fetch may be in flight');
  const request = pending.shift();assert.equal(request.url, path);
  request.resolve({ok: true, json: async () => value});await flush();
}
(async () => {
  vm.runInContext(script, context);
  await respond('/api/runs', {runs: ['A', 'B']});
  assert.equal(timers.length, 0, 'no next poll while request is delayed');
  await flush();assert.equal(pending.length, 1);
  await respond('/api/state?run=A', {questions: {active_question_id: 'Q1'}});
  await respond('/api/events?run=A&offset=0', {events: [{name:'one', kind:'Tool', details:{}}], offset:100});
  assert.equal(context.offset, 100);assert.equal(nodes.events.rows.length, 1);
  assert.equal(timers.length, 1);timers.shift()();
  await respond('/api/runs', {runs:['A','B']});
  await respond('/api/state?run=A', {questions: {active_question_id: 'Q2'}});
  await respond('/api/events?run=A&offset=100', {events:[{name:'two',kind:'Tool',details:{}}], offset:200});
  assert.equal(context.offset, 200);assert.equal(nodes.events.rows.length, 2);
  assert.equal(context.data.questions.active_question_id, 'Q2');
  timers.shift()();await respond('/api/runs', {runs:['A','B']});
  // Switching away and back must invalidate the old A request as well.
  context.selectRun('B');
  context.selectRun('A');
  assert.equal(pending.length, 1, 'selection must not start an overlapping poll');
  await respond('/api/state?run=A', {questions: {active_question_id:'stale'}});
  assert.equal(context.offset, 0);assert.equal(pending.length, 0);
  assert.equal(context.data.questions, undefined);
  timers.shift()();await respond('/api/runs', {runs:['A','B']});
  pending.shift().reject(Error('offline'));await flush();
  assert.equal(nodes.error.textContent,'offline');assert.equal(timers.length,1);
  // Reading older conversation must not jump to new events. Hidden Chat must
  // also retain its position while Knowledge is open.
  for(const view of ['chat','knowledge']){
    context.tab=view;nodes.activity.scrollHeight=900;nodes.activity.clientHeight=200;nodes.activity.scrollTop=120;
    timers.shift()();await respond('/api/runs',{runs:['A','B']});
    await respond('/api/state?run=A',{questions:{active_question_id:'Q3'}});
    await respond('/api/events?run=A&offset='+context.offset,{events:[],offset:300});
    assert.equal(nodes.activity.scrollTop,120,'reading position must be preserved');
  }
  context.tab='chat';nodes.activity.scrollTop=690;
  timers.shift()();await respond('/api/runs',{runs:['A','B']});
  await respond('/api/state?run=A',{});
  await respond('/api/events?run=A&offset=300',{events:[],offset:300});
  assert.equal(nodes.activity.scrollTop,900,'follow the bottom only when already nearby');
  console.log('Dashboard polling regression passed: serialized requests, stable cursor, stale-run rejection, error recovery.');
})().catch(error => {console.error(error);process.exitCode=1;});
