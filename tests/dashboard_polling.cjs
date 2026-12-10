// Exercise the actual ES-module controller against delayed fetches and switches.
const assert = require('node:assert/strict');
const { createDOM, createStorage } = require('./frontend_dom.cjs');
const flush = () => new Promise(resolve => setImmediate(resolve));
const state = company => ({ run: { version: 4, stage: 'product_research', research_page_attempts: 2, research_page_budget: 20, inputs: { company, product: 'Test' }, status: 'incomplete', settings: {} } });
(async () => {
  const { createDashboard } = await import('../src/research_agent/static/dashboard.js');
  const { document, nodes } = createDOM();
  const pending = [], timers = [];
  const app = createDashboard({
    document, storage: createStorage(),
    fetch: url => new Promise((resolve, reject) => pending.push({ url, resolve, reject })),
    schedule: (callback, delay) => { assert.equal(delay, 1000); timers.push(callback); },
  });
  async function respond(path, value) {
    assert.equal(pending.length, 1, 'only one fetch may be in flight');
    const request = pending.shift();
    assert.equal(request.url, path);
    request.resolve({ ok: true, json: async () => value });
    await flush();
  }
  app.selectRun('A');
  app.start();
  app.start(); // Initialization must not create a second polling loop.
  await respond('/api/runs', { runs: ['A', 'B'] });
  assert.equal(timers.length, 0, 'no next poll while request is delayed');
  await flush(); assert.equal(pending.length, 1);
  await respond('/api/state?run=A', state('Q1'));
  await respond('/api/events?run=A&offset=0', { events: [{ name: 'one', kind: 'Tool', details: {} }], offset: 100 });
  assert.equal(nodes.events.children.length, 1);
  const firstEntry = nodes.events.children[0];
  firstEntry.open = true; firstEntry.ontoggle();
  assert.equal(timers.length, 1); timers.shift()();
  await respond('/api/runs', { runs: ['A', 'B'] });
  await respond('/api/state?run=A', { ...state('Q2'), model_cost: { usd: 1.25, missing: ["Usage unavailable"], historical_repriced: 2, attempts: 3, timeouts: 1 } });
  await respond('/api/events?run=A&offset=100', { events: [{ name: 'two', kind: 'Tool', details: {} }], offset: 200 });
  assert.equal(nodes.events.children.length, 2);
  assert.equal(nodes.events.children[0], firstEntry, 'polling must retain expanded DOM entries');
  assert.equal(firstEntry.open, true);
  assert.equal(nodes.title.textContent, 'Q2');
  assert.ok(nodes.metrics.textContent.startsWith('Product research ·'));
  assert.ok(nodes.metrics.textContent.includes('Pages 2/20'));
  assert.ok(nodes.metrics.textContent.includes('Est. model cost $1.25'));
  for (const label of ['Usage unavailable', 'Historical usage', 'attempts', 'timeouts', 'partial estimate']) {
    assert.ok(!nodes.metrics.textContent.includes(label));
  }
  timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
  app.selectRun('B'); app.selectRun('A');
  assert.equal(pending.length, 1, 'selection must not start an overlapping poll');
  await respond('/api/state?run=A', state('stale'));
  assert.equal(pending.length, 0);
  assert.equal(nodes.events.children.length, 0);
  assert.notEqual(nodes.title.textContent, 'stale');
  timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
  pending.shift().reject(Error('offline')); await flush();
  assert.equal(nodes.error.textContent, 'offline'); assert.equal(timers.length, 1);
  // Replaying from cursor zero restores the expanded event after a run switch.
  timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
  await respond('/api/state?run=A', state('Q3'));
  await respond('/api/events?run=A&offset=0', { events: [{ name: 'one', kind: 'Tool', details: {} }], offset: 300 });
  assert.equal(nodes.events.children[0].open, true);
  for (const view of ['chat', 'knowledge']) {
    app.selectView(view);
    nodes.activity.scrollHeight = 900; nodes.activity.clientHeight = 200; nodes.activity.scrollTop = 120;
    timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
    await respond('/api/state?run=A', state('Q3'));
    await respond('/api/events?run=A&offset=300', { events: [], offset: 300 });
    assert.equal(nodes.activity.scrollTop, 120, 'reading position must be preserved');
  }
  app.selectView('chat'); nodes.activity.scrollTop = 690;
  timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
  await respond('/api/state?run=A', state('Q4'));
  await respond('/api/events?run=A&offset=300', { events: [], offset: 300 });
  assert.equal(nodes.activity.scrollTop, 900, 'follow only when already near the bottom');
  for (const [extra, label] of [
    [{ active: true }, 'Working'],
    [{ active: true, stopping: true }, 'Working · Stopping…'],
    [{ run: { status: 'waiting' } }, 'Waiting for your reply'],
    [{ run: { status: 'idle' } }, 'Idle'],
    [{ run: { status: 'complete' }, research_complete: true }, 'Idle'],
    [{ run: { status: 'stopped' } }, 'Idle · Stopped'],
    [{ run: { status: 'incomplete', error: 'Provider unavailable' } }, 'Idle · Error'],
  ]) {
    const base = state('Q4');
    const snapshot = { ...base, ...extra, run: { ...base.run, ...extra.run } };
    timers.shift()(); await respond('/api/runs', { runs: ['A', 'B'] });
    await respond('/api/state?run=A', snapshot);
    await respond('/api/events?run=A&offset=300', { events: [], offset: 300 });
    assert.equal(nodes.status.textContent, label);
    assert.equal(nodes['delete-run'].disabled, !!extra.active);
    assert.equal(nodes.metrics.textContent.includes('Profile completed'), !!extra.research_complete);
  }
  // A response from before deletion cannot resurrect the removed selection.
  timers.shift()();
  nodes['delete-run'].onclick();
  const removingA = nodes['confirm-delete'].onclick();
  assert.equal(pending.length, 2, 'mutation may overlap the single polling request');
  const deleteA = pending.pop();
  assert.equal(deleteA.url, '/api/delete?run=A');
  deleteA.resolve({ ok: true, status: 204 }); await removingA;
  await respond('/api/runs', { runs: ['A', 'B'], selected: 'A' });
  await respond('/api/state?run=B', state('Remaining B'));
  await respond('/api/events?run=B&offset=0', { events: [], offset: 0 });
  assert.equal(nodes.title.textContent, 'Remaining B');
  timers.shift()(); await respond('/api/runs', { runs: ['B'] });
  nodes['delete-run'].onclick();
  const removingB = nodes['confirm-delete'].onclick();
  const deleteB = pending.pop();
  assert.equal(deleteB.url, '/api/delete?run=B');
  deleteB.resolve({ ok: true, status: 204 }); await removingB;
  pending.shift().resolve({ ok: false, status: 400 }); await flush();
  assert.equal(nodes.title.textContent, 'Research workspace');
  assert.equal(nodes.error.textContent, '', 'stale removed-run errors must be ignored');
  assert.equal(nodes.events.children.length, 0);
  assert.equal(nodes['delete-run'].disabled, true);
  timers.shift()(); await respond('/api/runs', { runs: [], selected: 'B' });
  assert.equal(pending.length, 0, 'a deleted server-selected run must not be reopened');
  console.log('Dashboard polling regression passed: serialized requests, stable cursor, stale-run rejection, expanded activity, scroll and error recovery.');
})().catch(error => { console.error(error); process.exitCode = 1; });
