export function statusLabel(status) {
  return ({
    complete: 'Idle', idle: 'Idle', waiting: 'Waiting for your reply', incomplete: 'Idle · Incomplete / interrupted',
    stopped: 'Idle · Stopped', failed: 'Idle · Error', awaiting_continuation: 'Waiting for your reply · Budget approval',
  })[status] || status || 'Saved';
}

export function createNavigation({
  document, storage, fetchJSON, post, showError, selectRun, onDeleted,
}) {
  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  let signature = '', selected = '', inputs;

  let deletion = null, deleting = false, trashGeneration = 0;
  let collapsed = storage.getItem('research-sidebar-collapsed') === 'true';

  function renderSidebar() {
    $('workspace').dataset.sidebarCollapsed = String(collapsed);
    $('sidebar').hidden = collapsed;
    $('toggle-sidebar').setAttribute('aria-expanded', String(!collapsed));
    $('toggle-sidebar').setAttribute('aria-label', collapsed ? 'Show sidebar' : 'Hide sidebar');
    $('toggle-sidebar').title = collapsed ? 'Show sidebar' : 'Hide sidebar';
  }
  $('toggle-sidebar').onclick = () => {
    collapsed = !collapsed;
    storage.setItem('research-sidebar-collapsed', String(collapsed));
    renderSidebar();
  };
  renderSidebar();

  $('delete-run').onclick = () => {
    if (!selected || $('delete-run').disabled) return;
    // Capture identity now: polling or selection changes cannot retarget confirmation.
    deletion = selected;
    $('delete-description').textContent = [inputs?.company, inputs?.product, deletion].filter(Boolean).join(' · ');
    $('delete-error').textContent = '';
    $('delete-dialog').showModal();
  };
  $('cancel-delete').onclick = () => $('delete-dialog').close();
  $('delete-dialog').onclose = () => { deletion = null; };
  $('confirm-delete').onclick = async () => {
    if (!deletion || deleting) return;
    const target = deletion;
    deleting = true;
    $('confirm-delete').disabled = true;
    try {
      await post('delete', { confirm: target }, target);
      onDeleted(target);
      $('delete-dialog').close();
    } catch (error) {
      $('delete-error').textContent = error.message;
    } finally {
      deleting = false;
      $('confirm-delete').disabled = false;
    }
  };

  $('open-trash').onclick = async () => {
    const current = ++trashGeneration;
    $('trash-error').textContent = '';
    $('trash-list').replaceChildren(el('p', 'Loading…'));
    $('trash-dialog').showModal();
    try {
      const result = await fetchJSON('/api/trash');
      if (current !== trashGeneration) return;
      $('trash-list').replaceChildren();
      if (!result.runs.length) $('trash-list').append(el('p', 'Trash is empty.'));
      for (const entry of result.runs) {
        const row = el('div'), label = el('p'), restore = el('button', 'Restore');
        row.className = 'trash-entry';
        label.append(el('strong', entry.company + ' · ' + entry.product), el('small', entry.id));
        restore.setAttribute('aria-label', 'Restore ' + entry.company + ' · ' + entry.product + ' · ' + entry.id);
        restore.onclick = async () => {
          restore.disabled = true;
          try {
            await post('restore', {}, entry.id);
            selectRun(entry.id);
            $('trash-dialog').close();
            trashGeneration++;
          } catch (error) {
            $('trash-error').textContent = error.message;
            restore.disabled = false;
          }
        };
        row.append(label, restore);
        $('trash-list').append(row);
      }
    } catch (error) {
      if (current === trashGeneration) $('trash-error').textContent = error.message;
    }
  };
  $('close-trash').onclick = () => { trashGeneration++; $('trash-dialog').close(); };

  function startResearch(company = '', url = '') {
    const form = $('start-form');
    form.elements.company.value = company;
    form.elements.company_url.value = url;
    $('start').showModal();
  }

  function render(entries, run, selectedInputs) {
    selected = run;
    inputs = selectedInputs;
    const nextSignature = JSON.stringify([entries, run]);
    if (nextSignature === signature) return;
    signature = nextSignature;
    $('campaigns').replaceChildren();
    const groups = new Map();
    for (const entry of entries) {
      const company = entry.company || 'Older research';
      if (!groups.has(company)) groups.set(company, []);
      groups.get(company).push(entry);
    }
    for (const [company, runs] of groups) {
      const group = el('section'), heading = el('div');
      group.className = 'campaign';
      heading.className = 'company-heading';
      heading.title = company;
      heading.append(el('span', company), el('small', String(runs.length)));
      group.append(heading);
      runs.sort((a, b) => (b.created || 0) - (a.created || 0));
      for (const entry of runs) {
        const button = el('button');
        button.className = 'run-link';
        button.setAttribute('aria-current', String(entry.id === run));
        button.title = company + ' · ' + (entry.product || 'Research') + ' · ' + entry.id;
        const date = entry.created
          ? new Date(entry.created * 1000).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' })
          : 'Saved run';
        const status = entry.active && entry.status !== 'awaiting_continuation' ? 'Working' : statusLabel(entry.status);
        button.append(el('strong', entry.product || 'Research run'), el('small', date + ' · ' + status));
        button.onclick = () => selectRun(entry.id);
        group.append(button);
      }
      const add = el('button', '＋ Research this company');
      add.className = 'campaign-new';
      add.onclick = () => startResearch(company, runs[0].company_url || '');
      group.append(add);
      $('campaigns').append(group);
    }
    if (!entries.length) $('campaigns').append(el('p', 'No campaigns yet. Start your first research run.'));
  }

  $('new').onclick = () => startResearch(inputs?.company || '', inputs?.company_url || '');
  $('cancel').onclick = () => $('start').close();
  $('start-form').onsubmit = async event => {
    event.preventDefault();
    const form = new FormData(event.target), number = key => Number(form.get(key));
    try {
      const result = await post('start', {
        inputs: Object.fromEntries(['company', 'product', 'company_url', 'product_url', 'instructions'].map(key => [key, form.get(key)])),
        settings: {
          model: form.get('model'), max_model_calls: number('model_calls'),
          max_input_bytes: number('max_input_bytes'), output_tokens: number('output_tokens'),
          timeout_seconds: number('timeout_seconds'), map_limit: number('map_limit'),
          index_result_limit: number('index_result_limit'),
        },
        page_budget: number('page_budget'),
      }, selected);
      selectRun(result.run_id);
      $('start').close();
    } catch (error) {
      showError(error);
    }
  };

  return { render, setInputs(value) { inputs = value; } };
}
