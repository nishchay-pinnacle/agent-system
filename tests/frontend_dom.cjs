// Minimal DOM for the frontend regressions; real layout/CSS is checked in Chrome.
const fs = require('node:fs');
class Node {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.dataset = {};
    this.attributes = {};
    this.value = '';
    this.scrollTop = 0;
    this.scrollHeight = 100;
    this.clientHeight = 100;
  }
  set textContent(text) {
    this.children = [];
    this.text = String(text);
  }
  get textContent() { return (this.text || '') + this.children.map(n => n.textContent).join(''); }
  get firstChild() { return this.children[0]; }
  get firstElementChild() { return this.children.find(n => n.tagName !== '#TEXT'); }
  append(...nodes) {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) { this.text = ''; this.children = []; this.append(...nodes); }
  insertBefore(node, next) {
    node.parentElement = this;
    this.children.splice(next ? this.children.indexOf(next) : this.children.length, 0, node);
  }
  showModal() { this.open = true; }
  close() { this.open = false; if (this.onclose) this.onclose(); }
  setAttribute(key, value) { this.attributes[key] = value; }
  closest(tags) {
    return tags.split(',').includes(this.tagName.toLowerCase()) ? this : this.parentElement?.closest(tags);
  }
  replaceWith(fragment) {
    const parent = this.parentElement;
    const index = parent.children.indexOf(this);
    parent.children.splice(index, 1, ...fragment.children);
    fragment.children.forEach(node => { node.parentElement = parent; });
  }
}
function descendants(node) { return [node, ...node.children.flatMap(descendants)]; }
function createDOM() {
  const html = fs.readFileSync('src/research_agent/static/dashboard.html', 'utf8');
  const nodes = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(match => [match[1], new Node()]));
  const tabs = ['chat', 'knowledge'].map(view => {
    const node = new Node('button'); node.dataset.tab = view; return node;
  });
  const document = {
    getElementById: id => nodes[id] || Object.values(nodes).flatMap(descendants).find(node => node.id === id) || null,
    createElement: tag => new Node(tag),
    createTextNode(text) { const node = new Node('#text'); node.textContent = text; return node; },
    createDocumentFragment: () => new Node('fragment'),
    querySelectorAll: selector => selector === '[data-tab]' ? tabs : [],
    createTreeWalker(root) {
      const texts = descendants(root).filter(node => node.tagName === '#TEXT');
      return { nextNode() { this.currentNode = texts.shift(); return !!this.currentNode; } };
    },
  };
  return { document, nodes, tabs };
}
function createStorage(values = new Map()) {
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
  };
}
module.exports = { createDOM, createStorage };
