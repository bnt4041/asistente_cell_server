// Utilidades comunes. Todo el DOM se construye con textContent: nada de innerHTML.
window.$ = (s, r = document) => r.querySelector(s);
window.el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v; else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
};
window.api = async (path, method = 'GET', body) => {
  const r = await fetch(path, {
    method, credentials: 'same-origin',
    headers: { 'X-Requested-With': 'dash', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null; try { data = await r.json(); } catch (_) {}
  if (!r.ok) { const e = new Error((data && (data.detail || data.error)) || r.statusText); e.status = r.status; throw e; }
  return data;
};
window.fmtBytes = (n) => {
  n = Number(n) || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i ? n.toFixed(n >= 10 ? 0 : 1) : n) + ' ' + u[i];
};
window.fmtDate = (ts) => ts ? new Date(ts * 1000).toLocaleString('es-ES', { dateStyle: 'medium', timeStyle: 'short' }) : '—';
// El botón de la cabecera cambia a «Mi cuenta» si hay sesión
api('/api/me').then(() => { const a = $('#nav-account'); if (a) { a.textContent = 'Mi cuenta'; a.href = '/cuenta'; } }).catch(() => {});
