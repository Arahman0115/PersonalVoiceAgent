"use strict";

const api = globalThis.browser ?? chrome;
async function navigationCall(binding, path, data) {
  const endpoint = new URL(binding.endpoint);
  if (endpoint.protocol !== 'http:' || !['127.0.0.1','localhost'].includes(endpoint.hostname)) return null;
  const response = await fetch(binding.endpoint + '/api/browser/' + path, {
    method: 'POST', headers: {Authorization: 'Bearer ' + binding.token, 'Content-Type':'application/json'},
    body: JSON.stringify(data), cache: 'no-store',
  });
  if (response.status===403) return {needsPair:true};
  if (!response.ok) return null;
  return response.json();
}

// Runs in the extension's isolated world. Treat DOM data as data only.
function resolveNavigation(action, value, expectedURL) {
  if (expectedURL && location.href!==expectedURL) return {message:'The target page changed before I could act.'};
  if (action === 'up' || action === 'down') {
    // Some sites scroll an internal content pane rather than the window.
    // Prefer a central, visible scroll container, then the document itself.
    const sign = action === 'down' ? 1 : -1;
    const root = document.scrollingElement || document.documentElement;
    const height = window.innerHeight || root?.clientHeight || 800;
    const width = window.innerWidth || root?.clientWidth || 1000;
    const scrollable = el => {
      if (!el || el === root || el === document.body || el === document.documentElement) return false;
      const style = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return /^(auto|scroll|overlay)$/.test(style.overflowY) && el.scrollHeight > el.clientHeight + 2 &&
        r.width >= width * .25 && r.height >= height * .25 && r.bottom > 0 && r.top < height &&
        r.right > 0 && r.left < width && style.visibility !== 'hidden' && style.display !== 'none';
    };
    const central = [];
    for (const y of [.5,.65,.35]) {
      let el = document.elementFromPoint?.(width*.5,height*y);
      for (;el;el=el.parentElement) {
        if (scrollable(el) && !central.includes(el)) central.push(el);
      }
    }
    // A pane at its boundary must not cause a random sidebar to scroll.
    const target = central[0] || (root && root.scrollHeight > root.clientHeight + 2 ? root : null);
    if (target) {
      const before = target.scrollTop;
      const delta = sign * Math.max(1,Math.round((target.clientHeight || height)*.8));
      const limit = Math.max(0,target.scrollHeight-target.clientHeight);
      const desired = Math.max(0,Math.min(limit,before+delta));
      if (Math.abs(desired-before)<1) return {message:'The page did not scroll further.',detail:{target:target===root?'document':target.tagName,before,after:before,limit}};
      // Absolute position avoids browser smooth-scroll timing and wrong direction.
      if (typeof target.scrollTo === 'function') target.scrollTo({top:desired,behavior:'instant'});
      else target.scrollTop = desired;
      const result = () => ({message:sign*(target.scrollTop-before)>0.5?'Scrolled '+action+'.':'Could not verify that the page scrolled '+action+'.',detail:{target:target===root?'document':target.tagName,before,after:target.scrollTop,limit}});
      if (sign*(target.scrollTop-before)>0.5) return result();
      return new Promise(resolve=>setTimeout(()=>resolve(result()),180));
    }
    // Standard window fallback for pages without a measurable scroll element.
    const before = window.scrollY;
    window.scrollBy({top:sign*Math.round(height*.8),behavior:'instant'});
    const after = window.scrollY;
    return {message:sign*(after-before)>0.5?'Scrolled '+action+'.':'The page did not scroll further.',detail:{target:'window',before,after}};
  }
  if (action === 'media_fullscreen' || action === 'media_fullscreen_exit') {
    if (!['www.youtube.com', 'youtube.com'].includes(location.hostname)) {
      return {message:'Open a YouTube video to use its fullscreen control.'};
    }
    const player = document.querySelector('#movie_player');
    const button = player?.querySelector('button.ytp-fullscreen-button');
    if (!button || button.disabled || button.getAttribute('aria-disabled') === 'true') {
      return {message:'The YouTube fullscreen button is unavailable on this page.'};
    }
    const wantFullscreen = action === 'media_fullscreen';
    const active = () => document.fullscreenElement;
    const inFullscreen = () => Boolean(active() && (active() === player || player.contains(active()) ||
      player.classList.contains('ytp-fullscreen')));
    if (active() && !inFullscreen()) return {message:'A different element is already fullscreen.'};
    if (inFullscreen() === wantFullscreen) {
      return {message:wantFullscreen ? 'Video is fullscreen.' :
        value === 'verify' ? 'Exited video fullscreen.' : 'Video is already out of fullscreen.'};
    }
    if (value === 'verify') return (async () => {
      for (let attempt = 0; attempt < 10 && inFullscreen() !== wantFullscreen; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      if (inFullscreen() === wantFullscreen) {
        return {message:wantFullscreen ? 'Video is fullscreen.' : 'Exited video fullscreen.'};
      }
      return {message:'YouTube did not confirm fullscreen.'};
    })();
    if (value === 'prepare') button.focus({preventScroll:true});
    if (!document.hasFocus() || document.activeElement !== button) {
      return {message:'Could not focus the YouTube fullscreen button. Click the video tab and try again.'};
    }
    return {focused:true};
  }
  // Only control media on this authorized page, never the OS audio or Spotify.
  if (action.startsWith('media_')) {
    const media = Array.from(document.querySelectorAll('video,audio')).filter(m => {
      if (!m.currentSrc && !m.src && m.readyState === 0) return false;
      if (m.tagName === 'AUDIO') return true;
      const rect = m.getBoundingClientRect(), style = getComputedStyle(m);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
    });
    const main = document.querySelector('#movie_player video');
    const area = m => { const r=m.getBoundingClientRect(); return r.width*r.height; };
    const player = media.includes(main) ? main : media.sort((a,b)=>Number(a.paused)-Number(b.paused) || area(b)-area(a))[0];
    if (!player) return {message:'No loaded video or audio player was found on this page.'};
    const clamp = (n,lo,hi)=>Math.min(hi,Math.max(lo,n));
    if (action === 'media_play') {
      if (!player.paused) return {message:'The video is already playing.'};
      return (async()=>{
        let timer;
        try {
          const outcome=await Promise.race([
            Promise.resolve().then(()=>player.play()).then(()=> 'started'),
            new Promise(resolve=>{timer=setTimeout(()=>resolve('timeout'),3500);})
          ]);
          if (!player.paused) return {message:'Playing the video.'};
          return {message:outcome==='timeout'?'Playback is still waiting for the player to load. Try again when it is ready.':'Playback did not start. The player remained paused.'};
        } catch(error) {
          const name=error?.name || 'Error';
          if (!player.paused) return {message:'Playing the video.'};
          if (name==='NotAllowedError' || /NotAllowedError/.test(String(error))) return {message:'The browser blocked playback. Allow Audio and Video under YouTube autoplay permissions, then try again.'};
          if (name==='AbortError') return {message:'Playback was interrupted by the page. Wait until the video loads and try again.'};
          if (name==='NotSupportedError') return {message:'This media source is not supported by the browser.'};
          return {message:'Playback failed ('+name+'): '+String(error?.message || error).slice(0,180)};
        } finally { if (timer!==undefined && typeof clearTimeout==='function') clearTimeout(timer); }
      })();
    }
    if (action === 'media_pause') { player.pause(); return {message:player.paused?'Paused the video.':'I could not verify that the video paused.'}; }
    if (action === 'media_mute' || action === 'media_unmute') {
      player.muted = action === 'media_mute';
      return {message:player.muted?'Muted the video.':'Unmuted the video.'};
    }
    if (action === 'media_volume_status') return {message:`Video volume is ${Math.round(player.volume*100)} percent. ${player.muted?'Muted.':'Not muted.'}`};
    if (action === 'media_volume' || action === 'media_volume_delta') {
      const n=Number(value);
      if (!String(value).trim() || !Number.isFinite(n)) return {message:'Invalid video volume.'};
      if (action==='media_volume' && (n<0 || n>100)) return {message:'Choose a volume from zero to one hundred percent.'};
      const before=player.volume;
      if (!Number.isFinite(before)) return {message:'The video volume is not available yet.'};
      const target=Math.round(clamp(action==='media_volume'?n/100:before+n/100,0,1)*100)/100;
      // Give the page time to react to volumechange; some players restore their
      // own settings. Always retry the absolute target, never add the delta twice.
      return (async()=>{
        for (let attempt=0;attempt<3;attempt++) {
          if (expectedURL && location.href!==expectedURL) return {message:'The target page changed before I could act.'};
          try {
            player.volume=target;
            if (target>0 && (action==='media_volume' || n>0)) player.muted=false;
            await new Promise(resolve=>setTimeout(resolve,180));
            const shouldUnmute=target>0 && (action==='media_volume' || n>0);
            if (Math.abs(player.volume-target)<.005 && (!shouldUnmute || !player.muted)) {
              return {message:'Video volume is '+Math.round(player.volume*100)+' percent.'};
            }
          } catch (_) { break; }
        }
        return {message:'The video player did not retain the requested volume.', volumeTarget:Math.round(target*100), volumeUnmute:target>0 && (action==='media_volume' || n>0)};
      })();
    }
    if (action === 'media_seek' || action === 'media_restart') {
      const n=Number(value);
      if (action==='media_seek' && (!String(value).trim() || !Number.isFinite(n))) return {message:'Invalid seek amount.'};
      if (!Number.isFinite(player.duration) || player.duration<=0) return {message:'This video does not have a seekable duration.'};
      const start=player.currentTime;
      if (!Number.isFinite(start)) return {message:'The video position is not available yet.'};
      let target=clamp(action==='media_restart'?0:start+n,0,player.duration);
      if (player.seekable) {
        if (!player.seekable.length) return {message:'This video is not ready to seek. Try again once it loads.'};
        const ranges=Array.from({length:player.seekable.length},(_,i)=>[player.seekable.start(i),player.seekable.end(i)]);
        if (!ranges.some(([lo,hi])=>target>=lo && target<=hi)) {
          target=ranges.flat().reduce((best,t)=>Math.abs(t-target)<Math.abs(best-target)?t:best);
        }
      }
      if (Math.abs(target-start)<.1) return {message:'The video is already at the requested position.'};
      // currentTime assignment alone is not proof of a completed seek.
      return (async()=>{
        try { player.currentTime=target; } catch (_) { return {message:'The video player rejected the seek.'}; }
        for (let attempt=0;attempt<12;attempt++) {
          if (!player.seeking && Math.abs(player.currentTime-target)<2) {
            const moved=Math.round(Math.abs(target-start));
            return {message:action==='media_restart'?'Restarted the video.':`Skipped ${target>start?'forward':'backward'} ${moved} seconds. Video position is now ${Math.round(player.currentTime)} seconds.`};
          }
          await new Promise(resolve=>setTimeout(resolve,200));
        }
        return {message:'I requested a seek, but the player did not confirm the new position. It may be buffering or restrict seeking.'};
      })();
    }
    return {message:'Unsupported media action.'};
  }
  const visible = a => {
    const box = a.getBoundingClientRect(), style = getComputedStyle(a);
    return box.width > 0 && box.height > 0 && style.visibility !== 'hidden' && style.display !== 'none' && !a.closest('[hidden], [aria-hidden="true"], [inert]');
  };
  const isYouTube = location.hostname === 'www.youtube.com' || location.hostname === 'youtube.com';
  let selector = 'a[href]';
  const videoAction = action === 'video' || action === 'video_title' || (action === 'result' && isYouTube);
  if (videoAction) {
    if (!isYouTube) return {message:'Video navigation currently supports YouTube. Try opening a numbered link instead.'};
    selector = 'a[href*="/watch?"], a[href^="/shorts/"]';
  } else if (action === 'result') {
    return {message:'Numbered search results currently support YouTube. For other sites try a numbered same-site link.'};
  }
  const seen = new Set(), links = [];
  for (const a of document.querySelectorAll(selector)) {
    if (!visible(a)) continue;
    // Ignore ads, player controls, menus, and navigation chrome for YouTube videos.
    if (videoAction && a.closest('ytd-promoted-sparkles-web-renderer,ytd-ad-slot-renderer,ytd-display-ad-renderer,#movie_player,ytd-guide-renderer,ytd-mini-guide-renderer')) continue;
    let url;
    try { url = new URL(a.href, location.href); } catch { continue; }
    if (url.protocol !== 'https:' || url.username || url.password) continue;
    if (url.origin !== location.origin) continue;
    let key = url.href;
    if (isYouTube && url.pathname === '/watch') {
      if (!url.searchParams.get('v')) continue;
      key = 'video:' + url.searchParams.get('v');
      url = new URL('/watch?v=' + encodeURIComponent(url.searchParams.get('v')),location.origin);
    }
    // Prefer the real displayed title over accessibility labels with channel/view counts.
    const displayed = (a.getAttribute('title') || a.innerText || '').trim();
    const title = (displayed || a.getAttribute('aria-label') || '').trim().slice(0,240);
    const titleRank = a.getAttribute('title') ? 3 : displayed ? 2 : title ? 1 : 0;
    if (seen.has(key)) {
      const existing = links.find(x => x.key === key);
      if (existing && title && titleRank > existing.titleRank) Object.assign(existing,{title,titleRank});
      continue;
    }
    seen.add(key); links.push({key,url:url.href,title,titleRank});
  }
  let selected;
  if (action === 'video_title') {
    const numbers = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(' ');
    const tens = 'twenty thirty forty fifty sixty seventy eighty ninety'.split(' ');
    const norm = s => String(s).normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase()
      .replace(/['’]/g,'').replace(/&/g,' and ').replace(/[^\p{L}\p{N}]+/gu,' ').trim()
      .replace(/\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?: (one|two|three|four|five|six|seven|eight|nine))?\b/g,
        (_, ten, unit) => String((tens.indexOf(ten) + 2) * 10 + (unit ? numbers.indexOf(unit) : 0)))
      .split(' ')
      .map(word => numbers.includes(word) ? String(numbers.indexOf(word)) : word).join(' ');
    const query = norm(value);
    if (!query) return {message:'Please say the video title.'};
    const candidates = links.filter(x => x.title).map(x => ({...x, normalized:norm(x.title)}));
    const ambiguous = matches => ({message:'I found multiple matching videos. Say more of the title or a video number: ' + matches.slice(0,3).map(x=>x.title.slice(0,110)).join('; ') + '.'});
    const exact = candidates.filter(x=>x.normalized===query);
    if (exact.length > 1) return ambiguous(exact);
    if (exact.length === 1) selected = exact[0];
    if (!selected && query.length >= 3) {
      const partial = candidates.filter(x=>(' '+x.normalized+' ').includes(' '+query+' '));
      if (partial.length > 1) return ambiguous(partial);
      if (partial.length === 1) selected = partial[0];
    }
    // Also score title excerpts so one misheard word does not rule out a longer title.
    if (!selected && query.length >= 8) {
      const similarity = (a,b) => {
        let row = Array.from({length:b.length+1},(_,i)=>i);
        for (let i=1;i<=a.length;i++) {
          const next=[i];
          for(let j=1;j<=b.length;j++) next[j]=Math.min(row[j]+1,next[j-1]+1,row[j-1]+(a[i-1]===b[j-1]?0:1));
          row=next;
        }
        return 1-row[b.length]/Math.max(a.length,b.length,1);
      };
      const count = query.split(' ').length;
      const ranked = candidates.map(x=>{
        const words = x.normalized.split(' ');
        let score = similarity(query, x.normalized);
        for (let i=0;i+count<=words.length;i++) {
          score = Math.max(score, similarity(query, words.slice(i,i+count).join(' ')));
        }
        return {...x,score};
      }).sort((a,b)=>b.score-a.score);
      if (ranked[0]?.score >= .85) {
        if (ranked[1] && ranked[0].score-ranked[1].score < .08) return ambiguous(ranked.slice(0,2));
        selected=ranked[0];
      }
    }
    if (!selected) return {noVideoMatch:true,message:'I could not match that video title on the current page. Scroll to load more videos or say more of its title.'};
  } else if (action === 'label') {
    const norm = s => s.toLowerCase().replace(/\s+/g,' ').trim();
    const matches = links.filter(x => norm(x.title) === norm(value));
    if (matches.length !== 1) return {message: 'I could not identify a unique link with that exact name.'};
    selected = matches[0];
  } else selected = links[Number(value)-1];
  if (!selected) return {message: 'I could not find that numbered item on the current page. Wait for the page to load and try again.'};
  return {url:selected.url, title:selected.title};
}

// All actions remain limited to HTTPS origins explicitly enabled in the popup.
// The YouTube watch player has its own volume state; use it first, not the
// isolated HTML element. Only pass a numeric target and the authorized URL.
async function youtubeVolumeControl(action, value, expectedURL) {
  if (location.href!==expectedURL || !['youtube.com','www.youtube.com'].includes(location.hostname)) return {message:'The target page changed before I could act.'};
  const player=document.querySelector('#movie_player');
  const video=player?.querySelector('video.html5-main-video') || player?.querySelector('video');
  if (!video || typeof player.getVolume!=='function' || typeof player.setVolume!=='function') return {unavailable:true};
  const read=()=>({player:Number(player.getVolume()), media:Math.round(video.volume*100), muted:!!video.muted, playerMuted:typeof player.isMuted==='function'?!!player.isMuted():!!video.muted});
  let before;
  try { before=read(); } catch (_) { return {unavailable:true}; }
  if (!Number.isFinite(before.player) || before.player<0 || before.player>100) return {unavailable:true};
  if (action==='media_volume_status') return {message:`YouTube player volume is ${Math.round(before.player)} percent. Video element volume is ${before.media} percent. ${before.muted||before.playerMuted?'Muted.':'Not muted.'}`};
  const n=Number(value);
  if (!String(value).trim() || !Number.isFinite(n) || (action==='media_volume' && (n<0 || n>100))) return {message:'Choose a video volume between zero and one hundred percent.'};
  const target=Math.round(Math.max(0,Math.min(100,action==='media_volume'?n:before.player+n)));
  const unmute=target>0 && (action==='media_volume' || n>0);
  // Always use the same absolute target; never reapply a relative delta on retry.
  let after=before, error='';
  for (let attempt=0;attempt<3;attempt++) {
    if (location.href!==expectedURL) return {message:'The target page changed before I could act.'};
    try {
      player.setVolume(target);
      if (unmute) { if (typeof player.unMute==='function') player.unMute(); else video.muted=false; }
      await new Promise(resolve=>setTimeout(resolve,350));
      if (location.href!==expectedURL) return {message:'The target page changed before I could act.'};
      after=read();
      if (Math.abs(after.player-target)<=1 && Math.abs(after.media-target)<=1 && (!unmute || (!after.muted&&!after.playerMuted))) {
        return {message:'Video volume is '+Math.round(after.player)+' percent.', detail:{before,target,after,method:'youtube-player'}};
      }
    } catch(e) { error=String(e?.message||e).slice(0,120); }
  }
  return {message:`YouTube volume did not reach ${target} percent (player ${after.player}, video ${after.media}).`+(error?' '+error:''), detail:{before,target,after,method:'youtube-player'}};
}

const MEDIA_ACTIONS = ['media_play','media_pause','media_mute','media_unmute','media_volume','media_volume_delta','media_volume_status','media_seek','media_restart','media_fullscreen','media_fullscreen_exit'];
const PAGE_ACTIONS = ['video','video_title','video_play','video_title_play','result','link','label','up','down',...MEDIA_ACTIONS];
const tabOrigin = tab => { try { const u=new URL(tab.url); return u.protocol==='https:'?u.origin:null; } catch { return null; } };
const youtubeTab = tab => ['https://www.youtube.com','https://youtube.com'].includes(tabOrigin(tab));
const tabLabel = tab => String(tab.title || tabOrigin(tab) || 'Untitled').replace(/[\s\p{C}]+/gu,' ').trim().slice(0,100)||'Untitled';
const spokenNumbers = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(' ');
const spokenTens = 'twenty thirty forty fifty sixty seventy eighty ninety'.split(' ');

function tabWords(text) {
  const words = String(text || '').normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
  const normalized = [];
  for (let i = 0; i < words.length; i++) {
    const word = words[i];
    const tens = spokenTens.indexOf(word);
    const unit = spokenNumbers.indexOf(word);
    if (tens >= 0) {
      const next = spokenNumbers.indexOf(words[i + 1]);
      normalized.push(String((tens + 2) * 10 + (next > 0 && next < 10 ? next : 0)));
      if (next > 0 && next < 10) i++;
    } else {
      normalized.push(unit >= 0 ? String(unit) : word);
    }
  }
  return normalized;
}

function matchingTabPhrase(words, target) {
  for (let start = 0; start < words.length; start++) {
    let phrase = '';
    for (let i = start; i < words.length && phrase.length < target.length; i++) {
      phrase += words[i];
      if (phrase === target) return true;
      if (!target.startsWith(phrase)) break;
    }
  }
  return false;
}

function tabTitleSimilarity(title, query) {
  // Compare a title (or part of it) with the spoken query. An adjacent
  // transposition costs one edit, like a missing or substituted character.
  const target = query.join('');
  let best = 0;
  for (let start = 0; start < title.length; start++) {
    let phrase = '';
    for (let i = start; i < title.length && i < start + query.length + 2; i++) {
      phrase += title[i];
      if (phrase.length > target.length / 0.8) break;
      if (phrase.length < target.length * 0.8) continue;
      const rows = [Array.from({length: target.length + 1}, (_, j) => j)];
      for (let a = 1; a <= phrase.length; a++) {
        const row = [a];
        for (let b = 1; b <= target.length; b++) {
          row[b] = Math.min(rows[a - 1][b] + 1, row[b - 1] + 1,
            rows[a - 1][b - 1] + Number(phrase[a - 1] !== target[b - 1]));
          if (a > 1 && b > 1 && phrase[a - 1] === target[b - 2] && phrase[a - 2] === target[b - 1]) {
            row[b] = Math.min(row[b], rows[a - 2][b - 2] + 1);
          }
        }
        rows.push(row);
      }
      best = Math.max(best, 1 - rows[phrase.length][target.length] / Math.max(phrase.length, target.length));
    }
  }
  return best;
}

function chooseTab(tabs, query) {
  const words = tabWords(query);
  const q = words.join(' ');
  const ordinal=['first','second','third','fourth','fifth','sixth','seventh','eighth','ninth','tenth'].indexOf(q);
  const number=q.match(/^(?:number )?(\d+)(?:st|nd|rd|th)?$/);
  if (number || ordinal>=0) {
    const index=number?Number(number[1])-1:ordinal;
    return tabs[index]?{tab:tabs[index]}:{message:'That tab number is not open. Ask me to list the open tabs.'};
  }
  if (!q) return {message:'Say the name of the tab.'};
  const target = q.replaceAll(' ', '');
  const candidates = tabs.map(tab => ({
    tab, words: tabWords(tab.title),
    title: tabWords(String(tab.title || '').replace(/\s*[-–—]\s*YouTube$/i, '')).join(''),
  }));
  const exact = candidates.filter(candidate => candidate.title === target || candidate.words.join('') === target)
    .map(candidate => candidate.tab);
  const titles = candidates.filter(candidate => matchingTabPhrase(candidate.words, target)).map(candidate => candidate.tab);
  let matches = exact.length ? exact : titles.length ? titles
    : tabs.filter(tab => matchingTabPhrase(tabWords(tab.url), target));
  if (!matches.length && target.length >= 5) {
    const ranked = candidates.map(candidate => ({tab: candidate.tab, score: tabTitleSimilarity(candidate.words, words)}))
      .filter(candidate => candidate.score >= 0.8).sort((a, b) => b.score - a.score);
    if (ranked.length) matches = ranked.filter(candidate => ranked[0].score - candidate.score < 0.08).map(candidate => candidate.tab);
  }
  if (matches.length===1) return {tab:matches[0]};
  if (matches.length>1) {
    const options = matches.slice(0,4).map(tab => `Tab ${tabs.indexOf(tab) + 1}, ${tabLabel(tab).slice(0, 78)}`);
    return {message:`Multiple open tabs match. Say “Open tab” and its number. ${options.join('; ')}.`};
  }
  return {message:'No accessible tab matches that name.'};
}
let navigationBusy = false;
let lastActive = null, previousActive = null;
if (api.tabs?.onActivated) api.tabs.onActivated.addListener(({tabId})=>{
  if (tabId!==lastActive) { previousActive=lastActive; lastActive=tabId; }
});
async function handleNavigation(sender, fromConsole=false) {
  if (navigationBusy || sender.frameId !== 0 || !sender.tab?.id || !sender.url) return;
  navigationBusy = true;
  try {
    const source = new URL(sender.url);
    let {navigationBinding: binding} = await api.storage.local.get('navigationBinding');
    if (!binding) return;
    if (fromConsole) { if (source.origin!==binding.endpoint) return; }
    else if (!binding.origins.includes(source.origin)) return;
    const [initial] = await api.tabs.query({active:true,lastFocusedWindow:true});
    if (!fromConsole && initial?.id!==sender.tab.id) return;
    if (initial?.id!==lastActive) { previousActive=lastActive; lastActive=initial?.id; }
    // Query live browser state on every poll; no chat history or remembered tab titles.
    const allTabs=(await api.tabs.query({})).filter(t=>t.id!=null && !t.incognito);
    const tabs=allTabs.filter(t=>binding.origins.includes(tabOrigin(t)));
    const approved=[];
    for (const tab of tabs) if (await api.permissions.contains({origins:[tabOrigin(tab)+'/*']})) approved.push(tab);
    const allTabAccess=await api.permissions.contains({permissions:['tabs']});
    const visibleTabs=(allTabAccess?allTabs:approved).slice().sort((a,b)=>Number(b.windowId===initial?.windowId)-Number(a.windowId===initial?.windowId)||(a.windowId-b.windowId)||(a.index??0)-(b.index??0));
    const activeTab=approved.find(t=>t.id===initial?.id);
    const poll={origin:tabOrigin(activeTab||approved[0]||{}),activeOrigin:tabOrigin(activeTab||{}),connected:true};
    let response=await navigationCall(binding,'claim',poll);
    // A server restart rotates the token. Only the existing paired local console
    // can refresh it; a normal web page can never request a pairing token.
    if (response?.needsPair && fromConsole) {
      const pair=await api.tabs.sendMessage(sender.tab.id,{type:'pair-navigation'}).catch(()=>null);
      if (pair?.token && pair.origin===binding.endpoint) {
        binding={...binding,token:pair.token};
        await api.storage.local.set({navigationBinding:binding});
        response=await navigationCall(binding,'claim',poll);
      }
    }
    const job = response?.job;
    if (!job) return;
    const stillAllowed=async(tab, requireActive=false)=>{
      const current=await api.tabs.get(tab.id).catch(()=>null);
      if (!current || current.url!==tab.url || !binding.origins.includes(tabOrigin(current)) || !await api.permissions.contains({origins:[tabOrigin(tab)+'/*']})) return false;
      if (requireActive) {const [now]=await api.tabs.query({active:true,lastFocusedWindow:true}); return now?.id===tab.id;}
      return true;
    };
    const perform=async(tab,action,value,requireActive=false,newTab=false)=>{
      if (!tab) return 'The active tab is not authorized for voice navigation.';
      if (!await stillAllowed(tab,requireActive)) return 'The target page changed before I could act.';
      if (['video_title','video_title_play'].includes(action)) {
        if (!youtubeTab(tab)) return 'Switch to a YouTube page before asking for a video by title.';
        if (requireActive && (await api.windows.get(tab.windowId)).focused === false) {
          return 'Bring the YouTube window to the foreground before asking for a video.';
        }
      }
      if (action==='back' || action==='forward') {
        await (action==='back'?api.tabs.goBack(tab.id):api.tabs.goForward(tab.id));
        return action==='back'?'Requested the previous page.':'Requested the next page in browser history.';
      }
      if (!PAGE_ACTIONS.includes(action)) return 'Unsupported navigation action.';
      if (action==='media_fullscreen' || action==='media_fullscreen_exit') {
        if (!youtubeTab(tab)) return 'Open a YouTube video to use its fullscreen control.';
        if (!await stillAllowed(tab,true) || (await api.windows.get(tab.windowId)).focused === false) {
          return 'Switch to the video tab before changing fullscreen.';
        }
        const inspect = async phase => {
          const [entry] = await api.scripting.executeScript({target:{tabId:tab.id},func:resolveNavigation,
            args:[action,phase,tab.url]});
          return entry?.result;
        };
        const prepared = await inspect('prepare');
        if (!prepared?.focused) return prepared?.message || 'Could not find the YouTube fullscreen button.';
        if (!await stillAllowed(tab,true) || (await api.windows.get(tab.windowId)).focused === false) {
          return 'The video tab changed before I could activate the button.';
        }
        const confirmed = await inspect('confirm');
        if (!confirmed?.focused) return confirmed?.message || 'The YouTube fullscreen button lost focus.';
        const activation = await navigationCall(binding,'fullscreen-activate',{id:job.id});
        if (!activation?.ok) return 'The desktop could not activate the YouTube fullscreen button.';
        if (!await stillAllowed(tab,true)) return 'The video tab changed before I could verify fullscreen.';
        const result = await inspect('verify');
        return result?.message || 'YouTube did not confirm fullscreen.';
      }
      const playSelected=action==='video_play'||action==='video_title_play';
      const resolvedAction=action==='video_play'?'video':action==='video_title_play'?'video_title':action;
      const isVolume=['media_volume','media_volume_delta','media_volume_status'].includes(action);
      if (isVolume && youtubeTab(tab)) {
        let injected;
        try {
          [injected]=await api.scripting.executeScript({target:{tabId:tab.id},world:'MAIN',func:youtubeVolumeControl,args:[action,value,tab.url]});
        } catch (error) {
          console.debug('[JARVIS volume] Native player injection failed',String(error));
          return 'Could not access the YouTube player volume control: '+String(error?.message||error).slice(0,160);
        }
        if (injected?.result?.detail) console.debug('[JARVIS volume]',injected.result.detail);
        if (injected?.result?.message) return injected.result.message;
        if (injected?.error) console.debug('[JARVIS volume] Native player error',injected.error);
        // No usable player API: use the standard HTML media path, but never
        // apply a relative command twice after an ambiguous native failure.
        if (injected && !injected.result?.unavailable) return 'Could not verify YouTube player volume. Check the browser extension console.';
        if (!await stillAllowed(tab,requireActive)) return 'The target page changed before I could act.';
      }
      let [{result}] = await api.scripting.executeScript({target:{tabId:tab.id},func:resolveNavigation,args:[resolvedAction,value,tab.url]});
      if (action==='video_title_play' && result?.noVideoMatch && requireActive && youtubeTab(tab)) {
        const search = new URL('/results', tab.url);
        search.searchParams.set('search_query', value);
        if (new URL(tab.url).searchParams.get('search_query') !== value && await stillAllowed(tab, true)) {
          await api.tabs.update(tab.id,{url:search.href});
          const deadline = Date.now() + 6500;
          while (Date.now() < deadline) {
            await new Promise(resolve=>setTimeout(resolve,350));
            const current = await api.tabs.get(tab.id).catch(()=>null);
            const [focused] = await api.tabs.query({active:true,lastFocusedWindow:true});
            if (!current || focused?.id!==tab.id || tabOrigin(current)!==search.origin ||
                !await api.permissions.contains({origins:[search.origin+'/*']})) {
              return 'The YouTube tab changed before I could play the video.';
            }
            const loaded = new URL(current.url);
            if (loaded.pathname!==search.pathname || loaded.searchParams.get('search_query')!==value ||
                current.status==='loading') continue;
            try {
              const [answer] = await api.scripting.executeScript({target:{tabId:tab.id},func:resolveNavigation,
                args:[resolvedAction,value,current.url]});
              if (answer?.result && !answer.result.noVideoMatch) {
                result = answer.result;
                tab = current;
                break;
              }
            } catch { /* YouTube may still be replacing the document. */ }
          }
          if (result.noVideoMatch) return 'I searched YouTube for that title and could not find a confident match.';
        }
      }
      if (['up','down'].includes(action) && result?.detail) console.debug('[JARVIS scroll]',result.detail);
      if (isVolume && youtubeTab(tab) && action!=='media_volume_status' && /^Video volume is /.test(result?.message||'')) {
        // HTML-only success is not proof that the YouTube slider was updated.
        console.debug('[JARVIS volume] HTML media fallback; YouTube player API unavailable');
        return 'The video element reports '+result.message.replace(/^Video volume is /,'')+' I could not verify the YouTube player setting.';
      }
      if (!result?.url) return result?.message || 'The page did not return a result.';
      const target=new URL(result.url);
      if (target.origin!==tabOrigin(tab) || !await stillAllowed(tab,requireActive)) return 'The page changed or the link leads outside the authorized website.';
      if (newTab) await api.tabs.create({url:target.href,windowId:tab.windowId,active:true});
      else await api.tabs.update(tab.id,{url:target.href});
      if (playSelected && !newTab) {
        // Full navigation can take a few seconds. Do not play a previous or different video.
        const deadline=Date.now()+12000;
        for (let attempt=0;attempt<18 && Date.now()<deadline;attempt++) {
          await new Promise(resolve=>setTimeout(resolve,500));
          const current=await api.tabs.get(tab.id).catch(()=>null);
          if (!current || tabOrigin(current)!==target.origin || !await api.permissions.contains({origins:[target.origin+'/*']})) return 'Opened the video, but the target tab changed or lost permission.';
          if (requireActive) {const [now]=await api.tabs.query({active:true,lastFocusedWindow:true});if(now?.id!==tab.id) return 'Opened the video, but the active tab changed before playback.';}
          const currentURL=new URL(current.url);
          if (currentURL.pathname!==target.pathname || currentURL.searchParams.get('v')!==target.searchParams.get('v') || current.status==='loading') continue;
          try {
            const [{result:playback}]=await api.scripting.executeScript({target:{tabId:tab.id},func:resolveNavigation,args:['media_play','',current.url]});
            const msg=playback?.message||'';
            if (msg && !/No loaded|still waiting|interrupted by the page/.test(msg)) return msg;
          } catch (_) { /* the new document may not be ready */ }
        }
        return 'Opened the video, but could not confirm playback. Try saying play the video when it loads.';
      }
      return 'Opened '+(result.title||'the requested link')+' in the browser.';
    };
    let changedOrigin;
    const activate=async(tab)=>{
      const current=await api.tabs.get(tab.id).catch(()=>null);
      if (!current || current.incognito || current.url!==tab.url || (!await api.permissions.contains({permissions:['tabs']}) && !await stillAllowed(tab))) return 'The target tab changed or is not authorized for switching.';
      await api.tabs.update(tab.id,{active:true});
      await api.windows.update(tab.windowId,{focused:true});
      const [focused] = await api.tabs.query({active:true,lastFocusedWindow:true});
      const origin = focused?.id === tab.id && tabOrigin(focused);
      changedOrigin = origin && binding.origins.includes(origin) &&
        await api.permissions.contains({origins:[origin+'/*']}) ? origin : null;
      return 'Switched to '+tabLabel(tab)+'.';
    };
    let message;
    try {
      if (job.action==='tab_list') {
        const listed=visibleTabs.slice(0,60);
        message=(allTabAccess?'Open tabs: ':'Authorized open tabs: ')+(listed.length?listed.map((t,i)=>`${i+1}. ${tabLabel(t)}${t.id===initial?.id?' (active)':''}`).join('; '):'None')+'.';
        if (visibleTabs.length>listed.length) message+=` Showing ${listed.length} of ${visibleTabs.length} tabs.`;
        if (!allTabAccess) message+=' Enable all-tab discovery in the JARVIS add-on to list every tab.';
      } else if (job.action==='tab_current') {
        const current=visibleTabs.find(t=>t.id===initial?.id);
        message=current?'The active browser tab is '+tabLabel(current)+'.':'The active tab title is not accessible. Enable all-tab discovery in the JARVIS add-on.';
      } else if (job.action==='tab_switch') {
        const chosen=chooseTab(visibleTabs,job.value); message=chosen.tab?await activate(chosen.tab):chosen.message;
      } else if (job.action==='tab_next' || job.action==='tab_adjacent_previous') {
        const windowTabs=visibleTabs.filter(t=>t.windowId===initial?.windowId);
        const index=windowTabs.findIndex(t=>t.id===initial?.id);
        if (windowTabs.length<2 || index<0) message='No other accessible tab in the current window. Enable all-tab discovery in the add-on.';
        else message=await activate(windowTabs[(index+(job.action==='tab_next'?1:-1)+windowTabs.length)%windowTabs.length]);
      } else if (job.action==='tab_previous') {
        const previous=visibleTabs.find(t=>t.id===previousActive && t.id!==initial?.id) || visibleTabs.filter(t=>t.id!==initial?.id && Number.isFinite(t.lastAccessed)).sort((a,b)=>b.lastAccessed-a.lastAccessed)[0];
        message=previous?await activate(previous):'No previous accessible tab is known.';
      } else if (job.action==='tab_close') {
        if (!activeTab || !await stillAllowed(activeTab,true)) message='The active tab is not authorized or has changed.';
        else {await api.tabs.remove(activeTab.id); message='Closed the active tab.';}
      } else if (job.action==='tab_duplicate') {
        if (!activeTab || !await stillAllowed(activeTab,true)) message='The active tab is not authorized or has changed.';
        else {await api.tabs.create({url:activeTab.url,windowId:activeTab.windowId,active:true}); message='Opened the current page in a new tab.';}
      } else if (job.action==='tab_new') {
        const data=JSON.parse(job.value); message=await perform(activeTab,data.action,data.value,true,true);
      } else if (job.action==='tab_target') {
        const data=JSON.parse(job.value);
        if (!MEDIA_ACTIONS.includes(data.action)) throw new Error('Unsupported media action.');
        const others=approved.filter(t=>t.id!==initial?.id && (!youtubeTab(activeTab||{}) || youtubeTab(t)));
        const chosen=data.target==='other'?(others.length===1?{tab:others[0]}:{message:others.length?'Multiple other authorized tabs are open. Say the video title.':'No other authorized tab is open.'}):chooseTab(approved,data.target);
        message=chosen.tab?await perform(chosen.tab,data.action,data.value||''):chosen.message;
      } else if (job.action==='tab_all') {
        const data=JSON.parse(job.value);
        if (!['media_pause','media_mute','media_unmute'].includes(data.action)) throw new Error('Unsupported batch action.');
        const targets=approved.filter(t=>!data.youtube||youtubeTab(t));
        const results=await Promise.all(targets.map(async t=>{try {return await perform(t,data.action,'');} catch(e){return 'Failed: '+String(e.message||e);}}));
        const count=results.filter(m=>['Paused the video.','Muted the video.','Unmuted the video.'].includes(m)).length;
        message=`Completed ${count} of ${targets.length} authorized tab actions. ${targets.length-count?'Some tabs had no player or could not be controlled.':''}`.trim();
      } else message=await perform(activeTab,job.action,job.value,true);
    } catch (error) { message = 'I could not complete the browser action: '+String(error.message || error).slice(0,300); }
    console.debug('[JARVIS browser]',job.action,message);
    await navigationCall(binding,'result',{id:job.id,message:message.slice(0,job.action==='tab_list'?8000:500),
      ...(changedOrigin !== undefined ? {activeOrigin: changedOrigin} : {})});
  } finally { navigationBusy = false; }
}
api.runtime.onMessage.addListener((message,sender,respond) => {
  if (!['navigation-poll','navigation-console-poll'].includes(message?.type)) return;
  handleNavigation(sender,message.type==='navigation-console-poll').then(() => respond(true)).catch(() => respond(false));
  return true;
});
