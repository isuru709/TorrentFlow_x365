"""Mount before TorrentFlow's catch-all static route."""
import asyncio, hashlib, hmac, json, os, re, secrets, shutil, time, io, mimetypes, resource
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Request, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, RedirectResponse
from pydantic import BaseModel,Field
from . import transfers as t,tools,access,drive,file_links,mega_file
from .playback import MIME
from .catalog import Catalog
from .transfers import Job, Problem

router=APIRouter(prefix="/studio")

class Link(BaseModel):
    url:str=Field(max_length=4096)
    delay:int=Field(default=0,ge=0,le=604800)
    priority:int=Field(default=0,ge=0,le=5)
    parallel:bool=False
    rate:int=Field(default=0,ge=0)
    allow_unscanned:bool=False

class Task(BaseModel):
    keys:list[str]=Field(min_length=1,max_length=50)
    op:str
    start:float=Field(default=0,ge=0,le=86400)
    seconds:float=Field(default=30,ge=.1,le=86400)

class Relink(BaseModel):
    new_marker: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/link-browser")
async def link_browser(request:Request, data:Relink):
    # Only move controls the requesting profile already owns.
    old = access.browser(request.headers)
    new = access.browser({"x-tf-edit": data.new_marker})
    if not old or not new:
        raise Problem("Missing browser marker.")
    with t.lock:
        for key, owner in list(access.created.items()):
            if owner == old:
                access.created[key] = new
        for token, info in list(t.shares.items()):
            if info[3] == old:
                t.shares[token] = (*info[:3], new)
    return {"ok":True}


@router.get("/status")
def status():
    with t.lock:
        return dict(jobs=[j.view() for j in reversed(list(t.jobs.values()))],limit=t.LIMIT,used=t.usage(True),direct_bytes=max(0,t.usage()-t.usage(True)),max=t.MAX,
            ttl=t.TTL,reserve=t.RESERVE,uptime=time.time()-t.started,load=round(os.getloadavg()[0],2),
            memory=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,
            cloud=os.getenv("TF_PUBLIC_CLOUD")=="1" and all(os.getenv(x) for x in ("TF_BUCKET","TF_S3_KEY","TF_S3_SECRET")),
            translate=os.getenv("TF_PUBLIC_TRANSLATE")=="1" and bool(os.getenv("TF_TRANSLATE_KEY")))

@router.post("/direct")
def direct(data:Link):
    url=data.url.strip()
    u=t.validate(url)
    try:
        url=file_links.normalize(url)
    except drive.DriveError as e:
        raise Problem(str(e)) from None
    mega = u.hostname.removeprefix("www.") in mega_file.HOSTS
    j=Job(u.hostname,"Direct",mega_file.download if mega else t.direct,data.delay,data.priority)
    j.allow_unscanned=data.allow_unscanned
    j.url=url
    j.parallel=data.parallel and not mega and not url.startswith(drive.DOWNLOAD)
    j.rate=data.rate*1024
    return t.add(j)

@router.post("/action/{key}/{verb}")
def action(key:str,verb:str):
    if key not in t.jobs: raise Problem("Unknown job.")
    return t.action(t.jobs[key],verb)

@router.post("/upload")
async def upload(request:Request):
    # Raw streaming upload. Never accept a user-supplied filesystem path.
    from urllib.parse import unquote
    name=t.clean(unquote(request.headers.get("x-file-name","upload")))
    if Path(name).suffix.lower() not in t.MEDIA: raise Problem("Unsupported extension.")
    j=Job(name,"Upload")
    j.state="uploading"
    t.add(j)
    try:
        with j.part.open("wb") as out:
            async for data in request.stream():
                j.size+=len(data)
                if j.size>t.MAX: raise Problem("Upload too large.")
                t.capacity(len(data))
                await asyncio.to_thread(out.write,data)
        await asyncio.to_thread(j.finish)
        return j.view()
    finally:
        if j.state!="ready":
            j.part.unlink(missing_ok=True)
            t.jobs.pop(j.id,None)

@router.post("/tool")
def tool(data:Task, request:Request):
    resolve = t.asset if data.op in ("archive", "zip") else request.app.state.catalog.resolve
    first = resolve(data.keys[0])
    if data.op in ("join", "embed"):
        if len(data.keys) != 2 or data.keys[0] == data.keys[1]:
            raise Problem("Select two different files.")
        resolve(data.keys[1])
    elif data.op != "zip":
        data.keys = data.keys[:1]
    if data.op=="archive":
        if os.getenv("TF_PUBLIC_CLOUD")!="1": raise Problem("Public archive access is disabled.")
        return t.add(Job(first.name,"Archive",lambda j:tools.archive(j,first.id)))
    if data.op not in tools.types: raise Problem("Unknown tool.")
    name=t.clean(Path(first.name).stem[:32])[:32]+"-"+data.op+"."+tools.types[data.op]
    return t.add(Job(name,"Tool",lambda j:tools.tool(j,data.keys,data.op,data.start,data.seconds,resolve)))

@router.post("/translate")
def translation(lines:list[str]):
    if os.getenv("TF_PUBLIC_TRANSLATE")!="1": raise Problem("Translation is disabled on this public server.")
    return tools.translate(lines)

@router.get("/cloud")
def stored():
    if os.getenv("TF_PUBLIC_CLOUD")!="1": raise Problem("Public archive access is disabled.")
    try:
        response=tools.cloud().list_objects_v2(Bucket=os.environ["TF_BUCKET"],Prefix="torrentflow/",MaxKeys=500)
        return [{"name":x["Key"].split("/")[-1],"size":x["Size"],"key":x["Key"]} for x in response.get("Contents",[])]
    except Exception: raise Problem("Check your private S3 bucket configuration.") from None

@router.get("/cloud/file")
def cloud_file(key:str):
    if os.getenv("TF_PUBLIC_CLOUD")!="1": raise Problem("Public archive access is disabled.")
    if not re.fullmatch(r"torrentflow/[0-9a-f]{24}/[^/]+",key): raise Problem("Unknown object.")
    try:
        link=tools.cloud().generate_presigned_url("get_object",Params={"Bucket":os.environ["TF_BUCKET"],"Key":key,
            "ResponseContentDisposition":"attachment"},ExpiresIn=300)
        return RedirectResponse(link)
    except Exception: raise Problem("Cloud access unavailable.") from None

@router.get("/file/{key}")
def fetch(key:str,inline:bool=False):
    j=t.asset(key)
    mime=MIME.get(Path(j.name).suffix.lower()[1:]) if inline else None
    if inline and j.name.endswith((".jpg",".png",".gif")): mime=mimetypes.guess_type(j.name)[0]
    return FileResponse(j.file,media_type=mime or "application/octet-stream",filename=j.name,
                        content_disposition_type="inline" if mime else "attachment",
                        headers={"Content-Security-Policy":"default-src 'none'; sandbox"})

class Share(BaseModel):
    key:str
    minutes:int=Field(ge=1,le=1440)
    once:bool=True

@router.post("/share")
def share(data:Share, request:Request):
    item=t.asset(data.key)
    token=secrets.token_urlsafe(32)
    with t.lock:
        if len(t.shares)>=100: raise Problem("Revoke existing links first.")
        t.shares[token]=(item.id,min(item.expires,time.time()+60*data.minutes),data.once,
                         access.browser(request.headers))
    return {"token":token}

@router.post("/revoke")
def revoke(request:Request):
    key=access.browser(request.headers)
    with t.lock:
        if key:
            for token,share in list(t.shares.items()):
                if key==share[3]: t.shares.pop(token,None)
    return {"ok":True}

@router.post("/qr")
def qr(text:list[str]):
    if len(text)!=1 or len(text[0])>500: raise Problem("Invalid link.")
    import segno
    out=io.BytesIO()
    segno.make(text[0]).save(out,kind="png",scale=5)
    return Response(out.getvalue(),media_type="image/png")

@router.post("/redeem")
async def redeem(request:Request):
    from urllib.parse import parse_qs
    n=request.headers.get("content-length","")
    if not n.isdigit() or int(n)>2048: raise HTTPException(413)
    data=parse_qs((await request.body()).decode(errors="replace"))
    token=data.get("token",[""])[0]
    with t.lock:
        info=t.shares.get(token)
        if not info or info[1]<=time.time(): raise HTTPException(410,"Expired link.")
        if info[2]: t.shares.pop(token,None)
        return fetch(info[0],False)

class CleanupRequest(BaseModel):
    include_ready: bool = False
    keys: Optional[list[str]] = None


def install(app,media,torrents=None,torrent_root=None):
    from .storage import cleanup

    @app.post("/studio/cleanup")
    async def clean_files(request:Request, data:CleanupRequest):
        return cleanup(media, access.browser(request.headers), data.include_ready,
                       None if data.keys is None else set(data.keys))

    @app.post("/studio/dismiss/{key}")
    async def dismiss_error(key:str, request:Request):
        # A failed row with no published output can be dismissed on either domain.
        job = media.completed_jobs.get(key) if media else None
        if not job or job.state not in ("error","cancelled") or key in media.jobs or key in media.completed_files:
            raise Problem("Only failed or cancelled media without a result can be dismissed.")
        from .storage import media_paths
        paths = media_paths(job)
        if paths is None or paths[1]:
            raise Problem("Partial files remain. Use Settings → Clean server in the browser profile that started this job.")
        if paths[0].exists():
            try:
                paths[0].rmdir()
            except OSError:
                raise Problem("The media folder is still in use.")
        media.completed_jobs.pop(key,None)
        access.created.pop(key,None)
        media._save_state()
        return {"success":True}

    @app.post("/studio/tiktok-player")
    def tiktok_player(data:Link):
        from media_engine.tiktok_links import prepare, canonical, SHORT
        if not canonical(data.url) and not SHORT.fullmatch(data.url.split("?")[0].split("#")[0]):
            raise Problem("Use a TikTok video or share link.")
        try:
            url, _ = prepare(data.url)
        except ValueError:
            url = ""
        if not canonical(url):
            raise Problem("Open TikTok and copy the full @user/video link.")
        return {"id":url.rsplit("/",1)[-1]}

    catalog = app.state.catalog = Catalog(media, torrents, torrent_root)

    @app.get("/studio/sources")
    def sources():
        return list(catalog.list())

    @app.get("/studio/source/{ref}")
    def source_file(ref:str):
        if ":" not in ref:
            raise Problem("Choose a completed download.")
        item = catalog.resolve(ref)
        ext = item.file.suffix.lower()[1:]
        mime = MIME.get(ext)
        if ext in ("srt", "vtt") and item.size <= 4194304:
            mime = "text/plain"
        if not mime:
            raise Problem("Unsupported playback file or captions larger than 4 MB.")
        return FileResponse(item.file, media_type=mime, headers={
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox"})

    app.add_middleware(access.Public)
    app.include_router(router)

    @app.exception_handler(Problem)
    async def problem(request,exc):
        return JSONResponse({"detail":str(exc)},status_code=400)

    @app.get("/s")
    def receive():
        return HTMLResponse("""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        <body style="background:#101929;color:white;font:18px system-ui;padding:10%"><h1>TorrentFlow</h1>
        <form method="post" action="/studio/redeem"><input type="hidden" id="token" name="token">

        <button>Download shared file</button></form>
        <script>document.getElementById('token').value=location.hash.slice(1)</script></body>""",
        headers={"Referrer-Policy":"no-referrer","Cache-Control":"no-store"})

    @app.post("/studio/copy-completed/{key}/{index}")
    def copy_completed(key:str,index:int):
        if not torrents or key not in torrents.completed_files or key in torrents.torrents:
            raise Problem("Wait for the torrent to finish before copying a video.")
        f=next((x for x in torrents.completed_files[key].get("files",[]) if x["index"]==index),None)
        if not f or f.get("media_type") not in ("video","audio","subtitle"):
            raise Problem("Select a completed video, audio file or subtitle.")
        path=Path(f["absolute_path"])
        src=path.resolve()
        if (not src.is_relative_to(Path(torrent_root).resolve()) or path.is_symlink()
                or not src.is_file() or src.stat().st_size!=f["size"] or f["size"]>t.MAX):
            raise Problem("Check the completed file and studio size limit.")
        def copy(j):
            t.capacity(f["size"])
            with src.open("rb") as original, j.part.open("wb") as output:
                while block:=original.read(262144):
                    j.check()
                    output.write(block)
                    j.size+=len(block)
            if j.size!=f["size"]: raise Problem("File changed during the copy.")
        return t.add(Job(src.name,"Import",copy))

    @app.post("/studio/import/{key}/{index}")
    def copy_media(key:str,index:int):
        if not media or key not in media.completed_files: raise Problem("Media unavailable.")
        entry=media.completed_files[key]
        f=next((x for x in entry["files"] if x["index"]==index),None)
        if not f: raise Problem("File unavailable.")
        src=Path(f["absolute_path"]).resolve()
        from media_routes import DOWNLOAD_DIR
        if src.parent!=(DOWNLOAD_DIR/key).resolve() or not src.is_file() or src.stat().st_size>t.MAX:
            raise Problem("Cannot import this file. Check availability and size.")
        def copy(j):
            t.capacity(src.stat().st_size)
            shutil.copyfile(src,j.part)
        return t.add(Job(f["relative_path"],"Import",copy))

class Captions(BaseModel):
    url:str=Field(max_length=4096)
    lang:str=Field(pattern=r"^[A-Za-z0-9_-]{1,24}$")
    auto:bool=False

def caption_job(job,data):
    from yt_dlp import YoutubeDL
    from media_engine.ytdlp_source import YtDlpSource
    import tempfile
    t.validate(data.url)
    t.capacity(8388608)
    with tempfile.TemporaryDirectory(dir=t.ROOT) as tmp:
        options=YtDlpSource._base_opts()
        options.update(skip_download=True,noplaylist=True,playlistend=1,quiet=True,
            writesubtitles=not data.auto,writeautomaticsub=data.auto,
            subtitleslangs=[data.lang],subtitlesformat="vtt/srt/best",
            outtmpl=tmp+"/caption.%(ext)s",max_filesize=8388608,
            postprocessors=[{"key":"FFmpegSubtitlesConvertor","format":"vtt"}])
        with YoutubeDL(options) as ydl:
            ydl.extract_info(data.url,download=True)
        match=next(Path(tmp).glob("caption.*.vtt"),None)
        if not match or match.stat().st_size>8388608: raise Problem("No matching captions. Check language and automatic captions.")
        shutil.copyfile(match,job.part)

@router.post("/captions")
def captions(data:Captions):
    return t.add(Job("captions-"+data.lang+".vtt","Captions",lambda j:caption_job(j,data)))
