"""No live credentials or network required."""
import base64
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from studio import Link,direct,transfers as t,file_links as links,mega_file as mega


def response(url,body,content_type):
    conn=SimpleNamespace(close=lambda:None)
    headers={"Content-Type":content_type,"Content-Length":str(len(body))}
    return conn,SimpleNamespace(status=200,read=io.BytesIO(body).read,getheader=headers.get),t.validate(url)


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def xor(a,b):
    return bytes(x^y for x,y in zip(a,b))


def fixture():
    # Independently construct an encrypted test share using ECB for the MAC.
    raw=bytes(range(16))
    aes=algorithms.AES(raw)
    nonce=b"12345678"
    payload=bytes(range(256))*1560+b"trailer"
    encrypt=Cipher(aes,modes.ECB()).encryptor().update
    state=bytes(16)
    for part in (payload[:131072],payload[131072:393216],payload[393216:]):
        chunk=nonce*2
        for i in range(0,len(part),16):
            chunk=encrypt(xor(chunk,part[i:i+16].ljust(16,b"\0")))
        state=encrypt(xor(state,chunk))
    footer=nonce+xor(state[:4],state[4:8])+xor(state[8:12],state[12:16])
    key=b64(xor(raw,footer)+footer)
    body=Cipher(aes,modes.CTR(nonce+bytes(8))).encryptor().update(payload)
    attr=b"MEGA"+json.dumps({"n":"sample 🎬.mp4"}).encode()
    encrypted=Cipher(aes,modes.CBC(bytes(16))).encryptor().update(attr+bytes(-len(attr)%16))
    return key,payload,body,{"s":len(body),"at":b64(encrypted),"g":"https://files.example.org/content"}


class MegaFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key,cls.payload,cls.body,cls.info=fixture()

    def test_modern_and_old_links(self):
        for prefix in ("https://mega.nz/file/abcd1234#","https://mega.co.nz/#!abcd1234!"):
            with patch.object(t,"add",side_effect=lambda j:j):
                job=direct(Link(url=prefix+self.key,parallel=True))
            self.assertIs(job.run,mega.download)
            self.assertNotIn(self.key,str(job.view()))
            self.assertFalse(job.parallel)
        for bad in ("file/abcd1234","file/abcd1234#bad","folder/abcd1234#abc","#F!abc!123","#P!test"):
            with self.assertRaises(t.Problem):
                links.normalize("https://mega.nz/"+bad)

    def run_file(self,partial=False,corrupt=False):
        job=t.Job("mega.nz","Direct",mega.download)
        self.addCleanup(job.remove)
        job.url="https://mega.nz/file/abcd1234#"+self.key
        body=self.body
        if partial:
            job.part.write_bytes(self.payload[:131100])
            body=body[131072:]
        if corrupt:
            body=body[:-1]+bytes([body[-1]^1])
        def deliver(url,offset,tag):
            self.assertNotIn(self.key,url)
            self.assertTrue(url.endswith("/"+str(131072 if partial else 0)+"-"+str(len(self.body)-1)))
            return response(url,body,"application/octet-stream")
        with patch.object(mega,"metadata",return_value=self.info) as get,patch.object(t,"request",side_effect=deliver):
            if corrupt:
                with self.assertRaisesRegex(t.Problem,"verification"):
                    job.run(job)
                self.assertFalse(job.part.exists())
                self.assertFalse(job.file.exists())
                return
            job.run(job)
            get.assert_called_once_with("abcd1234")
            job.finish()
            self.assertEqual(job.file.read_bytes(),self.payload)
            self.assertEqual(job.name,"sample 🎬.mp4")
            self.assertFalse(job.url)

    def test_download(self):
        self.run_file()

    def test_resume(self):
        self.run_file(partial=True)

    def test_corruption(self):
        self.run_file(corrupt=True)

    def test_api_errors(self):
        with patch.object(mega.http.client,"HTTPSConnection") as client:
            conn=client.return_value
            conn.getresponse.return_value=SimpleNamespace(status=200,read=lambda n:b"[-17]")
            with self.assertRaisesRegex(t.Problem,"quota"):
                mega.metadata("abcd1234")
            self.assertNotIn(self.key,str(conn.request.call_args))


class Providers(unittest.TestCase):
    def test_rewrites(self):
        for url,part in [
            ("www.dropbox.com/scl/fi/x/test.mp4?rlkey=a%2Bb&dl=0","rlkey=a%2Bb&dl=1"),
            ("1drv.ms/v/s!abc?e=123","e=123&download=1"),
            ("github.com/one/two/blob/main/file.txt","?raw=1"),
            ("gitlab.com/one/two/-/blob/main/file.txt","/-/raw/main/file.txt"),
            ("huggingface.co/example/test/blob/main/file.txt","/resolve/main/file.txt?download=true")]:
            self.assertIn(part,links.normalize("https://"+url))
        unchanged="https://files.example.org/file?sig=123%2B4&key=ABC"
        self.assertEqual(links.normalize(unchanged),unchanged)

    def test_landing_page(self):
        for url,link in [
            ("https://www.mediafire.com/file/test",b'<a id="downloadButton" href="https://download1.mediafire.com/test.mp4">Get</a>'),
            ("https://example.org/view",b'<a download href="/test.mp4">Get</a>')]:
            job=t.Job("sample","Direct",t.direct)
            job.url=url
            self.addCleanup(job.remove)
            def deliver(target,*args):
                if target==url:
                    return response(url,link,"text/html")
                return response(target,b"media","video/mp4")
            with patch.object(t,"request",side_effect=deliver):
                job.run(job)
                job.finish()
                self.assertEqual(job.name,"test.mp4")
                self.assertEqual(job.file.read_bytes(),b"media")

    def test_reject_ambiguous_and_insecure(self):
        for html in [b"sign in",b'<a download href="/a"></a><a download href="/b"></a>',
                     b'<a download href="http://example.org/x">',b'<a download href="https://localhost/test">']:
            _,r,u=response("https://example.org/view",html,"text/html")
            with self.assertRaises(t.Problem):
                links.resolve_page(r,u)
