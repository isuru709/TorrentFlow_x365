"""Normalize public shares and follow an unambiguous download button only."""
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, unquote_plus
import re
from . import transfers as t, drive, mega_file

DROPBOX = {"www.dropbox.com","dropbox.com"}
ONEDRIVE = {"1drv.ms","onedrive.live.com"}
MEDIAFIRE = {"mediafire.com","www.mediafire.com"}
HTML = ("text/html","application/xhtml+xml")


def param(u, name, value, remove=()):
    # Keep existing signatures and percent escapes intact.
    fields = [p for p in u.query.split("&") if p and
              unquote_plus(p.partition("=")[0]).lower() not in (name,*remove)]
    fields.append(name+"="+value)
    return u._replace(query="&".join(fields),fragment="").geturl()


def normalize(url):
    u=t.validate(url)
    if mega_file.parse(url):
        return url
    host=u.hostname
    if host in DROPBOX:
        if u.path.startswith(("/sh/","/scl/fo/")):
            raise t.Problem("Use a Dropbox file link instead of a folder.")
        if u.path.startswith(("/s/","/scl/fi/")):
            return param(u,"dl","1",("raw",))
    if host in ONEDRIVE:
        if u.path.startswith(("/f/","/folder/")):
            raise t.Problem("Choose a single OneDrive file.")
        return param(u,"download","1")
    if host=="github.com" and re.match(r"^/[^/]+/[^/]+/blob/[^/]+/.+",u.path):
        return param(u,"raw","1")
    if host=="gitlab.com" and "/-/blob/" in u.path:
        return u._replace(path=u.path.replace("/-/blob/","/-/raw/",1),fragment="").geturl()
    if host=="huggingface.co" and "/blob/" in u.path:
        return param(u._replace(path=u.path.replace("/blob/","/resolve/",1)),"download","true")
    if host=="docs.google.com" and u.path.startswith(("/document/","/spreadsheets/","/presentation/")):
        if "/export" not in u.path:
            raise t.Problem("Export your Google document first or paste its public export URL.")
    return drive.normalize(url)


class DownloadPage(HTMLParser):
    def __init__(self, host):
        super().__init__()
        self.links=set()
        self.host=host

    def handle_starttag(self,tag,attrs):
        if tag!="a":
            return
        a=dict(attrs)
        href=(a.get("href") or "").strip()
        if not href or href.startswith(("#","javascript:","data:","blob:")):
            return
        if self.host in MEDIAFIRE:
            if a.get("id")=="downloadButton":
                self.links.add(href)
        elif "download" in a or a.get("id") in ("downloadButton","download-link"):
            self.links.add(href)


def resolve_page(resp,u):
    if u.hostname in ONEDRIVE or u.hostname in ("login.live.com","login.microsoftonline.com"):
        raise t.Problem("OneDrive did not return a file. Check anonymous access and download permissions.")
    if u.hostname in DROPBOX:
        raise t.Problem("Dropbox requires permission or the download is unavailable.")
    parser=DownloadPage(u.hostname)
    parser.feed(resp.read(1048576).decode("utf-8","replace"))
    if len(parser.links)!=1:
        raise t.Problem("This page has no single public download button. Copy the file URL, or use Media Downloader for video pages.")
    target=urljoin(u.geturl(),parser.links.pop())
    dest=t.validate(target)
    if u.scheme=="https" and dest.scheme!="https":
        raise t.Problem("Insecure download button rejected.")
    if u.hostname in MEDIAFIRE and not dest.hostname.endswith(".mediafire.com"):
        raise t.Problem("MediaFire did not provide an official file link.")
    return dest._replace(fragment="").geturl()


def is_page(resp):
    return (resp.getheader("Content-Type","").lower().startswith(HTML) and
            not resp.getheader("Content-Disposition","").lower().lstrip().startswith("attachment"))


def response(j,offset):
    url=j.url
    for attempt in range(2):
        c,r,u=t.request(url,offset,j.tag)
        if r.status!=200 or not is_page(r):
            return c,r,u
        try:
            if attempt:
                raise t.Problem("The download opens another web page. Use a public file link.")
            url=resolve_page(r,u)
        finally:
            c.close()
