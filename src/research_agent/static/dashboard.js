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
  let run = '', view = 'chat', generation = 0, catalogGeneration = 0, offset = 0;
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
      if (action === 'delete' && response.status === 409) throw Error('This run is active or locked. Stop it and wait before deleting.');
      if (action === 'message') {
        const details = await response.json().catch(() => null);
        if (details?.error) throw Error(details.error);
      }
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
  const navigation = createNavigation({ document, storage, fetchJSON, post, showError, selectRun, onDeleted });

  function onDeleted(id) {
    catalogGeneration++;
    entries = entries.filter(entry => entry.id !== id);
    if (run === id) selectRun(entries.at(-1)?.id || '');
    else navigation.render(entries, run, snapshot.run?.inputs);
  }

  function renderHeader() {
    $('chat').hidden = view !== 'chat';
    $('knowledge').hidden = view !== 'knowledge';
    document.querySelectorAll('[data-tab]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.tab === view));
    });
    const saved = snapshot.run;
    $('delete-run').disabled = !saved || !!snapshot.active;
    $('delete-run').title = snapshot.active ? 'Stop the run and wait before deleting' : 'Move this run to recoverable Trash';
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
      ? (snapshot.stopping ? 'Working · Stopping…' : saved.status === 'awaiting_continuation' ? 'Waiting for your reply · Budget approval' : 'Working')
      : (saved.error ? 'Idle · Error' : snapshot.stopping ? 'Idle · Stopped' : statusLabel(saved.status)) + (saved.version !== 4 || snapshot.execution_compatible === false ? ' · View-only' : '');
    const usage = (snapshot.calls || []).filter(Boolean);
    const pages = ['research', 'product_research'].includes(saved.stage)
      ? ` · Pages ${saved.research_page_attempts}/${saved.research_page_budget}` : '';
    const completion = snapshot.research_complete ? ' · Profile completed' : ' · Research incomplete';
    const cost = snapshot.model_cost;
    const costLabel = cost ? ` · ${cost.missing.length && !cost.usd ? 'Est. model cost unavailable' : 'Est. model cost $' + cost.usd.toFixed(2)}` : '';
    const tokens = usage.reduce((total, call) => total + (call.input_tokens || 0) + (call.output_tokens || 0), 0);
    $('metrics').textContent = `${saved.stage === 'product_research' ? 'Product research' : saved.stage} · Calls ${saved.model_calls}/${saved.settings?.max_model_calls}${pages} · ${tokens.toLocaleString()} reported tokens${costLabel}${completion}`;
  }

  function selectView(selected) {
    view = selected;
    renderHeader();
    chat.render(snapshot);
    knowledge.update(snapshot);
  }

  function selectRun(id) {
    generation++;
    catalogGeneration++;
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
    const current = catalogGeneration;
    const result = await fetchJSON('/api/runs');
    if (current !== catalogGeneration) return;
    entries = result.metadata || result.runs.map(id => ({
      id, company: 'Saved research', product: 'Research run',
    }));
    navigation.render(entries, run, snapshot.run?.inputs);
    if (run && !result.runs.includes(run)) {
      selectRun(result.runs.at(-1) || '');
    } else if (!run && result.runs.length) {
      const remembered = storage.getItem('research-selected');
      selectRun(result.runs.includes(remembered) ? remembered : result.runs.includes(result.selected) ? result.selected : result.runs.at(-1));
    } else if (!run) {
      selectView(view);
    }
  }

  async function poll() {
    if (!run) return;
    const current = generation, selected = run;
    try {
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
    } catch (error) {
      if (current === generation) throw error;
    }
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
