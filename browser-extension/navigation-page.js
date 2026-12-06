"use strict";
// No credentials are stored in the page. The background checks authorization
// and the active tab before claiming or performing a requested action.
(() => {
  if (globalThis.jarvisNavigationPolling) return;
  globalThis.jarvisNavigationPolling = true;
  const extension = globalThis.browser ?? chrome;
  let pending = false;
  async function poll() {
    if (pending || document.visibilityState !== 'visible') return;
    pending = true;
    try { await extension.runtime.sendMessage({type: 'navigation-poll'}); } catch {} finally { pending = false; }
  }
  document.addEventListener('visibilitychange', poll);
  setInterval(poll, 1000);
  void poll();
})();
