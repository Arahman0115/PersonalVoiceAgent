// Simulated browser APIs; no live browser or network required.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
(async()=>{
  const origin='https://www.youtube.com', endpoint='http://127.0.0.1:8766';
  const tabs=[{id:1,windowId:1,index:0,url:origin+'/@Nexpo',title:'Nexpo - YouTube',status:'complete'}, {id:2,windowId:1,index:1,url:origin+'/@MrBeast',title:'MrBeast - YouTube',status:'complete'}, {id:3,windowId:1,index:2,url:'https://example.org/',title:'Manual research tab'}, {id:4,windowId:1,index:3,url:'https://secret.example/',title:'Private',incognito:true}];
  let active=1, job=null, result=null, broad=false, stale=false, poll=null, volumeResult=null, windowState='maximized', fullscreenMock=false;
  let binding={origins:[origin],endpoint,token:'test'};
  const calls=[];
  const browser={runtime:{onMessage:{addListener(){}}},storage:{local:{get:async()=>({navigationBinding:binding}),set:async v=>{binding=v.navigationBinding;}}},
    permissions:{contains:async({origins,permissions})=>permissions?broad:origins[0]===origin+'/*'},
    tabs:{query:async q=>q.active?tabs.filter(t=>t.id===active):tabs, get:async id=>tabs.find(t=>t.id===id), update:async(id,opts)=>{const t=tabs.find(t=>t.id===id); if(opts.active)active=id;if(opts.url)t.url=opts.url;calls.push(['update',id,opts]);return t;}, remove:async id=>calls.push(['remove',id]), create:async opts=>calls.push(['create',opts]), sendMessage:async()=>({origin:endpoint,token:'fresh'})},
    windows:{get:async()=>({state:windowState}),update:async(id,opts)=>{if(opts.state)windowState=opts.state;}}, scripting:{executeScript:async({target,args,world})=>{calls.push(['script',target.tabId,args[0]]);if(world==='MAIN' && volumeResult)return [{result:volumeResult}];if(fullscreenMock){const responses={media_fullscreen:{message:'Video is fullscreen.'},media_fullscreen_exit:{message:'Exited video fullscreen.'}};if(responses[args[0]])return [{result:args[1]==='verify'?responses[args[0]]:{focused:true}}];}return [{result:args[0]==='video'?{url:origin+'/watch?v=abc',title:'Example'}:{message:args[0]==='media_play'?'Playing the video.':args[0]==='media_mute'?'Muted the video.':'Paused the video.'}}];}}};
  const sandbox={browser,URL,console:{debug(){}},setTimeout:fn=>fn(),fetch:async(url,opts)=>{
    if(stale&&opts.headers.Authorization==='Bearer test')return {ok:false,status:403};
    return {ok:true,json:async()=>{if(url.endsWith('/claim')){poll=JSON.parse(opts.body);return {job};}if(url.endsWith('/fullscreen-activate')){calls.push(['trusted',JSON.parse(opts.body).id]);return {ok:true};}result=JSON.parse(opts.body).message;return {};}};
  }};
  vm.createContext(sandbox);vm.runInContext(fs.readFileSync(path.join(__dirname,'browser-extension/background.js'),'utf8'),sandbox);
  const run=async(action,value='',consolePoll=false)=>{job={id:'test',action,value};result=null;calls.length=0;await sandbox.handleNavigation(consolePoll?{frameId:0,tab:{id:99},url:endpoint+'/'}:{frameId:0,tab:{id:active},url:tabs.find(t=>t.id===active).url},consolePoll);return result;};
  assert.match(await run('tab_list'),/Nexpo.*MrBeast/); assert.doesNotMatch(result,/Manual research|Private/);
  assert.equal(poll.activeOrigin,origin);
  assert.match(await run('tab_switch','MrBeast'),/Switched/);assert.equal(active,2);
  assert.match(await run('tab_target',JSON.stringify({target:'Nexpo',action:'media_pause'})),/Paused/);assert.deepEqual(calls,[['script',1,'media_pause']]);assert.equal(active,2);
  assert.match(await run('tab_all',JSON.stringify({action:'media_mute',youtube:true})),/Completed 2 of 2/);assert.equal(calls.length,2);
  assert.match(await run('tab_switch','YouTube'),/Multiple.*Tab 1, Nexpo.*Tab 2, MrBeast/);assert.equal(calls.length,0);
  assert.match(await run('media_pause'),/Paused/);assert.deepEqual(calls,[['script',2,'media_pause']]);
  volumeResult={message:'Video volume is 40 percent.',detail:{method:'youtube-player'}};
  assert.match(await run('media_volume_delta','-10'),/40 percent/);assert.deepEqual(calls,[['script',2,'media_volume_delta']]);
  volumeResult={message:'YouTube volume did not reach 30 percent.'};
  assert.match(await run('media_volume_delta','-10'),/did not reach/);assert.equal(calls.length,1);
  volumeResult={message:'YouTube player volume is 40 percent. Video element volume is 40 percent. Not muted.'};
  assert.match(await run('media_volume_status'),/player volume is 40 percent/);assert.equal(calls.length,1);
  volumeResult=null;
  assert.match(await run('video_play','1'),/Playing/);assert.deepEqual(calls.map(c=>c.slice(0,2)),[['script',2],['update',2],['script',2]]);
  fullscreenMock=true;
  assert.equal(await run('media_fullscreen'),'Video is fullscreen.');assert.equal(windowState,'maximized');assert.deepEqual(calls,[['script',2,'media_fullscreen'],['script',2,'media_fullscreen'],['trusted','test'],['script',2,'media_fullscreen']]);
  assert.equal(await run('media_fullscreen_exit'),'Exited video fullscreen.');assert.equal(windowState,'maximized');
  assert.match(await run('tab_target',JSON.stringify({target:'Nexpo',action:'media_fullscreen'})),/Switch to the video tab/);assert.equal(windowState,'maximized');
  fullscreenMock=false;
  assert.match(await run('tab_close'),/Closed/);assert.deepEqual(calls,[['remove',2]]);
  // Grant tab metadata access without granting access to other websites.
  broad=true;
  assert.match(await run('tab_list'),/Manual research tab/);assert.doesNotMatch(result,/Private/);
  assert.match(await run('tab_switch','Manual research',true),/Switched/);assert.equal(active,3);
  assert.match(await run('tab_current','',true),/Manual research tab/);assert.equal(poll.activeOrigin,null);
  assert.match(await run('media_pause','',true),/not authorized/);assert.equal(calls.length,0);
  assert.match(await run('tab_adjacent_previous','',true),/Switched/);assert.equal(active,2);
  assert.match(await run('tab_next','',true),/Manual research/);assert.equal(active,3);
  assert.match(await run('tab_switch','one',true),/Nexpo/);assert.equal(active,1);
  tabs.push({id:5,windowId:1,index:4,url:'https://new.example/',title:'Newly opened tab'});
  assert.match(await run('tab_list','',true),/Newly opened tab/);
  assert.match(await run('tab_switch','Newly opened',true),/Switched/);assert.equal(active,5);
  // Restart the server, rotate token, then remove every authorized tab. Console-only
  // discovery still works and does not grant page access on the remaining sites.
  stale=true; binding={...binding,origins:[]};
  assert.match(await run('tab_list','',true),/Newly opened tab/);assert.equal(binding.token,'fresh');
  assert.equal(poll.origin,null);assert.equal(poll.activeOrigin,null);
  assert.match(await run('tab_switch','Manual research',true),/Switched/);assert.equal(active,3);
  assert.match(await run('tab_switch','Nexpo',true),/Nexpo/);assert.equal(active,1);
  binding = {...binding, origins:[origin]};
  const previousInjection = browser.scripting.executeScript;
  browser.scripting.executeScript = async options => {
    const {args, target} = options;
    if (args[0] !== 'video_title') return previousInjection(options);
    calls.push(['script',target.tabId,args[0]]);
    if (!new URL(args[2]).searchParams.has('search_query')) return [{result:{noVideoMatch:true}}];
    return [{result:{url:origin+'/watch?v=selected',title:'The Darkest Corners'}}];
  };
  assert.match(await run('video_title_play','The Darkest Corners',true),/Playing/);
  assert.equal(tabs.find(tab=>tab.id===1).url,origin+'/watch?v=selected');
  assert.deepEqual(calls.map(call=>call.slice(0,2)),[['script',1],['update',1],['script',1],['update',1],['script',1]]);
  const getWindow = browser.windows.get;
  browser.windows.get = async()=>({focused:false});
  assert.match(await run('video_title_play','The Darkest Corners',true),/Bring the YouTube window/);
  assert.deepEqual(calls,[]);
  browser.windows.get = getWindow;
  browser.scripting.executeScript = previousInjection;
  binding = {...binding, origins:[]};
  tabs.push(
    {id:6,windowId:1,index:5,url:'https://example.org/threadline',title:'Threadline — Workspace'},
    {id:7,windowId:2,index:0,url:origin+'/watch?v=example',title:'The American Who Survived 6 Years Spying Inside North Korea - YouTube'},
  );
  assert.match(await run('tab_switch','Thread Line',true),/Threadline/);assert.equal(active,6);
  assert.match(await run('tab_switch','Thredline',true),/Threadline/);assert.equal(active,6);
  assert.match(await run('tab_switch','American Who Survived Six Years Spying Inside North Korea',true),/Survived 6 Years/);
  assert.equal(active,7);
  assert.match(await run('tab_switch','one',true),/Survived 6 Years/);
  assert.match(await run('tab_switch','an unrelated title',true),/No accessible tab/);assert.equal(calls.length,0);
  broad=false;
  assert.match(await run('tab_list','',true),/Authorized open tabs: None/);
  console.log('Multi-tab integration: all assertions passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
