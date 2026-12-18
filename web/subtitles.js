"use strict";
const CaptionStudio = (() => {
  const time = s => s.replace(",",".").split(":").reduce((n,x)=>n*60+Number(x),0);
  function parse(text) {
    if(text.length>4000000) throw Error("Subtitle file is too large.");
    const result=[];
    for (const block of text.replace(/\r/g,"").trim().split(/\n[ \t]*\n/)) {
      const lines=block.split("\n"), i=lines.findIndex(s=>s.includes("-->"));
      if(i<0) continue;
      const m=lines[i].match(/^\s*([\d:,\.]+)\s*-->\s*([\d:,\.]+)/);
      if(!m) continue;
      const a=time(m[1]),b=time(m[2]);
      if(a>=0&&b>a&&b<864000) result.push({a,b,text:lines.slice(i+1).join("\n"),si:""});
    }
    if(!result.length || result.length>20000) throw Error("Use a valid SRT or WebVTT file with up to 20,000 cues.");
    return result;
  }
  function stamp(x,vtt) {
    let ms=Math.max(0,Math.round(1000*x));
    const p=n=>String(n).padStart(2,"0");
    return p(Math.floor(ms/3600000))+":"+p(Math.floor(ms/60000)%60)+":"+p(Math.floor(ms/1000)%60)+(vtt?".":",")+String(ms%1000).padStart(3,"0");
  }
  function build(cues,scale,delay,mode,ext) {
    if(!Number.isFinite(delay)||!Number.isFinite(scale)||scale<=0) throw Error("Check the timing values.");
    const v=ext==="vtt";
    let rows=[];
    for(const c of cues) {
      let a=c.a*scale+delay,b=c.b*scale+delay;
      if(b<=0) continue;
      const text=mode==="both" ? [c.text,c.si].filter(Boolean).join("\n") : mode==="si" ? c.si||c.text : c.text;
      rows.push(ext==="txt"?text:(v?"":(rows.length+1)+"\n")+stamp(a,v)+" --> "+stamp(b,v)+"\n"+text);
    }
    return (v?"WEBVTT\n\n":"")+rows.join("\n\n")+"\n";
  }
  function align(cues,starts,scale) {
    if(!Array.isArray(starts)||starts.length>100000||starts.length<3||cues.length<3) throw Error("Select a speech analysis JSON file and at least three cues.");
    const bins=new Map();
    let used=0;
    for(const c of cues.slice(0,1200)){
      const at=c.a*scale;
      let lo=0,hi=starts.length;
      while(lo<hi){const i=(lo+hi)>>1; if(starts[i]<at-25)lo=i+1;else hi=i}
      for(let k=lo;k<Math.min(starts.length,lo+240)&&starts[k]<at+25;k++){
        const slot=Math.round((starts[k]-at)*10);
        for(const d of [-1,0,1]) bins.set(slot+d,(bins.get(slot+d)||0)+(d?1:2));
        used++;
      }
    }
    const best=[...bins].sort((a,b)=>b[1]-a[1])[0];
    if(!used || !best || best[1]<6) throw Error("No reliable match within 25 seconds.");
    return best[0]*100;
  }
  function mount({g,on,api,download,upload,refresh}) {
    let cues=[],track,anchor;
    const video=g("video"), value=id=>g(id).value;
    function exportText(ext){
      if(!cues.length) throw Error("Load captions first.");
      return build(cues,+value("scale"),+value("offset")/1000,value("language"),ext);
    }
    function render() {
      if(!cues.length)return;
      if(track){URL.revokeObjectURL(track.src); track.remove()}
      track=document.createElement("track");
      track.kind="subtitles";track.label="Studio";track.srclang=value("language")==="si"?"si":"en";
      track.default=true;
      track.src=URL.createObjectURL(new Blob([exportText("vtt")],{type:"text/vtt"}));
      video.append(track);track.track.mode="showing";
      g("sub-status").textContent=cues.length+" cues · "+value("offset")+" ms · ×"+value("scale");
    }
    function select() {
      const c=cues[+value("cue")];
      if(c){g("original").value=c.text;g("si").value=c.si}
    }
    function reset(){g("offset").value=0;g("scale").value=1;anchor=null;render()}
    function load(text) {
      cues=parse(text);
      g("cue").replaceChildren(...cues.map((c,i)=>new Option(stamp(c.a,true)+"  "+c.text.slice(0,45),i)));
      select();reset();
    }
    on("sub",async()=>{const f=g("sub").files[0];if(f)load(await f.text())},"change");
    on("load-sub",async()=>load(await api("/studio/file/"+value("sub-list"),null,"text")));
    on("cue",select,"change");
    for(const key of ["offset","scale","language"]) on(key,render,"change");
    for(const sign of [-1,1])on(sign<0?"minus":"plus",()=>{g("offset").value=+value("offset")+sign*100;render()});
    on("fps",()=>{g("scale").value=.95904;render()});on("reset",reset);
    on("mark",()=>{anchor=[cues[+value("cue")].a,video.currentTime];g("sub-status").textContent="First point marked. Select another line and seek to its dialogue."});
    on("fit",()=>{
      if(!anchor) throw Error("Mark the first point.");
      const ratio=(video.currentTime-anchor[1])/(cues[+value("cue")].a-anchor[0]);
      if(!(ratio>0&&ratio<10))throw Error("Choose distinct points in order.");
      g("scale").value=ratio.toFixed(7);g("offset").value=Math.round((anchor[1]-ratio*anchor[0])*1000);render();
    });
    on("auto",async()=>{
      const obj=JSON.parse(await api("/studio/file/"+value("speech-list"),null,"text"));
      g("offset").value=align(cues,obj.starts,+value("scale"));render();
    });
    on("savecue",()=>{
      let i=+value("cue");
      if(!cues[i])throw Error("Load a subtitle file.");
      cues[i].text=value("original");cues[i].si=value("si");
      g("cue").options[i].text=stamp(cues[i].a,true)+" "+cues[i].text.slice(0,45);render();
    });
    on("translate",async()=>{
      if(!cues.length||!confirm("Send the caption text to Google Cloud Translation? Your configured account may incur charges."))return;
      for(let i=0;i<cues.length;){
        let end=i,chars=0;
        while(end<cues.length&&end<i+60&&chars+cues[end].text.length<=5000)chars+=cues[end++].text.length;
        if(end===i)throw Error("Shorten the selected cue.");
        const result=await api("/studio/translate",cues.slice(i,end).map(c=>c.text));
        result.forEach((s,k)=>cues[i+k].si=s);i=end;
        g("sub-status").textContent=i+" / "+cues.length+" translated";
      }
      g("language").value="both";select();render();
    });
    for(const ext of ["txt","vtt","srt"])on(ext,()=>download(new Blob([exportText(ext)],{type:"text/plain"}),"captions."+ext));
    on("stash",async()=>{await upload(new File([exportText("vtt")],"captions.vtt"));await refresh();showNotification("Captions available in Media tools","success")});
  }
  return {parse,build,align,mount};
})();
