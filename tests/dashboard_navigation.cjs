// Navigation is a view over independent runs; hidden history must stay reachable.
const assert = require('node:assert/strict');
const { createDOM, createStorage } = require('./frontend_dom.cjs');
(async () => {
  const { createNavigation } = await import('../src/research_agent/static/navigation.js');
  const { createKnowledge } = await import('../src/research_agent/static/knowledge.js');
  const { document, nodes } = createDOM();
  const navigation = createNavigation({ document, storage: createStorage(), fetchJSON: async () => ({runs: []}), onDeleted: () => {}, post: async () => {}, showError: error => { throw error; }, selectRun: () => {} });
  const knowledge = createKnowledge({ document, fetchJSON: async () => ({}), showError: error => { throw error; }, showKnowledge: () => {} });
  navigation.render([
    {id:'first',company:'Same company',product:'Product A',created:1000,status:'incomplete',active:true},
    {id:'second',company:'Same company',product:'Product B',created:2000,status:'stopped'},
    {id:'legacy',company:'Older research',product:'Saved run',status:'unknown'}
  ], 'second');
  knowledge.selectRun('second');
  knowledge.update({artifacts:['profile.md','questions.json','versions/profile.md/hash1','versions/questions.json/hash2','versions/research_completion.json/hash3'],sources:[{id:'S1',title:'Long source title',url:'https://example.com/docs',reference:'sources/s_one.md'}]});
  const campaign = nodes.campaigns.children[0];
  const runs = campaign.children.filter(n => n.className === 'run-link');
  assert.equal(nodes.campaigns.children.length, 2);
  assert.equal(runs.length, 2, 'same-company runs remain independent');
  assert.equal(runs[0].children[0].textContent, 'Product B');
  assert.equal(runs[0].attributes['aria-current'], 'true');
  assert.equal(runs[1].children[0].textContent, 'Product A');
  assert.ok(runs[1].children[1].textContent.endsWith('Working'));
  assert.ok(runs[0].title.includes('second'), 'technical ID stays accessible');
  let documents = nodes.documents.children.filter(n => n.className === 'document-link');
  assert.equal(documents.length, 4);
  assert.ok(documents.some(n => n.children[0].textContent === 'Research completion · earlier version'), 'history without a current readable artifact remains reachable');
  assert.equal(documents.filter(n => n.children[0].textContent.includes('Product profile')).length, 1);
  nodes['document-filter'].value = 'long source';
  nodes['document-filter'].oninput();
  documents = nodes.documents.children.filter(n => n.className === 'document-link');
  assert.equal(documents.length, 1);
  assert.equal(documents[0].children[0].textContent, 'Long source title');
  // Document requests must reject both stale selection and stale run generations.
  const pending = [];
  const reader = createKnowledge({
    document, showKnowledge: () => {}, showError: error => { throw error; },
    fetchJSON: url => new Promise(resolve => pending.push({ url, resolve })),
  });
  reader.selectRun('A');
  const metadata = {
    artifacts: ['profile.md', 'questions.json', 'versions/questions.json/hash'],
    sources: [{ id: 'S1', title: 'Source title', url: 'https://example.com', reference: 'sources/s_one.md' }],
    revisions: { 'profile.md': '1', 'sources/s_one.md': '1' },
  };
  reader.update(metadata);
  const earlier = reader.openDocument('profile.md');
  const later = reader.openDocument('sources/s_one.md');
  assert.equal(pending[0].url, '/api/document?run=A&name=profile.md');
  pending[1].resolve({ content: 'Source body' }); await later;
  pending[0].resolve({ content: 'Stale profile' }); await earlier;
  assert.equal(nodes.document.firstChild.textContent, 'Source title');
  assert.ok(nodes.document.textContent.includes('Source body'));
  assert.ok(!nodes.document.textContent.includes('Stale profile'));
  pending.length = 0;
  const staleRun = reader.openDocument('profile.md');
  reader.selectRun('B'); reader.selectRun('A'); reader.update(metadata);
  pending.shift().resolve({ content: 'Wrong run generation' }); await staleRun;
  assert.ok(!nodes.document.textContent.includes('Wrong run generation'));
  const version = reader.openDocument('versions/questions.json/hash');
  pending.shift().resolve({ content: JSON.stringify({ questions: [{ id: 'Q1', question: 'Earlier question', status: 'open' }] }) });
  await version;
  assert.ok(nodes.document.textContent.includes('Earlier question'));
  assert.ok(nodes.document.textContent.includes('← Current research questions'));
  // Citations use the currently selected run's source metadata.
  const paragraph = document.createElement('p');
  paragraph.append(document.createTextNode('Evidence [S1]'));
  reader.citations(paragraph);
  const citation = paragraph.children.find(node => node.className === 'citation');
  assert.ok(citation);
  citation.onclick();
  assert.equal(pending[0].url, '/api/document?run=A&name=sources%2Fs_one.md');
  pending.shift().resolve({ content: 'Cited source' });
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(nodes.document.textContent.includes('Cited source'));
  // A saved revision refreshes the opened body without moving the reading position.
  nodes.document.scrollTop = 120;
  reader.update({ ...metadata, revisions: { ...metadata.revisions, 'sources/s_one.md': '2' } });
  assert.equal(pending.length, 1);
  pending.shift().resolve({ content: 'Updated source' });
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(nodes.document.textContent.includes('Updated source'));
  assert.equal(nodes.document.scrollTop, 120);
  // Nested editable documents retain distinct, navigable revision histories.
  const nested = 'artifacts/customer/interview.md';
  const prior = 'versions/' + encodeURIComponent(nested) + '/abc';
  reader.selectRun('B');
  reader.update({ artifacts: [nested, prior], sources: [] });
  const currentDoc = reader.openDocument(nested);
  pending.shift().resolve({ html: '<p>Current interview</p>' }); await currentDoc;
  const history = nodes.document.children.find(node => node.className === 'history-list');
  assert.ok(history && history.textContent.includes('1 prior version'));
  history.children[1].onclick();
  assert.equal(pending[0].url, '/api/document?run=B&name=' + encodeURIComponent(prior));
  pending.shift().resolve({ html: '<p>Earlier interview</p>' }); await new Promise(resolve => setImmediate(resolve));
  assert.ok(nodes.document.textContent.includes('← Current interview'));
  assert.equal(nodes.documents.children.filter(n => n.className === 'document-link').length, 1);

  const { createChat } = await import('../src/research_agent/static/chat.js');
  const opened = [];
  const chat = createChat({ document, storage: createStorage(), post: async () => {},
    showError: error => { throw error; }, isVisible: () => true, citations: () => {},
    openDocument: async name => opened.push(name) });
  chat.selectRun('B');
  chat.update({ run: { version: 4, status: 'complete' } }, [
    { kind: 'Tool', name: 'write_document', details: { path: nested }, time: '1' },
    { kind: 'Tool result', name: 'write_document', details: { artifact: nested }, time: '2' },
    { kind: 'Tool result', name: 'write_document', details: { error: 'Invalid citation' }, time: '3' },
  ], true);
  assert.equal(nodes.events.children[0].children.filter(n => n.tagName === 'BUTTON').length, 0);
  const link = nodes.events.children[1].children.find(n => n.tagName === 'BUTTON');
  await link.onclick();
  assert.deepEqual(opened, [nested], 'activity opens the document actually saved');
  assert.equal(nodes.events.children[2].children.filter(n => n.tagName === 'BUTTON').length, 0);
  chat.render({ run: { version: 3, status: 'waiting' }, compatibility_message: 'Historical run is view-only' });
  assert.equal(nodes.message.disabled, true);
  assert.equal(nodes.send.disabled, true);
  assert.equal(nodes.stop.hidden, true);
  assert.equal(nodes.delivery.textContent, 'Historical run is view-only');
  // Sidebar preference is independent of run/view selection and survives reload.
  const preferences = new Map([['research-draft:A', 'Keep this draft']]);
  const sent = [], deleted = [], selectedRuns = [], loads = [];
  function navigationBrowser() {
    const dom = createDOM();
    const nav = createNavigation({
      document: dom.document, storage: createStorage(preferences),
      fetchJSON: url => new Promise(resolve => loads.push({ url, resolve })),
      post: (action, body, id) => new Promise((resolve, reject) => sent.push({ action, body, id, resolve, reject })),
      showError: error => { throw error; }, selectRun: id => selectedRuns.push(id),
      onDeleted: id => deleted.push(id),
    });
    return { ...dom, nav };
  }
  let shell = navigationBrowser();
  shell.nodes['toggle-sidebar'].onclick();
  assert.equal(shell.nodes.sidebar.hidden, true);
  assert.equal(shell.nodes.workspace.dataset.sidebarCollapsed, 'true');
  assert.equal(shell.nodes['toggle-sidebar'].attributes['aria-expanded'], 'false');
  assert.equal(shell.nodes['toggle-sidebar'].attributes['aria-label'], 'Show sidebar');
  shell = navigationBrowser();
  assert.equal(shell.nodes.sidebar.hidden, true);
  shell.nodes['toggle-sidebar'].onclick();
  assert.equal(shell.nodes.sidebar.hidden, false);
  assert.equal(preferences.get('research-draft:A'), 'Keep this draft');
  shell.nav.render([{ id: 'A', company: 'First', product: 'Alpha' }], 'A', {company:'First',product:'Alpha'});
  shell.nodes['delete-run'].disabled = false;
  shell.nodes['delete-run'].onclick();
  assert.ok(shell.nodes['delete-description'].textContent.includes('First · Alpha · A'));
  shell.nodes['cancel-delete'].onclick();
  await shell.nodes['confirm-delete'].onclick();
  assert.equal(sent.length, 0, 'cancelled confirmation cannot delete');
  shell.nodes['delete-run'].onclick();
  shell.nav.render([{ id: 'B', company: 'Second' }], 'B');
  const deleting = shell.nodes['confirm-delete'].onclick();
  await shell.nodes['confirm-delete'].onclick();
  assert.equal(sent.length, 1, 'double confirmation sends only once');
  assert.equal(sent[0].id, 'A', 'selection changes never retarget deletion');
  assert.deepEqual(sent[0].body, {confirm:'A'});
  sent.shift().resolve(); await deleting;
  assert.deepEqual(deleted, ['A']);
  assert.equal(shell.nodes['delete-dialog'].open, false);
  shell.nodes['delete-run'].onclick();
  const rejected = shell.nodes['confirm-delete'].onclick();
  sent.shift().reject(Error('Run is active')); await rejected;
  assert.equal(shell.nodes['delete-dialog'].open, true);
  assert.equal(shell.nodes['delete-error'].textContent, 'Run is active');
  assert.deepEqual(deleted, ['A']);
  shell.nodes['cancel-delete'].onclick();
  const opening = shell.nodes['open-trash'].onclick();
  assert.equal(loads[0].url, '/api/trash');
  loads.shift().resolve({runs:[{id:'A',company:'First',product:'Alpha'}]}); await opening;
  const restoring = shell.nodes['trash-list'].children[0].children[1].onclick();
  assert.equal(sent[0].action, 'restore');
  assert.equal(sent[0].id, 'A');
  sent.shift().resolve(); await restoring;
  assert.deepEqual(selectedRuns, ['A']);
  assert.equal(shell.nodes['trash-dialog'].open, false);
  assert.equal(preferences.get('research-draft:A'), 'Keep this draft');
  console.log('Dashboard navigation regression passed: independent runs, selection, history, filtering, citations and stale-document rejection.');
})().catch(error => { console.error(error); process.exitCode = 1; });
