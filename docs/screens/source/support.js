// Renderizador mínimo do formato .dc.html, só para gerar os prints estáticos.
window.DCLogic = class { constructor(p){ this.props = p || {}; this.state = {}; } setState(s){ Object.assign(this.state, s); } forceUpdate(){} };
(function(){
  const get = (url) => { const x = new XMLHttpRequest(); x.open('GET', url, false); x.send(); return x.responseText; };
  const prep = (t) => t.replace(/<sc-(for|if)\b/g, '<template data-sc-$1').replace(/<\/sc-(for|if)>/g, '</template>');
  const lookup = (expr, scope) => {
    const e = expr.trim();
    if (e === 'true') return true; if (e === 'false') return false;
    if (/^-?\d+(\.\d+)?$/.test(e)) return Number(e);
    return e.split('.').reduce((o, k) => (o == null ? undefined : o[k]), scope);
  };
  const interp = (s, scope) => s.replace(/\{\{([^}]+)\}\}/g, (_, e) => { const v = lookup(e, scope); return v == null ? '' : String(v); });
  const whole = (s) => { const m = s.match(/^\s*\{\{([^}]+)\}\}\s*$/); return m ? m[1] : null; };
  const helmets = new Set();
  function renderDoc(url, props) {
    const doc = new DOMParser().parseFromString(prep(get(url)), 'text/html');
    const src = doc.querySelector('script[data-dc-script]').textContent;
    const Comp = new Function('DCLogic', src + '\nreturn Component;')(window.DCLogic);
    const scope = new Comp(props).renderVals() || {};
    const xdc = doc.querySelector('x-dc');
    const out = [];
    xdc.childNodes.forEach(n => out.push(...render(n, scope, url)));
    return out;
  }
  function render(node, scope, url) {
    if (node.nodeType === 3) return [document.createTextNode(interp(node.textContent, scope))];
    if (node.nodeType !== 1) return [];
    const tag = node.tagName.toLowerCase();
    if (tag === 'helmet') {
      if (!helmets.has(url)) { helmets.add(url); node.childNodes.forEach(c => { if (c.nodeType === 1) document.head.appendChild(document.importNode(c, true)); }); }
      return [];
    }
    if (tag === 'template' && node.hasAttribute('data-sc-for')) {
      const list = lookup(whole(node.getAttribute('list')), scope) || [];
      const as = node.getAttribute('as') || 'item';
      const res = [];
      list.forEach((it, i) => { const s2 = Object.assign({}, scope, { [as]: it, $index: i }); node.content.childNodes.forEach(c => res.push(...render(c, s2, url))); });
      return res;
    }
    if (tag === 'template' && node.hasAttribute('data-sc-if')) {
      if (!lookup(whole(node.getAttribute('value')), scope)) return [];
      const res = []; node.content.childNodes.forEach(c => res.push(...render(c, scope, url))); return res;
    }
    if (tag === 'dc-import') {
      const props = {};
      for (const a of node.attributes) {
        if (a.name === 'name' || a.name.startsWith('hint-')) continue;
        const key = a.name.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        const w = whole(a.value); props[key] = w ? lookup(w, scope) : interp(a.value, scope);
      }
      return renderDoc(node.getAttribute('name') + '.dc.html', props);
    }
    const el = node.namespaceURI && node.namespaceURI !== 'http://www.w3.org/1999/xhtml' ? document.createElementNS(node.namespaceURI, node.localName) : document.createElement(tag);
    for (const a of node.attributes) {
      const w = whole(a.value);
      if (w !== null) { const v = lookup(w, scope); if (v === false || v == null) continue; el.setAttribute(a.name, v === true ? '' : String(v)); }
      else el.setAttribute(a.name, interp(a.value, scope));
    }
    node.childNodes.forEach(c => render(c, scope, url).forEach(r => el.appendChild(r)));
    return [el];
  }
  document.addEventListener('DOMContentLoaded', () => {
    const file = location.pathname.split('/').pop();
    const nodes = renderDoc(file, {});
    document.body.innerHTML = '';
    nodes.forEach(n => document.body.appendChild(n));
    document.body.setAttribute('data-rendered', '1');
  });
})();
