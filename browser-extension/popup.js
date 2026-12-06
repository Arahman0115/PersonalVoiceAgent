"use strict";

const extension = globalThis.browser ?? chrome;
const button = document.getElementById("share");
const status = document.getElementById("status");
const openConsole = document.getElementById("open-console");
let destination = null;

openConsole.addEventListener("click", async () => {
  if (!destination) return;
  try {
    await extension.tabs.update(destination.id, {active: true});
    await extension.windows.update(destination.windowId, {focused: true});
  } catch {
    status.textContent = "The JARVIS tab was closed. Open it and share this page again.";
    openConsole.hidden = true;
    button.disabled = false;
  }
});

button.addEventListener("click", async () => {
  button.disabled = true;
  status.textContent = "";
  try {
    const [source] = await extension.tabs.query({active: true, currentWindow: true});
    if (!source?.id || !/^https?:\/\//i.test(source.url || "")) {
      throw new Error("Switch to a website tab first.");
    }
    const consoles = await extension.tabs.query({url: ["http://127.0.0.1/*", "http://localhost/*"]});
    const candidates = consoles.filter((tab) => tab.id !== source.id && tab.title === "JARVIS · Voice Console");
    if (consoles.some((tab) => tab.id === source.id && tab.title === "JARVIS · Voice Console")) {
      throw new Error("You're on JARVIS. Switch to the website you want to share, then open this add-on again.");
    }
    if (!candidates.length) throw new Error("Open the JARVIS console in a separate tab.");
    const [{result: page}] = await extension.scripting.executeScript({
      target: {tabId: source.id},
      func: () => ({
        title: document.title.slice(0, 250),
        url: location.href.slice(0, 2048),
        text: (document.body?.innerText || "").trim().slice(0, 6000),
      }),
    });
    if (!page?.text) throw new Error("This tab has no visible text to share.");
    candidates.sort((a, b) => (b.lastAccessed ?? 0) - (a.lastAccessed ?? 0));
    for (const tab of candidates) {
      const delivered = await extension.tabs.sendMessage(tab.id, {type: "share-page", page}).catch(() => false);
      if (delivered) {
        destination = tab;
        status.textContent = "Page attached. Open JARVIS and ask a question about it.";
        openConsole.hidden = false;
        return;
      }
    }
    throw new Error("Reload the JARVIS console and try again.");
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
});

const enableNav = document.getElementById('navigation-enable');
const disableNav = document.getElementById('navigation-disable');
const navScriptId = origin => 'nav-' + Array.from(new TextEncoder().encode(origin),n=>n.toString(16).padStart(2,'0')).join('');
// Permissions.request must be initiated by a real popup click.
let navTab;
extension.tabs.query({active:true,currentWindow:true}).then(([tab])=>{navTab=tab;}).catch(()=>{});
enableNav.addEventListener('click', async () => {
  try {
    if (!navTab?.id || !/^https:\/\//i.test(navTab.url || '')) throw new Error('Open an HTTPS website first.');
    const origin = new URL(navTab.url).origin;
    if (!await extension.permissions.request({origins:[origin+'/*']})) throw new Error('Site permission was declined.');
    const consoles = await extension.tabs.query({url:['http://127.0.0.1/*','http://localhost/*']});
    const consoleTab = consoles.find(t=>t.title === 'JARVIS · Voice Console');
    const pair = consoleTab && await extension.tabs.sendMessage(consoleTab.id,{type:'pair-navigation'}).catch(()=>null);
    if (!pair?.token) throw new Error('Open or reload the JARVIS console in another tab, then try again.');
    const {navigationBinding: old} = await extension.storage.local.get('navigationBinding');
    const origins = [...new Set([...(old?.origins || []),origin])];
    await extension.storage.local.set({navigationBinding:{origins,endpoint:pair.origin,token:pair.token}});
    const id=navScriptId(origin);
    await extension.scripting.unregisterContentScripts({ids:[id]}).catch(()=>{});
    await extension.scripting.registerContentScripts([{id,matches:[origin+'/*'],js:['navigation-page.js'],persistAcrossSessions:true}]);
    await extension.scripting.executeScript({target:{tabId:navTab.id},files:['navigation-page.js']});
    status.textContent='Voice navigation enabled on '+origin+'. Ask the orb to open the first video or scroll down.';
  } catch(error) {status.textContent=error.message;}
});
disableNav.addEventListener('click',async()=>{
  try {
    if (!navTab?.url) throw new Error('Open the website first.');
    const origin=new URL(navTab.url).origin;
    const {navigationBinding:b}=await extension.storage.local.get('navigationBinding');
    if(b) await extension.storage.local.set({navigationBinding:{...b,origins:b.origins.filter(x=>x!==origin)}});
    await extension.scripting.unregisterContentScripts({ids:[navScriptId(origin)]}).catch(()=>{});
    status.textContent='Voice navigation disabled on this website. Reload the page to stop polling.';
  } catch(error){status.textContent=error.message;}
});

// Tab titles and switching are separate from permission to read/control pages.
document.getElementById('tabs-enable').addEventListener('click', async () => {
  try {
    if (!await extension.permissions.request({permissions:['tabs']})) throw new Error('Tab discovery permission was declined.');
    const consoles=await extension.tabs.query({url:['http://127.0.0.1/*','http://localhost/*']});
    const consoleTab=consoles.find(t=>t.title==='JARVIS · Voice Console');
    const pair=consoleTab && await extension.tabs.sendMessage(consoleTab.id,{type:'pair-navigation'}).catch(()=>null);
    if (!pair?.token) throw new Error('Open or reload the JARVIS console in another tab and try again.');
    const {navigationBinding:old}=await extension.storage.local.get('navigationBinding');
    await extension.storage.local.set({navigationBinding:{origins:old?.origins||[],endpoint:pair.origin,token:pair.token}});
    status.textContent='Tab discovery enabled. Ask JARVIS what tabs are open or switch to a tab by name. Page actions still require site permission.';
  } catch(error) { status.textContent=error.message; }
});
