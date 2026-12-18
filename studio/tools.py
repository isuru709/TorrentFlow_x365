"""Restricted media commands. No user-supplied command lines or output paths."""
import html, json, math, os, re, shutil, subprocess, tempfile, time, zipfile
from pathlib import Path
import httpx
from . import transfers as t
from .transfers import Problem

types={"mp4":"mp4","remux":"mp4","compress":"mp4","trim":"mkv","join":"mkv",
       "mute":"mkv","embed":"mkv","thumb":"jpg","gif":"gif","inspect":"json",
       "speech":"json","srt":"srt","vtt":"vtt","ass":"ass","txt":"txt",
       "mp3":"mp3","aac":"m4a","flac":"flac","wav":"wav","opus":"opus","zip":"zip"}
formats="mov,matroska,webm,avi,mp3,ogg,wav,flac,aac,srt,webvtt,ass,gif,mp4,m4a,3gp,3g2,mj2"
def source(j):
    if Path(j.name).suffix.lower() not in t.MEDIA-{".txt",".json",".zip",".jpg",".png"}:
        raise Problem("Select a supported media or subtitle file.")
    return ["-protocol_whitelist","file","-format_whitelist",formats,"-i",str(j.file)]

def child(j,args,capture=False):
    with tempfile.TemporaryFile() as log:
        proc=subprocess.Popen(["nice","-n","12",*args],stdin=subprocess.DEVNULL,
                              stdout=log if capture else subprocess.DEVNULL,stderr=subprocess.DEVNULL if capture else log,
                              env={"PATH":os.environ["PATH"],"LC_ALL":"C.UTF-8"})
        try:
            deadline=time.monotonic()+900
            while proc.poll() is None:
                j.check()
                if time.monotonic()>deadline: raise Problem("Processing exceeded 15 minutes.")
                if j.part.exists():
                    j.size=j.part.stat().st_size
                    if j.size>t.MAX: raise Problem("Output too large.")
                if log.tell()>8388608: raise Problem("Too much diagnostic data.")
                t.capacity(0)
                time.sleep(.25)
            if proc.returncode: raise Problem("Unsupported input, missing stream or incompatible codecs.")
            log.seek(0)
            return log.read(8388608).decode("utf8","replace")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

def combine(j,items):
    if sum(x.size for x in items)>t.MAX: raise Problem("Selection exceeds the ZIP limit.")
    t.capacity(sum(x.size for x in items))
    with zipfile.ZipFile(j.part,'w') as z:
        for i,item in enumerate(items):
            with z.open(f"{i+1:03} - {item.name}",'w') as out, item.file.open("rb") as f:
                while block:=f.read(262144):
                    j.check()
                    out.write(block)
                    j.size+=len(block)

def tool(j,keys,op,start,seconds,resolve=t.asset):
    items=[resolve(k) for k in keys]
    if op=="zip": return combine(j,items)
    inp=source(items[0])
    if op=="inspect":
        result=child(j,["ffprobe","-v","error","-show_entries",
            "format=duration,size,bit_rate,format_name:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,sample_rate",
            "-of","json",*inp],True)
        j.part.write_text(json.dumps(json.loads(result),indent=2))
        return
    args=["ffmpeg","-nostdin","-hide_banner","-nostats","-loglevel","info" if op=="speech" else "error",
          "-threads","1","-filter_threads","1"]
    if op in ("trim","thumb","gif"): args+=["-ss",str(start)]
    args+=inp
    if op=="speech":
        result=child(j,args+["-t","10800","-vn","-af","silencedetect=noise=-35dB:d=0.22","-f","null","-"])
        starts=[float(x) for x in re.findall(r"silence_end: ([\d.]+)",result)]
        if len(starts)<3: raise Problem("Too few speech boundaries. Use manual alignment.")
        j.part.write_text(json.dumps({"starts":starts}))
        return
    if op in ("join","embed"):
        if len(items)<2: raise Problem("Select a second file.")
        args+=source(items[1])
    options={
        "mp4":["-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart"],
        "compress":["-vf","scale='min(1280,iw)':-2","-c:v","libx264","-crf","28","-preset","veryfast","-c:a","aac","-b:a","96k","-movflags","+faststart"],
        "remux":["-c","copy","-movflags","+faststart"],
        "trim":["-t",str(seconds),"-c","copy"],
        "mute":["-map","0:v:0","-an","-c:v","copy"],
        "join":["-map","0:v:0","-map","1:a:0","-c","copy","-shortest"],
        "embed":["-map","0:v:0","-map","0:a?","-map","1:s:0","-c","copy","-c:s","srt"],
        "thumb":["-frames:v","1","-update","1"],
        "gif":["-t",str(min(15,seconds)),"-vf","fps=10,scale=480:-2"],
        "srt":["-map","0:s:0","-c:s","srt"],"ass":["-map","0:s:0","-c:s","ass"],
        "vtt":["-map","0:s:0","-c:s","webvtt"],"txt":["-map","0:s:0","-c:s","srt","-f","srt"]}
    for kind,codec in {"mp3":"libmp3lame","aac":"aac","flac":"flac","wav":"pcm_s16le","opus":"libopus"}.items():
        options[kind]=["-map","0:a:0","-vn","-c:a",codec]
    # A generated extension lets FFmpeg choose the correct muxer.
    temp=j.part.with_suffix("."+types[op])
    try:
        t.capacity(min(items[0].size,t.MAX))
        command=args+options[op]+["-threads","1","-fs",str(t.MAX+1),str(temp)]
        original=j.part
        try:
            j.part=temp
            child(j,command)
        finally:
            j.part=original
        if temp.stat().st_size>=t.MAX: raise Problem("Output reached the size limit.")
        if op=="txt":
            if temp.stat().st_size>4194304: raise Problem("Subtitle too large.")
            temp.write_text('\n'.join(x for x in temp.read_text().splitlines() if not x.isdigit() and '-->' not in x))
        temp.rename(j.part)
    finally: temp.unlink(missing_ok=True)

def archive(j,key):
    import boto3
    from boto3.s3.transfer import TransferConfig
    item=t.asset(key)
    name="torrentflow/"+item.id+"/"+item.name
    client=cloud()
    client.upload_file(str(item.file),os.environ["TF_BUCKET"],name,
        Config=TransferConfig(use_threads=False),Callback=lambda n:j.check())
    j.message="Saved to "+name

def cloud():
    import boto3
    return boto3.client("s3",endpoint_url=os.getenv("TF_S3_ENDPOINT") or None,
        region_name=os.getenv("TF_S3_REGION","us-east-1"),
        aws_access_key_id=os.environ["TF_S3_KEY"],aws_secret_access_key=os.environ["TF_S3_SECRET"])

def translate(lines):
    key=os.getenv("TF_TRANSLATE_KEY")
    if not key: raise Problem("Set TF_TRANSLATE_KEY to enable Cloud Translation.")
    if not 1<=len(lines)<=60 or sum(map(len,lines))>5000: raise Problem("Use smaller translation batches.")
    try:
        r=httpx.post("https://translation.googleapis.com/language/translate/v2",
            headers={"X-Goog-Api-Key":key},json={"q":lines,"source":"en","target":"si","format":"text"},timeout=20)
        r.raise_for_status()
        return [html.unescape(x["translatedText"]) for x in r.json()["data"]["translations"]]
    except Exception:
        raise Problem("Translation failed. Check API access, quota and billing.") from None
