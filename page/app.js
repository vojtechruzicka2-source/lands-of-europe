/* The states are a layer on a live OpenStreetMap map (MapLibre drawing OpenFreeMap tiles).
   Everything about the states comes from map-data.json, which pipeline/build.py writes. No state is named here. */
'use strict';

const STYLES = { quiet: 'https://tiles.openfreemap.org/styles/positron', detailed: 'https://tiles.openfreemap.org/styles/liberty' };
const TINTS = ['#df3b28', '#dca400', '#74b832', '#009a8b', '#4c58dd', '#d75fb6'];   /* neighbours never share one */
const RAMP = ['#f2bfd6', '#e58fb8', '#cf5c96', '#aa2f72', '#7d1752', '#4d0a32'];     /* low to high */
const STEPS = Array.from({ length: 15 }, (_, i) => 1 + i / 2);   /* zooms at which more state names appear */
const INK = '#1c2d34', TODAY = '#c4161c';
const num = new Intl.NumberFormat('en-GB'), one = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 });
const MEASURES = {
  population: { label: 'Population', breaks: [5e5, 1e6, 2e6, 4e6, 8e6], tick: v => v < 1e6 ? '0.5m' : v / 1e6 + 'm', text: v => num.format(v) },
  area: { label: 'Area, km²', breaks: [1e4, 2e4, 3e4, 4e4, 6e4], tick: v => v / 1e3 + 'k', text: v => num.format(Math.round(v)) + ' km²' },
  density: { label: 'People per km²', breaks: [25, 50, 100, 200, 400], tick: String, text: v => (v < 10 ? one.format(v) : num.format(Math.round(v))) + ' per km²' }
};
const ui = { mode: 'states', sort: 'name', base: 'quiet', strength: 50, districts: false, capitals: false, today: false };
const $ = id => document.getElementById(id);
const el = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const panel = $('panel'), tip = $('tip');
const narrow = matchMedia('(max-width:759px)'), still = matchMedia('(prefers-reduced-motion:reduce)');
let map = null, meta = {}, states = [], byId = new Map(), districts = new Map(), sources = null, styled = false, ready = false;
let hover = null, chosen = null, mark = null;

/* ---------- data ---------- */

function unpack(data) {
  meta = data.meta;
  const size = data.transform.scale[0], round = v => Math.round(v * size * 1e5) / 1e5;
  const arcs = data.arcs.map(a => { let x = 0, y = 0; return a.map(([dx, dy]) => [round(x += dx), round(y += dy)]); });
  const line = refs => {
    const out = [];
    for (const i of refs) { const a = i < 0 ? arcs[~i].slice().reverse() : arcs[i]; for (let j = out.length ? 1 : 0; j < a.length; j++) out.push(a[j]); }
    return out;
  };
  const shape = g => {
    const coordinates = g.arcs.map(poly => poly.map(line)), box = [180, 90, -180, -90];
    for (const [ring] of coordinates) for (const [x, y] of ring) { box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y); }
    return { geometry: { type: 'MultiPolygon', coordinates }, box };
  };
  const of = k => data.objects[k].geometries;
  for (const g of of('districts')) districts.set(g.id, { id: g.id, ...g.properties, ...shape(g) });
  states = of('states').map(g => {
    const p = g.properties;
    return { id: g.id, ...p, ...shape(g), density: p.population / p.area, units: [], slug: plain(p.name).replace(/[^a-z0-9]+/g, '-') };
  }).sort((a, b) => a.name.localeCompare(b.name, 'en'));
  byId = new Map(states.map(s => [s.id, s]));
  for (const d of districts.values()) byId.get(d.state).units.push(d);
  for (const s of states) {
    s.units.sort((a, b) => b.population - a.population);
    s.find = [[s.name], [s.local || '', 'Local name: '], [s.capital, 'Capital: '], ...s.units.map(d => [d.name, 'District: '])].map(([t, why]) => ({ t, why, p: plain(t) }));
  }
  const all = features => ({ type: 'geojson', data: { type: 'FeatureCollection', features } });
  const item = (geometry, properties) => ({ type: 'Feature', geometry, properties });
  const point = (coordinates, properties) => item({ type: 'Point', coordinates }, properties);
  sources = {
    'lands-states': { ...all(states.map(s => item(s.geometry, { id: s.id, colour: s.colour, population: s.population, area: s.area, density: s.density }))), tolerance: .2 },
    'lands-districts': { ...all([...districts.values()].map(d => item(d.geometry, { id: d.id }))), tolerance: .2 },
    'lands-lines': { ...all(of('borders').map(g => item({ type: 'MultiLineString', coordinates: g.arcs.map(line) }, { kind: g.id }))), tolerance: .2 },
    'lands-names': all(states.map(s => point(s.label, { id: s.id, name: s.name, room: s.room, step: STEPS.findIndex((z, i) => z >= fitZoom(s) || i === STEPS.length - 1) }))),
    'lands-capitals': all(states.map(s => point(s.at, { id: s.id, capital: s.capital, population: s.population }))),
    'lands-mark': all([])
  };
}

/* The zoom from which a state's name fits inside it. Names of island states may spill over the sea. */
function fitZoom(s) {
  const words = s.name.split(' '), letters = s.name.length > 9 && words.length > 1 ? Math.max(...words.map(w => w.length)) : s.name.length;
  return Math.log2(letters * 7 * 360 / (512 * s.room)) - (s.island ? 2 : .8);
}

function plain(t) {
  return t.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[łıøđðþßæœ]/g, c => ({ 'ł': 'l', 'ı': 'i', 'ø': 'o', 'đ': 'd', 'ð': 'd', 'þ': 'th', 'ß': 'ss', 'æ': 'ae', 'œ': 'oe' })[c]);
}

/* ---------- the map underneath ---------- */

async function baseStyle(name) {
  const reply = await fetch(STYLES[name]);
  if (!reply.ok) throw new Error(`map style ${reply.status}`);
  const style = await reply.json();
  for (const l of style.layers) /* English names where OpenStreetMap has them */
    if (l.type === 'symbol' && ['place', 'water_name', 'waterway'].includes(l['source-layer']) && l.layout?.['text-field'])
      l.layout['text-field'] = ['coalesce', ['get', 'name_en'], ['get', 'name:latin'], ['get', 'name']];
  return style;
}

async function useBase(name) {
  if (!map) return;
  try {
    const style = await baseStyle(name);
    if (name !== ui.base) return; /* switched again meanwhile */
    ready = styled = false;
    map.setStyle(style, { diff: false });
    say('');
  } catch (e) { console.error(e); say('The map background did not load. Check your connection.'); }
}

/* ---------- the states layer ---------- */

const strong = () => ui.strength / 100;
const fillColour = () => ui.mode === 'states'
  ? ['match', ['get', 'colour'], ...TINTS.flatMap((c, i) => [i, c]), '#888']
  : ['step', ['get', ui.mode], RAMP[0], ...MEASURES[ui.mode].breaks.flatMap((b, i) => [b, RAMP[i + 1]])];
const fillStrength = () => Math.min(1, strong() * (ui.mode === 'states' ? .9 : 1.4));
const only = thing => ['==', ['get', 'id'], thing ? thing.id : ''];
const grow = (...stops) => ['interpolate', ['linear'], ['zoom'], ...stops];

function addStates() {
  if (!sources || !styled || map.getSource('lands-states')) return;
  for (const [id, s] of Object.entries(sources)) map.addSource(id, s);
  const layers = map.getStyle().layers;
  const under = layers.find(l => l.id === 'water')?.id ?? layers.find(l => l.type !== 'background')?.id; /* the sea, lakes, roads and names stay on top */
  const names = layers.find(l => l.type === 'symbol')?.id;
  const line = (id, source, more, before = names) => map.addLayer({ id, type: 'line', source, layout: { 'line-join': 'round', 'line-cap': 'round' }, ...more }, before);
  const kind = k => ['==', ['get', 'kind'], k];

  map.addLayer({ id: 'lands-fill', type: 'fill', source: 'lands-states', paint: { 'fill-color': fillColour(), 'fill-antialias': false } }, under);
  map.addLayer({ id: 'lands-district-fill', type: 'fill', source: 'lands-districts', paint: { 'fill-opacity': 0 } }, under);
  line('lands-edge', 'lands-lines', { filter: kind('edge'), paint: { 'line-color': INK, 'line-width': grow(3, .8, 8, 1.8) } }, under);
  line('lands-district', 'lands-lines', { filter: kind('district'), paint: { 'line-color': INK, 'line-width': grow(3, .25, 6, .7, 10, 1.4) } });
  line('lands-border-halo', 'lands-lines', { filter: kind('state'), paint: { 'line-color': '#fff', 'line-width': grow(3, 1.8, 8, 5) } });
  line('lands-border', 'lands-lines', { filter: kind('state'), paint: { 'line-color': INK, 'line-width': grow(3, .8, 8, 2.2) } });
  if (map.getSource('openmaptiles')) {
    const today = { 'source-layer': 'boundary', filter: ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1], ['!=', ['get', 'disputed'], 1]] };
    line('lands-today-halo', 'openmaptiles', { ...today, paint: { 'line-color': '#fff', 'line-width': grow(3, 2.6, 8, 5), 'line-opacity': .8 } });
    line('lands-today', 'openmaptiles', { ...today, layout: { 'line-join': 'round' }, paint: { 'line-color': TODAY, 'line-width': grow(3, 1.3, 8, 2.6), 'line-dasharray': [3, 1.6] } });
  }
  map.addLayer({ id: 'lands-mark', type: 'fill', source: 'lands-mark', paint: { 'fill-color': INK, 'fill-opacity': .32 } }, names);
  line('lands-hover', 'lands-states', { filter: only(null), paint: { 'line-color': INK, 'line-width': 2.4 } });
  line('lands-chosen-halo', 'lands-states', { filter: only(null), paint: { 'line-color': '#fff', 'line-width': 6 } });
  line('lands-chosen', 'lands-states', { filter: only(null), paint: { 'line-color': INK, 'line-width': 3 } });

  map.addLayer({ id: 'lands-capital', type: 'circle', source: 'lands-capitals', paint: { 'circle-radius': grow(3, 2.2, 7, 4.5), 'circle-color': '#fff', 'circle-stroke-color': INK, 'circle-stroke-width': grow(3, 1.3, 7, 2.4) } });
  map.addLayer({ id: 'lands-capital-name', type: 'symbol', source: 'lands-capitals', minzoom: 4.6,
    layout: { 'text-field': ['get', 'capital'], 'text-font': ['Noto Sans Regular'], 'text-size': 13, 'text-variable-anchor': ['left', 'right', 'top', 'bottom'], 'text-radial-offset': .6, 'text-justify': 'auto', 'symbol-sort-key': ['-', ['get', 'population']] },
    paint: { 'text-color': INK, 'text-halo-color': '#fff', 'text-halo-width': 1.6 } });
  const name = { type: 'symbol', source: 'lands-names', paint: { 'text-color': '#0d1b21', 'text-halo-color': 'rgba(255,255,255,.88)', 'text-halo-width': 1.7 } };
  const type = { 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Bold'], 'text-size': grow(3, 11.5, 5, 13, 8, 18), 'text-max-width': 6, 'text-line-height': 1.05, 'text-padding': 1 };
  for (let i = STEPS.length - 1; i >= 0; i--) /* widest states last, so their names win when space is short */
    map.addLayer({ id: 'lands-name-' + i, ...name, minzoom: STEPS[i], layout: { ...type, 'symbol-sort-key': ['-', ['get', 'room']] } });
  map.addLayer({ id: 'lands-name-chosen', ...name, filter: only(null), layout: { ...type, 'text-allow-overlap': true } });
  ready = true;
  paint(); outline();
}

/* Bring the layer in line with the controls. */
function paint() {
  if (!ready) return;
  const on = strong() > 0, show = (id, yes) => map.getLayer(id) && map.setLayoutProperty(id, 'visibility', yes ? 'visible' : 'none');
  const fade = Math.min(1, strong() * 2.2);
  map.setPaintProperty('lands-fill', 'fill-color', fillColour());
  map.setPaintProperty('lands-fill', 'fill-opacity', fillStrength());
  map.setPaintProperty('lands-edge', 'line-opacity', fade * .6);
  map.setPaintProperty('lands-border', 'line-opacity', fade);
  map.setPaintProperty('lands-border-halo', 'line-opacity', fade * .55);
  map.setPaintProperty('lands-district', 'line-opacity', fade * .55);
  STEPS.forEach((_, i) => { map.setPaintProperty('lands-name-' + i, 'text-opacity', fade); show('lands-name-' + i, on); });
  for (const id of ['lands-fill', 'lands-edge', 'lands-border', 'lands-border-halo']) show(id, on);
  for (const id of ['lands-district', 'lands-district-fill']) show(id, on && ui.districts);
  for (const id of ['lands-capital', 'lands-capital-name']) show(id, ui.capitals);
  for (const id of ['lands-today', 'lands-today-halo']) show(id, ui.today);
  /* names of the countries and provinces that the states replace; they come back with "Today's countries" or at zero strength */
  const plainMap = ui.today || !on;
  for (const l of map.getStyle().layers) {
    if (/^label_country/.test(l.id)) map.setPaintProperty(l.id, 'text-opacity', plainMap ? 1 : ['case', ['in', ['get', 'iso_a2'], ['literal', meta.countries]], 0, 1]);
    if (l.id === 'label_state') map.setLayoutProperty(l.id, 'visibility', plainMap ? 'visible' : 'none');
  }
}
function outline() {
  if (!ready) return;
  map.setFilter('lands-hover', only(hover && hover !== chosen ? hover : null));
  for (const id of ['lands-chosen', 'lands-chosen-halo', 'lands-name-chosen']) map.setFilter(id, only(chosen));
  STEPS.forEach((_, i) => map.setFilter('lands-name-' + i, ['all', ['==', ['get', 'step'], i], ['!=', ['get', 'id'], chosen ? chosen.id : '']]));
  map.getSource('lands-mark').setData({ type: 'FeatureCollection', features: mark ? [{ type: 'Feature', properties: {}, geometry: mark.geometry }] : [] });
}

/* ---------- moving around ---------- */

const sheetHeight = () => ({ half: .52, full: .84 })[panel.dataset.open] * innerHeight || (innerHeight <= 560 ? 118 : 148);
function clear() { /* space the controls take at each side */
  return narrow.matches ? { left: 12, right: 12, top: 62, bottom: sheetHeight() + 46 } : { left: 24, right: innerWidth > 1060 ? 24 : 20, top: 66, bottom: 40 };
}
const pace = () => ({ duration: still.matches ? 0 : 900 });
const corners = b => [[b[0], b[1]], [b[2], b[3]]];
function frame(box, most) {
  if (!map) return;
  const view = map.cameraForBounds(corners(box), { padding: clear(), maxZoom: most });
  if (view) map.easeTo({ ...view, ...pace() });
}
function home(now) {
  if (!map) return;
  const view = map.cameraForBounds(corners(meta.opening_view || [-10.5, 34.6, 44.9, 70.2]), { padding: clear() });
  if (!view) return;
  if (narrow.matches) view.zoom += .2;
  now ? map.jumpTo(view) : map.easeTo({ ...view, ...pace() });
}
function reveal(b) { /* slide the map only if the thing is behind a control or off the edge */
  if (!map) return;
  const c = clear(), W = map.getContainer().clientWidth, H = map.getContainer().clientHeight, p = map.project([b[0], b[3]]), q = map.project([b[2], b[1]]);
  const push = (lo, hi, a, z) => hi - lo > z - a ? (lo + hi - a - z) / 2 : lo < a ? lo - a : hi > z ? hi - z : 0;
  const dx = push(p.x, q.x, c.left, W - c.right), dy = push(p.y, q.y, c.top, H - c.bottom);
  if (Math.abs(dx) + Math.abs(dy) > 4) map.panBy([dx, dy], pace());
}
function at(layer, p, reach) {
  if (!ready || !strong()) return null;
  const hit = box => map.queryRenderedFeatures(box, { layers: [layer] })[0]?.properties.id;
  return hit(p) ?? (reach ? hit([[p.x - reach, p.y - reach], [p.x + reach, p.y + reach]]) : undefined);
}
function listen() {
  map.on('mousemove', e => {
    if (e.originalEvent.buttons) return;
    const s = byId.get(at('lands-fill', e.point, 4)) || null;
    map.getCanvas().style.cursor = s ? 'pointer' : '';
    if (s !== hover) { hover = s; outline(); }
    tip.hidden = !s;
    if (!s) return;
    const d = ui.districts && districts.get(at('lands-district-fill', e.point));
    tip.replaceChildren(el('b', { textContent: s.name }), ...[s.local, 'Capital: ' + s.capital, d && 'District: ' + (d.name === d.country ? d.name : `${d.name}, ${d.country}`)].filter(Boolean).map(t => el('div', { textContent: t })));
    const { x, y } = e.point, w = tip.offsetWidth, h = tip.offsetHeight, W = map.getContainer().clientWidth, H = map.getContainer().clientHeight;
    tip.style.transform = `translate(${Math.max(6, x + 16 + w > W ? x - w - 12 : x + 16)}px,${Math.max(6, y + 18 + h > H ? y - h - 10 : y + 18)}px)`;
  });
  const leave = () => { tip.hidden = true; if (hover) { hover = null; outline(); } };
  map.on('mouseout', leave); map.on('movestart', () => { tip.hidden = true; });
  map.on('click', e => {
    layersOpen(false);
    const s = byId.get(at('lands-fill', e.point, matchMedia('(pointer:coarse)').matches ? 12 : 4));
    s ? choose(s, 'map') : close();
  });
}

/* ---------- list, search and details ---------- */

function found() {
  const q = plain($('q').value.trim()), by = ui.sort;
  const rank = s => {
    let best = null;
    s.find.forEach((f, i) => {
      const at = f.p.indexOf(q);
      if (at < 0 || !f.p) return;
      const r = (i === 0 ? 0 : i < 3 ? 2 : 4) + (at === 0 || !/[a-z0-9]/.test(f.p[at - 1]) ? 0 : i > 2 ? 3 : 1);
      if (!best || r < best.r) best = { s, r, why: f.why && f.why + f.t };
    });
    return best;
  };
  const rows = q ? states.map(rank).filter(Boolean) : states.map(s => ({ s, r: 0 }));
  return rows.sort((a, b) => a.r - b.r || (by === 'name' ? 0 : b.s[by] - a.s[by]));
}
function renderList() {
  const rows = found(), q = $('q').value.trim(), key = ui.sort === 'name' ? 'population' : ui.sort, m = MEASURES[key];
  $('list').replaceChildren(...rows.map(({ s, why }) => el('li', {}, el('button', { onclick: () => choose(s, 'list') },
    el('b', { textContent: s.name }), el('span', { textContent: m.text(s[key]) }), ...(why ? [el('small', { textContent: why })] : [])))));
  $('count').textContent = (q ? `${rows.length} found · ` : '') + m.label;
  $('none').hidden = rows.length > 0; $('none').textContent = `Nothing matches “${q}”. Try another state, capital or district.`;
  $('clear').hidden = !q;
}
function sheet(open) { panel.dataset.open = open; $('grip').setAttribute('aria-expanded', open !== 'peek'); }
function choose(s, from) {
  if (s === chosen && from !== 'list') return;
  chosen = s; mark = null;
  const count = new Map(); for (const d of s.units) count.set(d.country, (count.get(d.country) || 0) + 1);
  const places = [...count].sort((a, b) => b[1] - a[1]), several = places.length > 1;
  const fig = (t, v) => el('div', {}, el('dt', { textContent: t }), el('dd', { textContent: v }));
  const head = el('h2', { textContent: s.name, tabIndex: -1 });
  const list = el('ul', { className: 'units' }, ...s.units.map(d => {
    const b = el('button', { onclick: () => { mark = mark === d ? null : d; press(); outline(); if (mark) reveal(d.box); } },
      el('div', { textContent: d.name + (several && d.name !== d.country ? `, ${d.country}` : '') }), el('span', { textContent: num.format(d.population) }));
    b.unit = d; b.setAttribute('aria-pressed', false); return el('li', {}, b);
  }));
  const press = () => list.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', b.unit === mark));
  $('card').replaceChildren(
    el('div', { className: 'top' }, el('button', { textContent: '‹ All states', onclick: close }), el('button', { textContent: 'Zoom to state', onclick: () => frame(s.box, 10) })),
    head, ...(s.local ? [el('p', { className: 'local', textContent: s.local })] : []),
    el('p', { className: 'seat' }, 'Capital: ', el('b', { textContent: s.capital })),
    el('dl', { className: 'figs' }, fig('Population', num.format(s.population)), fig('Area', MEASURES.area.text(s.area)), fig('Density', MEASURES.density.text(s.density))),
    ...(s.note ? [el('p', { className: 'note', textContent: s.note })] : []),
    el('h3', { textContent: s.units.length === 1 ? '1 district' : `${s.units.length} districts` }),
    el('p', { className: 'from', textContent: 'Today in ' + places.map(([c, n]) => several ? `${c} (${n})` : c).join(', ') + '. Population shown.' }), list);
  panel.dataset.view = 'card'; $('browse').hidden = true; $('card').hidden = false; $('card').scrollTop = 0;
  if (narrow.matches) sheet('half');
  from === 'map' ? reveal(s.box) : frame(s.box, 7.5);
  if (from === 'list') head.focus({ preventScroll: true });
  if (location.hash.slice(1) !== s.slug) history.replaceState(null, '', '#' + s.slug);
  outline();
}
function close() {
  if (!chosen) { if (narrow.matches) sheet('peek'); return; }
  chosen = mark = null;
  panel.dataset.view = 'browse'; $('card').hidden = true; $('browse').hidden = false;
  if (narrow.matches) sheet($('q').value ? 'half' : 'peek');
  history.replaceState(null, '', location.pathname + location.search);
  outline();
}

/* ---------- controls ---------- */

function say(text) { $('alert').textContent = text; $('alert').hidden = !text; }
function layersOpen(yes) { $('layers').toggleAttribute('data-open', yes); $('open').setAttribute('aria-expanded', yes); }
function apply() {
  for (const k of ['mode', 'base']) for (const r of document.getElementsByName(k)) r.checked = r.value === ui[k];
  for (const k of ['districts', 'capitals', 'today']) $('show-' + k).checked = ui[k];
  $('sort').value = ui.sort; $('strength').value = ui.strength; $('percent').textContent = ui.strength + '%';
  const m = MEASURES[ui.mode];
  $('key').hidden = !m;
  if (m) {
    $('key').firstElementChild.textContent = m.label;
    $('bars').replaceChildren(...RAMP.map(c => el('i', { style: `background:${c};opacity:${Math.max(.15, fillStrength())}` })));
    $('ticks').replaceChildren(...m.breaks.map((b, i) => el('span', { textContent: m.tick(b), style: `left:${(i + 1) * 100 / 6}%` })));
  }
  try { localStorage.setItem('lands-of-europe', JSON.stringify(ui)); } catch {}
  paint();
}
function controls() {
  $('mode').addEventListener('change', e => { ui.mode = e.target.value; apply(); });
  $('base').addEventListener('change', e => { ui.base = e.target.value; apply(); useBase(ui.base); });
  $('strength').addEventListener('input', e => { ui.strength = +e.target.value; apply(); });
  $('sort').addEventListener('change', e => { ui.sort = e.target.value; apply(); renderList(); });
  for (const k of ['districts', 'capitals', 'today']) $('show-' + k).addEventListener('change', e => { ui[k] = e.target.checked; apply(); });
  $('open').addEventListener('click', () => layersOpen(!$('layers').hasAttribute('data-open')));
  $('q').addEventListener('input', () => { renderList(); $('browse').scrollTop = 0; });
  $('q').addEventListener('focus', () => { layersOpen(false); if (narrow.matches) sheet('full'); });
  $('q').addEventListener('keydown', e => {
    if (e.key === 'Enter') { const r = found()[0]; if (r) { $('q').blur(); choose(r.s, 'list'); } }
    else if (e.key === 'Escape') { $('q').value = ''; renderList(); }
  });
  $('clear').addEventListener('click', () => { $('q').value = ''; renderList(); $('q').focus(); });
  $('grip').addEventListener('click', () => sheet(panel.dataset.open === 'half' || panel.dataset.open === 'full' ? 'peek' : 'half'));
  $('in').addEventListener('click', () => map?.zoomIn()); $('out').addEventListener('click', () => map?.zoomOut());
  $('home').addEventListener('click', () => home());
  addEventListener('keydown', e => { if (e.key === 'Escape') { layersOpen(false); if (chosen) close(); } });
  addEventListener('hashchange', fromHash);
}
function fromHash() { const s = states.find(s => s.slug === location.hash.slice(1)); if (s && s !== chosen) choose(s, 'link'); else if (!s && chosen) close(); }

/* ---------- start: the map first, then the states on top ---------- */

async function start() {
  try { Object.assign(ui, JSON.parse(localStorage.getItem('lands-of-europe')) || {}); } catch {}
  if (!MEASURES[ui.mode]) ui.mode = 'states';
  if (!STYLES[ui.base]) ui.base = 'quiet';
  controls(); apply();
  const data = fetch('map-data.json', { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(`map-data.json ${r.status}`); return r.json(); });
  data.catch(() => {});
  let style = { version: 8, sources: {}, layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#dfe6e8' } }], glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf' };
  try { style = await baseStyle(ui.base); } catch (e) { console.error(e); say('The map background did not load. Check your connection.'); }
  try {
    map = new maplibregl.Map({ container: 'map', style, center: [14, 52], zoom: 3, minZoom: 1.5, maxZoom: 16, dragRotate: false, pitchWithRotate: false, touchPitch: false, renderWorldCopies: false, attributionControl: false });
  } catch (e) { console.error(e); map = null; say('This browser could not draw the map. The list of states still works.'); }
  if (map) {
    map.touchZoomRotate.disableRotation(); map.keyboard.disableRotation();
    map.on('style.load', () => { styled = true; addStates(); });
    home(true); listen();
  }
  try {
    unpack(await data);
    $('sub').textContent = `${meta.states} states made from ${num.format(meta.districts)} districts`;
    $('built').textContent = `${meta.credit}. Built ${new Date(meta.built + 'T12:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })} from ${meta.workbook}.`;
    map?.addControl(new maplibregl.AttributionControl({ compact: false, customAttribution: meta.credit.split('. ')[0] }), 'bottom-right');
    renderList(); home(true);
    addStates(); fromHash();
  } catch (e) { console.error(e); $('sub').textContent = 'The states did not load. Reload the page to try again.'; }
}
start();
