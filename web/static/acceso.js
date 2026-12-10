const errs = { cancelado: 'Has cancelado el acceso.', estado: 'La sesión de acceso caducó; inténtalo de nuevo.',
  proveedor: 'El proveedor no respondió; inténtalo de nuevo.', bloqueada: 'Esta cuenta está bloqueada.' };
const code = new URLSearchParams(location.search).get('error');
if (code) { const e = $('#err'); e.textContent = errs[code] || 'No se pudo iniciar sesión.'; e.classList.remove('hidden'); }
api('/auth/providers').then((p) => {
  let any = false;
  for (const n of ['github', 'google']) { if (p[n]) { $('#b-' + n).removeAttribute('aria-disabled'); any = true; } }
  if (!any) $('#none').classList.remove('hidden');
}).catch(() => $('#none').classList.remove('hidden'));
