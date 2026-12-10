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
load();
