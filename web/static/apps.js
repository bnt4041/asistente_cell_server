const STATUS = { pending: ['En revisión', ''], approved: ['Publicada', 'ok'], rejected: ['Rechazada', 'bad'] };
const glyph = (i) => (/^[a-z][a-z0-9-]*$/.test(i || '') ? i[0].toUpperCase() : (i || '▦'));
const text = (id, msg, cls) => { const e = $(id); e.textContent = msg || ''; e.classList.toggle('hidden', !msg); };
let me = null;

function card(a) {
  return el('article', { class: 'card app-card' },
    el('div', { class: 'row' }, el('span', { class: 'app-icon', 'aria-hidden': 'true' }, glyph(a.icon)),
      el('div', {}, el('h3', { style: 'margin:0' }, a.name), el('span', { class: 'muted small-t' }, `v${a.version} · ${a.publisher || a.author}`))),
    el('p', { class: 'muted' }, a.description || 'Sin descripción.'),
    el('div', { class: 'row spread' },
      el('span', { class: 'pill' + (a.level === 'safe' ? ' ok' : ' bad') }, a.level === 'safe' ? 'Solo usa el SDK' : 'Código avanzado'),
      el('button', { class: 'btn ghost small', type: 'button', onclick: () => openDetail(a.id) }, 'Ver detalles')));
}

async function loadList() {
  const q = $('#q').value.trim();
  const { apps } = await api('/api/store/apps' + (q ? '?q=' + encodeURIComponent(q) : ''));
  $('#amsg').textContent = apps.length ? '' : (q ? 'Ninguna APP coincide.' : 'Todavía no hay APPs publicadas: ¡sé la primera persona!');
  $('#list').replaceChildren(...apps.map(card));
}

async function loadBuiltin() {
  const { apps } = await api('/api/store/builtin');
  $('#builtin').replaceChildren(...apps.map((a) => el('article', { class: 'card app-card' },
    el('div', { class: 'row' }, el('span', { class: 'app-icon', 'aria-hidden': 'true' }, a.icon), el('h3', { style: 'margin:0' }, a.name)),
    el('p', { class: 'muted' }, a.description),
    el('p', { class: 'muted small-t' }, 'Pide: ' + a.permissions.join(' · ')))));
}

async function openDetail(id) {
  const d = await api('/api/store/apps/' + encodeURIComponent(id));
  const box = $('#detail'); box.classList.remove('hidden');
  const code = Object.entries(d.sources).map(([name, src]) =>
    el('details', {}, el('summary', {}, name), el('pre', { style: 'overflow:auto;max-height:380px;font-size:.82rem' }, src)));
  const reportBtn = el('button', { class: 'btn ghost small', type: 'button', onclick: async () => {
    const reason = prompt('¿Qué problema tiene esta APP? (malware, contenido engañoso, derechos de autor…)');
    if (!reason || reason.trim().length < 5) return;
    try { await api('/api/store/apps/' + encodeURIComponent(id) + '/report', 'POST', { reason }); alert('Gracias: lo revisaremos.'); }
    catch (e) { alert(e.status === 401 ? 'Accede con tu cuenta para avisar.' : e.message); }
  } }, 'Avisar de un problema');
  box.replaceChildren(
    el('div', { class: 'row spread' }, el('h2', { style: 'margin:0' }, `${glyph(d.icon)} ${d.name}`), el('button', { class: 'btn ghost small', type: 'button', onclick: () => box.classList.add('hidden') }, 'Cerrar')),
    el('p', { class: 'muted small-t' }, `v${d.version} · publicada por ${d.publisher}${d.author && d.author !== d.publisher ? ` (autoría: ${d.author})` : ''} · ${d.downloads} descargas · ${fmtBytes(d.size)}`),
    el('p', {}, d.description || ''),
    el('h3', {}, 'Permisos que pedirá'),
    d.permissions.length ? el('ul', {}, d.permissions.map((p) => el('li', {}, p.text))) : el('p', { class: 'muted' }, 'No pide ningún permiso.'),
    d.network.length ? el('p', { class: 'muted' }, 'Sitios web a los que podrá acceder: ' + d.network.join(', ')) : null,
    el('h3', {}, 'Instalar'),
    el('p', {}, 'En el panel del asistente: ', el('em', {}, 'APPs → Catálogo → Revisar e instalar'), '. Verás de nuevo permisos y código antes de confirmar.'),
    el('p', { class: 'muted small-t' }, 'SHA-256 del paquete: ', el('code', {}, d.sha256)),
    el('h3', {}, 'Código'), ...code, el('div', { style: 'margin-top:12px' }, reportBtn));
  box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  history.replaceState(null, '', '?id=' + encodeURIComponent(id));
}

async function loadMine() {
  const { apps } = await api('/api/me/apps');
  const tb = $('#mine'); tb.replaceChildren();
  if (!apps.length) tb.append(el('tr', {}, el('td', { colspan: 4, class: 'muted' }, 'Aún no has subido ninguna.')));
  for (const a of apps) a.versions.forEach((v, i) => {
    const [label, cls] = STATUS[v.status] || [v.status, ''];
    tb.append(el('tr', {},
      el('td', {}, i === 0 ? el('strong', {}, `${a.id}`) : ''), el('td', {}, v.version),
      el('td', {}, el('span', { class: 'pill ' + cls }, label), v.note ? el('div', { class: 'muted small-t' }, 'Nota: ' + v.note) : null,
        v.issues.length ? el('div', { class: 'muted small-t' }, `${v.issues.length} aviso(s) del análisis: la revisión será más detallada`) : null),
      el('td', {}, i === 0 ? el('button', { class: 'btn danger small', type: 'button', onclick: async () => {
        if (!confirm(`¿Eliminar «${a.id}» y todas sus versiones? Dejará de estar disponible.`)) return;
        try { await api('/api/me/apps/' + encodeURIComponent(a.id), 'DELETE'); loadMine(); loadList(); } catch (e) { text('#perr', e.message); }
      } }, 'Eliminar') : '')));
  });
}

$('#send').addEventListener('click', async () => {
  const f = $('#zip').files[0]; text('#perr', ''); text('#pok', '');
  if (!f) return text('#perr', 'Elige un fichero .zip');
  $('#send').disabled = true;
  try {
    const r = await fetch('/api/me/apps', { method: 'POST', credentials: 'same-origin',
      headers: { 'X-Requested-With': 'dash', 'Content-Type': 'application/zip' }, body: await f.arrayBuffer() });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || r.statusText);
    text('#pok', data.status === 'approved' ? `«${data.id}» ${data.version} publicada.` : `«${data.id}» ${data.version} recibida: una persona la revisará antes de publicarla.`);
    $('#zip').value = ''; loadMine(); loadList();
  } catch (e) { text('#perr', e.message); }
  $('#send').disabled = false;
});

let timer; $('#q').addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(loadList, 250); });
(async () => {
  try { me = await api('/api/me'); $('#pub-form').classList.remove('hidden'); loadMine(); } catch (_) { $('#pub-login').classList.remove('hidden'); }
  loadBuiltin().catch(() => {});
  await loadList();
  const id = new URLSearchParams(location.search).get('id'); if (id) openDetail(id).catch(() => {});
})();
