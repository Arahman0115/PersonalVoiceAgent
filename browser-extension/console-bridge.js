"use strict";

const extension = globalThis.browser ?? chrome;
extension.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== extension.runtime.id || !document.body?.hasAttribute("data-jarvis-console")) return;
  if (message?.type === "pair-navigation") {
    fetch("/api/browser/pair", {method: "POST"}).then(async (response) => {
      respond(response.ok ? {origin: location.origin, ...await response.json()} : null);
    }).catch(() => respond(null));
    return true;
  }
  if (message?.type !== "share-page") return;
  // Firefox requires a string payload across the content-script boundary.
  const delivery = new CustomEvent("jarvis:share-page", {
    detail: JSON.stringify(message.page), cancelable: true,
  });
  respond(!document.dispatchEvent(delivery));
});

// Keep the local console open for explicit actions on background tabs.
if (document.body?.hasAttribute('data-jarvis-console') && !globalThis.jarvisConsolePolling) {
  globalThis.jarvisConsolePolling=true;
  let pending=false;
  setInterval(async()=>{
    if (pending) return;
    pending=true;
    try {await extension.runtime.sendMessage({type:'navigation-console-poll'});} catch {} finally {pending=false;}
  },1000);
}
