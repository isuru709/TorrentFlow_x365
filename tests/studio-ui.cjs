// Node smoke test for control wiring, workspace navigation and subtitle arithmetic.
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const html=fs.readFileSync("web/index.html","utf8"),nodes={},pages=[],buttons=[];
class Element{
  constructor(tag){this.tagName=tag.toUpperCase();this.value="";this.dataset={};this.children=[];this.style={};this.handlers={};this.classList={toggle(){},remove(){},contains(){return false}};}
  addEventListener(event,fn){this.handlers[event]=fn}
  append(...x){this.children.push(...x)}
  add(x){this.append(x)}
  replaceChildren(...x){this.children=x}
  setAttribute(){}
  pause(){}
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
const context=vm.createContext({document,window:{scrollTo(){}},console,localStorage:{},URL,
Option:class{},formatBytes:x=>x,formatETA:x=>x,showNotification:message=>assert.fail(message),setTimeout(){},
fetch:async path=>{calls.push(path);return {ok:true,json:async()=>path==="/health"?{}:path==="/studio/status"?{jobs:[],limit:50}:[]}}});
for(const f of ["subtitles","studio"])vm.runInContext(fs.readFileSync("web/"+f+".js","utf8"),context);
const sub=vm.runInContext("CaptionStudio",context);
const cues=sub.parse("1\n00:00:01,000 --> 00:00:02,000\nHello\n\n2\n00:00:10,000 --> 00:00:11,000\nසිංහල 🎬\n\n3\n00:00:20,000 --> 00:00:22,000\nEnd\n");
assert.equal(sub.align(cues,[3,12,22],1),2000);
assert.match(sub.build(cues,1,2,"en","vtt"),/00:00:03.000/);
assert.equal(sub.parse(sub.build(cues,1,0,"en","srt"))[1].text,"සිංහල 🎬");
(async()=>{
  assert.equal(buttons.length,10);
  for(const b of buttons){await b.handlers.click({});assert(!b.disabled)}
  assert(calls.includes("/studio/status"));
  console.log("10 sidebar destinations and subtitle operations passed.");
})().catch(e=>{console.error(e);process.exitCode=1});
