function versionOriginal(name) {
  const original = decodeURIComponent(name.split('/')[1]);
  return original === 'research_completion.json' ? 'research/completion.json' : original;
}

function artifactTitle(name) {
  const titles = {
    'profile.md': 'Product profile', 'questions.json': 'Research questions',
    'research/interview.md': 'Interview questions', 'research/completion.json': 'Research completion',
  };
  if (name.startsWith('versions/')) return artifactTitle(versionOriginal(name)) + ' · earlier version';
  if (titles[name]) return titles[name];
  const base = name.split('/').at(-1).replace(/\.(md|json|txt)$/, '').replace(/[_-]/g, ' ');
  return base.charAt(0).toUpperCase() + base.slice(1);
}

function domain(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

export function createKnowledge({ document, fetchJSON, showError, showKnowledge }) {
  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  let run = '', snapshot = {}, generation = 0;
  let openedDocument = '', openedRevision = '', requestGeneration = 0;

  function selectRun(id) {
    run = id;
    snapshot = {};
    generation++;
    openedDocument = '';
    openedRevision = '';
    $('document').replaceChildren();
    const empty = el('div');
    empty.className = 'empty-document';
    empty.append(el('small', 'KNOWLEDGE'), el('h2', 'Open a document'), el('p', 'Choose an artifact or saved source. New research will appear here as it is saved.'));
    $('document').append(empty);
    $('documents').dataset.signature = '';
    $('document-filter').value = '';
  }

  function citations(node) {
    const walker = document.createTreeWalker(node, 4); // NodeFilter.SHOW_TEXT
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    for (const text of texts) {
      if (text.parentElement.closest('button,a,code,pre')) continue;
      const parts = text.textContent.split(/(\[S[1-9][0-9]*\])/g);
      if (parts.length < 2) continue;
      const fragment = document.createDocumentFragment();
      for (const part of parts) {
        if (/^\[S/.test(part)) {
          const button = el('button', part);
          button.className = 'citation';
          button.onclick = () => openSource(part.slice(1, -1));
          fragment.append(button);
        } else {
          fragment.append(document.createTextNode(part));
        }
      }
      text.replaceWith(fragment);
    }
  }

  function renderDocuments() {
    const filter = $('document-filter').value.trim().toLowerCase();
    const signature = JSON.stringify([snapshot.artifacts, snapshot.sources, openedDocument, filter]);
    if ($('documents').dataset.signature === signature) return;
    $('documents').dataset.signature = signature;
    $('documents').replaceChildren();
    let count = 0;
    function add(name, title, secondary) {
      if (!(title + ' ' + secondary + ' ' + name).toLowerCase().includes(filter)) return;
      const button = el('button');
      button.className = 'document-link';
      button.setAttribute('aria-current', String(openedDocument === name));
      button.title = title + ' · ' + name;
      button.append(el('strong', title), el('small', secondary));
      button.onclick = () => openDocument(name).catch(showError);
      $('documents').append(button);
      count++;
    }
    $('documents').append(el('h3', 'Artifacts'));
    for (const name of snapshot.artifacts || []) {
      if (name.startsWith('sources/')) continue;
      const version = name.startsWith('versions/');
      if (version && (snapshot.artifacts || []).includes(versionOriginal(name))) continue;
      add(name, artifactTitle(name), version ? 'Saved version · ' + name.split('/').at(-1).slice(0, 12) : 'Research artifact');
    }
    $('documents').append(el('h3', 'Sources'));
    for (const source of snapshot.sources || []) {
      add(source.reference, source.title || 'Untitled source', source.id + ' · ' + (source.kind === 'upload' ? source.file_type.toUpperCase() + ' · ' + source.original_filename : domain(source.url)));
    }
    if (!count) {
      const empty = el('p', filter ? 'No matching documents.' : 'No documents saved yet.');
      empty.className = 'empty';
      $('documents').append(empty);
    }
  }

  function update(data) {
    snapshot = data;
    renderDocuments();
    if (openedDocument && snapshot.revisions?.[openedDocument] !== openedRevision) {
      openedRevision = snapshot.revisions?.[openedDocument];
      openDocument(openedDocument, true).catch(showError);
    }
  }

  function openSource(id) {
    const source = (snapshot.sources || []).find(item => item.id === id);
    if (source?.reference) openDocument(source.reference).catch(showError);
  }

  async function openDocument(name, refresh = false) {
    const scroll = $('document').scrollTop;
    const current = generation, request = ++requestGeneration;
    if (!refresh) {
      openedDocument = name;
      openedRevision = snapshot.revisions?.[name];
      showKnowledge();
      renderDocuments();
      $('document').textContent = 'Loading document…';
    }
    let result;
    try {
      result = await fetchJSON('/api/document?run=' + encodeURIComponent(run) + '&name=' + encodeURIComponent(name));
    } catch (error) {
      if (current === generation && request === requestGeneration) {
        $('document').textContent = 'Could not open this document. Select it to try again.';
      }
      throw error;
    }
    // Run switches and newer document selections both invalidate this response.
    if (current !== generation || request !== requestGeneration) return;
    openedDocument = name;
    openedRevision = snapshot.revisions?.[name];
    const source = (snapshot.sources || []).find(item => item.reference === name);
    $('document').replaceChildren(el('h2', source?.title || artifactTitle(name)));
    const meta = el('p', source ? source.id + ' · ' + (source.kind === 'upload' ? source.file_type.toUpperCase() + ' · ' + source.original_filename : domain(source.url)) : name);
    meta.className = 'document-meta';
    if (source && /^https?:\/\//i.test(source.url)) {
      const link = el('a', source.url);
      link.href = source.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      meta.append(link);
    }
    $('document').append(meta);
    if (source?.limitations?.length) $('document').append(el('p', source.limitations.join('; ')));
    const original = name.startsWith('versions/') ? versionOriginal(name) : name;
    if (original !== name && (snapshot.artifacts || []).includes(original)) {
      const button = el('button', '← Current ' + artifactTitle(original).toLowerCase());
      button.onclick = () => openDocument(original).catch(showError);
      meta.append(button);
    }
    const versions = (snapshot.artifacts || []).filter(item => item.startsWith('versions/' + (name === 'research/completion.json' ? 'research_completion.json' : encodeURIComponent(name)) + '/'));
    if (versions.length) {
      const history = el('details');
      history.className = 'history-list';
      history.append(el('summary', versions.length + ' prior version' + (versions.length === 1 ? '' : 's')));
      for (const [index, version] of versions.entries()) {
        const button = el('button', 'Saved version ' + (index + 1) + ' · ' + version.split('/').at(-1).slice(0, 12));
        button.title = version;
        button.onclick = () => openDocument(version).catch(showError);
        history.append(button);
      }
      $('document').append(history);
    }
    if (result.html) {
      const body = el('div');
      body.className = 'markdown';
      body.innerHTML = result.html;
      const first = body.firstElementChild;
      if (first?.tagName === 'H1' && first.textContent.trim().toLowerCase() === artifactTitle(name).toLowerCase()) first.remove();
      citations(body);
      $('document').append(body);
    } else if (original === 'questions.json') {
      const index = JSON.parse(result.content);
      for (const question of index.questions || []) {
        const card = el('section');
        card.append(el('h3', question.id + ' · ' + question.question));
        card.append(el('small', question.status === 'needs_interview' ? 'Interview question' : question.status));
        card.append(el('p', question.answer || question.closure_reason || 'Unresolved'));
        citations(card);
        $('document').append(card);
      }
    } else {
      $('document').append(el('pre', result.content));
    }
    $('document').scrollTop = refresh ? scroll : 0;
    renderDocuments();
  }

  $('document-filter').oninput = renderDocuments;
  return { selectRun, update, citations, openDocument };
}
