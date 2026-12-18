"""Single low-priority work queue and isolated, temporary asset directory."""
import hashlib, http.client, ipaddress, os, re, secrets, shutil, socket, ssl
import tempfile, threading, time, mimetypes, zipfile
from email.message import Message
from . import drive
from pathlib import Path
from urllib.parse import urlsplit, urljoin, unquote, quote

ROOT=Path(tempfile.mkdtemp(prefix="tf-studio-"))
MAX=max(16,min(4096,int(os.getenv("TF_FILE_MB","512"))))*1048576
LIMIT=max(MAX,int(os.getenv("TF_STORAGE_MB","1536"))*1048576)
RESERVE=max(256,int(os.getenv("TF_RESERVE_MB","768")))*1048576
TTL=max(1,min(72,int(os.getenv("TF_EXPIRY_HOURS","6"))))*3600
jobs={}
lock=threading.RLock()
worker=None
started=time.time()
shares={}
MEDIA={".mov",".m4v",".mp4",".webm",".mkv",".avi",".wav",".mp3",".m4a",".aac",".ogg",".opus",".flac",".gif",".srt",".vtt",".ass",".txt",".jpg",".png",".json",".zip",".mka"}
class Stop(Exception): pass
class Problem(Exception): pass

def clean(name):
    name=re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]',"_",name)
    return name.encode()[:175].decode("utf8","ignore").strip(". ") or "download"

def usage(exclude_direct=False):
    excluded = {p for j in list(jobs.values()) if j.kind=="Direct" for p in (j.file,j.part)} if exclude_direct else set()
    total=0
    for p in ROOT.glob("*"):
        try:
            if p not in excluded and p.is_file(): total+=p.stat().st_size
        except FileNotFoundError:
            continue
    return total

def capacity(n):
    with lock:
        if n<0 or usage(True)+n>LIMIT or shutil.disk_usage(ROOT).free<RESERVE+n:
            raise Problem("Studio limit or free-space reserve reached.")

def asset(key):
    j=jobs.get(key)
    if not j or j.state!="ready" or not j.file.is_file():
        raise Problem("File unavailable or expired.")
    return j

def public_ip(ip):
    addr=ipaddress.ip_address(ip)
    if addr.version==6 and (addr not in ipaddress.ip_network("2000::/3") or addr.sixtofour or addr.teredo):
        return False
    return addr.is_global and not addr.is_multicast and not addr.is_reserved and ip!="168.63.129.16"

def validate(url):
    if len(url)>4096 or re.search(r"[\x00-\x20\\]",url):
        raise Problem("Invalid link. Encode spaces in the URL.")
    try:
        u=urlsplit(url)
        if u.scheme not in ("http","https") or u.username is not None or not u.hostname or u.port not in (None,443 if u.scheme=="https" else 80):
            raise Problem("Use public HTTP or HTTPS on the standard port.")
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}",u.hostname) or u.hostname.endswith((".local",".internal",".localhost",".lan",".home",".onion")):
            raise Problem("Use a public domain name.")
        return u
    except ValueError:
        raise Problem("Invalid URL.") from None

def request(url,offset,validator):
    for _ in range(6):
        u=validate(url)
        secure=u.scheme=="https"
        port=443 if secure else 80
        answers=socket.getaddrinfo(u.hostname,port,type=socket.SOCK_STREAM)
        if not answers or not all(public_ip(a[4][0]) for a in answers):
            raise Problem("Non-public destination rejected.")
        conn=(http.client.HTTPSConnection if secure else http.client.HTTPConnection)(u.hostname,port,timeout=15)
        def pinned(*args,**kwargs):
            for fam,typ,proto,_,addr in answers:
                s=socket.socket(fam,typ,proto)
                try:
                    s.settimeout(15)
                    s.connect(addr)
                    return s
                except OSError:
                    s.close()
            raise OSError("Unreachable host")
        conn._create_connection=pinned
        headers={"User-Agent":"TorrentFlow/1.0","Accept-Encoding":"identity"}
        if offset and validator:
            headers.update({"Range":f"bytes={offset}-","If-Range":validator})
        target=quote(u.path or "/",safe="/%:@!$&'()*+,;=-._~")
        if u.query:
            target+="?"+quote(u.query,safe="%:@!$&'()*+,;=-._~/?")
        try:
            conn.request("GET",target,headers=headers)
            resp=conn.getresponse()
            if resp.status not in (301,302,303,307,308):
                return conn,resp,u
            new=urljoin(url,resp.getheader("Location",""))
            if secure and validate(new).scheme!="https":
                raise Problem("Insecure redirect rejected.")
            url=new
        except Exception:
            conn.close()
            raise
        conn.close()
    raise Problem("Too many redirects.")

def direct_capacity(n):
    if n < 0 or shutil.disk_usage(ROOT).free < RESERVE+n:
        raise Problem("Not enough server space after reserving free disk for other downloads.")


def direct_response(j,offset):
    url = j.url
    if urlsplit(url).hostname != drive.HOST:
        from . import file_links
        return file_links.response(j,offset)
    for attempt in range(2):
        c,r,u = request(url,offset,j.tag)
        try:
            if r.status in (403,404,429) or u.hostname=="accounts.google.com":
                raise Problem("Drive denied this request. Check public access, download permissions and quota.")
            if not r.getheader("Content-Type","").lower().startswith("text/html"):
                return c,r,u
            if attempt or u.hostname != drive.HOST:
                raise Problem("Drive requires sign-in or declined the download. Check sharing and quota.")
            url = drive.confirmation(j.url,r.read(524288).decode("utf8","replace"),j.allow_unscanned)
        except drive.DriveError as e:
            raise Problem(str(e)) from None
        finally:
            if r.status not in (200,206) or r.getheader("Content-Type","").lower().startswith("text/html") or u.hostname=="accounts.google.com":
                c.close()


def parallel(j,first):
    """Optional two-stream fetch. Require a strong validator and exact byte ranges."""
    from concurrent.futures import ThreadPoolExecutor
    half=j.total//2
    c,r,_=request(j.url,half,j.tag)
    try:
        if (r.status!=206 or r.getheader("ETag")!=j.tag or
                r.getheader("Content-Range")!=f"bytes {half}-{j.total-1}/{j.total}"):
            return False
        counts=[0,0]
        start=time.monotonic()
        abort=threading.Event()
        # Only a contiguous prefix may survive for later resumption.
        def read_segment(source,index,size):
            try:
                with j.part.open("r+b",buffering=0) as out:
                    out.seek(index*half)
                    while counts[index]<size and not abort.is_set():
                        j.check()
                        chunk=source.read(min(256*1024,size-counts[index]))
                        if not chunk: raise OSError("Interrupted")
                        if out.write(chunk)!=len(chunk): raise OSError("Write incomplete")
                        counts[index]+=len(chunk)
                        j.size=sum(counts)
                        j.speed=j.size/max(.1,time.monotonic()-start)
                        if counts[index]%4194304==0: direct_capacity(524288)
            except Exception:
                abort.set()
                raise
        j.part.touch()
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(read_segment,first,0,half),pool.submit(read_segment,r,1,j.total-half)]
                for f in futures: f.result()
            j.size=sum(counts)
            return True
        except Exception:
            with j.part.open("r+b") as out: out.truncate(counts[0])
            j.size=counts[0]
            raise
    finally:
        c.close()

def direct(j):
    offset=j.part.stat().st_size if j.part.exists() and j.tag else 0
    c,r,u=direct_response(j,offset)
    try:
        if r.status in (429,500,502,503,504):
            raise OSError("Temporary failure")
        if r.status==416 and offset:
            j.tag=None
            raise OSError("Changed file")
        if r.status not in (200,206):
            raise Problem(f"Source returned HTTP {r.status}.")
        if r.getheader("Content-Encoding","identity").lower()!="identity":
            raise Problem("The source requires a compressed transport.")
        from .file_links import is_page
        if is_page(r):
            raise Problem("The provider returned a web page. Use a public download link.")
        etag=r.getheader("ETag","")
        tag=etag if etag.startswith('"') else r.getheader("Last-Modified")
        length=int(r.getheader("Content-Length") or 0)
        if r.status==206:
            m=re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",r.getheader("Content-Range",""))
            if not offset or not m or int(m[1])!=offset or int(m[2])+1!=int(m[3]) or tag!=j.tag:
                j.tag=None
                raise OSError("Range mismatch")
            j.total=int(m[3])
        else:
            offset=0
            j.total=length
            j.part.unlink(missing_ok=True)
        direct_capacity(max(0,j.total-offset))
        j.tag=tag
        msg=Message()
        msg["Content-Disposition"]=r.getheader("Content-Disposition","")
        j.name=clean(msg.get_filename() or unquote(u.path.split("/")[-1]) or "download")
        if (j.parallel and u.geturl()==j.url and not offset and not j.rate and j.total>=16*1048576 and etag.startswith('"')
                and r.getheader("Accept-Ranges","").lower()=="bytes" and parallel(j,r)):
            return
        j.size=offset
        stamp=time.monotonic()
        with j.part.open("ab" if offset else "wb") as out:
            while True:
                j.check()
                data=r.read(256*1024)
                if not data: break
                direct_capacity(len(data))
                out.write(data)
                j.size+=len(data)
                elapsed=time.monotonic()-stamp
                j.speed=(j.size-offset)/max(.1,elapsed)
                if j.speed>j.rate>0:
                    j.sleep((j.size-offset)/j.rate-elapsed)
        if j.total and j.size!=j.total:
            raise OSError("Interrupted")
        if not j.size:
            raise Problem("Empty response.")
    finally:
        c.close()

class Job:
    def __init__(self,name,kind,run=None,delay=0,priority=0):
        self.id=secrets.token_hex(12)
        self.name=clean(name)
        self.kind=kind
        self.run=run
        self.created=time.time()
        self.due=self.created+delay
        self.priority=priority
        self.state="queued"
        self.part=ROOT/(self.id+".part")
        self.file=ROOT/self.id
        self.message=self.digest=self.url=self.action=""
        self.size=self.total=self.speed=self.rate=self.expires=0
        self.allow_unscanned=False
        self.parallel=False
        self.tag=None

    def check(self):
        if self.action:
            raise Stop()

    def sleep(self,seconds):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            self.check()
            time.sleep(.1)

    def finish(self):
        self.size=self.part.stat().st_size
        if self.size<=0 or (self.kind!="Direct" and self.size>MAX):
            raise Problem("No usable output, or file too large.")
        sha=hashlib.sha256()
        with self.part.open("rb") as f:
            for block in iter(lambda:f.read(1024*1024),b""):
                self.check()
                sha.update(block)
        with lock:
            self.check()
            self.digest=sha.hexdigest()
            self.part.rename(self.file)
            self.expires=time.time()+TTL
            if self.kind=="Direct" and self.url and "#" in self.url:
                # Do not keep fragment keys after the job has been verified.
                self.url=""
            self.state="ready"
            self.message=""

    def view(self):
        return {k:getattr(self,k) for k in ("id","name","kind","created","due","state","message","size","total","speed","expires","digest","priority")}

    def remove(self):
        if self.state in ("running","uploading"):
            raise Problem("Cancel or wait for this job first.")
        self.file.unlink(missing_ok=True)
        self.part.unlink(missing_ok=True)
        self.state="removed"
        self.url=""
        self.run=None

def loop():
    while True:
        with lock:
            now=time.time()
            for key,j in list(jobs.items()):
                if j.expires and j.expires<=now and j.state not in ("running","uploading","removed","queued"):
                    j.remove()
                if j.state in ("removed","cancelled","archived") and j.created<now-86400:
                    jobs.pop(key,None)
            for token,info in list(shares.items()):
                if info[1]<=now: shares.pop(token,None)
            j=min((a for a in jobs.values() if a.state=="queued" and a.due<=now),
                  key=lambda a:(-a.priority,a.due),default=None)
            if j: j.state="running"
        if not j:
            time.sleep(.6)
            continue
        try:
            for attempt in range(3):
                try:
                    j.check()
                    j.run(j)
                    break
                except (OSError,http.client.HTTPException):
                    if j.kind!="Direct" or attempt==2: raise
                    j.message="Retrying source…"
                    j.sleep(2**(attempt+1))
            if j.kind=="Archive":
                j.state="archived"
            else:
                j.finish()
        except Stop:
            j.state="paused" if j.action=="pause" else "cancelled"
        except Exception as exc:
            j.message=str(exc) if isinstance(exc,Problem) else (
                "Transfer interrupted. Check provider availability and disk space, then retry."
                if j.kind=="Direct" else "Operation failed. Check the source, storage and format.")
            j.state="failed"
        finally:
            j.speed=0
            if j.state!="ready": j.expires=time.time()+TTL
            if j.state=="cancelled" or (j.kind!="Direct" and j.state!="ready"):
                j.part.unlink(missing_ok=True)

def add(j):
    global worker
    with lock:
        if len(jobs)>=500 or sum(a.state in ("queued","running","paused","uploading") for a in jobs.values())>=30:
            raise Problem("Queue full. Remove unused jobs.")
        if j.url and any(a.url==j.url and a.state in ("queued","running","ready","paused") for a in jobs.values()):
            raise Problem("Link already in the queue or ready.")
        jobs[j.id]=j
        if worker is None or not worker.is_alive():
            worker=threading.Thread(target=loop,daemon=True)
            worker.start()
    return j.view()

def action(j,verb):
    with lock:
        if verb=="remove":
            j.remove()
            jobs.pop(j.id,None)
        elif verb=="cancel" and j.state in ("running","queued","paused"):
            j.action="cancel"
            if j.state!="running":
                j.state="cancelled"
                j.part.unlink(missing_ok=True)
        elif verb=="pause" and j.kind=="Direct" and j.state in ("running","queued"):
            j.action="pause"
            if j.state=="queued":
                j.state="paused"
                j.expires=time.time()+TTL
        elif verb=="retry" and j.state in ("paused","failed","cancelled") and j.run:
            j.action=j.message=""
            j.due=time.time()
            j.expires=0
            j.state="queued"
        elif verb=="first" and j.state=="queued":
            j.priority=max(x.priority for x in jobs.values())+1
        else: raise Problem("Job state changed. Refresh and retry.")
        return j.view()
