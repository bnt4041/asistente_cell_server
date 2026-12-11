const show = (id, msg) => { const e = $(id); e.textContent = msg || ''; e.classList.toggle('hidden', !msg); };
async function load() {
  let me;
  try { me = await api('/api/me'); } catch (e) { if (e.status === 401) { location.href = '/acceso'; return; } throw e; }
  $('#loading').classList.add('hidden'); $('#app').classList.remove('hidden');
  $('#uname').textContent = me.user.name;
  $('#provs').textContent = 'Acceso con ' + me.providers.map((p) => (p === 'github' ? 'GitHub' : 'Google')).join(' y ');
  const av = $('#avatar'); if (me.user.avatar) av.src = me.user.avatar; else av.classList.add('hidden');
  $('#admin-link').classList.toggle('hidden', me.user.role !== 'admin');

  const { bytes_today: b, quota: q } = me.usage;
  const pct = q > 0 ? Math.min(100, (b / q) * 100) : 0;
  const f = $('#qfill'); f.style.width = pct + '%'; f.className = 'bar-fill' + (pct >= 100 ? ' b' : pct >= 80 ? ' w' : '');
  $('#qbar').setAttribute('aria-valuenow', Math.round(pct));
  $('#qtext').textContent = q > 0 ? `${fmtBytes(b)} de ${fmtBytes(q)} hoy (se reinicia a las 00:00 UTC).` : `${fmtBytes(b)} hoy · sin límite.`;
  if (pct >= 100) $('#qtext').textContent += ' Has alcanzado el límite: las conexiones se cortan hasta mañana.';

  const tb = $('#creds'); tb.replaceChildren();
  if (!me.credentials.length) tb.append(el('tr', {}, el('td', { colspan: 5, class: 'muted' }, 'Aún no tienes claves.')));
  for (const c of me.credentials) {
    tb.append(el('tr', {},
      el('td', {}, c.name), el('td', {}, fmtDate(c.created_at)), el('td', {}, fmtDate(c.last_seen)),
      el('td', {}, el('span', { class: 'pill ' + (c.online ? 'ok' : '') }, c.online ? 'PC conectado' : 'Desconectado')),
      el('td', {}, el('button', { class: 'btn ghost small', type: 'button', onclick: () => reveal(c) }, 'Clave y QR'), ' ', el('button', { class: 'btn ghost small', type: 'button', onclick: () => revoke(c) }, 'Revocar'))));
  }
  $('#newform button').disabled = me.credentials.length >= me.max_credentials;

  const u = await api('/api/me/usage?days=30');
  const h = $('#hist'); h.replaceChildren();
  const max = Math.max(1, ...u.days.map((d) => d.bytes));
  for (const d of u.days) h.append(el('span', { style: `height:${Math.max(3, (d.bytes / max) * 100)}%`, title: `${d.day}: ${fmtBytes(d.bytes)}` }));
  const tot = u.days.reduce((s, d) => s + d.bytes, 0);
  $('#histtext').textContent = u.days.length ? `${fmtBytes(tot)} en los últimos 30 días.` : 'Sin actividad todavía.';
}
async function revoke(c) {
  if (!confirm(`¿Revocar «${c.name}»? Dejará de funcionar y se cortará su conexión ahora mismo.`)) return;
  try { await api('/api/me/credentials/' + encodeURIComponent(c.id), 'DELETE'); show('#cerr'); load(); } catch (e) { show('#cerr', e.message); }
}
// QR de configuración: puente + clave (la clave es también el token del PC, así que no hace falta nada más).
function drawQr(key) {
  $('#keyval').textContent = key; $('#newkey').classList.remove('hidden'); $('#copy').textContent = 'Copiar';
  try {
    const qr = qrcode(0, 'M');
    qr.addData('asistente://bridge?bridge=' + encodeURIComponent(location.origin) + '&bk=' + encodeURIComponent(key));
    qr.make(); $('#keyqr').src = qr.createDataURL(4, 8); $('#keyqr').classList.remove('hidden');
  } catch (_) { $('#keyqr').classList.add('hidden'); }
  $('#newkey').scrollIntoView({ block: 'nearest' });
}
async function reveal(c) {
  try { drawQr((await api('/api/me/credentials/' + encodeURIComponent(c.id) + '/reveal', 'POST')).key); show('#cerr'); }
  catch (e) { show('#cerr', e.message); }
}
$('#newform').addEventListener('submit', async (ev) => {
  ev.preventDefault(); show('#cerr');
  try {
    const r = await api('/api/me/credentials', 'POST', { name: $('#newname').value.trim() });
    drawQr(r.key); $('#newkey').classList.remove('hidden'); $('#newname').value = ''; load();
  } catch (e) { show('#cerr', e.message); }
});
$('#copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('#keyval').textContent); $('#copy').textContent = 'Copiada'; } catch (_) { $('#copy').textContent = 'Selecciónala a mano'; }
});
$('#logout').addEventListener('click', async () => { await api('/auth/logout', 'POST'); location.href = '/'; });
$('#del').addEventListener('click', async () => {
  if (!confirm('Se eliminará tu cuenta, tus claves y tu historial de uso. No se puede deshacer. ¿Continuar?')) return;
  try { await api('/api/me', 'DELETE'); location.href = '/'; } catch (e) { show('#cerr', e.message); }
});
load();
