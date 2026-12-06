// Run with node test_browser_navigation.js; simulated DOM, not live YouTube.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
function link(href, title='', opts={}) {
  return {href, innerText:title, getAttribute:()=>null,
    getBoundingClientRect:()=>({width:opts.hidden?0:20,height:20}),
    closest: selector=>opts.ad && selector.includes('ytd-ad-slot-renderer') ? {} : null};
}
const links=[link('https://www.youtube.com/watch?v=ad','Ad',{ad:true}),
  link('https://www.youtube.com/watch?v=first&list=abc'),link('https://www.youtube.com/watch?v=first','First video'),
  link('https://www.youtube.com/watch?v=hidden','Hidden',{hidden:true}),
  link('https://www.youtube.com/watch?v=second','Second video'),link('https://other.example/watch?v=third','Other')];
const location = new URL('https://www.youtube.com/@Nexpo');
const sandbox={URL, location, document:{querySelectorAll:()=>links},
  getComputedStyle:()=>({visibility:'visible',display:'block'}),
  chrome:{runtime:{onMessage:{addListener:()=>{}}}}};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname,'browser-extension/background.js'),'utf8'),sandbox);
let first=sandbox.resolveNavigation('video','1');
assert.equal(first.url,'https://www.youtube.com/watch?v=first');
assert.equal(first.title,'First video');
assert.equal(sandbox.resolveNavigation('video','2').url,'https://www.youtube.com/watch?v=second');
assert.match(sandbox.resolveNavigation('video','3').message,/could not find/);
assert.equal(sandbox.resolveNavigation('label','First video').url,'https://www.youtube.com/watch?v=first');
links.push(link('https://www.youtube.com/watch?v=dark','The Darkest Corners of the Internet'));
links.push(link('https://www.youtube.com/watch?v=dark2','The Darkest Corners of Reddit'));
assert.equal(sandbox.resolveNavigation('video_title','the DARKEST corners of the internet!').url,'https://www.youtube.com/watch?v=dark');
assert.equal(sandbox.resolveNavigation('video_title','corners of the internet').url,'https://www.youtube.com/watch?v=dark');
assert.equal(sandbox.resolveNavigation('video_title','The Darkest Corners of the Internat').url,'https://www.youtube.com/watch?v=dark');
assert.match(sandbox.resolveNavigation('video_title','darkest corners').message,/multiple matching/);
assert.match(sandbox.resolveNavigation('video_title','totally unrelated title').message,/could not match/);
assert.match(sandbox.resolveNavigation('video_title','Hidden').message,/could not match/);
assert.match(sandbox.resolveNavigation('video_title','Ad').message,/could not match/);
links.push(link('https://www.youtube.com/watch?v=six','The American Who Survived 6 Years Spying Inside North Korea'));
assert.equal(sandbox.resolveNavigation('video_title','survived six years spying').url,'https://www.youtube.com/watch?v=six');
assert.equal(sandbox.resolveNavigation('video_title','survived six yeers spyng').url,'https://www.youtube.com/watch?v=six');
links.push(link('https://www.youtube.com/watch?v=mysteries','20 Impossible Mysteries That Happened Right Here on Earth'));
assert.equal(sandbox.resolveNavigation('video_title','the twenty impossible mysteries that happened right here on earth').url,
  'https://www.youtube.com/watch?v=mysteries');
links.push(link('https://www.youtube.com/watch?v=duplicate','The Darkest Corners of the Internet'));
assert.match(sandbox.resolveNavigation('video_title','The Darkest Corners of the Internet').message,/multiple matching/);
console.log('Browser DOM selection: 13 assertions passed.');

// Test playback controls against a simulated HTMLMediaElement.
(async () => {
  const media={tagName:'VIDEO',currentSrc:'https://example.com/video',paused:true,muted:false,volume:.5,currentTime:30,duration:120,
    getBoundingClientRect:()=>({width:800,height:450}),play:async function(){this.paused=false;},pause:function(){this.paused=true;}};
  sandbox.document.querySelectorAll=()=>[media];
  sandbox.document.querySelector=()=>media;
  sandbox.setTimeout=(fn,ms)=>({unref(){}}); // deterministic test; play resolves immediately
  assert.equal((await sandbox.resolveNavigation('media_play','')).message,'Playing the video.');
  assert.equal(media.paused,false);
  assert.match(sandbox.resolveNavigation('media_pause','').message,/Paused/);
  assert.equal(media.paused,true);
  sandbox.resolveNavigation('media_mute',''); assert.equal(media.muted,true);
  sandbox.resolveNavigation('media_unmute',''); assert.equal(media.muted,false);
  sandbox.setTimeout=(fn)=>fn();
  await sandbox.resolveNavigation('media_volume','35'); assert.equal(media.volume,.35);
  await sandbox.resolveNavigation('media_volume_delta','-50'); assert.equal(media.volume,0);
  await sandbox.resolveNavigation('media_volume_delta','120'); assert.equal(media.volume,1);
  media.volume=.4; media.muted=true;
  assert.match((await sandbox.resolveNavigation('media_volume_delta','20')).message,/60 percent/);
  assert.equal(media.volume,.6); assert.equal(media.muted,false);
  media.muted=true; await sandbox.resolveNavigation('media_volume_delta','-10'); assert.equal(media.muted,true);
  Object.defineProperty(media,'volume',{configurable:true,get:()=>.4,set:()=>{}});
  const refused=await sandbox.resolveNavigation('media_volume_delta','20');
  assert.match(refused.message,/did not retain/); assert.equal(refused.volumeTarget,60);
  Object.defineProperty(media,'volume',{configurable:true,writable:true,value:.4});
  sandbox.document.querySelector=()=>({querySelector:()=>media,setVolume:n=>{media.volume=n/100;},getVolume:()=>media.volume*100,unMute:()=>{media.muted=false;}});
  assert.match((await sandbox.youtubeVolumeControl('media_volume','60',location.href)).message,/60 percent/);
  assert.equal(media.volume,.6); assert.equal(media.muted,false);
  // YouTube's own setting can differ from the DOM. Compute deltas from it.
  let nativeVolume=70, attempts=[];
  sandbox.document.querySelector=()=>({querySelector:()=>media,setVolume:n=>{attempts.push(n);nativeVolume=n;media.volume=n/100;},getVolume:()=>nativeVolume,isMuted:()=>media.muted,unMute:()=>{media.muted=false;}});
  const nativeResult=await sandbox.youtubeVolumeControl('media_volume_delta','-10',location.href);
  assert.equal(nativeResult.message,'Video volume is 60 percent.'); assert.deepEqual(attempts,[60]); assert.equal(nativeResult.detail.before.player,70);
  assert.match((await sandbox.youtubeVolumeControl('media_volume_status','',location.href)).message,/player volume is 60 percent.*element volume is 60 percent/);
  attempts=[]; sandbox.document.querySelector=()=>({querySelector:()=>media,setVolume:n=>{attempts.push(n);nativeVolume=n;},getVolume:()=>nativeVolume});
  const mismatch=await sandbox.youtubeVolumeControl('media_volume_delta','-10',location.href);
  assert.match(mismatch.message,/did not reach 50 percent/); assert.deepEqual(attempts,[50,50,50]);
  sandbox.document.querySelector=()=>media;
  assert.match(sandbox.resolveNavigation('media_volume','101').message,/Choose/);
  assert.match((await sandbox.resolveNavigation('media_seek','15')).message,/Skipped forward 15/); assert.equal(media.currentTime,45);
  await sandbox.resolveNavigation('media_seek','-100'); assert.equal(media.currentTime,0);
  await sandbox.resolveNavigation('media_seek','200'); assert.equal(media.currentTime,120);
  await sandbox.resolveNavigation('media_restart',''); assert.equal(media.currentTime,0);
  media.seekable={length:0};
  assert.match((await sandbox.resolveNavigation('media_seek','15')).message,/not ready/);
  delete media.seekable;
  Object.defineProperty(media,'currentTime',{configurable:true,get:()=>0,set:()=>{}});
  sandbox.setTimeout=(fn)=>fn();
  assert.match((await sandbox.resolveNavigation('media_seek','15')).message,/did not confirm/);
  Object.defineProperty(media,'currentTime',{configurable:true,writable:true,value:0});
  sandbox.setTimeout=(fn,ms)=>({unref(){}});
  media.play=async()=>{throw new Error('NotAllowedError');};
  assert.match((await sandbox.resolveNavigation('media_play','')).message,/blocked playback/);
  media.play=async()=>{const e=new Error('interrupted');e.name='AbortError';throw e;};
  assert.match((await sandbox.resolveNavigation('media_play','')).message,/interrupted by the page/);
  media.play=async()=>{throw new Error('decoder broke');};
  assert.match((await sandbox.resolveNavigation('media_play','')).message,/Playback failed .*decoder broke/);
  assert.match(sandbox.resolveNavigation('media_pause','','https://other.example/').message,/target page changed/);
  const tabs=[{id:1,title:'Nexpo - YouTube',url:'https://www.youtube.com/@Nexpo'}, {id:2,title:'MrBeast - YouTube',url:'https://www.youtube.com/@MrBeast'}];
  assert.equal(sandbox.chooseTab(tabs,'Nexpo').tab.id,1);
  assert.equal(sandbox.chooseTab(tabs,'MrBeast').tab.id,2);
  assert.match(sandbox.chooseTab(tabs,'YouTube').message,/Multiple/);
  assert.match(sandbox.chooseTab(tabs,'Missing').message,/No accessible/);
  sandbox.document.querySelectorAll=()=>[];
  assert.match(sandbox.resolveNavigation('media_pause','').message,/No loaded/);
  sandbox.window={scrollY:0,innerHeight:1000,scrollBy({top}){this.scrollY=Math.max(0,this.scrollY+top);}};
  assert.match(sandbox.resolveNavigation('down','').message,/Scrolled down/); assert.equal(sandbox.window.scrollY,800);
  assert.match(sandbox.resolveNavigation('up','').message,/Scrolled up/); assert.equal(sandbox.window.scrollY,0);
  assert.match(sandbox.resolveNavigation('up','').message,/did not scroll/);
  // A nested scrolling pane can move while window.scrollY remains at zero.
  const root={scrollTop:0,scrollHeight:1000,clientHeight:1000,clientWidth:1200};
  const pane={tagName:'MAIN',scrollTop:800,scrollHeight:2400,clientHeight:800,parentElement:root,
    getBoundingClientRect:()=>({width:1000,height:800,top:0,bottom:800,left:100,right:1100}),
    scrollTo({top}){this.scrollTop=top;}};
  sandbox.window.innerWidth=1200;
  sandbox.document.scrollingElement=root;
  sandbox.document.elementFromPoint=()=>pane;
  sandbox.getComputedStyle=()=>({overflowY:'auto',visibility:'visible',display:'block'});
  assert.match((await sandbox.resolveNavigation('up','')).message,/Scrolled up/);
  assert.equal(pane.scrollTop,160); assert.equal(root.scrollTop,0);
  await sandbox.resolveNavigation('up',''); assert.equal(pane.scrollTop,0);
  assert.match((await sandbox.resolveNavigation('up','')).message,/did not scroll further/);
  await sandbox.resolveNavigation('down',''); assert.equal(pane.scrollTop,640);
  sandbox.document.elementFromPoint=()=>root; root.scrollHeight=3000;root.scrollTop=1000;
  assert.match((await sandbox.resolveNavigation('up','')).message,/Scrolled up/);assert.equal(root.scrollTop,200);
  root.scrollTo=()=>{};sandbox.setTimeout=fn=>fn();
  assert.match((await sandbox.resolveNavigation('up','')).message,/Could not verify/);
  // Only the native YouTube fullscreen button can receive the trusted input.
  let fullscreenButton;
  const player = {querySelector: selector=>selector==='button.ytp-fullscreen-button'?fullscreenButton:null,
    contains:()=>false, classList:{contains:()=>false},
    requestFullscreen:()=>{throw new Error('Do not request fullscreen directly');}};
  fullscreenButton = {getAttribute:()=>null, focus:()=>{
    sandbox.document.activeElement=fullscreenButton;
  },click:()=>{throw new Error('A synthetic click cannot activate fullscreen');}};
  sandbox.document.querySelector=selector=>selector==='#movie_player'?player:null;
  sandbox.document.fullscreenElement=null;
  sandbox.document.hasFocus=()=>true;
  sandbox.document.exitFullscreen=()=>{throw new Error('Use the YouTube button');};
  sandbox.document.createElement=()=>{throw new Error('Do not inject fullscreen CSS');};
  assert.equal(sandbox.resolveNavigation('media_fullscreen','prepare').focused,true);
  assert.equal(sandbox.resolveNavigation('media_fullscreen','confirm').focused,true);
  sandbox.document.fullscreenElement=player;
  assert.equal(sandbox.resolveNavigation('media_fullscreen','verify').message,'Video is fullscreen.');
  assert.equal(sandbox.resolveNavigation('media_fullscreen_exit','prepare').focused,true);
  sandbox.document.fullscreenElement=null;
  assert.equal(sandbox.resolveNavigation('media_fullscreen_exit','verify').message,'Exited video fullscreen.');
  assert.match((await sandbox.resolveNavigation('media_fullscreen','verify')).message,/did not confirm/);
  sandbox.document.activeElement=null;
  assert.match(sandbox.resolveNavigation('media_fullscreen','confirm').message,/Could not focus/);
  fullscreenButton=null;
  assert.match(sandbox.resolveNavigation('media_fullscreen','prepare').message,/button is unavailable/);
  console.log('Browser media, scroll and tab matching: all assertions passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
