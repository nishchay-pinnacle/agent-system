// Navigation is a view over independent runs; hidden history must stay reachable.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('src/research_agent/static/dashboard.js', 'utf8');
function node() {
  return {
    value: '', dataset: {}, children: [], attributes: {},
    append(...items) { this.children.push(...items); },
    replaceChildren(...items) { this.children = items; },
    setAttribute(key, value) { this.attributes[key] = value; },
  };
}
const nodes = {};
const context = vm.createContext({
  document: {createElement: node, getElementById: id => nodes[id] ||= node()},
});
vm.runInContext(source.slice(0, source.indexOf('async function fetchJSON')), context);
vm.runInContext(`
  run='second';
  navigation=[
    {id:'first',company:'Same company',product:'Product A',created:1000,status:'complete'},
    {id:'second',company:'Same company',product:'Product B',created:2000,status:'stopped'},
    {id:'legacy',company:'Older research',product:'Saved run',status:'unknown'}
  ];
  renderNavigation();
  data={artifacts:['profile.md','questions.json','versions/profile.md/hash1','versions/questions.json/hash2','versions/research_completion.json/hash3'],sources:[{id:'S1',title:'Long source title',url:'https://example.com/docs',reference:'sources/s_one.md'}]};
  renderDocuments();
`, context);
const campaign = nodes.campaigns.children[0];
const runs = campaign.children.filter(n => n.className === 'run-link');
assert.equal(nodes.campaigns.children.length, 2);
assert.equal(runs.length, 2, 'same-company runs remain independent');
assert.equal(runs[0].children[0].textContent, 'Product B');
assert.equal(runs[0].attributes['aria-current'], 'true');
assert.equal(runs[1].children[0].textContent, 'Product A');
assert.ok(runs[0].title.includes('second'), 'technical ID stays accessible');
let documents = nodes.documents.children.filter(n => n.className === 'document-link');
assert.equal(documents.length, 4);
assert.ok(documents.some(n => n.children[0].textContent === 'Research completion · earlier version'), 'history without a current readable artifact remains reachable');
assert.equal(documents.filter(n => n.children[0].textContent.includes('Product profile')).length, 1);
nodes['document-filter'].value = 'long source';
vm.runInContext('renderDocuments()', context);
documents = nodes.documents.children.filter(n => n.className === 'document-link');
assert.equal(documents.length, 1);
assert.equal(documents[0].children[0].textContent, 'Long source title');
console.log('Dashboard navigation regression passed: independent campaigns/runs, selection, history and local filtering.');
