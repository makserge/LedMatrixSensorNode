"""Headless Chrome for the tests of the page (part C), driven over a pipe with the standard library only: no package, no open port.

The profile is a new empty directory each time, and no name but 127.0.0.1 resolves inside the browser.
"""
from __future__ import annotations

import base64
import fcntl
import json
import os
import select
import shutil
import subprocess
import tempfile
import time
from typing import Optional

PLACES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser")


def find_chrome() -> Optional[str]:
    env = os.environ.get("RZL_CHROME")
    if env is not None:
        return env or None                         # RZL_CHROME= (empty) switches these tests off
    return next((p for p in PLACES if os.access(p, os.X_OK)), None) or shutil.which("google-chrome") or shutil.which("chromium")


class PageError(AssertionError):
    pass


class NoAnswer(PageError):
    pass


class Browser:
    def __init__(self, exe: str) -> None:
        self.dir = tempfile.mkdtemp(prefix="rzl-chrome-")
        to_r, self._w = os.pipe()
        self._r, from_w = os.pipe()
        args = [exe, "--headless=new", "--remote-debugging-pipe", "--user-data-dir=" + self.dir, "--no-first-run", "--no-default-browser-check",
                "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-extensions", "--disable-gpu", "--hide-scrollbars",
                "--metrics-recording-only", "--no-pings", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1", "about:blank"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")
        # Chrome reads its commands from descriptor 3 and answers on 4; high numbers here, so that neither is overwritten on the way there
        ends = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 50) for fd in (to_r, from_w)]
        self.proc = subprocess.Popen(["/bin/bash", "-c", 'exec 3<&%d 4>&%d; exec "$@"' % tuple(ends), "chrome", *args],
                                     pass_fds=ends, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for fd in (to_r, from_w, *ends):
            os.close(fd)
        self._buf, self._id, self.events = b"", 0, []

    def close(self) -> None:
        try:
            self.call("Browser.close", wait=5)
        except (PageError, OSError):
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        os.close(self._w)
        os.close(self._r)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _read(self, until: float) -> dict:
        while b"\0" not in self._buf:
            if not select.select([self._r], [], [], max(0.0, until - time.monotonic()))[0]:
                raise NoAnswer("the browser does not answer")
            data = os.read(self._r, 1 << 20)
            if not data:
                raise PageError("the browser is gone")
            self._buf += data
        msg, self._buf = self._buf.split(b"\0", 1)
        return json.loads(msg)

    def call(self, method: str, params: Optional[dict] = None, session: Optional[str] = None, wait: float = 20) -> dict:
        self._id += 1
        mine = self._id
        msg = {"id": mine, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        data = json.dumps(msg).encode() + b"\0"
        while data:
            data = data[os.write(self._w, data):]
        until = time.monotonic() + wait
        while True:
            got = self._read(until)
            if got.get("id") == mine:
                if "error" in got:
                    raise PageError(method + ": " + got["error"]["message"])
                return got["result"]
            if "method" in got:
                self.events.append(got)

    def page(self, url: str, width: int, height: int, touch: bool = False) -> "Page":
        try:
            page = Page(self, width, height, touch)
        except NoAnswer:                             # a browser that has only just started, on a busy computer: a new tab at times stays dead
            page = Page(self, width, height, touch)
        page.go(url)
        return page


class Page:
    """One tab with an empty storage of its own. Errors of the page and refusals of its CSP are collected in ``errors()``."""

    def __init__(self, browser: Browser, width: int, height: int, touch: bool) -> None:
        self.b = browser
        self.context = browser.call("Target.createBrowserContext")["browserContextId"]
        self.target = browser.call("Target.createTarget", {"url": "about:blank", "browserContextId": self.context})["targetId"]
        self.session = browser.call("Target.attachToTarget", {"targetId": self.target, "flatten": True})["sessionId"]
        for d in ("Page", "Runtime", "Log", "DOM"):
            self.call(d + ".enable")
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": touch})
        if touch:
            self.call("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 2})
        self.touch = touch

    def call(self, method: str, params: Optional[dict] = None, wait: float = 20) -> dict:
        return self.b.call(method, params, self.session, wait)

    def close(self) -> None:
        self.b.call("Target.disposeBrowserContext", {"browserContextId": self.context})

    def go(self, url: str) -> None:
        self.call("Page.navigate", {"url": url})

    def errors(self) -> list:
        self.js("1")
        out = []
        for e in self.b.events:
            if e.get("sessionId") != self.session:
                continue
            p = e["params"]
            if e["method"] == "Runtime.exceptionThrown":
                d = p["exceptionDetails"]
                out.append(d.get("exception", {}).get("description") or d["text"])
            elif e["method"] == "Log.entryAdded" and p["entry"]["level"] == "error" and p["entry"].get("source") != "network":
                out.append(p["entry"]["text"])
        return out

    def js(self, code: str):
        r = self.call("Runtime.evaluate", {"expression": code, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise PageError(d.get("exception", {}).get("description") or d["text"])
        return r["result"].get("value")

    def until(self, code: str, what: str = "", secs: float = 20):
        end = time.monotonic() + secs
        while True:
            try:
                v, why = self.js(code), ""
            except PageError as exc:                     # the page or the element is not there yet
                v, why = None, str(exc)
            if v:
                return v
            if time.monotonic() > end:
                raise PageError("not seen in %.0f s: %s %s\n%s" % (secs, what or code, why, self.js("(document.querySelector('.sheet') || document.body || {}).innerText?.slice(0, 1500)")))
            time.sleep(0.04)

    def text(self) -> str:
        return self.js("document.body.innerText")

    def see(self, words: str) -> None:
        self.until("document.body.innerText.includes(%s)" % json.dumps(words), "text " + repr(words))

    # ------------------------------------------------------------ hands
    def _spot(self, find: str, what: str) -> tuple:
        """The middle of an element, after it was scrolled into view; what lies on top of it must be the element itself."""
        got = self.until("(() => { const e = %s; if (!e || e.disabled) return null; e.scrollIntoView({block: 'nearest'}); const r = e.getBoundingClientRect();"
                         " if (!r.width || !r.height) return null; const x = r.x + r.width / 2, y = r.y + r.height / 2, t = document.elementFromPoint(x, y);"
                         " return t && (e.contains(t) || t.contains(e)) ? [x, y] : null; })()" % find, what)
        return got[0], got[1]

    def click(self, words: str, within: str = "body", nth: int = 0) -> None:
        """A button or link by its text or label, the way a finger finds it."""
        find = ("[...document.querySelector(%s).querySelectorAll('button,a,label.btn,summary')].filter(e => e.checkVisibility() && "
                "((e.innerText || '').trim() === %s || e.getAttribute('aria-label') === %s))[%d]") % (json.dumps(within), json.dumps(words), json.dumps(words), nth)
        self.tap(*self._spot(find, "button " + repr(words)))

    def click_css(self, css: str) -> None:
        self.tap(*self._spot("document.querySelector(%s)" % json.dumps(css), css))

    def tap(self, x: float, y: float) -> None:
        self.drag([(x, y)])

    def drag(self, points: list, hold: float = 0) -> None:
        """Down at the first point, through the others, up. A finger on a touch page, else the mouse."""
        if self.touch:
            def send(kind, p):
                self.call("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": p[0], "y": p[1]}] if p else []})
            send("touchStart", points[0])
            time.sleep(hold)
            for p in self._way(points):
                send("touchMove", p)
            send("touchEnd", None)
        else:
            def mouse(kind, p, buttons):
                self.call("Input.dispatchMouseEvent", {"type": kind, "x": p[0], "y": p[1], "button": "left" if kind != "mouseMoved" or buttons else "none", "buttons": buttons, "clickCount": 1})
            mouse("mouseMoved", points[0], 0)
            mouse("mousePressed", points[0], 1)
            time.sleep(hold)
            for p in self._way(points):
                mouse("mouseMoved", p, 1)
            mouse("mouseReleased", points[-1], 0)

    @staticmethod
    def _way(points: list) -> list:
        out = []
        for a, b in zip(points, points[1:]):
            out += [(a[0] + (b[0] - a[0]) * i / 5, a[1] + (b[1] - a[1]) * i / 5) for i in range(1, 6)]
        return out

    def pinch(self, a: tuple, b: tuple, to_a: tuple, to_b: tuple) -> None:
        def send(kind, *ps):
            self.call("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": p[0], "y": p[1], "id": i} for i, p in enumerate(ps)]})
        send("touchStart", a)
        send("touchStart", a, b)
        for i in range(1, 6):
            send("touchMove", *[(p[0] + (q[0] - p[0]) * i / 5, p[1] + (q[1] - p[1]) * i / 5) for p, q in ((a, to_a), (b, to_b))])
        send("touchEnd")

    def key(self, name: str) -> None:
        code = {"Escape": 27, "Enter": 13, "ArrowRight": 39, "ArrowLeft": 37, "ArrowUp": 38, "ArrowDown": 40, "Delete": 46}[name]
        for kind in ("keyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", {"type": kind, "key": name, "code": name, "windowsVirtualKeyCode": code})

    def type(self, css: str, words: str) -> None:
        """Into the field, instead of what is in it."""
        self.click_css(css)
        self.until("(() => { const e = document.querySelector(%s); if (!e || e.disabled) return false; e.focus(); if (e.select) e.select();"
                   " return document.activeElement === e; })()" % json.dumps(css), "field " + css)      # the tap may have drawn it anew
        if words:
            self.call("Input.insertText", {"text": words})
        else:
            self.js("(() => { const e = document.activeElement; e.value = ''; e.dispatchEvent(new Event('input', {bubbles: true})); })()")

    def choose(self, css: str, value: str) -> None:
        self.until("(() => { const e = document.querySelector(%s); if (!e) return false; e.value = %s;"
                   " e.dispatchEvent(new Event(e.tagName === 'SELECT' ? 'change' : 'input', {bubbles: true})); return true; })()" % (json.dumps(css), json.dumps(value)), css)

    def files(self, css: str, path: str) -> None:
        self.until("!!document.querySelector(%s)" % json.dumps(css), css)
        doc = self.call("DOM.getDocument")["root"]["nodeId"]
        node = self.call("DOM.querySelector", {"nodeId": doc, "selector": css})["nodeId"]
        self.call("DOM.setFileInputFiles", {"nodeId": node, "files": [path]})

    def on_map(self, x: float, y: float) -> tuple:
        """Picture pixels -> screen, once the map stands still (it fits itself to the frame after a step of the wizard)."""
        code = "(() => { const p = new DOMPoint(%r, %r).matrixTransform(document.querySelector('.scene').getScreenCTM()); return [p.x, p.y]; })()" % (x, y)
        last, end = self.until(code, "the map"), time.monotonic() + 5
        while time.monotonic() < end:
            self.js("new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(() => ok(1))))")
            now = self.js(code)
            if now == last:
                break
            last = now
        return tuple(last)

    def shot(self, path: str) -> None:
        with open(path, "wb") as f:
            f.write(base64.b64decode(self.call("Page.captureScreenshot", {"format": "png"})["data"]))
