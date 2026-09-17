// POC — puente con Python vía pywebview.api y validación de las 3 premisas.

function whenReady(fn) {
  // pywebview inyecta window.pywebview.api tras disparar el evento 'pywebviewready'.
  if (window.pywebview && window.pywebview.api) fn();
  else window.addEventListener('pywebviewready', fn, { once: true });
}

whenReady(() => {
  const api = window.pywebview.api;

  // --- Premisa 2: arrastrar la ventana desde la barra de título ---
  const titlebar = document.getElementById('titlebar');
  titlebar.addEventListener('mousedown', (e) => {
    // Ignorar el botón de cerrar.
    if (e.target.closest('#btn-close')) return;
    api.begin_drag();
  });

  document.getElementById('btn-close').addEventListener('click', () => api.close());

  // --- Premisa 3: exclusión de captura ---
  const toggle = document.getElementById('capture-toggle');
  const capStatus = document.getElementById('capture-status');
  toggle.addEventListener('change', async () => {
    const res = await api.set_capture_hidden(toggle.checked);
    if (res.ok) {
      capStatus.innerHTML =
        'Exclusión de captura: <b>' + (res.hidden ? 'ACTIVADA' : 'desactivada') + '</b>';
    } else {
      toggle.checked = false;
      capStatus.innerHTML = 'No se pudo aplicar: <b>' + res.msg + '</b>';
    }
  });

  // --- Premisa 1: confirmar que el texto (incluido el swipe) llega ---
  const line = document.getElementById('line');
  const area = document.getElementById('area');
  const echoOut = document.getElementById('echo-out');

  // Muestra en vivo lo último tecleado/deslizado, para ver el swipe al instante.
  function live(el) {
    el.addEventListener('input', () => { echoOut.textContent = el.value || '—'; });
  }
  live(line);
  live(area);

  document.getElementById('btn-echo').addEventListener('click', async () => {
    const text = (line.value || area.value || '');
    const res = await api.echo(text);
    echoOut.textContent = res.received + '  (' + res.len + ' caracteres)';
  });
});
