const rows = (d) => [['Versión', d.version], ['Fichero', d.name], ['Tamaño', fmtBytes(d.size)],
  ['Publicada', d.published ? new Date(d.published).toLocaleDateString('es-ES') : '—'],
  ['SHA-256', d.sha256 || 'no publicada']];
api('/api/downloads').then((r) => {
  let any = false;
  for (const kind of ['desktop', 'apk']) {
    const d = r[kind]; if (!d) continue; any = true;
    const dl = $(`#card-${kind} dl`);
    for (const [k, v] of rows(d)) dl.append(el('dt', {}, k), el('dd', { class: k === 'SHA-256' ? 'mono' : '' }, v));
    $(`#btn-${kind}`).removeAttribute('aria-disabled');
  }
  if (!any) $('#dl-none').classList.remove('hidden');
}).catch(() => $('#dl-none').classList.remove('hidden'));
