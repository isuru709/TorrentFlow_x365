"""Public reading and creation. Keep destructive controls scoped to the submitting browser."""
import hashlib
import json
import re
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

created={}
start={
    "/api/download":"torrent_id", "/api/upload-torrent":"torrent_id",
    "/api/media/download":"job_id", "/studio/direct":"id", "/studio/tool":"id",
    "/studio/upload":"id", "/studio/captions":"id"
}

def browser(headers):
    key=headers.get("x-tf-edit","")
    return hashlib.sha256(key.encode()).digest() if re.fullmatch("[a-f0-9]{64}",key) else None

class Public:
    def __init__(self,app):
        self.app=app

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http" or scope["method"] not in ("POST","DELETE"):
            return await self.app(scope,receive,send)
        path=scope["path"].rstrip("/")
        key=browser(Headers(scope=scope))
        match=re.fullmatch(r"/api/(?:torrents|media)/([^/]+)(?:/(?:pause|resume))?",path)
        if path=="/api/media/probe" and scope["method"]=="POST":
            match=None
        match=match or re.fullmatch(r"/studio/action/([^/]+)/[^/]+",path)
        field=start.get(path) if scope["method"]=="POST" else None
        if re.fullmatch(r"/studio/(?:import|copy-completed)/[^/]+/\d+",path):
            field="id"
        if match and not field:
            if not key or created.get(match[1])!=key:
                return await JSONResponse({"detail":"Only the browser that started this job can change it."},403)(scope,receive,send)
        if not field and not match:
            return await self.app(scope,receive,send)
        status=0
        result=bytearray()
        async def forward(event):
            nonlocal status
            if event["type"]=="http.response.start":
                status=event["status"]
            elif event["type"]=="http.response.body" and 200<=status<300:
                if field and key:
                    result.extend(event.get("body",b""))
                    if not event.get("more_body",False):
                        data=json.loads(result)
                        if data.get(field):
                            created.setdefault(str(data[field]),key)
                elif match and (scope["method"]=="DELETE" or path.endswith("/remove")):
                    created.pop(match[1],None)
            await send(event)
        return await self.app(scope,receive,forward)
