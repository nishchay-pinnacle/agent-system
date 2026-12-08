export function statusLabel(status) {
  return ({
    complete: 'Completed', waiting: 'Waiting for you', incomplete: 'Paused / interrupted',
    stopped: 'Stopped', failed: 'Failed',
  })[status] || status || 'Saved';
}

export function createNavigation({ document, post, showError, selectRun }) {
  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  let signature = '', selected = '', inputs;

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
        button.append(el('strong', entry.product || 'Research run'), el('small', date + ' · ' + statusLabel(entry.status)));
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
          model: form.get('model'), max_model_calls: number('orientation_calls'),
          max_input_bytes: number('max_input_bytes'), output_tokens: number('output_tokens'),
          timeout_seconds: number('timeout_seconds'), map_limit: number('map_limit'),
          index_result_limit: number('index_result_limit'),
        },
        workflow: {
          full_workflow: !form.has('orientation_only'), model_calls: number('model_calls'),
          page_budget: number('page_budget'), max_input_bytes: number('max_input_bytes'),
          index_result_limit: number('index_result_limit'),
        },
      }, selected);
      selectRun(result.run_id);
      $('start').close();
    } catch (error) {
      showError(error);
    }
  };

  return { render, setInputs(value) { inputs = value; } };
}
