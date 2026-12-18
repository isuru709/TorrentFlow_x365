"""Public Google Drive file shares. Never forward browser credentials."""
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit, parse_qs, urlencode

HOST = "drive.usercontent.google.com"
DOWNLOAD = "https://" + HOST + "/download"


class DriveError(ValueError):
    pass


def normalize(url):
    u = urlsplit(url)
    if u.hostname not in ("drive.google.com", HOST):
        return url
    q = parse_qs(u.query)
    m = re.fullmatch(r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]+)(?:/(?:view|preview|edit))?/?", u.path)
    file_id = m[1] if m else q.get("id", [""])[0] if u.path in ("/open", "/uc", "/download") else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", file_id):
        raise DriveError("Paste a Google Drive file link. Folders and Google Docs require an exported file.")
    params = {"id":file_id, "export":"download"}
    if "resourcekey" in q:
        params["resourcekey"] = q["resourcekey"][0]
    return DOWNLOAD+"?"+urlencode(params)


class Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.params = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.active = (a.get("id") == "download-form" and a.get("action") == DOWNLOAD
                           and (a.get("method") or "get").lower() == "get")
        if tag == "input" and self.active and a.get("name") in ("id","confirm","uuid","at"):
            self.params[a["name"]] = a.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


def confirmation(url, body, allowed):
    form = Form()
    form.feed(body)
    q = {k:v[0] for k,v in parse_qs(urlsplit(url).query).items()}
    if form.params.get("id") != q.get("id") or not form.params.get("confirm"):
        if "quota" in body.lower() or "too many users" in body.lower():
            raise DriveError("Google Drive download quota reached. Try again later.")
        raise DriveError("Drive did not provide a file. Check sharing and download permission while signed out.")
    if not allowed:
        raise DriveError("Drive requires confirmation. If you trust this file, enable the unscanned file option and submit again.")
    q.update(form.params)
    return DOWNLOAD + "?" + urlencode(q)
