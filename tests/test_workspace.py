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

    def test_one_browser_origin(self):
        for entry in ["/", "/index.html", "/?video=a%26b&other=1", "/s", "/s/"]:
            result = self.client.get(entry)
            self.assertEqual([h.status_code for h in result.history], [307])
            self.assertEqual(result.history[0].headers["cache-control"], "no-store")
            expected = entry.replace("/index.html","/").replace("/s/","/s")
            self.assertEqual(str(result.url), SITE+expected)
            self.assertEqual(result.status_code, 200)
        for host in [SITE,"https://localhost",ALIAS+".example.org"]:
            self.assertFalse(self.client.get(host+"/").history)

    def test_data_routes_stay_direct(self):
        for path in ["/studio/status","/studio/sources","/health","/api/media/jobs","/api/torrents","/studio/file/unknown","/app.js"]:
            self.assertFalse(self.client.get(path).history)
        self.assertIsNone(access.workspace_entry({"type":"websocket","path":"/ws"}))
        self.assertFalse(self.client.post("/studio/cleanup",json={}).history)

    def test_edit_on_either_entry(self):
        keys = {SITE:"e"*64, ALIAS:"f"*64}
        def open_from(url):
            origin = str(self.client.get(url).url).rstrip("/")
            return origin, {"x-tf-edit":keys[origin]}
        for first,second in [(ALIAS,SITE),(SITE,ALIAS)]:
            one,headers = open_from(first)
            j = self.client.post(one+"/studio/upload",headers={**headers,"x-file-name":"sample.txt"},content=b"hello").json()
            two,headers = open_from(second)
            path = two+"/studio/action/"+j["id"]+"/remove"
            self.assertEqual(self.client.get(two+"/studio/file/"+j["id"]).content,b"hello")
            self.assertEqual(self.client.post(path,headers={"x-tf-edit":"b"*64}).status_code,403)
            self.assertEqual(self.client.post(path,headers=headers).status_code,200)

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
