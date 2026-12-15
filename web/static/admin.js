const showErr = (m) => { const e = $('#aerr'); e.textContent = m || ''; e.classList.toggle('hidden', !m); };
const stat = (label, value) => el('div', { class: 'card' }, el('div', { class: 'muted small-t' }, label), el('div', { style: 'font-size:1.6rem;font-weight:800' }, value));
async function load() {
  let s, u;
  try { [s, u] = await Promise.all([api('/api/admin/summary'), api('/api/admin/users')]); }
  catch (e) { if (e.status === 401) location.href = '/acceso'; else $('#loading').textContent = 'No tienes acceso a esta página.'; return; }
  $('#loading').classList.add('hidden'); $('#app').classList.remove('hidden');
  const dl = s.downloads_30d || {};
  $('#stats').replaceChildren(stat('Cuentas', s.users), stat('Claves activas', s.credentials), stat('PCs conectados', s.pcs_online),
    stat('Tráfico hoy', fmtBytes(s.bytes_today)), stat('Sesiones de móvil hoy', s.sessions_today),
    stat('Descargas 30 d', `PC ${dl.desktop || 0} · APK ${dl.apk || 0}`));
  const tb = $('#users'); tb.replaceChildren();
  for (const x of u.users) {
    const quota = el('input', { type: 'number', min: 0, step: 0.5, value: x.quota_bytes == null ? '' : x.quota_bytes / 1024 ** 3,
      placeholder: (s.default_quota / 1024 ** 3).toFixed(1) + ' (por defecto)', 'aria-label': 'Cuota diaria en GB', style: 'width:130px' });
    const save = async (body) => { try { showErr(); await api('/api/admin/users/' + x.id, 'PATCH', body); load(); } catch (e) { showErr(e.message); } };
    tb.append(el('tr', {},
      el('td', {}, x.display_name, ' ', el('span', { class: 'pill' }, (x.providers || '') + (x.role === 'admin' ? ' · admin' : '')), x.banned ? el('span', { class: 'pill bad' }, 'bloqueada') : null),
      el('td', {}, x.creds), el('td', {}, fmtBytes(x.b_today)), el('td', {}, fmtBytes(x.b_30)),
      el('td', {}, el('div', { class: 'row' }, quota,
        el('button', { class: 'btn ghost small', type: 'button', onclick: () => quota.value === '' ? save({ reset_quota: true }) : save({ quota_bytes: Math.round(parseFloat(quota.value) * 1024 ** 3) }) }, 'Guardar'))),
      el('td', {}, el('button', { class: 'btn ' + (x.banned ? 'ghost' : 'danger') + ' small', type: 'button',
        onclick: () => confirm(x.banned ? '¿Desbloquear?' : '¿Bloquear esta cuenta y cortar sus conexiones?') && save({ banned: !x.banned }) }, x.banned ? 'Desbloquear' : 'Bloquear'))));
  }
}

const sErr = (m) => { const e = $('#serr'); e.textContent = m || ''; e.classList.toggle('hidden', !m); };
async function loadStore() {
  let d;
  try { d = await api('/api/admin/store'); } catch (e) { return; }
  const pend = $('#pending'); pend.replaceChildren();
  if (!d.pending.length) pend.append(el('p', { class: 'muted' }, 'No hay nada pendiente.'));
  for (const v of d.pending) {
    const note = el('input', { type: 'text', maxlength: 300, placeholder: 'Nota para quien la publicó (opcional)', 'aria-label': 'Nota', style: 'min-width:240px' });
    const code = el('div', {});
    const act = async (approve) => { try { sErr(); await api(`/api/admin/store/${v.id}/${v.version}/review`, 'POST', { approve, note: note.value }); loadStore(); } catch (e) { sErr(e.message); } };
    pend.append(el('article', { class: 'card', style: 'margin-bottom:12px' },
      el('strong', {}, `${v.name} (${v.id}) ${v.version}`), ' ', el('span', { class: 'pill ' + (v.level === 'safe' ? 'ok' : 'bad') }, v.level === 'safe' ? 'solo SDK' : 'avanzado'),
      el('p', { class: 'muted small-t' }, `Editor: ${v.publisher} · ${fmtDate(v.created_at)} · ${fmtBytes(v.size)}`),
      el('p', {}, v.description),
      el('p', { class: 'small-t' }, 'Permisos: ' + (v.permissions.map((p) => p.id).join(', ') || 'ninguno') + (v.network.length ? ' · red: ' + v.network.join(', ') : '')),
      v.issues.length ? el('ul', { class: 'small-t' }, v.issues.map((i) => el('li', {}, i))) : null,
      el('div', { class: 'row' }, el('button', { class: 'btn ghost small', type: 'button', onclick: async () => {
        if (code.childNodes.length) return code.replaceChildren();
        const { sources } = await api(`/api/admin/store/${v.id}/${v.version}/source`);
        code.replaceChildren(...Object.entries(sources).map(([n, s]) => el('details', { open: n.endsWith('.py') ? '' : false }, el('summary', {}, n), el('pre', { style: 'overflow:auto;max-height:420px;font-size:.8rem' }, s))));
      } }, 'Ver código'), note,
        el('button', { class: 'btn small', type: 'button', onclick: () => act(true) }, 'Aprobar'),
        el('button', { class: 'btn danger small', type: 'button', onclick: () => act(false) }, 'Rechazar')),
      code));
  }
  const pub = $('#published'); pub.replaceChildren();
  for (const a of d.published) pub.append(el('tr', {}, el('td', {}, a.name, ' ', el('code', {}, a.id)), el('td', {}, a.version), el('td', {}, a.publisher), el('td', {}, a.downloads),
    el('td', {}, el('button', { class: 'btn danger small', type: 'button', onclick: async () => {
      if (!confirm(`¿Retirar «${a.id}» de la tienda? Se borran todas sus versiones.`)) return;
      try { await api('/api/admin/store/' + a.id, 'DELETE'); loadStore(); } catch (e) { sErr(e.message); } } }, 'Retirar'))));
  const rep = $('#reports'); rep.replaceChildren();
  if (!d.reports.length) rep.append(el('tr', {}, el('td', { colspan: 3, class: 'muted' }, 'Sin avisos.')));
  for (const r of d.reports) rep.append(el('tr', {}, el('td', {}, r.app_id), el('td', {}, r.reason), el('td', {}, r.who + ' · ' + fmtDate(r.created_at))));
}
loadStore();
load();
