"""Check entry points, edit permissions, share links and workspace tools."""
import importlib.util
import unittest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from studio import install, access

ALIAS = "https://isuru-09b54b4a431f.herokuapp.com"
SITE = "https://uni.isuruhub.us"


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        install(app, None)
        @app.get("/")
        async def home():
            return {"ready": True}
        self.client = TestClient(app, base_url=ALIAS)
        self.addCleanup(self.client.close)

    def test_both_addresses_open_directly(self):
        for origin in [SITE, ALIAS]:
            for page in ["/", "/?video=demo", "/s"]:
                r=self.client.get(origin+page)
                self.assertEqual(r.status_code,200)
                self.assertFalse(r.history)
                self.assertEqual(str(r.url),origin+page)

    def test_data_routes_stay_direct(self):
        for path in ["/studio/status","/studio/sources","/health","/api/media/jobs","/api/torrents","/studio/file/unknown","/app.js"]:
            self.assertFalse(self.client.get(path).history)
        self.assertFalse(self.client.post("/studio/cleanup",json={}).history)

    def test_edit_on_either_entry(self):
        keys = {SITE:"e"*64, ALIAS:"f"*64}
        ids=[]
        for host,key in keys.items():
            r=self.client.post(host+"/studio/upload",headers={"x-tf-edit":key,"x-file-name":"sample.txt"},content=b"hello")
            ids.append(r.json()["id"])
        self.assertEqual(self.client.post(ALIAS+"/studio/action/"+ids[0]+"/remove",
                          headers={"x-tf-edit":keys[ALIAS]}).status_code,403)
        shared="d"*64
        for host,key in keys.items():
            res=self.client.post(host+"/studio/link-browser",headers={"x-tf-edit":key},json={"new_marker":shared})
            self.assertEqual(res.status_code,200)
        for host,jid in zip([ALIAS,SITE],ids):
            path=host+"/studio/action/"+jid+"/remove"
            self.assertEqual(self.client.get(host+"/studio/file/"+jid).content,b"hello")
            self.assertEqual(self.client.post(path,headers={"x-tf-edit":"b"*64}).status_code,403)
            self.assertEqual(self.client.post(path,headers={"x-tf-edit":shared}).status_code,200)

    @unittest.skipUnless(importlib.util.find_spec("segno"), "QR library available in deployment image")
    def test_qr(self):
        response=self.client.post("/studio/qr",json=[SITE+"/s#demo"])
        self.assertTrue(response.content.startswith(b"\x89PNG"))

    def test_disabled_services(self):
        self.assertEqual(self.client.get("/studio/cloud").status_code,400)
        self.assertEqual(self.client.post("/studio/translate",json=["demo"]).status_code,400)

class ExtraTools(unittest.TestCase):
    def test_speech_boundaries(self):
        import json, subprocess
        from studio import tools, transfers as t
        source = t.Job("tones.wav","Upload")
        result = t.Job("tones-speech.json","Tool")
        self.addCleanup(source.remove)
        self.addCleanup(result.remove)
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=frequency=440:duration=5",
            "-af","volume=0:enable='lt(mod(t,1),0.45)'","-f","wav",str(source.part)],check=True)
        source.finish()
        tools.tool(result,[source.id],"speech",0,5,lambda key:source)
        result.finish()
        self.assertGreaterEqual(len(json.loads(result.file.read_text())["starts"]),4)

    def test_direct_queue(self):
        from studio import transfers as t
        job=t.Job("file","Direct",t.direct,600,1)
        t.jobs[job.id]=job
        self.addCleanup(t.jobs.pop,job.id,None)
        for action,state in [("first","queued"),("pause","paused"),("retry","queued"),("cancel","cancelled"),("remove","removed")]:
            with t.lock:
                self.assertEqual(t.action(job,action)["state"],state)
                job.due+=600
