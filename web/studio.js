"use strict";
window.studio=(()=>{
  const $=id=>document.getElementById(id),g=id=>$("tf-"+id), val=id=>g(id).value;
  const fail=e=>showNotification(e.message||"Operation failed","error");
  function listen(node,fn,event="click"){
    node.addEventListener(event,async e=>{
      let button=node.tagName==="BUTTON";
      try {if(button)node.disabled=true; await fn(e)}
      catch(err){fail(err)}
      finally {if(button)node.disabled=false}
    });
  }
  const on=(key,fn,event)=>listen(g(key),fn,event);
  function el(tag,text,cls){
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!==undefined)n.textContent=text;
    return n;
  }
  const box=()=>el("div",undefined,"tf-card");
  function row(...items){const d=el("div",undefined,"tf-row");d.append(...items);return d}
  function button(label,fn){let b=el("button",label);b.type="button";listen(b,fn);return b}
  function link(text,url){const a=el("a",text);a.href=url;a.download="";return a}
  function download(blob,name){
    const href=URL.createObjectURL(blob),a=link(name,href);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(href),30000);
  }
  async function api(path,body=null,type="json"){
    const r=await (body===null ? fetch : publicFetch)(path,body===null?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    if(!r.ok){const data=await r.json().catch(()=>({}));throw Error(typeof data.detail==="string"?data.detail:"Check the input and try again.")}
    return r[type]();
  }
  let page="home",data={jobs:[]},last={},selected=new Set(),samples=[],changed="",progress=0;
  const movie=g("video"), path=id=>(id.includes(":")?"/studio/source/":"/studio/file/")+encodeURIComponent(id);
  const narrow=window.matchMedia?.("(max-width:950px)")||{matches:false};
  let expanded=false;
  function menu(open){
    expanded=open;
    g("toggle").setAttribute("aria-expanded",String(open));
    g("toggle").textContent=open?"✕ Close menu":"☰ Menu";
    g("nav").classList.toggle("open",open);
    g("nav").inert=!open;
    g("shade").hidden=!(open&&narrow.matches);
    document.body.classList.toggle("tf-folded",!open&&!narrow.matches);
    document.body.classList.toggle("tf-drawer",open&&narrow.matches);
  }
  menu(!narrow.matches);
  narrow.addEventListener?.("change",()=>menu(!narrow.matches));
  let downloaded=[],checked=0,sequence=0;
  async function sources(){
    const ticket=++sequence;
    checked=Date.now();
    try{
      const list=await api("/studio/sources");
      if(ticket===sequence){downloaded=list;render()}
    }catch(e){if(ticket===sequence){downloaded=[];render();fail(e)}}
  }
  const usesFiles=()=>["tools","player","subs"].includes(page);
  function go(tab){
    page=tab;changed="";
    document.querySelectorAll("[data-page]").forEach(p=>p.hidden=!p.dataset.page.split(" ").includes(tab));
    document.querySelectorAll("[data-tab]").forEach(btn=>btn.classList.toggle("on",btn.dataset.tab===tab));
    for(const id of ["torrent","media"])$("view-"+id).style.display=tab===id?"block":"none";
    if(narrow.matches&&expanded){menu(false);g("toggle").focus?.()}
    if(usesFiles())sources();
    g("player-title").textContent=tab==="subs"?"Subtitle studio":"Stream player";
    if(!["player","subs"].includes(tab)){
      movie.pause();g("embed").replaceChildren();movie.hidden=false;g("controls").hidden=false;
      document.body.classList.remove("tf-theatre");
    }
    if(["files","history"].includes(tab))sourceList().catch(fail);
    render();window.scrollTo(0,0);
  }
  document.querySelectorAll("[data-tab],[data-go]").forEach(b=>listen(b,()=>go(b.dataset.tab||b.dataset.go)));
  on("toggle",()=>menu(!expanded));
  on("shade",()=>{menu(false);g("toggle").focus?.()});
  document.addEventListener("keydown",e=>{
    if(e.key==="Escape"&&expanded&&!g("dialog").open&&(narrow.matches||g("nav").contains?.(e.target))){
      menu(false);g("toggle").focus?.();
    }
  });
  function http(s,secure=false){
    const u=new URL(s);
    if(u.username||u.password||!["https:",...(secure?[]:["http:"])].includes(u.protocol))throw Error("Enter a valid public "+(secure?"HTTPS":"HTTP or HTTPS")+" link.");
    return u;
  }
  on("route",()=>{
    const s=val("smart").trim(),target=g("suggest");
    target.replaceChildren();
    if(/^magnet:\?|^[a-f0-9]{40}$/i.test(s)||/\.torrent(\?|$)/i.test(s)){
      $("magnet-input").value=s;return go("torrent");
    }
    const u=http(s),ext=u.pathname.split(".").pop().toLowerCase();
    const choices={
      direct:button("Fetch file",()=>{g("links").value=s;go("direct")}),
      play:button("Watch",()=>{g("url").value=s;go("player");return openUrl()}),
      media:button("Media downloader",()=>{setMedia(s);go("media")}),
      sub:button("Get subtitles",()=>{g("links").value=s;go("direct")})
    };
    const share=["drive.google.com","drive.usercontent.google.com","mega.nz","mega.co.nz","mega.app","mega.io","dropbox.com","mediafire.com","1drv.ms","onedrive.live.com","github.com","gitlab.com","huggingface.co"].includes(u.hostname.replace(/^www[.]/,""));
    const first=share?"direct":["srt","vtt","ass"].includes(ext)?"sub":/^(mp4|mov|mp3|m3u8|mpd|webm|ogg|wav)$/.test(ext)?"play":
      /^(zip|gz|iso|pdf|rar|7z|tar|bin|exe|deb|apk|mkv|jpg|png)$/.test(ext)?"direct":"media";
    choices[first].className="tf-primary";
    target.append(choices[first],...Object.entries(choices).filter(([k])=>k!==first&&k!=="sub").map(([,b])=>b));
  });
  on("smart",e=>{if(e.key==="Enter")g("route").click()},"keydown");
  on("queue",async()=>{
    const urls=val("links").split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
    if(!urls.length||urls.length>30)throw Error("Enter 1 to 30 links.");
    const errors=[],remaining=[];
    for(const url of urls){
      try{await api("/studio/direct",{url,allow_unscanned:g("unscanned").checked,parallel:g("parallel").checked,delay:Math.round(+val("delay")*60),rate:+val("rate"),priority:+val("priority")})}
      catch(e){errors.push("Link "+(urls.indexOf(url)+1)+" · "+e.message);remaining.push(url)}
    }
    g("unscanned").checked=false;
    g("links").value=remaining.join("\n");await refresh();
    if(errors.length)throw Error(errors[0]);
  });
  function upload(file){
    return new Promise((resolve,reject)=>{
      const x=new XMLHttpRequest(),meter=g("upload-meter");
      x.open("POST","/studio/upload");
      x.setRequestHeader("X-TF-Edit",editMarker());
      x.setRequestHeader("X-File-Name",encodeURIComponent(file.name));
      x.upload.onprogress=e=>{meter.hidden=false;meter.value=e.loaded*100/Math.max(1,e.total)};
      x.onloadend=()=>meter.hidden=true;
      x.onload=()=>x.status===200?resolve():reject(Error("Upload failed. Check file type, size and free space."));
      x.onerror=()=>reject(Error("Upload interrupted."));
      x.send(file);
    });
  }
  on("upload-btn",async()=>{for(const f of g("upload").files)await upload(f);await refresh()});
  async function task(keys,op){
    if(!keys.length||!keys[0])throw Error("Select a source file.");
    const request={keys,op};
    if(["trim","gif","thumb"].includes(op))request.start=+val("start");
    if(["trim","gif"].includes(op))request.seconds=+val("seconds");
    await api("/studio/tool",request);
    await refresh();
  }
  on("op",render,"change");
  on("first",render,"change");
  on("run",()=>{
    const keys=[val("first")];
    if(["join","embed"].includes(val("op"))){
      if(!val("second"))throw Error("Choose a compatible second file.");
      keys.push(val("second"));
    }
    return task(keys,val("op"));
  });
  on("zip",()=>task([...selected],"zip"));
  on("delete",async()=>{
    if(selected.size&&confirm("Delete "+selected.size+" selected studio files?")){
      for(const k of selected)await api("/studio/action/"+k+"/remove",{});
      selected.clear();await refresh();
    }
  });
  on("grid",()=>{g("files").classList.toggle("tf-tiles");changed="";render()});
  for(const k of ["filter","sort"])on(k,()=>{changed="";render()},"input");
  function dialog(...children){
    g("content").replaceChildren(...children);
    if(!g("dialog").open)g("dialog").showModal();
  }
  on("dismiss",()=>g("dialog").close());
  async function share(item){
    const mins=el("input"),once=el("input"),l=el("label","One download ");
    mins.type="number";mins.value=15;mins.min=1;mins.max=1440;
    once.type="checkbox";once.checked=true;l.append(once);
    dialog(el("h3","Share a studio file"),el("p","Set expiry in minutes. The original file remains public in Files."),row(mins),row(l,button("Create link",async()=>{
      const {token}=await api("/studio/share",{key:item.id,minutes:+mins.value,once:once.checked});
      const url=location.origin+"/s#"+token;
      dialog(el("h3","Shared link"),el("p",url),button("Copy",()=>navigator.clipboard.writeText(url)));
      const qr=el("img");qr.alt="Download QR code";
      qr.src=URL.createObjectURL(await api("/studio/qr",[url],"blob"));
      qr.onload=()=>URL.revokeObjectURL(qr.src);
      g("content").append(qr);
    })));
  }
  async function inspect(j){
    if(j.size>4000000)throw Error("Download this large file to inspect it.");
    dialog(el("h3",j.name),el("pre",await api(path(j.id),null,"text")));
  }
  function card(j,full=false){
    const d=box(), actions=row(), ready=j.state==="ready", running=j.state==="running";
    const ext=j.name.split(".").pop().toLowerCase(), src=path(j.id);
    const playable=/^(mov|m4a|avi|mp4|webm|mkv|mp3|flac|ogg|wav|opus|aac|m4v)$/.test(ext);
    const image=/^(gif|jpg|png)$/.test(ext);
    if(full){
      const input=el("input");input.type="checkbox";input.checked=selected.has(j.id);
      input.setAttribute("aria-label","Select "+j.name);
      input.onchange=()=>input.checked?selected.add(j.id):selected.delete(j.id);
      d.append(input," ");
    }
    d.append(el("strong",j.name));
    let info=[j.kind,j.state,formatBytes(j.size),new Date(j.created*1000).toLocaleString()];
    if(j.state==="queued"&&j.due>Date.now()/1000)info.push("Starts "+new Date(j.due*1000).toLocaleString());
    if(running&&j.speed>0)info.push(formatSpeed(j.speed),j.total?formatETA(Math.floor((j.total-j.size)/j.speed)):"");
    if(ready)info.push("Expires "+new Date(j.expires*1000).toLocaleTimeString());
    d.append(el("p",info.filter(Boolean).join(" · ")));
    if(j.message)d.append(el("p",j.message));
    if(running){const p=el("progress");if(j.total){p.max=j.total;p.value=j.size}d.append(p)}
    function action(verb,label){
      actions.append(button(label,async()=>{
        if(verb==="remove"&&!confirm("Remove this studio entry and its file?"))return;
        await api("/studio/action/"+j.id+"/"+verb,{});await refresh();
      }));
    }
    if(ready){
      if(full&&(image||playable)&&g("files").classList.contains("tf-tiles")){
        const thumb=el(image?"img":"video");thumb.preload="metadata";thumb.muted=true;thumb.src=src+"?inline=true";d.prepend(thumb);
      }
      actions.append(link("Download",src));
      if(playable)actions.append(button("Play",()=>playFile(j.id)));
      if(image)actions.append(button("Preview",()=>{const i=el("img");i.src=src+"?inline=true";dialog(i)}));
      if(["json","srt","vtt","ass","txt"].includes(ext))actions.append(button("Preview",()=>inspect(j)));
      if(["srt","vtt"].includes(ext))actions.append(button("Sync",()=>{go("subs");g("sub-list").value=j.id;g("load-sub").click()}));
      if(full){
        if(playable||["srt","vtt","ass","gif","mka"].includes(ext)){
          actions.append(button("Tools",()=>{
            g("op").value="inspect";
            go("tools");
            g("first").value=j.id;
            render();
          }));
        }
        actions.append(button("Share",()=>share(j)),
          button("SHA-256",()=>dialog(el("h3","SHA-256"),el("p",j.digest))));
        if(data.cloud)actions.append(button("Archive",()=>task([j.id],"archive")));
        if(data.jobs.some(a=>a.id!==j.id&&a.digest===j.digest&&a.state==="ready"))d.append(el("small","DUPLICATE CONTENT"));
      }
    }
    if(j.state==="queued")action("first","Move first");
    if(j.kind==="Direct"&&(running||j.state==="queued"))action("pause","Pause");
    if(running||["queued","paused"].includes(j.state))action("cancel","Cancel");
    if(["paused","failed","cancelled"].includes(j.state))action("retry",j.state==="paused"?"Resume":"Retry");
    if(!running&&j.state!=="uploading")action("remove","Remove");
    if(actions.childElementCount)d.append(actions);
    return d;
  }
  function populate(id,arr){
    const select=g(id),old=select.value;
    const hash=arr.map(j=>j.id).join(",");
    if(select.dataset.hash===hash)return;
    select.dataset.hash=hash;
    select.replaceChildren(...arr.map(j=>new Option("["+(j.kind||"Studio")+"] "+j.name+" · "+formatBytes(j.size)+" · "+j.id.slice(-6),j.id)));
    select.disabled=!arr.length;
    if(!arr.length)select.add(new Option("No compatible files yet",""));
    if(arr.some(j=>j.id===old))select.value=old;
  }
  function render(){
    if(!data.limit)return;
    const jobs=data.jobs.filter(j=>j.state!=="removed"),ready=jobs.filter(j=>j.state==="ready");
    for(const key of selected)if(!ready.some(j=>j.id===key))selected.delete(key);
    const all=[...ready,...downloaded],op=val("op");
    const video=j=>/\.(mp4|m4v|mkv|avi|webm|mov)$/i.test(j.name);
    const audio=j=>/\.(mp3|wav|ogg|opus|m4a|aac|flac|mka)$/i.test(j.name);
    const sub=j=>/\.(vtt|srt|ass)$/i.test(j.name);
    const av=j=>video(j)||audio(j);
    const visual=j=>video(j)||/\.gif$/i.test(j.name);
    let compatible=video;
    if(op==="inspect")compatible=j=>visual(j)||audio(j)||sub(j);
    else if(["srt","vtt","ass","txt"].includes(op))compatible=j=>sub(j)||video(j);
    else if(["mp3","aac","flac","wav","opus","speech","trim","remux"].includes(op))compatible=av;
    else if(["mp4","compress","thumb","gif"].includes(op))compatible=visual;
    populate("first",all.filter(compatible));
    g("start-box").hidden=!["trim","gif","thumb"].includes(op);
    g("length-box").hidden=!["trim","gif"].includes(op);
    g("extra").hidden=!["join","embed"].includes(op);
    g("extra-label").textContent=op==="join"?"Audio source":"Subtitle file";
    populate("second",all.filter(j=>j.id!==val("first")&&(op==="join"?av(j):op==="embed"&&sub(j))));
    populate("sub-list",all.filter(j=>/\.(vtt|srt)$/i.test(j.name)));
    populate("speech-list",ready.filter(j=>j.name.endsWith("-speech.json")));
    populate("video-list",all.filter(j=>av(j)&&!j.name.toLowerCase().endsWith(".mka")));
    const list=(id,arr)=>g(id).replaceChildren(...(arr.length?arr.map(j=>card(j,id==="files")):[el("p","No matching files or jobs yet.")]));
    if(page==="home"){
      const stats=[["Active torrents",data.health?.active_torrents??0],["Media jobs",data.health?.active_media_jobs??0],
        ["Ready in Files",ready.length],["Studio queue",jobs.filter(j=>["queued","running","paused"].includes(j.state)).length],["Failed jobs",jobs.filter(j=>j.state==="failed").length],["Studio usage",formatBytes(data.used)+" / "+formatBytes(data.limit)],["Server disk free",(data.health?.storage?.free_gb??"–")+" GB"],
        ["Today · direct",formatBytes(jobs.filter(j=>j.kind==="Direct"&&new Date(j.created*1000).toDateString()===new Date().toDateString()).reduce((s,j)=>s+j.size,0))]];
      g("metrics").replaceChildren(...stats.map(([label,value])=>{let x=el("div",label,"tf-stat");x.append(el("b",value));return x}));
      list("recent",jobs.slice(0,4));
    }
    if(page==="direct"){
      g("limits").textContent="Direct files occupy "+formatBytes(data.direct_bytes||0)+". No fixed file size cap. "+formatBytes(data.reserve)+" disk reserve · "+data.ttl/3600+" h retention. Server restarts clear temporary files.";
      list("transfers",jobs.filter(j=>j.kind==="Direct"));
    }
    if(page==="tools")list("tool-jobs",jobs.filter(j=>j.kind!=="Direct"));
    if(page==="history")list("history",jobs);
    if(page==="files"){
      const hash=ready.map(j=>j.id).join(";");
      if(changed!==hash||!g("files").childElementCount){
        changed=hash;
        let arr=ready.filter(j=>j.name.toLowerCase().includes(val("filter").toLowerCase()));
        if(val("sort")==="name")arr.sort((a,b)=>a.name.localeCompare(b.name));
        if(val("sort")==="size")arr.sort((a,b)=>b.size-a.size);
        list("files",arr);
      }
    }
    g("config").textContent=["Public access","Studio "+formatBytes(data.used)+" used of "+formatBytes(data.limit),"S3 "+(data.cloud?"on":"off"),"Translation "+(data.translate?"on":"off"),
      "Peak app memory "+formatBytes(data.memory),"System load "+data.load,"Uptime "+formatETA(Math.floor(data.uptime)),
      "Disk reserve "+formatBytes(data.reserve),"Retention "+data.ttl/3600+" h"].join(" · ");
  }
  async function refresh(){
    const [next,health]=await Promise.all([api("/studio/status"),api("/health")]);
    data={...next,health};
    if(usesFiles()&&Date.now()-checked>15000)sources();
    for(const j of data.jobs){
      if(last[j.id]&&last[j.id]!==j.state&&["ready","failed","archived"].includes(j.state)){
        if(tfStorage.tfNotify==="1"&&window.Notification?.permission==="granted")new Notification(j.name,{body:j.state});
        showNotification(j.name+" · "+j.state,j.state==="failed"?"error":"success");
      }
      last[j.id]=j.state;
    }
    samples.push(data.jobs.reduce((n,j)=>n+j.speed,0));samples=samples.slice(-40);
    const ctx=g("chart").getContext("2d");ctx.clearRect(0,0,900,92);ctx.fillStyle="#67e4c9";
    samples.forEach((v,i)=>{let h=2+85*v/Math.max(1,...samples);ctx.fillRect((40-samples.length+i)*22.5,92-h,19,h)});
    render();
  }
  async function sourceList(){
    const sources=await Promise.all(["torrents","media/jobs"].map(route=>api("/api/"+route)));
    const nodes=[];
    for(let i=0;i<2;i++)for(const job of sources[i]){
      const d=box();d.append(el("strong",job.name),el("p",(i?"Media":"Torrent")+" · "+job.state));
      if(job.files_available!==false)d.append(button("Browse files",()=>downloadTorrent(job.id,i?"media":"torrent")));
      nodes.push(d);
    }
    g(page==="history"?"past":"originals").replaceChildren(...nodes);
  }
  on("sources",sourceList);
  on("revoke",async()=>{await api("/studio/revoke",{});showNotification("Your links revoked","success")});
  on("cloud",async()=>{
    if(!data.cloud)throw Error("Shared archive is disabled.");
    const files=await api("/studio/cloud");
    g("objects").replaceChildren(...(files.length?files.map(f=>row(link(f.name+" · "+formatBytes(f.size),"/studio/cloud/file?key="+encodeURIComponent(f.key)))):[el("p","No archived files.")]));
  });
  on("notify",async()=>{
    if(!window.Notification)throw Error("Notifications unavailable.");
    tfStorage.tfNotify=tfStorage.tfNotify==="1"?"0":(await Notification.requestPermission())==="granted"?"1":"0";
    g("notify").textContent=tfStorage.tfNotify==="1"?"Disable notifications":"Enable notifications";
  });
  if(tfStorage.tfNotify==="1")g("notify").textContent="Disable notifications";
  const mediaURL=()=>$("media-url-input").value.trim();
  function setMedia(url){
    $("media-url-input").value=url;
    resetFormats();
    $("studio-format").value="";
  }
  function resetFormats(){
    const list=$("studio-format");
    if(list.selectedIndex>=4)list.selectedIndex=0;
    list.length=4;g("info").textContent="";
  }
  on("probe",async()=>{
    const url=mediaURL();
    g("info").textContent="Checking…";
    try{
      const info=await api("/api/media/probe",{url});
      if(url!==mediaURL())return;
      g("info").textContent=info.title+"\nCaption languages: "+(info.subtitles.join(", ")||"none listed");
      const list=$("studio-format");list.length=4;
      for(const f of info.formats){
        if(!/^[a-zA-Z0-9_.-]+$/.test(f.format_id))continue;
        list.add(new Option(f.resolution+" · "+f.ext+" · "+f.format_id,f.format_id+(f.acodec==="none"&&f.vcodec!=="none"?"+bestaudio":"")));
      }
    }catch(e){if(url===mediaURL())g("info").textContent=e.message}
  });
  $("media-url-input").addEventListener("input",resetFormats);
  on("captions",async()=>{
    await api("/studio/captions",{url:mediaURL(),lang:val("lang"),auto:g("generated").checked});
    await refresh();go("tools");
  });
  let adaptive, localURL, a=null,b=null,lastTap=0,cleanup=()=>{},generation=0;
  g("resume").checked=tfStorage.tfResume!=="off";
  on("resume",()=>tfStorage.tfResume=g("resume").checked?"on":"off","change");
  // A user click opens the other trusted site. Both opt into a fresh marker.
  // Never put the marker in a URL, query string, or persistent server record.
  const sites=["https://uni.isuruhub.us","https://isuru-09b54b4a431f.herokuapp.com"];
  const here=window.location?.origin,peer=sites.find(site=>site!==here);
  if(sites.includes(here)){
    let popup,deadline=0,marker="";
    const pairing=window.location.hash==="#link-controls"&&window.opener;
    g("pair").hidden=false;
    async function adopt(key){
      await api("/studio/link-browser",{new_marker:key});
      tfStorage.setItem("tf-edit-v1",key);
    }
    on("pair",()=>{
      deadline=Date.now()+90000;
      popup=window.open(peer+"/#link-controls","_blank","popup,width=540,height=630");
      if(!popup)throw Error("Allow the connection popup and try again.");
      g("paired").textContent="Approve the link in the other window.";
    });
    window.addEventListener("message",async e=>{
      if(e.origin!==peer)return;
      try{
        if(pairing&&e.source===window.opener&&e.data?.type==="tf-link"&&/^[a-f0-9]{64}$/.test(e.data.key)){
          if(!confirm("Link your own TorrentFlow job controls with "+peer+" in this browser?"))return;
          await adopt(e.data.key);
          e.source.postMessage("tf-linked",peer);
          window.close();
        }else if(popup&&e.source===popup&&Date.now()<deadline){
          if(e.data==="tf-ready"){
            marker=Array.from(crypto.getRandomValues(new Uint8Array(32)),v=>v.toString(16).padStart(2,"0")).join("");
            popup.postMessage({type:"tf-link",key:marker},peer);
          }else if(e.data==="tf-linked"&&marker){
            deadline=0;
            await adopt(marker);
            g("paired").textContent="Controls linked for this browser.";
          }
        }
      }catch(err){fail(err)}
    });
    if(pairing)window.opener.postMessage("tf-ready",peer);
  }
  on("clean",async()=>{
    const output=g("clean-result"),include_ready=g("clean-ready").checked;
    output.textContent="Checking storage…";
    try{
      const plan=await api("/studio/cleanup",{include_ready});
      const summary=plan.keys.length+" items · "+formatBytes(plan.bytes)+" · "+plan.skipped+" skipped";
      output.textContent=summary;
      if(!plan.keys.length)return;
      if(!confirm("Permanently remove "+summary+"?"+(include_ready?" Completed files are included.":"")+" Torrents are excluded."))return;
      const result=await api("/studio/cleanup",{include_ready,keys:plan.keys});
      output.textContent="Removed "+result.keys.length+" items · "+formatBytes(result.bytes)+" in files · "+(plan.keys.length-result.keys.length)+" unchanged";
      g("clean-ready").checked=false;
      downloaded=[];checked=0;
      await Promise.all([refresh(),loadMediaJobs()]);
    }catch(e){output.textContent=e.message}
  });
  on("forget",()=>{for(const key of Object.keys(tfStorage))if(key.startsWith("tfPos:"))tfStorage.removeItem(key)});
  function memory(v,id,signal){
    let lastSaved=0;
    const key="tfPos:"+id;
    v.addEventListener("loadedmetadata",()=>{
      const pos=Number(tfStorage.getItem(key));
      if(g("resume").checked&&pos>5&&pos<v.duration-5)v.currentTime=pos;
    },{once:true,signal});
    v.addEventListener("timeupdate",()=>{
      if(g("resume").checked&&Date.now()-lastSaved>3000&&v.currentTime>1){
        lastSaved=Date.now();tfStorage.setItem(key,String(v.currentTime));
      }
    },{signal});
    v.addEventListener("ended",()=>tfStorage.removeItem(key),{signal});
  }
  function watch(v,url){
    cleanup();
    const ctrl=new AbortController(),opt={signal:ctrl.signal},note=$("playback-note");
    let timer,tries=0,point=0,waiting=false,stamp=0;
    note.textContent="Loading media…";v.preload="auto";
    memory(v,url,opt.signal);
    function retry(){
      if(waiting||ctrl.signal.aborted)return;
      if(v.error?.code===3){note.textContent="Decode failed. Try a compatible MP4 copy or download the file.";return}
      if(tries>=4){note.textContent="The next piece or codec is unavailable. Wait for completion, then reopen the file.";return}
      waiting=true;tries++;point=v.currentTime||point;
      note.textContent="Waiting for data · retry "+tries+" of 4";
      timer=setTimeout(()=>{
        waiting=false;
        if(ctrl.signal.aborted)return;
        v.addEventListener("loadedmetadata",()=>{if(point>0)v.currentTime=point},{once:true,signal:ctrl.signal});
        v.src=url;v.load();v.play().catch(()=>{});
      },3000*tries);
    }
    v.addEventListener("timeupdate",()=>{
      if(v.currentTime>0)point=v.currentTime;
      if(Math.abs(point-stamp)>4){stamp=point;tries=0}
    },opt);
    v.addEventListener("error",retry,opt);
    const buffering=()=>{
      if(waiting||v.paused||v.ended)return;
      note.textContent="Buffering · waiting for the next playable bytes…";
      clearTimeout(timer);const at=v.currentTime;
      timer=setTimeout(()=>{if(!v.paused&&!v.ended&&v.currentTime===at)retry()},14000);
    };
    v.addEventListener("waiting",buffering,opt);
    v.addEventListener("stalled",buffering,opt);
    v.addEventListener("playing",()=>{clearTimeout(timer);waiting=false;note.textContent=""},opt);
    cleanup=()=>{ctrl.abort();clearTimeout(timer);note.textContent=""};
  }
  let ctrl;
  async function load(url,key,embed=""){
    const seq=++generation;
    const original=g("provider-link");
    original.hidden=!url.startsWith("https://");
    original.href=original.hidden?"":url;
    ctrl?.abort();ctrl=new AbortController();
    if(adaptive){const old=adaptive;adaptive=null;await old.destroy()}
    if(seq!==generation)return;
    movie.pause();movie.removeAttribute("src");movie.load();a=b=null;
    if(localURL&&localURL!==url){URL.revokeObjectURL(localURL);localURL=null}
    g("play-status").textContent="";
    g("embed").replaceChildren();movie.hidden=g("controls").hidden=!!embed;
    g("resolution").hidden=g("audio").hidden=true;
    if(embed){
      const frame=el("iframe");
      frame.referrerPolicy="strict-origin-when-cross-origin";
      frame.src=embed.src;frame.allow="fullscreen; picture-in-picture; encrypted-media; autoplay";
      frame.allowFullscreen=true;frame.title=embed.title;
      g("embed").append(frame);
      g("play-status").textContent="If the provider limits playback or requires login, open the original link.";
      return;
    }
    if(key)memory(movie,key,ctrl.signal);
    if(/\.(m3u8|mpd)(\?|#|$)/i.test(url)&&!(url.includes(".m3u8")&&movie.canPlayType("application/vnd.apple.mpegurl"))){
      if(!window.shaka)await new Promise((resolve,reject)=>{
        const script=el("script");script.src="/shaka.js";script.onload=resolve;script.onerror=()=>reject(Error("Adaptive playback library unavailable."));document.head.append(script);
      });
      if(seq!==generation)return;
      const p=adaptive=new shaka.Player();
      await p.attach(movie);await p.load(url);
      const variants=p.getVariantTracks();
      g("resolution").replaceChildren(new Option("Auto",""),...variants.map(x=>new Option([x.height?x.height+"p":"Audio",x.language,x.label].filter(Boolean).join(" · "),x.id)));
      g("resolution").hidden=false;
      const languages=p.getAudioLanguages();
      g("audio").replaceChildren(...languages.map(x=>new Option(x,x)));g("audio").hidden=languages.length<2;
    }else movie.src=url;
    movie.playbackRate=+val("speed");
    movie.play().catch(()=>g("play-status").textContent="Press play to start. Check URL and browser codec support if playback fails.");
  }
  on("resolution",()=>{
    adaptive.configure({abr:{enabled:!val("resolution")}});
    if(val("resolution"))adaptive.selectVariantTrack(adaptive.getVariantTracks().find(x=>x.id==val("resolution")),true);
  },"change");
  on("audio",()=>adaptive.selectAudioLanguage(val("audio")),"change");
  async function openUrl(){
    const u=http(val("url").trim(),true);
    const host=u.hostname.replace(/^(www|m|music)\./,"");
    const original=g("provider-link");
    original.hidden=false;original.href=u.href;
    if(["youtube.com","youtube-nocookie.com","youtu.be"].includes(host)){
      const id=host==="youtu.be"?u.pathname.split("/")[1]:u.searchParams.get("v")||
        u.pathname.match(/^\/(?:shorts|embed|live|v)\/([\w-]{11})/)?.[1];
      if(!/^[\w-]{11}$/.test(id||""))throw Error("Use a link to a single YouTube video.");
      return load(u.href,id,{src:"https://www.youtube-nocookie.com/embed/"+id,title:"YouTube player"});
    }
    if(["tiktok.com","vt.tiktok.com","vm.tiktok.com"].includes(host)){
      const seq=++generation;
      let id=u.pathname.match(/\/(?:video|embed|v|player\/v1)\/(\d{8,24})(?:\/|\.html|$)/)?.[1];
      if(!id){
        try{id=(await api("/studio/tiktok-player",{url:u.href})).id}
        catch(e){if(seq===generation)g("play-status").textContent=e.message;return}
      }
      if(seq!==generation)return;
      if(!/^\d{8,24}$/.test(id))throw Error("Use the full TikTok video link.");
      return load(u.href,id,{src:"https://www.tiktok.com/player/v1/"+id,title:"TikTok player"});
    }
    const key=crypto.subtle?Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(u.href)))).join("-"):null;
    await load(u.href,key);
  }
  on("url",e=>{if(e.key==="Enter")g("open").click()},"keydown");
  function playFile(id){
    if(!id)throw Error("Choose a playable file.");
    go("player");return load(path(id)+"?inline=true",id);
  }
  on("open",openUrl);
  on("play",()=>playFile(val("video-list")));
  on("local",async()=>{
    const file=g("local").files[0];
    if(file){const u=URL.createObjectURL(file);await load(u,"local-"+file.size+"-"+file.lastModified);localURL=u}
  },"change");
  for(const rate of [.25,.5,.75,1,1.25,1.5,1.75,2,2.5,3])g("speed").add(new Option(rate+"×",rate,false,rate===1));
  on("speed",()=>movie.playbackRate=+val("speed"),"change");
  on("a",()=>{a=movie.currentTime;b=null;g("play-status").textContent="A at "+a.toFixed(1)+" seconds"});
  on("b",()=>{if(a===null||movie.currentTime<=a)throw Error("Set A before B.");b=movie.currentTime;movie.currentTime=a;g("play-status").textContent="Loop "+a.toFixed(1)+" – "+b.toFixed(1)});
  on("clear",()=>{a=b=null;g("play-status").textContent=""});
  movie.addEventListener("timeupdate",()=>{if(b&&movie.currentTime>=b)movie.currentTime=a});
  movie.addEventListener("error",()=>g("play-status").textContent="Cannot play this link. Use a direct media URL or open the original page. Check access and codec support.");
  const seek=seconds=>movie.currentTime=Math.max(0,movie.currentTime+seconds);
  on("back",()=>seek(-10));on("forward",()=>seek(10));
  on("pip",async()=>{if(!movie.requestPictureInPicture)throw Error("Use your browser’s picture-in-picture control.");await movie.requestPictureInPicture()});
  on("wide",()=>document.body.classList.toggle("tf-theatre"));
  on("shot",()=>{
    const c=el("canvas");c.width=movie.videoWidth;c.height=movie.videoHeight;
    try{c.getContext("2d").drawImage(movie,0,0);c.toBlob(blob=>blob&&download(blob,"frame.png"))}
    catch{throw Error("This source does not permit screenshots.")}
  });
  movie.addEventListener("touchend",e=>{
    const at=Date.now();if(at-lastTap<330)seek(e.changedTouches[0].clientX-movie.getBoundingClientRect().left<movie.clientWidth/2?-10:10);lastTap=at;
  });
  document.addEventListener("keydown",e=>{
    if(!["player","subs"].includes(page)||movie.hidden||e.target!==document.body||g("dialog").open)return;
    if(e.code==="Space"){e.preventDefault();if(movie.paused)movie.play().catch(fail);else movie.pause()}
    if(e.code==="ArrowRight"||e.code==="ArrowLeft")seek(e.code==="ArrowRight"?10:-10);
  });
  CaptionStudio.mount({g,on,api,path,download,upload,refresh});
  go("home");
  (async function poll(){
    try{await refresh()}catch(e){if(!data.limit)g("recent").textContent="Waiting for studio connection…"}
    setTimeout(poll,document.hidden?12000:3000);
  })();
  return {go,watch,setMedia,release:()=>cleanup(),async importMedia(id,index,fromTorrent){
    try{await api((fromTorrent?"/studio/copy-completed/":"/studio/import/")+id+"/"+index,{});document.querySelector(".file-picker-backdrop")?.remove();go("tools");await refresh()}catch(e){fail(e)}
  }};
})();
