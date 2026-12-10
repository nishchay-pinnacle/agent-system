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

  const fileDrafts = new Map();
  let fileGeneration = 0, filesLoading = false;
  const fileDB = typeof indexedDB === 'undefined' ? Promise.resolve(null) : new Promise((resolve, reject) => {
    const request = indexedDB.open('research-attachments', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('drafts');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(Error('Could not open attachment draft storage'));
  });
  async function storedFiles(id, value) {
    const db = await fileDB;
    if (!db) return value === undefined ? (fileDrafts.get(id) || []) : undefined;
    return new Promise((resolve, reject) => {
      const transaction = db.transaction('drafts', value === undefined ? 'readonly' : 'readwrite');
      const store = transaction.objectStore('drafts');
      const request = value === undefined ? store.get(id) : store.put(value, id);
      transaction.oncomplete = () => resolve(request.result || []);
      transaction.onerror = () => reject(Error('Could not save attachment drafts; free browser storage and retry'));
    });
  }
  function renderFiles() {
    $('attachments').replaceChildren();
    for (const item of fileDrafts.get(run) || []) {
      const row = el('div'), remove = el('button', 'Remove');
      remove.type = 'button';
      remove.setAttribute('aria-label', 'Remove ' + item.filename);
      remove.onclick = async () => {
        const selected = run, next = (fileDrafts.get(selected) || []).filter(file => file !== item);
        try {
          await storedFiles(selected, next);
          fileDrafts.set(selected, next);
          if (run === selected) renderFiles();
        } catch (error) { showError(error); }
      };
      row.append(el('span', item.filename + ' '), remove);
      $('attachments').append(row);
    }
  }
  $('attach').onclick = () => { if (run && !viewOnly) $('attachment-files').click(); };
  $('attachment-files').onchange = async () => {
    if (filesLoading) { showError(Error('Attachment drafts are still loading; try again shortly')); return; }
    const selected = run;
    filesLoading = true;
    const chosen = [...$('attachment-files').files];
    $('attachment-files').value = '';
    try {
      const next = [...(fileDrafts.get(selected) || [])];
      if (next.length + chosen.length > 5) throw Error('Attach at most 5 files per message');
      for (const file of chosen) {
        if (!/\.(txt|md|pdf|docx)$/i.test(file.name) || !file.size || file.size > 5 * 1024 * 1024) throw Error('Use .txt, .md, .pdf or .docx files, each nonempty and at most 5 MiB');
        const bytes = new Uint8Array(await file.arrayBuffer());
        let binary = '';
        for (let offset = 0; offset < bytes.length; offset += 8192) binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
        next.push({ filename: file.name, data: btoa(binary), id: uuid() });
      }
      await storedFiles(selected, next);
      fileDrafts.set(selected, next);
      if (run === selected) renderFiles();
    } catch (error) { showError(error); }
    finally { if (run === selected) filesLoading = false; }
  };

  function position() {
    const pane = $('activity');
    return { top: pane.scrollTop, follow: pane.scrollHeight - pane.scrollTop - pane.clientHeight < 45 };
  }

  function selectRun(id) {
    if (run && isVisible()) storage.setItem('research-position:' + run, JSON.stringify(position()));
    run = id;
    const generation = ++fileGeneration;
    filesLoading = typeof indexedDB !== 'undefined';
    renderFiles();
    storedFiles(id).then(files => {
      if (generation !== fileGeneration) return;
      filesLoading = false;
      fileDrafts.set(id, files);
      renderFiles();
    }).catch(showError);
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
    $('attach').disabled = !run || viewOnly;
    $('send').disabled = !run || viewOnly || submitting;
    $('chat-empty').hidden = !!$('events').children.length;
    const saved = snapshot.run;
    if (!saved) {
      $('stop').hidden = true;
      $('continuation').replaceChildren();
      return;
    }
    $('stop').hidden = !snapshot.active || viewOnly;
    $('stop').disabled = !!snapshot.stopping;
    $('delivery').textContent = viewOnly
      ? (snapshot.compatibility_message || 'Historical run is view-only. Start a new product-research run.')
      : snapshot.active
      ? (snapshot.stopping ? 'Stopping after the current call. Progress is saved.' : 'Queued messages reach the next model request, not the call in progress.')
      : saved.error ? saved.error + ' Your next message can retry; budgets still apply.'
      : saved.continuation?.status === 'pending' ? 'Allowance approval is required. Sending a message does not approve more budget.'
      : snapshot.stopping || saved.status === 'stopped' ? 'Stopped. Send a message to continue or ask about saved work.'
      : saved.status === 'waiting' ? 'Reply to continue. Your answer is saved before execution starts.'
      : 'Send a message to ask a question or continue research.';
    for (const message of snapshot.messages || []) {
      let node = $('message-' + message.id);
      if (!node) {
        node = el('div');
        node.id = 'message-' + message.id;
        node.className = 'message operator';
        node.append(el('small'), el('p', message.text), el('time', displayTime(message.time)));
        for (const attachment of message.attachments || []) {
          const link = el('button', '[' + attachment.source_id + '] ' + attachment.filename);
          link.onclick = () => openDocument(attachment.reference).catch(showError);
          node.append(link);
        }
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
    if (filesLoading) { showError(Error('Attachment drafts are still loading; try again shortly')); return; }
    submitting = true;
    $('send').disabled = true;
    $('send').textContent = 'Sending…';
    const selected = run, text = $('message').value, key = 'research-submit:' + selected;
    const attachments = fileDrafts.get(selected) || [];
    const attachmentKey = JSON.stringify(attachments);
    if (!text.trim() && !attachments.length) { submitting = false; $('send').disabled = false; $('send').textContent = 'Send ↑'; return; }
    let message = JSON.parse(storage.getItem(key) || 'null');
    // An uncertain receipt retries the same ID, even after switching or reload.
    if (!message || message.text !== text || message.files !== attachments.map(item => item.id).join('|')) message = { id: uuid(), text, files: attachments.map(item => item.id).join('|') };
    storage.setItem(key, JSON.stringify(message));
    try {
      await post('message', { id: message.id, text: message.text, ...(attachments.length ? { attachments: attachments.map(({ filename, data }) => ({ filename, data })) } : {}) }, selected);
      if (JSON.stringify(fileDrafts.get(selected) || []) === attachmentKey) {
        await storedFiles(selected, []);
        fileDrafts.set(selected, []);
        if (run === selected) renderFiles();
      }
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
  $('stop').onclick = () => post('stop', {}, run).catch(showError);

  return { selectRun, render, update };
}
