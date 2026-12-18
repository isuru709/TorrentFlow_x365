from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import io
from studio import drive,transfers as t
from studio import direct,Link

ID="1-AbCdEF1234567890123456789012345"
URL="https://drive.google.com/file/d/"+ID+"/view?usp=sharing"
FORM=f"""<form id="download-form" action="{drive.DOWNLOAD}" method="get">
<input name="id" value="{ID}"><input name="confirm" value="t">
<input name="uuid" value="test"></form>""".encode()

class DriveFiles(TestCase):
    def test_file_routes(self):
        for link in [URL,"https://drive.google.com/open?id="+ID,"https://drive.google.com/uc?id="+ID]:
            self.assertEqual(drive.normalize(link),drive.DOWNLOAD+"?id="+ID+"&export=download")
        with self.assertRaises(drive.DriveError):
            drive.normalize("https://drive.google.com/drive/folders/"+ID)
        with patch.object(t,"add",side_effect=lambda j:j):
            j=direct(Link(url=URL+"&resourcekey=sample",parallel=True))
            self.assertIn("resourcekey=sample",j.url)
            self.assertFalse(j.parallel)
            self.assertEqual(j.rate,0)

    def test_confirmation_boundaries(self):
        url=drive.normalize(URL)
        for page,allowed in [(FORM,False),(FORM.replace(ID.encode(),b"bad"),True),
                             (FORM.replace(b"google.com",b"example.org"),True),
                             (b"Sign in",True),(b"Quota exceeded",True)]:
            with self.assertRaises(drive.DriveError):
                drive.confirmation(url,page.decode(),allowed)

    def test_direct_file_and_confirmation(self):
        for large in [False,True]:
            job=t.Job("test","Direct",t.direct)
            job.url=drive.normalize(URL)
            job.allow_unscanned=large
            payload=b"verified bytes"*30000
            def respond(url,offset,tag):
                html=large and "confirm=t" not in url
                data=FORM if html else payload
                headers={"Content-Type":"text/html" if html else "video/mp4","Content-Length":str(len(data)),
                         "Content-Disposition":'attachment; filename="Lec 01_Part 03.mp4"'}
                return SimpleNamespace(close=lambda:None),SimpleNamespace(status=200,read=io.BytesIO(data).read,
                    getheader=headers.get),t.validate(url)
            with patch.object(t,"request",side_effect=respond) as runs,patch.object(t,"MAX",2),patch.object(t,"LIMIT",3):
                t.direct(job)
                job.finish()
                self.assertEqual(job.file.read_bytes(),payload)
                self.assertEqual(job.name,"Lec 01_Part 03.mp4")
                self.assertEqual(runs.call_count,2 if large else 1)
                job.remove()

    def test_free_space_guard(self):
        with patch.object(t.shutil,"disk_usage",return_value=SimpleNamespace(free=t.RESERVE)):
            with self.assertRaises(t.Problem):
                t.direct_capacity(1)
