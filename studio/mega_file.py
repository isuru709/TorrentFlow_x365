"""Read public MEGA files with the supplied key. Verify the file before publishing."""
import base64
import hmac
import http.client
import json
import re
import secrets
import struct
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from . import transfers as t

HOSTS = {"mega.nz", "mega.co.nz", "mega.io", "mega.app"}
MIB = 1024 * 1024


def decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def parse(url):
    u = urlsplit(url)
    if u.hostname.removeprefix("www.") not in HOSTS:
        return None
    fragment = u.fragment
    if u.path.startswith("/folder/") or fragment.startswith("F!"):
        raise t.Problem("MEGA folder link. Share an individual file instead.")
    if fragment.startswith("P!"):
        raise t.Problem("Password-protected MEGA links cannot be used here.")
    match = re.fullmatch(r"/file/([\w-]{8})/?", u.path, re.ASCII)
    if match:
        handle, key = match[1], fragment
    else:
        legacy = re.fullmatch(r"!([\w-]{8})!(.*)", fragment, re.ASCII)
        if not legacy or u.path not in ("", "/"):
            raise t.Problem("Use a public MEGA file link with its #key.")
        handle, key = legacy.groups()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}=?", key):
        raise t.Problem("Incomplete MEGA link. Copy the full file link including # and its key.")
    return handle, decode(key)


def metadata(handle):
    # The decryption key never goes to the metadata or storage service.
    conn = http.client.HTTPSConnection("g.api.mega.co.nz", timeout=20)
    try:
        body = json.dumps([{"a":"g", "g":1, "p":handle, "ssl":2}])
        conn.request("POST", "/cs?id="+str(secrets.randbelow(1_000_000_000)), body,
                     {"Content-Type":"application/json", "User-Agent":"TorrentFlow/1.0"})
        r = conn.getresponse()
        if r.status in (429, 509):
            raise t.Problem("MEGA transfer quota reached. Try again later.")
        if r.status != 200:
            raise t.Problem(f"MEGA metadata request failed (HTTP {r.status}).")
        result = json.loads(r.read(262144))
    except ValueError:
        raise t.Problem("MEGA did not return file details.") from None
    finally:
        conn.close()
    info = result[0] if isinstance(result, list) and result else result
    code = info.get("e") if isinstance(info, dict) else info
    if code:
        errors = {-9:"File missing or link expired.", -11:"Access denied.", -16:"File unavailable.",
                  -17:"Transfer quota reached.", -4:"Too many requests.", -3:"Temporarily unavailable."}
        msg = errors.get(code, "Could not access this public file.") if isinstance(code,int) else "Unable to read file."
        raise t.Problem("MEGA · "+msg)
    if not isinstance(info,dict) or not isinstance(info.get("g"),str):
        raise t.Problem("MEGA did not return a single download URL.")
    return info


def attributes(info, aes):
    try:
        cipher = Cipher(aes, modes.CBC(bytes(16))).decryptor()
        plain = cipher.update(decode(info["at"])) + cipher.finalize()
        if not plain.startswith(b'MEGA{'):
            raise ValueError
        name = json.loads(plain[4:].rstrip(b"\0"))["n"]
        if not isinstance(name,str) or not name:
            raise ValueError
        return t.clean(name)
    except (KeyError, TypeError, ValueError):
        raise t.Problem("MEGA file key or filename is invalid. Recopy the complete link.") from None


class Integrity:
    def __init__(self, aes, nonce):
        self.aes = aes
        self.iv = nonce * 2
        self.fold = Cipher(aes, modes.CBC(bytes(16))).encryptor()
        self.mac = bytes(16)

    def update(self, block):
        enc = Cipher(self.aes, modes.CBC(self.iv)).encryptor()
        padded = block + bytes(-len(block) % 16)
        self.mac = self.fold.update(enc.update(padded)[-16:])

    def tag(self):
        a,b,c,d = struct.unpack(">4I", self.mac)
        return struct.pack(">2I", a^b, c^d)


def chunks(size):
    length = 131072
    while size:
        n = min(length, size)
        yield n
        size -= n
        length = min(MIB, length+131072)


def download(j):
    handle, key = parse(j.url)
    aes = algorithms.AES(bytes(x ^ y for x,y in zip(key[:16], key[16:])))
    nonce = key[16:24]
    info = metadata(handle)
    size = info.get("s")
    if type(size) is not int or size <= 0:
        raise t.Problem("MEGA returned an empty file or invalid size.")
    j.name = attributes(info, aes)
    j.total = size
    target = t.validate(info["g"])
    if target.scheme != "https":
        raise t.Problem("MEGA did not offer an HTTPS download.")
    check = Integrity(aes, nonce)
    offset = 0
    # Resume only on block boundaries. Recompute the MAC over the saved prefix.
    if j.part.is_file():
        with j.part.open("rb") as saved:
            for n in chunks(size):
                j.check()
                data = saved.read(n)
                if len(data) != n:
                    break
                check.update(data)
                offset += n
        with j.part.open("r+b") as saved:
            saved.truncate(offset)
    j.size = offset
    t.direct_capacity(size-offset)
    if offset < size:
        path = target.path.rstrip("/") + f"/{offset}-{size-1}"
        url = target._replace(path=path, fragment="").geturl()
        conn,resp,_ = t.request(url,0,None)
        try:
            if resp.status in (429,509):
                raise t.Problem("MEGA transfer quota reached. Try again later.")
            if resp.status not in (200,206) or resp.getheader("Content-Type","").lower().startswith("text/html"):
                raise t.Problem(f"MEGA could not serve the file (HTTP {resp.status}).")
            length = resp.getheader("Content-Length")
            if length and int(length) != size-offset:
                raise t.Problem("MEGA returned an unexpected file length.")
            dec = Cipher(aes, modes.CTR(nonce + (offset//16).to_bytes(8,"big"))).decryptor()
            start = time.monotonic()
            pos = 0
            with j.part.open("ab") as out:
                for n in chunks(size):
                    pos += n
                    if pos <= offset:
                        continue
                    j.check()
                    block = resp.read(n)
                    if len(block) != n:
                        raise OSError("Interrupted MEGA transfer")
                    data = dec.update(block)
                    check.update(data)
                    t.direct_capacity(n)
                    out.write(data)
                    j.size = pos
                    elapsed = max(.001, time.monotonic()-start)
                    j.speed = (pos-offset)/elapsed
                    if j.speed > j.rate > 0:
                        j.sleep((pos-offset)/j.rate-elapsed)
        finally:
            conn.close()
    if not hmac.compare_digest(check.tag(),key[24:]):
        j.part.unlink(missing_ok=True)
        raise t.Problem("MEGA verification failed. The incomplete file was discarded.")
