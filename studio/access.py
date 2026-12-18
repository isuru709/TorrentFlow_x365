"""Single-owner sessions for one worker, including authenticated WebSocket handshakes."""
import os, time, base64, hmac, hashlib, secrets, struct
from collections import deque
from urllib.parse import urlsplit, parse_qs
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response, RedirectResponse, JSONResponse
from starlette.websockets import WebSocket
from pathlib import Path

sessions = {}
attempts = deque()
last_otp = -1
name = "tf_owner"
password = os.getenv("TF_OWNER_HASH","").strip().lower()
otp = os.getenv("TF_TOTP_SECRET","").strip().replace(" ","").upper()


def verify_otp(code, now):
    global last_otp
    if not otp:
        return True
    try:
        key = base64.b32decode(otp+'='*(-len(otp)%8))
        for i in range(int(now//30)-1,int(now//30)+2):
            digest = hmac.digest(key,struct.pack(">Q",i),"sha1")
            offset = digest[-1]&15
            n = (int.from_bytes(digest[offset:offset+4],"big") & 0x7fffffff)%1000000
            if i>last_otp and hmac.compare_digest(f"{n:06d}",code):
                last_otp=i
                return True
    except (ValueError,TypeError):
        pass
    return False


def login(message=""):
    return HTMLResponse((Path(__file__).with_name("login.html")).read_text().replace("{{message}}",message),
                        headers={"Cache-Control":"no-store","X-Frame-Options":"DENY","Referrer-Policy":"no-referrer"})


class Owner:
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        kind=scope["type"]
        if kind not in ("http","websocket"):
            return await self.app(scope,receive,send)
        ws=kind=="websocket"
        r=WebSocket(scope,receive,send) if ws else Request(scope,receive)
        path=scope["path"]
        origin=r.headers.get("origin","")
        host=r.headers.get("host","")
        local=host.partition(":")[0] in ("localhost","127.0.0.1") and not os.getenv("DYNO")
        same=origin=="https://"+host or (local and origin=="http://"+host)
        token=r.cookies.get(name,"")
        now=time.time()
        for k,v in list(sessions.items()):
            if v<=now:
                sessions.pop(k,None)
        if ws:
            if token not in sessions or not same:
                return await send({"type":"websocket.close","code":1008})
            async def outgoing(event):
                if event["type"]=="websocket.send" and sessions.get(token,0)<=time.time():
                    await send({"type":"websocket.close","code":1008})
                    raise RuntimeError("Session expired")
                await send(event)
            return await self.app(scope,receive,outgoing)
        post=r.method not in ("GET","HEAD")
        if path=="/health" and not post and token not in sessions:
            res=JSONResponse({"status":"healthy"})
        elif not local and r.url.scheme!="https":
            res=Response("Use HTTPS",403) if post else RedirectResponse(str(r.url.replace(scheme="https")),307)
        elif post and not same:
            res=Response("Same origin required",403)
        elif origin and not same:
            res=Response("Cross-origin request denied",403)
        elif path=="/owner/login" and r.method=="POST":
            while attempts and attempts[0]<now-300:
                attempts.popleft()
            if len(attempts)>=8:
                res=login("Too many attempts. Wait five minutes.")
                res.status_code=429
            elif not r.headers.get("content-length","").isdigit() or int(r.headers["content-length"])>2048:
                res=Response(status_code=413)
            else:
                attempts.append(now)
                data=parse_qs((await r.body()).decode("utf8","replace"))
                value=data.get("password",[""])[0]
                if len(value)>=20 and hmac.compare_digest(hashlib.sha256(value.encode()).hexdigest().encode(),password.encode()) and verify_otp(data.get("otp",[""])[0],now):
                    attempts.clear()
                    sessions.pop(token,None)
                    if len(sessions)>=8:
                        sessions.pop(next(iter(sessions)))
                    key=secrets.token_urlsafe(32)
                    sessions[key]=now+43200
                    res=RedirectResponse("/",303)
                    res.set_cookie(name,key,httponly=True,samesite="strict",secure=not local,max_age=43200)
                else:
                    res=login("Sign-in failed. Check the owner password and optional code.")
        elif path in ("/s","/studio/redeem") and password:
            return await self.app(scope,receive,send)
        elif token not in sessions:
            if path in ("/","/index.html","/owner/login") and not post:
                res=login("" if password else "Owner setup required. Set TF_OWNER_HASH in the server configuration.")
            else:
                res=JSONResponse({"detail":"Owner login required"},401)
        elif path=="/owner/logout" and post:
            sessions.clear()
            res=RedirectResponse("/",303)
            res.delete_cookie(name)
        else:
            async def private(event):
                if event["type"]=="http.response.start":
                    event["headers"]=[(k,v) for k,v in event["headers"] if k.lower()!=b"cache-control"]
                    event["headers"].append((b"cache-control",b"private, no-store"))
                await send(event)
            return await self.app(scope,receive,private)
        await res(scope,receive,send)
