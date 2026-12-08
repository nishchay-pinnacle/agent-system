import { createChat } from './chat.js';
import { createKnowledge } from './knowledge.js';
import { createNavigation, statusLabel } from './navigation.js';

// The controller alone selects runs/views and advances the polling cursor.
export function createDashboard({
  document = globalThis.document,
  storage = globalThis.localStorage,
  fetch = globalThis.fetch,
  schedule = globalThis.setTimeout,
} = {}) {
  const $ = id => document.getElementById(id);
  let run = '', view = 'chat', generation = 0, offset = 0;
  let snapshot = {}, signature = '', entries = [], started = false;

  function showError(error) {
    $('error').textContent = error.message;
  }

  async function fetchJSON(url) {
    const response = await fetch(url, { signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw Error('Run artifacts unavailable');
    return response.json();
  }

  async function post(action, body, selected) {
    const response = await fetch('/api/' + action + '?run=' + encodeURIComponent(selected), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      throw Error('Request rejected (' + response.status + '). Check run status and configuration.');
    }
    return response.status === 204 ? null : response.json();
  }

  const knowledge = createKnowledge({
    document, fetchJSON, showError, showKnowledge: () => selectView('knowledge'),
  });
  const chat = createChat({
    document, storage, post, showError,
    isVisible: () => view === 'chat',
    citations: knowledge.citations,
    openDocument: knowledge.openDocument,
  });
  const navigation = createNavigation({ document, post, showError, selectRun });

  function renderHeader() {
    $('chat').hidden = view !== 'chat';
    $('knowledge').hidden = view !== 'knowledge';
    document.querySelectorAll('[data-tab]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.tab === view));
    });
    const saved = snapshot.run;
    if (!saved) {
      $('title').textContent = run ? 'Loading research…' : 'Research workspace';
      $('scope').textContent = run ? 'Opening saved conversation' : 'Select a campaign or start new research';
      $('status').textContent = run ? 'Loading' : 'No run selected';
      $('metrics').textContent = '';
      return;
    }
    $('title').textContent = saved.inputs?.company || 'Saved research';
    $('scope').textContent = (saved.inputs?.product || 'Research run') + ' · ' + run;
    $('scope').title = run;
    $('status').textContent = snapshot.active
      ? (snapshot.stopping ? 'Stopping…' : 'Running')
      : statusLabel(saved.status) + (saved.version !== 4 || snapshot.execution_compatible === false ? ' · View-only' : '');
    const usage = (snapshot.calls || []).filter(Boolean);
    const pages = ['research', 'product_research'].includes(saved.stage)
      ? ` · Pages ${saved.research_page_attempts}/${saved.research_page_budget}` : '';
    const tokens = usage.reduce((total, call) => total + (call.input_tokens || 0) + (call.output_tokens || 0), 0);
    $('metrics').textContent = `${saved.stage === 'product_research' ? 'Product research' : saved.stage} · Calls ${saved.model_calls}/${saved.settings?.max_model_calls}${pages} · ${tokens.toLocaleString()} reported tokens`;
  }

  function selectView(selected) {
    view = selected;
    renderHeader();
    chat.render(snapshot);
    knowledge.update(snapshot);
  }

  function selectRun(id) {
    generation++;
    run = id;
    offset = 0;
    signature = '';
    snapshot = {};
    storage.setItem('research-selected', run);
    chat.selectRun(run);
    knowledge.selectRun(run);
    navigation.render(entries, run, snapshot.run?.inputs);
    renderHeader();
    chat.render(snapshot);
    knowledge.update(snapshot);
  }

  async function refreshRuns() {
    const result = await fetchJSON('/api/runs');
    entries = result.metadata || result.runs.map(id => ({
      id, company: 'Saved research', product: 'Research run',
    }));
    navigation.render(entries, run, snapshot.run?.inputs);
    if (!run && result.runs.length) {
      const remembered = storage.getItem('research-selected');
      selectRun(result.selected || (result.runs.includes(remembered) ? remembered : result.runs.at(-1)));
    } else if (!run) {
      selectView(view);
    }
  }

  async function poll() {
    if (!run) return;
    const current = generation, selected = run;
    // Serial requests cannot leave a sibling fetch pending after a failure.
    const state = await fetchJSON('/api/state?run=' + encodeURIComponent(selected));
    if (current !== generation) return;
    const events = await fetchJSON(`/api/events?run=${encodeURIComponent(selected)}&offset=${offset}`);
    // Compare generations, not just IDs: A → B → A invalidates the first A.
    if (current !== generation) return;
    const nextSignature = JSON.stringify(state);
    const changed = nextSignature !== signature;
    snapshot = state;
    if (changed) {
      signature = nextSignature;
      renderHeader();
      knowledge.update(snapshot);
      navigation.setInputs(snapshot.run?.inputs);
    }
    chat.update(snapshot, events.events, changed);
    offset = events.offset;
  }

  async function tick() {
    try {
      await refreshRuns();
      await poll();
      $('error').textContent = '';
    } catch (error) {
      showError(error);
    } finally {
      schedule(tick, 1000);
    }
  }

  document.querySelectorAll('[data-tab]').forEach(button => {
    button.onclick = () => selectView(button.dataset.tab);
  });

  return {
    selectRun,
    selectView,
    start() {
      if (started) return;
      started = true;
      return tick();
    },
  };
}

// This file is the browser entry point; importing it in Node does not start work.
if (typeof document !== 'undefined') createDashboard().start();
