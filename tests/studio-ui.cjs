// Node smoke test for control wiring, workspace navigation and subtitle arithmetic.
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const html=fs.readFileSync("web/index.html","utf8"),nodes={},pages=[],buttons=[];
class Element{
  constructor(tag){this.tagName=tag.toUpperCase();this.value="";this.dataset={};this.children=[];this.style={};this.handlers={};this.classList={toggle(){},remove(){},contains(){return false}};}
  addEventListener(event,fn){this.handlers[event]=fn}
  append(...x){this.children.push(...x)}
  add(x){this.append(x)}
  replaceChildren(...x){this.children=x}
  setAttribute(k,v){this[k]=v}
  pause(){}
  play(){return Promise.resolve()}
  load(){}
  removeAttribute(k){delete this[k]}
  getContext(){return {clearRect(){},fillRect(){}}}
}
for(const [,tag,attrs] of html.matchAll(/<([a-z0-9]+)(\s[^>]*?)?>/gi)){
  if(!attrs)continue;
  const a=Object.fromEntries([...attrs.matchAll(/([\w-]+)="([^"]+)"/g)].map(x=>[x[1],x[2]]));
  const el=new Element(tag);
  if(a.id){assert(!nodes[a.id],a.id);nodes[a.id]=el}
  if(a["data-page"]){el.dataset.page=a["data-page"];pages.push(el)}
  if(a["data-tab"]){el.dataset.tab=a["data-tab"];buttons.push(el)}
}
const calls=[],document={body:new Element("body"),getElementById:id=>{if(!nodes[id])throw Error("Missing "+id);return nodes[id]},
querySelectorAll:s=>s==="[data-page]"?pages:buttons,addEventListener(){},createElement:tag=>new Element(tag)};
const media={matches:false,addEventListener(key,fn){this.changed=fn}};
const fixture=[{id:"torrent:test:1",name:"movie.mkv",kind:"torrent"},{id:"media:test:2",name:"clip.mp3",kind:"media"},{id:"torrent:test:3",name:"sub.srt",kind:"torrent"}];
const partner="https://isuru-09b54b4a431f.herokuapp.com";
const messages=[],paired=[],browserHandlers={};
const popup={postMessage:(payload,origin)=>messages.push({payload,origin})};
const context=vm.createContext({document,AbortController,crypto:{getRandomValues:bytes=>bytes.fill(8)},
  publicFetch:async (url,opts)=>{paired.push([url,JSON.parse(opts.body)]);return {ok:true,json:async()=>({ok:true})}},
  window:{scrollTo(){},matchMedia:()=>media,location:{origin:"https://uni.isuruhub.us",hash:""},
    open:url=>{assert.equal(url,partner+"/#link-controls");return popup},
    addEventListener:(name,fn)=>browserHandlers[name]=fn},
  console,tfStorage:{setItem(k,v){this[k]=v}},URL,
Option:class{constructor(label,value){this.label=label;this.value=value}},formatBytes:x=>x,formatETA:x=>x,showNotification:message=>assert.fail(message),setTimeout(){},
fetch:async path=>{calls.push(path);return {ok:true,json:async()=>path==="/studio/sources"?fixture:path==="/health"?{}:path==="/studio/status"?{jobs:[],limit:50}:[]}}});
for(const f of ["subtitles","studio"])vm.runInContext(fs.readFileSync("web/"+f+".js","utf8"),context);
const sub=vm.runInContext("CaptionStudio",context);
const cues=sub.parse("1\n00:00:01,000 --> 00:00:02,000\nHello\n\n2\n00:00:10,000 --> 00:00:11,000\nසිංහල 🎬\n\n3\n00:00:20,000 --> 00:00:22,000\nEnd\n");
assert.equal(sub.align(cues,[3,12,22],1),2000);
assert.match(sub.build(cues,1,2,"en","vtt"),/00:00:03.000/);
assert.equal(sub.parse(sub.build(cues,1,0,"en","srt"))[1].text,"සිංහල 🎬");
(async()=>{
  await nodes["tf-pair"].handlers.click({});
  await browserHandlers.message({source:popup,origin:"https://example.org",data:"tf-ready"});
  assert.equal(messages.length,0);
  await browserHandlers.message({source:popup,origin:partner,data:"tf-ready"});
  assert.equal(messages[0].origin,partner);
  await browserHandlers.message({source:popup,origin:partner,data:"tf-linked"});
  assert.equal(paired[0][0],"/studio/link-browser");
  assert.equal(context.tfStorage["tf-edit-v1"],messages[0].payload.key);
  for(const [url,src] of [
    ["https://www.youtube.com/watch?v=3xna16AdTJo","https://www.youtube-nocookie.com/embed/3xna16AdTJo"],
    ["https://youtu.be/3xna16AdTJo/","https://www.youtube-nocookie.com/embed/3xna16AdTJo"],
    ["https://www.tiktok.com/@sample/video/7718178182062558503","https://www.tiktok.com/player/v1/7718178182062558503"]
  ]){
    nodes["tf-url"].value=url;
    await nodes["tf-open"].handlers.click({});
    assert.equal(nodes["tf-embed"].children[0].src,src);
    assert.equal(nodes["tf-provider-link"].href,url);
  }
  nodes["tf-url"].value="https://example.org/sample.mp4";
  await nodes["tf-open"].handlers.click({});
  assert.equal(nodes["tf-video"].src,nodes["tf-url"].value);
  assert.equal(nodes["tf-video"].hidden,false);
  const toggle=nodes["tf-toggle"];
  assert.equal(toggle["aria-expanded"],"true");
  await toggle.handlers.click({});
  assert.equal(toggle["aria-expanded"],"false");
  await toggle.handlers.click({});
  media.matches=true;media.changed();
  await toggle.handlers.click({});
  assert.equal(nodes["tf-shade"].hidden,false);
  await nodes["tf-shade"].handlers.click({});
  assert.equal(toggle["aria-expanded"],"false");
  await toggle.handlers.click({});
  await buttons[1].handlers.click({});
  assert.equal(toggle["aria-expanded"],"false");
  media.matches=false;media.changed();
  assert.equal(toggle["aria-expanded"],"true");
  nodes["studio-format"].selectedIndex=5;
  context.window.studio.setMedia("https://vt.tiktok.com/ZSGQxAhdD/");
  assert.equal(nodes["studio-format"].selectedIndex,0);
  assert.equal(buttons.length,10);
  for(const b of buttons){await b.handlers.click({});assert(!b.disabled)}
  await new Promise(resolve=>setImmediate(resolve));
  assert(calls.includes("/studio/status")&&calls.includes("/studio/sources"));
  const task=nodes["tf-op"];
  task.value="embed";await task.handlers.change({});
  assert.equal(nodes["tf-second"].children[0].value,"torrent:test:3");
  assert.equal(nodes["tf-first"].children[0].value,"torrent:test:1");
  assert.equal(nodes["tf-video-list"].children.length,2);
  assert.equal(nodes["tf-sub-list"].children.length,1);
  task.value="mp3";await task.handlers.change({});
  assert(nodes["tf-extra"].hidden);
  assert.equal(nodes["tf-first"].children.length,2);
  for(const [op,start,length] of [["trim",true,true],["gif",true,true],["thumb",true,false],["mp3",false,false],["embed",false,false],["inspect",false,false]]){
    task.value=op;await task.handlers.change({});
    assert.equal(nodes["tf-start-box"].hidden,!start);
    assert.equal(nodes["tf-length-box"].hidden,!length);
  }
  console.log("10 sidebar destinations and subtitle operations passed.");
})().catch(e=>{console.error(e);process.exitCode=1});
