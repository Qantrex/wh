"""wh's logged-in part: the user's chats and own ads, over the same web API willhaben's site uses, with the session
cookie of a browser where the user is logged in. The login itself always happens in a real browser: wh never sees a
password and never touches the login page, its captcha or its fingerprint check.

Where the cookie comes from (`wh login`): Firefox's cookie store (read again on every run), a Chromium-family browser
(Chrome, Chromium, Brave, Edge, Vivaldi, Arc; decrypted with the browser's key from the keyring or Keychain), an rbw
(Bitwarden CLI) entry (read with `rbw get` on every run), or pasted once. The session file (SESSION, mode 600) holds
the source and, for a browser or a paste, the cookie.

Sending a message or saving an ad never happens without an explicit yes (a prompt on a terminal, --yes otherwise).
willhaben's terms forbid automated access: this is for one person's own account, at a human pace.
"""
import base64
import glob
import hashlib
import html
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import ssl
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

BASE = "https://www.willhaben.at"
API = BASE + "/webapi"
WS_HOST = "chat-realtime-web.willhaben.at"
WS_PATH = "/webapi/chat-ws/v1/ws/"
HOSTS = {"www.willhaben.at", WS_HOST}                       # the only hosts that ever get the cookie
COOKIE = "BBX_JSESSIONID"
CSRF = "x-bbx-csrf-token"
CLIENT = "api@willhaben.at;responsive_web;server;1.0.0;desktop"
SESSION = os.path.expanduser(os.environ.get("WH_SESSION", "~/.local/share/wh/session.json"))
GAP = 1.0                                                   # seconds between logged-in requests, at least
MAX_BYTES = 20 * 1024 * 1024
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"   # wh sets its own
THROTTLE = [lambda: None]                                   # wh puts its shared rate limit here
CONTEXT = [None]                                            # wh puts its TLS context here
_last = [0.0]


class AccountError(Exception):
    """Something to report as `wh: …`."""


class SessionExpired(AccountError):
    pass


def home():
    """Where browsers keep their profiles; WH_BROWSER_HOME points elsewhere (tests)."""
    return os.path.expanduser(os.environ.get("WH_BROWSER_HOME") or "~")


# ---- reading a cookie from a browser ---------------------------------------------------------------------------

def _copy_db(path, tmp):
    """A copy of a browser's SQLite file (and its -wal), since the running browser locks the original."""
    dst = os.path.join(tmp, "c.sqlite")
    for suffix in ("", "-wal"):
        if os.path.isfile(path + suffix):
            shutil.copyfile(path + suffix, dst + suffix)
    return dst


def firefox_profiles():
    h = home()
    roots = [os.path.join(h, ".mozilla", "firefox"), os.path.join(h, ".config", "mozilla", "firefox"),
             os.path.join(h, "snap", "firefox", "common", ".mozilla", "firefox"),
             os.path.join(h, ".var", "app", "org.mozilla.firefox", ".mozilla", "firefox"),
             os.path.join(h, "Library", "Application Support", "Firefox", "Profiles")]
    return [p for r in roots for p in sorted(glob.glob(os.path.join(glob.escape(r), "*")))
            if os.path.isfile(os.path.join(p, "cookies.sqlite"))]


def firefox_cookie(profile):
    """(value, expiry as unix time) of the willhaben session cookie in a Firefox profile, or None."""
    with tempfile.TemporaryDirectory() as tmp:
        con = sqlite3.connect(_copy_db(os.path.join(profile, "cookies.sqlite"), tmp))
        try:
            row = con.execute("SELECT value, expiry FROM moz_cookies WHERE name = ? AND host IN "
                              "('.willhaben.at', 'www.willhaben.at', 'willhaben.at') ORDER BY expiry DESC LIMIT 1",
                              (COOKIE,)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            con.close()
    if not row or not row[0]:
        return None
    exp = row[1] or 0
    return row[0], exp / 1000 if exp > 1e11 else exp        # newer Firefox stores milliseconds


# Chromium family: (name, folder under ~/.config on Linux, folder under ~/Library/Application Support on macOS,
# the Keychain item on macOS, the keyring application on Linux)
CHROMIUM = (
    ("chrome", "google-chrome", "Google/Chrome", "Chrome Safe Storage", "chrome"),
    ("chromium", "chromium", "Chromium", "Chromium Safe Storage", "chromium"),
    ("brave", "BraveSoftware/Brave-Browser", "BraveSoftware/Brave-Browser", "Brave Safe Storage", "brave"),
    ("edge", "microsoft-edge", "Microsoft Edge", "Microsoft Edge Safe Storage", "microsoft-edge"),
    ("vivaldi", "vivaldi", "Vivaldi", "Vivaldi Safe Storage", "vivaldi"),
    ("arc", None, "Arc/User Data", "Arc Safe Storage", None),
)
BROWSERS = ("firefox",) + tuple(b[0] for b in CHROMIUM)


def chromium_stores(only=None):
    """[(browser, cookie file)] of every Chromium-family profile on this machine."""
    h, out = home(), []
    for name, linux, mac, _, _ in CHROMIUM:
        if only and name != only:
            continue
        for root in ([os.path.join(h, ".config", linux)] if linux else []) + [
                os.path.join(h, "Library", "Application Support", mac)]:
            for prof in sorted(glob.glob(os.path.join(glob.escape(root), "*"))):
                for f in (os.path.join(prof, "Network", "Cookies"), os.path.join(prof, "Cookies")):
                    if os.path.isfile(f):
                        out.append((name, f))
                        break
    return out


def chromium_row(path):
    """(encrypted value, expiry as unix time, host, database version) of the willhaben cookie, or None."""
    with tempfile.TemporaryDirectory() as tmp:
        con = sqlite3.connect(_copy_db(path, tmp))
        try:
            ver = con.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
            row = con.execute("SELECT encrypted_value, expires_utc, host_key, value FROM cookies WHERE name = ? AND "
                              "host_key IN ('.willhaben.at', 'www.willhaben.at', 'willhaben.at') "
                              "ORDER BY expires_utc DESC LIMIT 1", (COOKIE,)).fetchone()
        except sqlite3.Error:
            return None
        finally:
            con.close()
    if not row:
        return None
    enc, exp, host, plainval = row
    if plainval:                                            # very old profiles keep it unencrypted
        enc = b"plain:" + plainval.encode()
    return bytes(enc), (exp / 1e6 - 11644473600 if exp else 0), host, int(ver[0]) if ver else 0


def _run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.rstrip("\n") if r.returncode == 0 else None


def chromium_passwords(browser):
    """Candidate passwords for the browser's cookie key: the Keychain (macOS, may show the user a prompt) or the
    keyring (Linux), then Chromium's fixed fallbacks."""
    spec = next(b for b in CHROMIUM if b[0] == browser)
    if sys.platform == "darwin":
        pw = _run(["security", "find-generic-password", "-w", "-s", spec[3]])
        return [pw.encode()] if pw else []
    out = []
    if spec[4] and shutil.which("secret-tool"):
        pw = _run(["secret-tool", "lookup", "application", spec[4]])
        if pw:
            out.append(pw.encode())
    if shutil.which("kwallet-query"):
        pw = _run(["kwallet-query", "-r", spec[3], "-f", spec[3].replace("Safe Storage", "Keys"), "kdewallet"])
        if pw:
            out.append(pw.encode())
    return out + [b"peanuts", b""]


def chromium_decrypt(enc, host, version, passwords, iterations=None):
    """The cookie's value, or None if no password fits. v10/v11 values are AES-128-CBC with a PBKDF2 key; since
    database version 24 the plaintext starts with SHA-256 of the cookie's host, which also proves the key right."""
    if enc.startswith(b"plain:"):
        return enc[6:].decode()
    if enc[:3] not in (b"v10", b"v11"):
        return None                                         # Windows (DPAPI, app-bound): not supported
    rounds = iterations or (1003 if sys.platform == "darwin" else 1)
    for pw in passwords:
        key = hashlib.pbkdf2_hmac("sha1", pw, b"saltysalt", rounds, 16)
        try:
            out = aes_cbc_decrypt(key, b" " * 16, enc[3:])
        except ValueError:
            continue
        if version >= 24:
            if out[:32] != hashlib.sha256(host.encode()).digest():
                continue
            out = out[32:]
        try:
            val = out.decode("ascii")
        except UnicodeDecodeError:
            continue
        if val and val.isprintable():
            return val
    return None


# ---- AES-128 decryption (the standard library has none) ---------------------------------------------------------

def _xt(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a, b = _xt(a), b >> 1
    return r


def _make_sbox():
    sbox, p, q = [0] * 256, 1, 1
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        rot = lambda x, n: ((x << n) | (x >> (8 - n))) & 0xFF  # noqa: E731
        sbox[p] = q ^ rot(q, 1) ^ rot(q, 2) ^ rot(q, 3) ^ rot(q, 4) ^ 0x63
        if p == 1:
            break
    sbox[0] = 0x63
    return sbox


SBOX = _make_sbox()
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i


def _round_keys(key):
    w, rcon = [list(key[i:i + 4]) for i in range(0, 16, 4)], 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xt(rcon)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(11)]


def aes_decrypt_block(rk, block):
    s = [b ^ k for b, k in zip(block, rk[10])]
    for rnd in range(9, -1, -1):
        s = [INV_SBOX[s[r + 4 * ((c - r) % 4)]] for c in range(4) for r in range(4)]   # InvShiftRows, InvSubBytes
        s = [b ^ k for b, k in zip(s, rk[rnd])]
        if rnd:
            out = []
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                out += [_mul(a0, 14) ^ _mul(a1, 11) ^ _mul(a2, 13) ^ _mul(a3, 9),
                        _mul(a0, 9) ^ _mul(a1, 14) ^ _mul(a2, 11) ^ _mul(a3, 13),
                        _mul(a0, 13) ^ _mul(a1, 9) ^ _mul(a2, 14) ^ _mul(a3, 11),
                        _mul(a0, 11) ^ _mul(a1, 13) ^ _mul(a2, 9) ^ _mul(a3, 14)]
            s = out
    return bytes(s)


def aes_cbc_decrypt(key, iv, data):
    if not data or len(data) % 16:
        raise ValueError("not whole blocks")
    rk, prev, out = _round_keys(key), iv, b""
    for i in range(0, len(data), 16):
        block = data[i:i + 16]
        out += bytes(a ^ b for a, b in zip(aes_decrypt_block(rk, block), prev))
        prev = block
    pad = out[-1]
    if not 1 <= pad <= 16 or out[-pad:] != bytes([pad]) * pad:
        raise ValueError("bad padding")
    return out[:-pad]


# ---- the session --------------------------------------------------------------------------------------------------

def parse_cookie(text):
    """The session cookie's value from what a user pastes: the bare value, `BBX_JSESSIONID=…`, or a whole Cookie
    header. None if it doesn't look like one."""
    text = (text or "").strip()
    if text.lower().startswith("cookie:"):
        text = text[7:]
    m = re.search(r"(?:^|[;\s])%s=([^;\s,\"]+)" % COOKIE, text)
    val = m.group(1) if m else (text if "=" not in text and ";" not in text else "")
    return val if re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,400}", val or "") else None


def load_session():
    try:
        with open(SESSION, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise AccountError("can't read %s: run `wh login` again" % SESSION)


def save_session(s):
    """Written to a fresh file created with mode 600, then moved into place: the cookie is never world-readable."""
    d = os.path.dirname(SESSION)
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = "%s.%d.tmp" % (SESSION, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(s, f)
        os.replace(tmp, SESSION)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def source_label(s):
    if s["source"] == "firefox":
        return "Firefox (%s)" % os.path.basename(s["profile"])
    if s["source"] in BROWSERS:
        return "%s (%s)" % (s["source"].capitalize(), os.path.basename(os.path.dirname(s["path"]).replace(
            os.sep + "Network", "")) if s.get("path") else "")
    if s["source"] == "rbw":
        return "rbw entry %r" % s["entry"]
    return "a pasted cookie"


def read_source(s):
    """The cookie's value from the session's source right now (None if the source has none)."""
    src = s["source"]
    if src == "firefox":
        got = firefox_cookie(s["profile"]) if os.path.isdir(s["profile"]) else None
        return got and got[0]
    if src == "rbw":
        out = _run(["rbw", "get", s["entry"]])
        return parse_cookie(out) if out else None
    if src in BROWSERS:
        row = chromium_row(s["path"]) if os.path.isfile(s.get("path", "")) else None
        return row and chromium_decrypt(row[0], row[2], row[3], chromium_passwords(src))
    return s.get("cookie")


def expired_text(s):
    if s["source"] == "firefox":
        how = "open willhaben.at in Firefox and log in if it asks, then run the command again"
    elif s["source"] in BROWSERS:
        how = "open willhaben.at in %s and log in if it asks, then run `wh login`" % s["source"].capitalize()
    elif s["source"] == "rbw":
        how = "log in at willhaben.at, then put the new %s cookie into rbw entry %r" % (COOKIE, s["entry"])
    else:
        how = "log in at willhaben.at in your browser, then run `wh login --paste` with the new cookie"
    return "your willhaben session has expired (from %s): %s" % (source_label(s), how)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):                         # a redirect means "log in first": never follow it with
        return None                                         # the cookie (it would go to the login server)


def wait():
    THROTTLE[0]()
    t = _last[0] + GAP - time.monotonic()
    if t > 0:
        time.sleep(t)
    _last[0] = time.monotonic()


class Client:
    def __init__(self, session=None):
        self.session = session or load_session()
        if not self.session:
            raise AccountError("not logged in: run `wh login` (log in at willhaben.at in your browser first)")
        self.value = self.session.get("cookie") if self.session["source"] not in ("firefox", "rbw") else None
        self.value = self.value or read_source(self.session)
        if not self.value:
            raise SessionExpired(expired_text(self.session))
        self.csrf = None
        self.refreshed = False
        self.opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(
            context=CONTEXT[0] or ssl.create_default_context()))

    def refresh(self):
        """After a 401: read the source again once. True if it holds a different cookie now."""
        if self.refreshed or self.session["source"] == "paste":
            return False
        self.refreshed = True
        val = read_source(self.session)
        if not val or val == self.value:
            return False
        self.value = val
        if self.session["source"] in BROWSERS:
            save_session(dict(self.session, cookie=val))
        return True

    def take(self, headers):
        for h in headers.get_all("Set-Cookie") or []:
            name, _, rest = h.partition("=")
            if name.strip() == CSRF:
                self.csrf = rest.split(";")[0]

    def request(self, method, url, body=None, page=False):
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or u.hostname not in HOSTS:
            raise AccountError("won't send the session to %s" % url)
        while True:
            cookie = "%s=%s" % (COOKIE, self.value) + ("; %s=%s" % (CSRF, self.csrf) if self.csrf else "")
            hdr = {"User-Agent": UA, "Cookie": cookie, "Accept-Language": "de-AT,de;q=0.9"}
            if page:
                hdr["Accept"] = "text/html,application/xhtml+xml"
            else:
                hdr.update({"Accept": "application/json", "X-WH-Client": CLIENT})
            data = None
            if body is not None:
                data = json.dumps(body, ensure_ascii=False).encode()
                hdr["Content-Type"] = "application/json"
            if method != "GET":
                if not self.csrf:
                    raise AccountError("no CSRF token from willhaben yet (read a page first)")
                hdr[CSRF] = self.csrf
                hdr["Origin"] = BASE
            wait()
            try:
                with self.opener.open(urllib.request.Request(url, data, hdr, method=method), timeout=30) as r:
                    self.take(r.headers)
                    out = r.read(MAX_BYTES + 1)
                    if len(out) > MAX_BYTES:
                        raise AccountError("answer too big")
                    return out.decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                with e:
                    self.take(e.headers)
                    detail = e.read(4000).decode("utf-8", "replace") if e.code >= 400 and e.code != 401 else ""
                if e.code == 401 or 300 <= e.code < 400:
                    if self.refresh():
                        continue
                    raise SessionExpired(expired_text(self.session))
                try:
                    detail = json.loads(detail).get("errorResponse", {}).get("message") or ""
                except (ValueError, AttributeError):
                    detail = ""
                raise AccountError("willhaben said HTTP %d for %s%s" % (e.code, u.path, ": " + text(detail)[:300]
                                                                         if detail else ""))
            except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
                raise AccountError("can't reach willhaben: %s" % e)

    def json(self, method, path, body=None):
        out = self.request(method, API + path, body)
        try:
            return json.loads(out) if out.strip() else {}
        except ValueError:
            raise AccountError("willhaben sent no JSON for %s" % path)

    def page_props(self, path):
        h = self.request("GET", BASE + path, page=True)
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
        if not m:
            raise AccountError("unexpected page from willhaben for %s" % path)
        try:
            return json.loads(m.group(1))["props"]["pageProps"]
        except (ValueError, KeyError, TypeError) as e:
            raise AccountError("can't read willhaben's page data for %s (%s)" % (path, type(e).__name__))


# ---- chats --------------------------------------------------------------------------------------------------------

CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f  ]")


def text(s):
    """Other people's text, safe for a terminal: tags out, entities decoded, no control characters."""
    s = re.sub(r"<br\s*/?>|</p>|</li>", "\n", str(s or ""))
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return CONTROL.sub(" ", re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", s)).strip())


def when(ts):
    """'08.12. 17:55' in local time, from willhaben's UTC timestamps."""
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return str(ts or "")[:16]
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone().strftime("%d.%m. %H:%M")


def conversations(c, limit=50):
    return c.json("GET", "/chat-api/v1/conversations?limit=%d&offset=0" % limit).get("conversations") or []


def messages(c, cid, limit=30):
    """(conversation info, messages oldest first)."""
    d = c.json("GET", "/chat-api/v1/conversations/%s/messages?limit=%d&offset=0" % (urllib.parse.quote(cid), limit))
    return d.get("conversation_info") or {}, list(reversed(d.get("messages") or []))


def chat_row(cv):
    ad, who, last = cv.get("ad_info") or {}, cv.get("participant_info") or {}, cv.get("last_message") or {}
    r = {
        "id": cv.get("conversation_id"),
        "turn": "them" if last.get("is_mine") else "you",   # whose move it is
        "unread": cv.get("unseen") or 0,
        "who": text(who.get("name")),
        "ad": text(ad.get("subject")),
        "ad_id": ad.get("id"),
        "price": ad.get("price_eur") or None,
        "ad_status": ad.get("status"),
        "last": text(last.get("preview")),
        "at": last.get("timestamp") or cv.get("updated_at"),
        "blocked": bool(cv.get("is_blocked_participant") or cv.get("is_blocked_by_participant")),
    }
    r["waiting"] = r["turn"] == "you" and not r["blocked"] and r["ad_status"] == "active"   # needs an answer
    return r


def find_conversation(convs, ref):
    """A conversation by its id, a unique start of it, or its ad's id."""
    ref = str(ref).strip()
    hits = [cv for cv in convs if cv.get("conversation_id") == ref]
    hits = hits or [cv for cv in convs if str(cv.get("conversation_id", "")).startswith(ref)]
    hits = hits or [cv for cv in convs if str((cv.get("ad_info") or {}).get("id")) == ref]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise AccountError("no chat %r among your last %d (see `wh chats`)" % (ref, len(convs)))
    raise AccountError("%r fits %d chats, give more of the id: %s" % (
        ref, len(hits), ", ".join(str(cv.get("conversation_id"))[:13] for cv in hits)))


# The chat sends over willhaben's WebSocket (the site does the same); a tiny client, as the standard library has none.

class WebSocket:
    def __init__(self, sock):
        self.sock, self.buf = sock, b""

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def handshake(self, host, path, cookie):
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nOrigin: %s\r\nUser-Agent: %s\r\n"
                           "Cookie: %s=%s\r\n\r\n" % (path, host, key, BASE, UA, COOKIE, cookie)).encode())
        while b"\r\n\r\n" not in self.buf:
            if len(self.buf) > 65536:
                raise ConnectionError("no handshake answer")
            chunk = self.sock.recv(4096)
            if not chunk:
                break
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split()[1]) if len(lines[0].split()) > 1 and lines[0].split()[1].isdigit() else 0
        if status != 101:
            return status
        want = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        accept = [ln.split(":", 1)[1].strip() for ln in lines[1:] if ln.lower().startswith("sec-websocket-accept:")]
        if accept != [want.decode()]:
            raise ConnectionError("bad WebSocket handshake")
        return 101

    def send(self, data, op=1):
        if isinstance(data, str):
            data = data.encode()
        n, mask = len(data), os.urandom(4)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                     if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """(opcode, payload) of the next whole message; answers pings on the way."""
        parts, first = [], None
        while True:
            b0, b1 = self._need(2)
            n = b1 & 127
            if n == 126:
                n = struct.unpack(">H", self._need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._need(8))[0]
            mask = self._need(4) if b1 & 0x80 else None
            data = self._need(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            op = b0 & 15
            if op == 9:
                self.send(data, op=10)
                continue
            if op in (8, 10):
                if op == 8:
                    return 8, data
                continue
            if op != 0:                                     # a new message (0 continues the last one)
                first, parts = op, []
            parts.append(data)
            if b0 & 0x80:
                return first, b"".join(parts)

    def close(self):
        try:
            self.send(struct.pack(">H", 1000), op=8)
        except OSError:
            pass
        self.sock.close()


def ws_connect(host):
    """A TLS socket to the chat server (patched in tests)."""
    raw = socket.create_connection((host, 443), timeout=20)
    return (CONTEXT[0] or ssl.create_default_context()).wrap_socket(raw, server_hostname=host)


def send_message(c, cid, msg, timeout=20):
    """Send one text message. Returns ("sent", None), ("error", why) or ("unknown", why). Never retries: on a
    timeout it looks for the message in the chat instead."""
    request_id, cmid = str(uuid.uuid4()), str(uuid.uuid4())
    frame = json.dumps({"payload": {"conversation_id": cid, "client_message_id": cmid, "text": msg, "type": "text"},
                        "req_type": "send_message", "request_id": request_id}, ensure_ascii=False)
    for _ in range(2):
        wait()
        try:
            ws = WebSocket(ws_connect(WS_HOST))
            status = ws.handshake(WS_HOST, WS_PATH, c.value)
        except (OSError, ConnectionError) as e:
            raise AccountError("can't reach willhaben's chat server: %s" % e)
        if status == 101:
            break
        ws.sock.close()
        if status == 401 and c.refresh():
            continue
        if status == 401:
            raise SessionExpired(expired_text(c.session))
        raise AccountError("willhaben's chat server said HTTP %d" % status)
    else:
        raise SessionExpired(expired_text(c.session))
    why = "no answer from the chat server"
    try:
        ws.send(frame)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            ws.sock.settimeout(max(end - time.monotonic(), 0.1))
            op, data = ws.recv()
            if op == 8:
                why = "the chat server closed the connection"
                break
            if op != 1:
                continue
            try:
                m = json.loads(data)
            except ValueError:
                continue
            if m.get("req_type") == "send_message" and m.get("request_id") == request_id:
                if m.get("status") == "success":
                    return "sent", None
                if m.get("status") == "error":
                    return "error", text(json.dumps(m.get("payload") or m.get("message") or m, ensure_ascii=False))[:300]
    except (socket.timeout, TimeoutError):
        pass
    except (OSError, ConnectionError) as e:
        why = str(e)
    finally:
        ws.close()
    try:
        _, msgs = messages(c, cid, 10)
        if any(x.get("client_message_id") == cmid for x in msgs):
            return "sent", None
    except AccountError:
        pass
    return "unknown", why


# ---- own ads ------------------------------------------------------------------------------------------------------

def my_ads(c):
    pp = c.page_props("/iad/myprofile/myadverts")
    out = []
    for v in (pp.get("initialUserAdsList") or {}).get("verticalList") or []:
        for a in v.get("advertDetails") or []:
            at = {x["name"]: (x.get("values") or [""])[0] for x in (a.get("attributes") or {}).get("attribute") or []}
            out.append({"id": str(a.get("id")), "title": text(a.get("description")),
                        "status": (a.get("advertStatus") or {}).get("id"), "price": at.get("PRICE") or None,
                        "views": int(at["PAGEVIEWS"]) if str(at.get("PAGEVIEWS", "")).isdigit() else None,
                        "watchers": int(at["SEEN_BY_USER_FOLDER_MEMBERS"])
                        if str(at.get("SEEN_BY_USER_FOLDER_MEMBERS", "")).isdigit() else None,
                        "start": a.get("startDate"), "end": a.get("endDate"), "kind": a.get("adTypeId")})
    return out


DROP = ("name", "phoneNo", "phoneNo2", "street", "categorySuggestionTracking", "seoMetaData", "productHint")


def edit_ad(c, ad_id, kind=67):
    """The ad as willhaben's edit form loads it (marketplace ads only)."""
    ad = c.page_props("/iad/anzeige-bearbeiten/marktplatz?adId=%s&adTypeId=%d" % (ad_id, kind)).get("ad")
    if not ad or str(ad.get("adId")) != str(ad_id):
        raise AccountError("ad %s is not one of your marketplace ads" % ad_id)
    return ad


def html_text(plain):
    """Plain text as the editor's HTML: paragraphs at blank lines, <br> for single line breaks."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", plain.strip()) if p.strip()]
    return "".join("<p>%s</p>" % "<br>".join(html.escape(ln, quote=False) for ln in p.split("\n")) for p in paras)


def edit_body(ad, price=None, title=None, body=None):
    """The JSON the edit form PUTs: the loaded ad minus what the form leaves out, the price as a string."""
    out = {k: v for k, v in ad.items() if k not in DROP}
    p = ad.get("price") if price is None else price
    out["price"] = (("%d" % p if float(p) == int(p) else "%.2f" % p) if isinstance(p, (int, float))
                    else p if p is None else str(p))        # an ad without a price stays without one
    if title is not None:
        out["heading"] = title
    if body is not None:
        out["description"] = body if body.lstrip().startswith("<") else html_text(body)
    return out


def save_ad(c, ad, body):
    link = next((x for x in (ad.get("contextLinkList") or {}).get("contextLink") or [] if x.get("id") == "selfLinkEdit"),
                None)
    if not link or link.get("serviceName") != "iad" or not str(link.get("relativePath", "")).startswith("/"):
        raise AccountError("willhaben's edit page has no save link for this ad")
    return c.json("PUT", "/iad" + link["relativePath"], body)


# ---- commands -----------------------------------------------------------------------------------------------------

def confirm(question, yes):
    if yes:
        return True
    if sys.stdin.isatty() and sys.stdout.isatty():
        return input("%s [y/N] " % question).strip().lower() in ("y", "yes", "j", "ja")
    print("Not done: add --yes once the user has approved exactly this.")
    return False


def found_sources(browser=None):
    """[(session dict, expiry)] for every browser profile here that holds a willhaben session, Firefox first, then
    the latest-expiring. Chromium values stay encrypted until one is picked (on macOS decrypting shows a Keychain prompt)."""
    out = []
    if browser in (None, "firefox"):
        for p in firefox_profiles():
            got = firefox_cookie(p)
            if got:
                out.append(({"source": "firefox", "profile": p}, got[1]))
    if browser != "firefox":
        for name, path in chromium_stores(browser):
            row = chromium_row(path)
            if row:
                out.append(({"source": name, "path": path}, row[1]))
    return sorted(out, key=lambda x: (x[0]["source"] != "firefox", -x[1]))   # Firefox first: read fresh each run


def check(s):
    c = Client(s)
    n = c.json("GET", "/chat-api/v1/counter").get("unread")
    return c, n


def paste_help():
    return ("Copy the cookie from a browser where you're logged in to willhaben.at:\n"
            "  Chrome, Edge, Brave, Vivaldi, Arc: F12 (Mac: Cmd+Option+I) > Application > Cookies > "
            "https://www.willhaben.at\n"
            "  Firefox: F12 (Mac: Cmd+Option+I) > Storage > Cookies > https://www.willhaben.at\n"
            "  Safari: Settings > Advanced > Show features for web developers, then Cmd+Option+I > Storage > Cookies\n"
            "and copy the value of %s." % COOKIE)


def cmd_login(a):
    tried = []
    if a.paste or a.from_ == "paste":
        print(paste_help())
        import getpass
        val = parse_cookie(getpass.getpass("%s (input hidden): " % COOKIE))
        if not val:
            raise AccountError("that doesn't look like a %s value" % COOKIE)
        cands = [{"source": "paste", "cookie": val}]
    elif a.rbw:
        if not shutil.which("rbw"):
            raise AccountError("rbw is not installed")
        cands = [{"source": "rbw", "entry": a.rbw}]
    else:
        found = found_sources(a.from_ if a.from_ in BROWSERS else None)
        if a.profile:
            found = [f for f in found if a.profile in (f[0].get("profile") or f[0].get("path"))]
        cands = [s for s, exp in found if exp > time.time()]
        if not cands:
            raise AccountError("no browser here holds a willhaben login%s. Log in at willhaben.at in your browser and "
                               "run `wh login` again, or use `wh login --paste`.\n%s" % (
                                   " (%s)" % a.from_ if a.from_ else "", paste_help()))
    for s in cands:
        if s["source"] in BROWSERS[1:]:
            row = chromium_row(s["path"])
            val = row and chromium_decrypt(row[0], row[2], row[3], chromium_passwords(s["source"]))
            if not val:
                tried.append("%s: can't decrypt the cookie" % source_label(s))
                continue
            s = dict(s, cookie=val)
        try:
            _, n = check(s)
        except SessionExpired:
            tried.append("%s: the session there has expired" % source_label(s))
            continue
        save_session(dict(s, saved=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        print("Logged in from %s; %s unread chat message%s." % (source_label(s), n, "" if n == 1 else "s"))
        if s["source"] == "firefox":
            print("wh reads the cookie from Firefox on every run, so it stays fresh while you use willhaben there.")
        return
    raise AccountError("no working willhaben login found:\n  " + "\n  ".join(tried) +
                       "\nLog in at willhaben.at in your browser, then run `wh login` again (or `wh login --paste`).")


def cmd_logout(a):
    if os.path.exists(SESSION):
        os.unlink(SESSION)
        print("Forgot the willhaben session (%s). Your browser stays logged in." % SESSION)
    else:
        print("Not logged in.")


def cut(s, n):
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[:n - 1] + "…"


def cmd_chats(a):
    c = Client()
    rows = [chat_row(cv) for cv in conversations(c, a.limit)]
    if a.waiting:
        rows = [r for r in rows if r["waiting"] or r["unread"]]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return
    if not rows:
        print("No chats." if not a.waiting else "Nobody is waiting for an answer.")
        return
    print("%-8s  %-4s %3s  %-12s  %-16s  %-30s  %s" % ("id", "turn", "new", "last", "who", "ad", "last message"))
    for r in rows:
        print("%-8s  %-4s %3s  %-12s  %-16s  %-30s  %s" % (
            r["id"][:8], r["turn"], r["unread"] or "", when(r["at"]), cut(r["who"], 16),
            cut(r["ad"] + (" (%s €)" % r["price"] if r["price"] else ""), 30), cut(r["last"], 60)))
    print("\nturn: you = they wrote last, them = you did. --waiting: chats on live ads that need an answer, and unread "
          "ones. `wh chat ID` shows a chat.")


def cmd_chat(a):
    c = Client()
    cv = find_conversation(conversations(c, 100), a.chat)
    info, msgs = messages(c, cv["conversation_id"], a.limit)
    r = chat_row(info or cv)
    if a.json:
        print(json.dumps({"chat": r, "messages": [{"at": m.get("created_at"), "mine": bool(m.get("is_mine")),
                                                   "read": m.get("read"), "text": text(m.get("text")),
                                                   "type": m.get("type")} for m in msgs]},
                         ensure_ascii=False, indent=1))
        return
    print("%s  |  %s%s  |  ad %s%s" % (r["who"], r["ad"], " (%s €)" % r["price"] if r["price"] else "", r["ad_id"],
                                       "" if r["ad_status"] in (None, "active") else " (%s)" % r["ad_status"]))
    print("chat %s\n" % r["id"])
    for m in msgs:
        body = text(m.get("text")) if m.get("type") == "text" else "[%s]" % m.get("type")
        print("%s  %s: %s" % (when(m.get("created_at")), "me" if m.get("is_mine") else cut(r["who"], 12) or "them",
                              body.replace("\n", "\n" + " " * 16)))


def check_message(row, msg):
    """The message as it would go out, or AccountError."""
    msg = (msg or "").strip()
    if not msg:
        raise AccountError("nothing to send")
    if len(msg) > 4000:
        raise AccountError("that's %d characters; keep a chat message under 4000" % len(msg))
    if row["blocked"]:
        raise AccountError("this chat is blocked")
    return msg


def sent_or_raise(status, why, cid):
    if status == "error":
        raise AccountError("willhaben refused the message: %s" % why)
    if status != "sent":
        raise AccountError("not sure the message went out (%s). Check with `wh chat %s` before sending it again."
                           % (why, cid[:8]))


def cmd_send(a):
    msg = sys.stdin.read() if a.text == ["-"] else " ".join(a.text)
    if not msg.strip():
        raise AccountError("nothing to send")
    c = Client()
    r = chat_row(find_conversation(conversations(c, 100), a.chat))
    msg = check_message(r, msg)
    print("To:   %s\nAd:   %s\nLast: %s %s\n\n%s\n" % (r["who"], r["ad"], "they wrote" if r["turn"] == "you"
                                                       else "you wrote", cut(r["last"], 80), msg))
    if not confirm("Send this message to %s?" % r["who"], a.yes):
        return
    sent_or_raise(*send_message(c, r["id"], msg), r["id"])
    print("Sent.")


def cmd_myads(a):
    rows = my_ads(Client())
    if not a.all:
        rows = [r for r in rows if r["status"] not in ("sold", "deleted", "expired")]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return
    if not rows:
        print("No ads." if a.all else "No live ads (--all shows sold and expired ones).")
        return
    print("%-11s %-9s %8s %6s %8s  %-10s  %s" % ("id", "status", "price", "views", "watchers", "ends", "title"))
    for r in rows:
        print("%-11s %-9s %8s %6s %8s  %-10s  %s" % (
            r["id"], r["status"], ("%s €" % r["price"]) if r["price"] else "", r["views"] if r["views"] is not None
            else "", r["watchers"] if r["watchers"] is not None else "", (r["end"] or "")[:10], cut(r["title"], 60)))


def ad_number(s):
    m = re.search(r"(\d{6,})/?(?:[?#].*)?$", str(s).strip())
    if not m:
        raise AccountError("%r is not an ad number or link" % s)
    return m.group(1)


def cmd_edit(a):
    ad_id = ad_number(a.ad)
    body = None
    if a.text_file:
        with open(a.text_file, encoding="utf-8") as f:
            body = f.read()
    if a.price is None and a.title is None and body is None:
        raise AccountError("nothing to change: give --price, --title or --text-file")
    c = Client()
    ad, new, changes = plan_edit(c, ad_id, a.price, a.title, body)
    if not changes:
        print("Nothing changes: the ad already says that.")
        return
    print("Ad %s: %s\n\n%s\n" % (ad_id, text(ad.get("heading")), "\n".join(changes)))
    print("willhaben may check a saved ad again before it's live (usually minutes).")
    if not confirm("Save this change to your ad?", a.yes):
        return
    print(saved_text(save_and_check(c, ad_id, ad, new)))


def plan_edit(c, ad_id, price=None, title=None, body=None):
    """(the ad as loaded, the body to save, the changes in words). No changes: nothing to save."""
    if price is not None and not 0 <= price < 10_000_000:
        raise AccountError("price out of range")
    ad = edit_ad(c, ad_id)
    new = edit_body(ad, price, title, body)
    changes = []
    if price is not None and str(ad.get("price")) != new["price"]:
        changes.append("price: %s € -> %s €" % (ad.get("price"), new["price"]))
    if title is not None and ad.get("heading") != new["heading"]:
        changes.append("title: %s\n   -> %s" % (text(ad.get("heading")), new["heading"]))
    if body is not None and ad.get("description") != new["description"]:
        changes.append("text (%d -> %d characters):\n%s" % (len(text(ad.get("description"))),
                                                            len(text(new["description"])), text(new["description"])))
    return ad, new, changes


def save_and_check(c, ad_id, ad, new):
    """Saves, reads the ad back and returns its status; AccountError if what willhaben shows differs."""
    save_ad(c, ad, new)
    after = edit_ad(c, ad_id)
    wrong = [k for k in ("price", "heading", "description") if str(after.get(k)) != str(new[k])
             and not (k == "price" and float(after.get(k) or 0) == float(new[k] or 0))]
    if wrong:
        raise AccountError("saved, but willhaben now shows a different %s: check the ad" % ", ".join(wrong))
    return next((r["status"] for r in my_ads(c) if r["id"] == str(ad_id)), None)


def saved_text(status):
    if status == "passive":
        return "Saved and checked. willhaben is reviewing the change; the ad is offline until it's done (minutes)."
    return "Saved and checked%s." % (": the ad is %s" % status if status else "")


def doctor_lines():
    """(level, message) about the login, without any request."""
    try:
        s = load_session()
    except AccountError as e:
        return [("warn", str(e))]
    if not s:
        return [("info", "not logged in (`wh login`; only chats and own ads need it)")]
    mode = oct(os.stat(SESSION).st_mode & 0o777)
    out = [("ok" if mode == "0o600" else "warn", "%s, session file %s%s" % (
        source_label(s), SESSION.replace(os.path.expanduser("~"), "~", 1),
        "" if mode == "0o600" else " has mode %s, should be 600" % mode[2:]))]
    if s["source"] == "firefox":
        got = firefox_cookie(s["profile"]) if os.path.isdir(s["profile"]) else None
        if not got:
            out.append(("warn", "no willhaben login in that Firefox profile any more: log in at willhaben.at there"))
        elif got[1] < time.time():
            out.append(("warn", "the cookie in Firefox has expired: open willhaben.at in Firefox"))
        else:
            out.append(("ok", "cookie in Firefox valid until %s" % datetime.fromtimestamp(got[1]).strftime("%Y-%m-%d")))
    return out
