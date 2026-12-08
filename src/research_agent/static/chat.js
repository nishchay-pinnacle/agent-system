export function createChat({
  document, storage, post, showError, isVisible, citations, openDocument,
  uuid = () => crypto.randomUUID(),
}) {
  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  let run = '', submitting = false, viewOnly = false, restorePosition = null;
  const expanded = new Set();

  function position() {
    const pane = $('activity');
    return { top: pane.scrollTop, follow: pane.scrollHeight - pane.scrollTop - pane.clientHeight < 45 };
  }

  function selectRun(id) {
    if (run && isVisible()) storage.setItem('research-position:' + run, JSON.stringify(position()));
    run = id;
    restorePosition = JSON.parse(storage.getItem('research-position:' + run) || 'null');
    expanded.clear();
    for (const key of JSON.parse(storage.getItem('research-expanded:' + run) || '[]')) expanded.add(key);
    $('events').replaceChildren();
    $('message').value = storage.getItem('research-draft:' + run) || '';
    $('continuation').dataset.signature = '';
  }

  function place(node, time) {
    node.dataset.time = time || '';
    const next = [...$('events').children].find(item => item.dataset.time > node.dataset.time);
    $('events').insertBefore(node, next || null);
  }

  function displayTime(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  }

  function activityEntry(event) {
    $('chat-empty').hidden = true;
    if (event.kind === 'Assistant') {
      const message = el('div'), body = el('div');
      message.className = 'message assistant';
      body.className = 'markdown';
      // Only HTML produced by the server's safe Markdown renderer is inserted.
      if (event.html) body.innerHTML = event.html;
      else body.textContent = event.name;
      message.append(el('small', 'RESEARCH AGENT'), body, el('time', displayTime(event.time)));
      citations(message);
      place(message, event.time);
      return;
    }
    const details = el('details'), summary = el('summary');
    details.className = 'activity-entry';
    summary.append(el('strong', event.kind), document.createTextNode(' · ' + event.name));
    details.append(summary, el('time', event.time), el('pre', JSON.stringify(event.details || {}, null, 2)));
    const key = JSON.stringify([event.time, event.kind, event.name]);
    details.open = expanded.has(key);
    const selected = run;
    details.ontoggle = () => {
      if (run !== selected) return;
      if (details.open) expanded.add(key);
      else expanded.delete(key);
      storage.setItem('research-expanded:' + selected, JSON.stringify([...expanded]));
    };
    const artifact = event.name === 'write_document'
      ? (event.kind === 'Tool result' ? event.details?.artifact : null)
      : event.name === 'finish_research' ? (event.details?.profile || event.details?.artifact || 'profile.md')
      : event.name === 'update_profile' ? 'profile.md'
      : event.name === 'update_questions' ? 'questions.json' : null;
    if (artifact) {
      const button = el('button', 'Open updated artifact ↗');
      button.onclick = () => openDocument(artifact).catch(showError);
      details.append(button);
    }
    place(details, event.time);
  }

  function renderContinuation(continuation) {
    const signature = JSON.stringify(continuation);
    if ($('continuation').dataset.signature === signature) return;
    $('continuation').dataset.signature = signature;
    $('continuation').replaceChildren();
    if (continuation?.status !== 'pending') return;
    const calls = el('input'), pages = el('input');
    calls.type = pages.type = 'number';
    calls.setAttribute('aria-label', 'Additional model calls');
    pages.setAttribute('aria-label', 'Additional page attempts');
    calls.value = continuation.additional_calls;
    pages.value = continuation.additional_pages;
    $('continuation').append(
      el('p', continuation.reason), el('p', continuation.next_steps),
      el('span', 'Calls '), calls, el('span', ' Pages '), pages,
    );
    for (const approve of [true, false]) {
      const button = el('button', approve ? 'Approve allowance' : 'Keep paused');
      button.onclick = () => post('continuation', {
        request_id: continuation.request_id, approve,
        additional_calls: Number(calls.value), additional_pages: Number(pages.value),
      }, run).catch(showError);
      $('continuation').append(button);
    }
  }

  function render(snapshot) {
    viewOnly = snapshot.execution_compatible === false || (!!snapshot.run && snapshot.run.version !== 4);
    $('message').disabled = !run || viewOnly;
    $('send').disabled = !run || viewOnly || submitting;
    $('chat-empty').hidden = !!$('events').children.length;
    const saved = snapshot.run;
    if (!saved) {
      $('resume').hidden = $('stop').hidden = true;
      $('continuation').replaceChildren();
      return;
    }
    $('resume').hidden = !!snapshot.active;
    $('stop').hidden = !snapshot.active;
    $('stop').disabled = !!snapshot.stopping;
    $('resume').disabled = viewOnly || saved.continuation?.status === 'pending';
    $('resume').textContent = saved.status === 'complete' ? 'Follow up' : 'Resume';
    $('delivery').textContent = viewOnly
      ? (snapshot.compatibility_message || 'Historical run is view-only. Start a new product-research run.')
      : snapshot.active
      ? (snapshot.stopping ? 'Stopping after the current call. Progress is saved.' : 'Queued messages reach the next model request, not the call in progress.')
      : saved.status === 'waiting' ? 'Reply to continue. Your answer is saved before execution resumes.'
      : saved.status === 'complete' ? 'Send your message, then choose Follow up to continue.'
      : 'Messages are saved. Choose Resume when you are ready to continue.';
    for (const message of snapshot.messages || []) {
      let node = $('message-' + message.id);
      if (!node) {
        node = el('div');
        node.id = 'message-' + message.id;
        node.className = 'message operator';
        node.append(el('small'), el('p', message.text), el('time', displayTime(message.time)));
        place(node, message.time);
      }
      node.firstChild.textContent = message.request === null ? 'You · queued' : 'You · included in request ' + message.request;
      $('chat-empty').hidden = true;
    }
    renderContinuation(viewOnly ? null : saved.continuation);
  }

  function update(snapshot, events, changed) {
    // Decide whether to follow before inserting anything. Hidden Chat must not
    // lose its reading position while the operator is in Knowledge.
    const follow = isVisible() && position().follow;
    if (changed) render(snapshot);
    for (const event of events) activityEntry(event);
    if (restorePosition && isVisible()) {
      $('activity').scrollTop = restorePosition.follow ? $('activity').scrollHeight : restorePosition.top;
      restorePosition = null;
    } else if (follow) {
      $('activity').scrollTop = $('activity').scrollHeight;
    }
  }

  $('activity').onscroll = () => {
    if (!run || restorePosition || !isVisible()) return;
    storage.setItem('research-position:' + run, JSON.stringify(position()));
  };
  $('message').oninput = () => storage.setItem('research-draft:' + run, $('message').value);
  $('composer').onsubmit = async event => {
    event.preventDefault();
    if (!run || viewOnly || submitting) return;
    submitting = true;
    $('send').disabled = true;
    $('send').textContent = 'Sending…';
    const selected = run, text = $('message').value, key = 'research-submit:' + selected;
    let message = JSON.parse(storage.getItem(key) || 'null');
    // An uncertain receipt retries the same ID, even after switching or reload.
    if (!message || message.text !== text) message = { id: uuid(), text };
    storage.setItem(key, JSON.stringify(message));
    try {
      await post('message', message, selected);
      storage.removeItem(key);
      // The operator may have typed a newer draft while this send was pending.
      if (storage.getItem('research-draft:' + selected) === text) storage.removeItem('research-draft:' + selected);
      if (run === selected && $('message').value === text) $('message').value = '';
    } catch (error) {
      showError(error);
    } finally {
      submitting = false;
      $('send').disabled = !run || viewOnly;
      $('send').textContent = 'Send ↑';
    }
  };
  $('resume').onclick = () => post('resume', {}, run).catch(showError);
  $('stop').onclick = () => post('stop', {}, run).catch(showError);

  return { selectRun, render, update };
}
