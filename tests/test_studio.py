"""Offline checks. Isolated app with no real torrent session, cloud or account."""
import hashlib
import io
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from studio import install, access, tools, playback as pb, transfers as t


class PieceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.payload=bytes(range(256))*12289
        self.file=self.root/"demo.mp4"
        self.file.write_bytes(self.payload)
        self.manager=SimpleNamespace(torrents={},completed_files={"x":{}},
            get_torrent_files=lambda tid:([dict(index=3,absolute_path=self.file,size=len(self.payload))],"demo"))
        app=FastAPI()
        @app.api_route("/",methods=["GET","HEAD"])
        async def route(request:Request):
            return await pb.play(request,self.manager,"x",3,self.root)
        self.c=TestClient(app)

    def test_full_request_over_2mb(self):
        r=self.c.get("/")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.content,self.payload)
        self.assertEqual(int(self.c.head("/").headers["content-length"]),len(self.payload))

    def test_seeks_and_suffix(self):
        for header,a,b in [("bytes=0-0",0,1),("bytes=-244",-244,None),("bytes=2000000-",2000000,None),("bytes=80-99999999",80,None)]:
            r=self.c.get("/",headers={"Range":header})
            self.assertEqual(r.status_code,206)
            self.assertEqual(r.content,self.payload[a:b])
        for value in ("bytes=99-7","bytes=-0","bytes=999999999-","bytes=1-3,6-8"):
            self.assertEqual(self.c.get("/",headers={"Range":value}).status_code,416)

    def test_missing_piece_and_resume(self):
        have={0,1,3}
        info=SimpleNamespace(piece_length=lambda:16384,map_file=lambda i,p,n:
            SimpleNamespace(piece=(p+51)//16384,start=(p+51)%16384))
        self.manager.completed_files.clear()
        self.manager.torrents["x"]=SimpleNamespace(have_piece=have.__contains__,get_torrent_info=lambda:info)
        end=2*16384-51
        r=self.c.get("/",headers={"Range":"bytes=0-"})
        self.assertEqual(r.content,self.payload[:end])
        self.assertEqual(pb.contiguous(self.manager,"x",3,end,end+100),end-1)
        self.assertEqual(self.c.get("/").status_code,503)
        have.add(2)
        self.assertEqual(self.c.get("/",headers={"Range":f"bytes={end}-"}).content,self.payload[end:end+32768])


class AccessTests(unittest.TestCase):
    def setUp(self):
        app=FastAPI()
        install(app,None)
        self.site="https://testserver"
        self.c=TestClient(app,base_url=self.site)
        self.headers={"origin":self.site}
        self.secret="test-passphrase-12345678"
        for key,value in [("password",hashlib.sha256(self.secret.encode()).hexdigest()),("otp","")]:
            p=patch.object(access,key,value)
            p.start()
            self.addCleanup(p.stop)

    def login(self):
        r=self.c.post("/owner/login",headers=self.headers,data={"password":self.secret},follow_redirects=False)
        self.assertEqual(r.status_code,303)

    def test_session(self):
        self.assertEqual(self.c.get("/studio/status").status_code,401)
        self.login()
        self.assertEqual(self.c.get("/studio/status").status_code,200)
        self.assertEqual(self.c.post("/studio/direct",json={"url":"https://example.com/file"},headers={"origin":"https://other.test"}).status_code,403)
        self.c.post("/owner/logout",headers=self.headers)
        self.assertEqual(self.c.get("/studio/status").status_code,401)

    def test_isolated_upload_and_link(self):
        self.login()
        r=self.c.post("/studio/upload",content=b"demo",headers={**self.headers,"x-file-name":"demo.txt"})
        key=r.json()["id"]
        self.assertEqual(self.c.get("/studio/file/"+key).content,b"demo")
        r=self.c.post("/studio/share",json={"key":key,"minutes":1,"once":True,"password":"test"},headers=self.headers)
        token=r.json()["token"]
        self.c.cookies.clear()
        self.assertEqual(self.c.get("/studio/file/"+key).status_code,401)
        for value,code in [("bad",403),("test",200),("test",410)]:
            r=self.c.post("/studio/redeem",headers=self.headers,data={"token":token,"password":value})
            self.assertEqual(r.status_code,code)
        t.action(t.jobs[key],"remove")

    def test_otp_replay(self):
        with patch.object(access,"otp","GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"),patch.object(access,"last_otp",-1):
            self.assertTrue(access.verify_otp("287082",59))
            self.assertFalse(access.verify_otp("287082",59))


class WorkTests(unittest.TestCase):
    def test_blocked_links(self):
        for url in ("http://127.0.0.1/a","file:///tmp/a","https://example.org:8080","http://u:p@example.org","http://local.internal"):
            with self.assertRaises(t.Problem): t.validate(url)
        for addr in ("127.0.0.1","::1","192.168.3.1","169.254.169.254","fd00::1","::ffff:10.0.0.1"):
            self.assertFalse(t.public_ip(addr))
        with patch("socket.getaddrinfo",return_value=[(2,1,0,"",("127.0.0.1",443))]):
            with self.assertRaises(t.Problem): t.request("https://example.org/test",0,None)

    def test_parallel_exact_bytes(self):
        j=t.Job("file","Direct",t.direct)
        j.url="https://example.org/file"
        j.parallel=True
        data=b"abcd"*4194304+b"z"
        def send(url,offset,tag):
            n=len(data)
            header={"Content-Length":str(n-offset),"Content-Range":f"bytes {offset}-{n-1}/{n}",
                    "ETag":'"unique"',"Accept-Ranges":"bytes"}
            response=SimpleNamespace(getheader=header.get,read=io.BytesIO(data[offset:]).read,status=206 if offset else 200)
            return SimpleNamespace(close=lambda:None),response,t.validate(j.url)
        with patch.object(t,"request",side_effect=send) as call:
            t.direct(j)
            self.assertEqual(call.call_count,2)
            j.finish()
            self.assertEqual(j.digest,hashlib.sha256(data).hexdigest())
            j.remove()

    def test_range_resume(self):
        j=t.Job("file","Direct",t.direct)
        j.url="https://example.org/file"
        j.part.write_bytes(b"abc")
        j.tag='"v1"'
        header={"Content-Length":"3","Content-Range":"bytes 3-5/6","ETag":j.tag}
        response=SimpleNamespace(getheader=header.get,read=io.BytesIO(b"def").read,status=206)
        with patch.object(t,"request",return_value=(SimpleNamespace(close=lambda:None),response,t.validate(j.url))):
            t.direct(j)
            j.finish()
            self.assertEqual(j.file.read_bytes(),b"abcdef")
            self.assertEqual(j.digest,hashlib.sha256(b"abcdef").hexdigest())
            j.remove()

    def test_ffmpeg(self):
        source=t.Job("සිංහල 🎥.mp4","Upload")
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=blue:s=96x96:r=10",
            "-f","lavfi","-i","sine=frequency=440","-t","1","-c:v","libx264","-c:a","aac","-f","mp4",str(source.part)],check=True)
        source.finish()
        sub=t.Job("subs.srt","Upload")
        sub.part.write_text("1\n00:00:00,000 --> 00:00:00,750\nHello\n\n")
        sub.finish()
        t.jobs.update({source.id:source,sub.id:sub})
        try:
            for op in ["inspect","mp3","aac","flac","wav","opus","mp4","compress","remux","trim","mute","thumb","gif","join","embed","vtt","txt","ass","zip"]:
                with self.subTest(op=op):
                    j=t.Job("out."+tools.types[op],"Tool")
                    keys=[source.id,sub.id]
                    if op=="join": keys[1]=source.id
                    if op in ("vtt","txt","ass"): keys=[sub.id]
                    tools.tool(j,keys,op,0,.7)
                    j.finish()
                    self.assertGreater(j.size,0)
                    j.remove()
        finally:
            for job in [source,sub]:
                job.remove()
                t.jobs.pop(job.id,None)


if __name__=="__main__":
    unittest.main()
