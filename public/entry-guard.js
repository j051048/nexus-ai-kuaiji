// The module graph can fail before main.tsx installs Vite's lazy-chunk handler.
(() => {
  const stop = () => window.removeEventListener('error', onError, true);
  function onError(event) {
    const script = event.target;
    if (!(script instanceof HTMLScriptElement) || script.type !== 'module' || !script.src) return;
    const source = new URL(script.src);
    if (
      source.origin !== location.origin ||
      !/^\/(src\/main\.tsx|assets\/(?:main|index)-[\w-]+\.js)$/.test(source.pathname)
    )
      return;
    const root = document.getElementById('root');
    if (!root || root.hasChildNodes()) return;
    stop();
    const url = new URL(location.href);
    // Reuse the existing one-shot recovery marker. No API or form replay.
    if (!url.searchParams.has('_deploy_reload')) {
      url.searchParams.set('_deploy_reload', String(Date.now()));
      location.replace(url.href);
      return;
    }
    const message = document.createElement('p');
    message.role = 'alert';
    message.textContent = '工作台加载失败，请检查网络后重试。';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.textContent = '重新加载工作台';
    retry.onclick = () => location.reload();
    root.append(message, retry);
  }
  window.addEventListener('error', onError, true);
  window.addEventListener('load', stop, { once: true });
})();
