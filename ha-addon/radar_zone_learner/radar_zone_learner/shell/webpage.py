"""The status page of the app (0.8.0): what it does, what it learned, why a zone is on or off, what to do next.

Opened from Home Assistant's side panel through the Supervisor's ingress proxy. **Read-only**: there is no form and no command on
it, only GET (and HEAD) of the page itself; every answer stays on the entities. With the map editor (``PageServer.editor``, an
``editor_http.EditorHttp``) the side panel opens on the editor, this page is at ``./status``, and the server also takes the editor's POST
requests: with an exact Content-Length below the route's limit and the token of the running app. The proxy authenticates the user, so the server
accepts connections from the proxy (``172.30.32.2``) and from loopback only; everybody else gets 403. The page needs no other
host: styles, script and the drawing are inline, links are relative (the ingress path is not known to the app).

The page's threads only read ``layer.facts``, a dict the worker replaces as a whole. A port that cannot be bound costs the page,
not the app.
"""
from __future__ import annotations

import logging
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit

from . import explain as X
from .editor_http import CSP as EDITOR_CSP
from .editor_http import error

log = logging.getLogger("radar_zone_learner.page")

PAGE_PORT = 8098
ALLOWED = ("172.30.32.2", "127.0.0.1", "::1", "::ffff:127.0.0.1", "::ffff:172.30.32.2")
STALE_MS = 30_000
MAX_REQUESTS = 8                         # at the same time; more are answered 503
STATUS_CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
              "form-action 'none'")

_W = {
    "title": ("Presence Map", "Карта присутствия"), "now": ("Now", "Сейчас"), "next": ("What to do", "Что сделать"),
    "zones": ("Zones and why they are on or off", "Зоны и почему они заняты или свободны"),
    "watched": ("Places it is still studying", "Места, которые оно ещё изучает"),
    "journal": ("What happened lately", "Что происходило недавно"), "how": ("How it works", "Как это работает"),
    "map": ("Map", "Карта"), "no_zones": ("No zones yet.", "Зон пока нет."),
    "map_zones": ("The zones you drew on the map are on the main page.", "Зоны, нарисованные на карте, показаны на главной странице."),
    "editor": ("Map and zones", "Карта и зоны"),
    "no_watched": ("Nothing yet. The list is made at night, at {night}.", "Пока ничего. Список составляется ночью, в {night}."),
    "no_journal": ("Nothing since the app started.", "С запуска приложения ничего."),
    "map_note": ("Seen from above; the radar is at the bottom, distances in metres. Zones: green = occupied, orange = held, grey = free. "
                 "Circle with a letter: a place it asks about. Dashed circle: a place it is studying. Red dot: a person now.",
                 "Вид сверху; радар внизу, расстояния в метрах. Зоны: зелёная занята, оранжевая удерживается, серая свободна. "
                 "Кружок с буквой: место, о котором есть вопрос. Пунктирный: место, которое изучается. Красная точка: человек сейчас."),
    "action": ("Last press or answer:", "Последнее нажатие или ответ:"), "at": ("As of {at}", "По состоянию на {at}"),
    "wait": ("The app is starting, no data yet. The page updates by itself.", "Приложение запускается, данных пока нет. Страница "
             "обновится сама."),
    "stale": ("Attention: the data on this page are old, the app has not updated them for {t}.",
              "Внимание: данные на странице устарели, приложение не обновляло их {t}."),
    "on": ("occupied", "занята"), "held": ("held", "удерживается"), "off": ("free", "свободна"), "na": ("no data", "нет данных"),
    "export": ("Recording: 'Daily export' is ON. The app stores raw radar frames and copies one day per night to the folder "
               "share/radar_zone_learner/daily (the last 7 days). The files stay on your Home Assistant; the switch 'Daily export' stops it.",
               "Запись: «Daily export» включён. Приложение хранит сырые кадры радара и каждую ночь копирует один день в папку "
               "share/radar_zone_learner/daily (последние 7 дней). Файлы остаются на вашем Home Assistant; отключается "
               "переключателем «Daily export»."),
    "compressed": ("Diagnostics: {n} radar batches had timestamps too close together and were not used.",
                   "Диагностика: {n} пакетов радара пришли со слишком близкими метками времени и не использованы."),
    "nightly": ("Diagnostics: the nightly run failed {n} times since the start; see the app log.",
                "Диагностика: ночная обработка не удалась {n} раз с запуска; подробности в журнале приложения."),
    "lost": ("Connection to the app lost, trying again.", "Связь с приложением потеряна, пробую снова."),
}

_CSS = """
:root{color-scheme:light dark;--bg:#f4f5f7;--card:#fff;--fg:#1c1e21;--mut:#5f6670;--line:#d9dce1;--on:#1a7f45;--held:#9a6200;
--off:#5f6670;--acc:#0b63c5;--warn:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#111418;--card:#1b1f25;--fg:#e7e9ec;--mut:#a0a7b1;--line:#323842;--on:#5fd08d;
--held:#e9b04d;--off:#a0a7b1;--acc:#7db4f5;--warn:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:880px;margin:0 auto;padding:16px}h1{font-size:1.4rem;margin:0}h2{font-size:1.1rem;margin:0 0 8px}
h3{font-size:1rem;margin:0}header{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:12px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px;margin:0 0 12px}
p{margin:4px 0}ul,ol{margin:4px 0;padding-left:20px}li{margin:4px 0}.mut{color:var(--mut);font-size:.9rem}a{color:var(--acc)}
.big{font-size:1.1rem}.zone{border-top:1px solid var(--line);padding:12px 0}.zone:first-of-type{border-top:0;padding-top:0}
.st{font-weight:600}.on{color:var(--on)}.held{color:var(--held)}.off,.na{color:var(--off)}.warn{color:var(--warn)}
time{color:var(--mut);font-variant-numeric:tabular-nums;margin-right:8px}svg{width:100%;height:auto;display:block}
svg text{fill:var(--fg);font:16px system-ui,sans-serif}svg .ax{fill:var(--mut);font-size:14px}ul.log{list-style:none;padding:0}
"""

_JS = """
(function(){var m=document.getElementById('live'),l=document.getElementById('lost');function go(){
fetch('?part=1&lang='+document.documentElement.lang,{cache:'no-store'}).then(function(r){if(!r.ok)throw 0;return r.text()})
.then(function(t){m.innerHTML=t;l.hidden=true}).catch(function(){l.hidden=false}).then(function(){setTimeout(go,3000)})}
setTimeout(go,3000)})();
"""


def w(lang: str, key: str, **kw) -> str:
    text = _W[key][1 if lang == "ru" else 0]
    return text.format(**kw) if kw else text


def pick_lang(query_lang: Optional[str], accept: Optional[str], default: str) -> str:
    """The link's choice, else the browser's first language the page knows, else the option."""
    if query_lang in X.LANGS:
        return query_lang
    for part in (accept or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in X.LANGS:
            return code
    return X.lang_of(default)


# ---------------------------------------------------------------- the map
def _map_svg(facts: dict, lang: str) -> str:
    """The zones, the open places, the studied places and the people, from above, the radar at the bottom, 1 m = 60 units."""
    core = facts["core"]
    k = 60.0
    zones = [z for z in core["zones"] if len(z["poly_cm"]) > 2]
    marks = [(i["data"]["x_cm"], i["data"]["y_cm"], str(i["data"].get("tag", "?"))) for i in facts["items"]
             if isinstance(i["data"].get("x_cm"), int) and isinstance(i["data"].get("y_cm"), int)]
    xs = [q[0] for z in zones for q in z["poly_cm"]] + [m[0] for m in marks] + [c["x_cm"] for c in core["watched"]] \
        + [q[0] for q in core["live"]]
    ys = [q[1] for z in zones for q in z["poly_cm"]] + [m[1] for m in marks] + [c["y_cm"] for c in core["watched"]] \
        + [q[1] for q in core["live"]]
    half = min(7, max(3, int(max([abs(x) for x in xs] or [0]) / 100.0) + 1))
    deep = min(8, max(4, int(max(ys or [0]) / 100.0) + 1))
    width, height = 2 * half * k, deep * k + 24

    def px(x):
        return round((x / 100.0 + half) * k, 1)

    def py(y):
        return round((deep - y / 100.0) * k, 1)

    out = ['<svg viewBox="0 0 %d %d" role="img" aria-label="%s">' % (width, height, escape(w(lang, "map")))]
    for m in range(1, deep + 1):
        out.append('<line x1="0" x2="%d" y1="%s" y2="%s" stroke="var(--line)"/><text class="ax" x="4" y="%s">%d %s</text>'
                   % (width, py(m * 100), py(m * 100), py(m * 100) + 15, m, "м" if lang == "ru" else "m"))
    for z in zones:
        st = z["state"]
        col = "--off" if st is None or not st["occ"] else ("--on" if st["people"] else "--held")
        pts = " ".join("%s,%s" % (px(x), py(y)) for x, y in z["poly_cm"])
        out.append('<polygon points="%s" fill="var(%s)" fill-opacity=".25" stroke="var(%s)" stroke-width="2"/>' % (pts, col, col))
        out.append('<text x="%s" y="%s" text-anchor="middle">%s</text>'
                   % (px(z["x_cm"]), py(z["y_cm"]) + 5, escape(X.cut(X.zone_name(z["name"], lang), 18))))
    for c in core["watched"]:
        out.append('<circle cx="%s" cy="%s" r="12" fill="none" stroke="var(--mut)" stroke-dasharray="4 4"/>' % (px(c["x_cm"]), py(c["y_cm"])))
    for x, y, tag in marks:
        out.append('<circle cx="%s" cy="%s" r="15" fill="var(--card)" stroke="var(--acc)" stroke-width="2"/>'
                   '<text x="%s" y="%s" text-anchor="middle">%s?</text>' % (px(x), py(y), px(x), py(y) + 5, escape(tag)))
    for x, y in core["live"]:
        out.append('<circle cx="%s" cy="%s" r="7" fill="var(--warn)"/>' % (px(x), py(y)))
    out.append('<path d="M%s %s l-9 14 h18 z" fill="var(--acc)"/></svg>' % (px(0), deep * k))
    return "".join(out)


# ---------------------------------------------------------------- the page
def render_part(facts: Optional[dict], lang: str, hhmm: Callable[[int], str], day: Callable[[int], str], now_ms: int) -> str:
    """Everything that changes (what the script replaces)."""
    if facts is None:
        return "<section><p class='big'>%s</p></section>" % escape(w(lang, "wait"))
    core = facts["core"]
    e = escape
    out = []
    if now_ms - facts["made_ms"] > STALE_MS:
        out.append("<section><p class='warn'>%s</p></section>"
                   % e(w(lang, "stale", t=X.dur((now_ms - facts["made_ms"]) / 1000, lang))))
    out.append("<section><h2>%s</h2><p class='big'>%s</p>" % (e(w(lang, "now")), e(X.now_text(facts, lang))))
    seen = X.seen_text(facts, lang)
    if seen:
        out.append("<p>%s</p>" % e(seen))
    out.append("<p class='mut'>%s</p></section>" % e(w(lang, "at", at=hhmm(facts["made_ms"]))))

    out.append("<section><h2>%s</h2><ul>" % e(w(lang, "next")))
    for i, step in enumerate(X.next_steps(facts, lang)):
        out.append("<li%s>%s</li>" % (" class='big'" if i == 0 else "", e(step)))
    out.append("</ul>")
    if facts["items"]:
        out.append("<ol>%s</ol>" % "".join("<li>%s</li>" % e(X.question_text(i, facts, lang)) for i in facts["items"]))
    out.append("<p class='mut'>%s %s</p></section>" % (e(w(lang, "action")), e(X.action_text(facts["last_action"], lang))))

    out.append("<section><h2>%s</h2>" % e(w(lang, "zones")))
    if not core["zones"]:
        out.append("<p>%s</p>" % e(w(lang, "map_zones" if facts.get("map_zones") else "no_zones")))
    usable = X.phase(facts) in ("learn_first", "learn_on", "paused")
    for z in core["zones"]:
        st = z["state"]
        word = "na" if st is None or not st["valid"] or not usable else ("off" if not st["occ"] else ("on" if st["people"] else "held"))
        out.append("<div class='zone'><h3>%s <span class='st %s'>%s</span></h3><p>%s</p>"
                   % (e(X.zone_name(z["name"], lang)), word, e(w(lang, word)), e(X.zone_reason(z, facts, lang, hhmm))))
        warn = X.zone_warning(facts, z, lang)
        if warn:
            out.append("<p class='warn'>%s</p>" % e(warn))
        out.append("<p class='mut'>%s %s</p></div>" % (e(X.zone_origin(z, lang, day)), e(X.zone_delay(z, lang))))
    if core["zones"]:
        out.append("<p class='mut'>%s</p>" % e(X.tr(lang, "do_blueprint")))
    out.append("</section>")

    out.append("<section><h2>%s</h2>%s<p class='mut'>%s</p></section>"
               % (e(w(lang, "map")), _map_svg(facts, lang), e(w(lang, "map_note"))))

    m = core["nightly_at_min"]
    out.append("<section><h2>%s</h2>" % e(w(lang, "watched")))
    if core["watched"]:
        out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % e(X.watched_text(c, lang)) for c in core["watched"]))
    else:
        out.append("<p>%s</p>" % e(w(lang, "no_watched", night="%02d:%02d" % (m // 60, m % 60))))
    out.append("</section>")

    out.append("<section><h2>%s</h2>" % e(w(lang, "journal")))
    if facts["journal"]:
        out.append("<ul class='log'>%s</ul>" % "".join(
            "<li><time>%s</time>%s</li>" % (e(hhmm(j["ms"])), e(X.entry_text(j, lang))) for j in reversed(facts["journal"])))
    else:
        out.append("<p>%s</p>" % e(w(lang, "no_journal")))
    out.append("</section>")

    notes = []
    if facts["daily_export"]:
        notes.append(w(lang, "export"))
    if core["compressed"]:
        notes.append(w(lang, "compressed", n=core["compressed"]))
    if core["nightly_errors"]:
        notes.append(w(lang, "nightly", n=core["nightly_errors"]))
    if notes:
        out.append("<section>%s</section>" % "".join("<p class='mut'>%s</p>" % e(n) for n in notes))
    return "".join(out)


def render_page(facts: Optional[dict], lang: str, hhmm, day, now_ms: int) -> str:
    e = escape
    how = ""
    if facts is not None:
        how = "<section><h2>%s</h2>%s</section>" % (e(w(lang, "how")), "".join(
            "<h3>%s</h3><p>%s</p>" % (e(head), e(body)) for head, body in X.how_it_works(facts["core"], lang)))
    back = "<a href='./'>%s</a> " % e(w(lang, "editor")) if facts is not None and facts.get("map_zones") is not None else ""
    other, label = ("en", "English") if lang == "ru" else ("ru", "Русский")
    return ("<!DOCTYPE html><html lang='%s'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,"
            "initial-scale=1'><title>%s</title><style>%s</style><noscript><meta http-equiv='refresh' content='10'></noscript></head>"
            "<body><main><header><h1>%s</h1>%s<a href='?lang=%s' lang='%s'>%s</a></header><p id='lost' class='warn' role='status' hidden>%s</p>"
            "<div id='live'>%s</div>%s</main><script>%s</script></body></html>"
            % (lang, e(w(lang, "title")), _CSS, e(w(lang, "title")), back, other, other, label, e(w(lang, "lost")),
               render_part(facts, lang, hhmm, day, now_ms), how, _JS))


# ---------------------------------------------------------------- the server
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        log.debug("page request failed", exc_info=True)            # a closed browser tab is no news


class PageServer:
    """``start`` / ``stop`` like ``HealthServer``; ``start`` returns False (and logs) when the port cannot be bound."""

    def __init__(self, layer, port: int = PAGE_PORT, host: str = "0.0.0.0", clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.layer = layer
        self.port = port
        self.host = host
        self.clock_ms = clock_ms
        self.monotonic = monotonic
        self.editor = None                       # set by ``service.main``; None: the status page only, as in 0.8.0
        self._slots = threading.BoundedSemaphore(MAX_REQUESTS)
        self._server: Optional[_Server] = None
        self._thread: Optional[threading.Thread] = None

    def respond(self, client: str, target: str, accept_language: Optional[str]) -> tuple:
        """(status, body) of a GET."""
        if client not in ALLOWED:
            return 403, "Forbidden"
        url = urlsplit(target)
        if url.path.strip("/") not in ("", "index.html"):
            return 404, "Not found"
        q = parse_qs(url.query)
        lang = pick_lang((q.get("lang") or [None])[0], accept_language, self.layer.language)
        self.layer.viewed_at = self.monotonic()
        render = render_part if "part" in q else render_page
        return 200, render(self.layer.facts, lang, self.layer.hhmm, self.layer.day, self.clock_ms())

    def start(self) -> bool:
        page = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 15
            server_version = "radar_zone_learner"
            sys_version = ""

            def do_GET(self, head: bool = False) -> None:
                self._guarded(lambda: self._get(head))

            def _guarded(self, fn) -> None:
                if not page._slots.acquire(blocking=False):
                    self.close_connection = True
                    self._send(503, "text/plain; charset=utf-8", b"Busy")
                    return
                try:
                    fn()
                finally:
                    page._slots.release()

            def _get(self, head: bool) -> None:
                client, target = self.client_address[0], self.path
                try:
                    if page.editor is not None and client in ALLOWED:
                        url = urlsplit(target)
                        path = url.path.lstrip("/")
                        reply = page.editor.get(path, parse_qs(url.query))
                        if reply is not None:
                            self._reply(reply, head)
                            return
                        target = "/?" + url.query if path.rstrip("/") == "status" else "/" + path
                    status, body = page.respond(client, target, self.headers.get("Accept-Language"))
                except Exception:
                    log.exception("the page could not be made")
                    status, body = 500, "Internal error"
                self._send(status, "text/html; charset=utf-8" if status == 200 else "text/plain; charset=utf-8", body.encode("utf-8"),
                           head=head)

            def do_POST(self) -> None:
                if page.editor is None:
                    self.send_error(501, "Unsupported method ('POST')")
                    return
                self._guarded(self._post)

            def _post(self) -> None:
                editor = page.editor
                self.close_connection = True              # an unread body must not be taken for the next request
                if self.client_address[0] not in ALLOWED:
                    self._send(403, "text/plain; charset=utf-8", b"Forbidden")
                    return
                path = urlsplit(self.path).path.lstrip("/")
                limit = editor.body_limit(path)
                length = self.headers.get("Content-Length") or ""
                try:
                    if limit is None:
                        reply = error(404, "not_found", "Not found")
                    elif self.headers.get("Transfer-Encoding") or not (length.isascii() and length.isdigit()):
                        reply = error(411, "no_length", "The request has no length.")
                    elif int(length) > limit:
                        reply = error(413, "too_large", "This is too large to be stored.")
                    else:
                        data = self.rfile.read(int(length))      # also before a refusal: closing on an unread body loses the answer
                        reply = editor.refuse(self.headers)
                        if reply is None:
                            reply = editor.post(path, data) if len(data) == int(length) else error(400, "cut_off", "The request was cut off.")
                except Exception as exc:                  # its text may hold what the owner typed: the log gets the traceback only
                    log.error("request %s failed: %s", path, exc.__class__.__name__, exc_info=True)
                    reply = error(500, "internal", "Something went wrong in the app; see its log.")
                self._reply(reply)

            def _reply(self, reply, head: bool = False) -> None:
                self._send(reply.status, reply.ctype, reply.data(), EDITOR_CSP, reply.headers, head)

            def _send(self, status: int, ctype: str, data: bytes, csp: str = STATUS_CSP, headers=None, head: bool = False) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", csp)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                if not head:
                    self.wfile.write(data)

            def do_HEAD(self) -> None:
                self.do_GET(head=True)

            def log_message(self, fmt, *args) -> None:
                pass

        try:
            self._server = _Server((self.host, self.port), Handler)
        except OSError as exc:
            log.warning("status page: port %d cannot be opened (%s); the app runs without the page", self.port, exc.strerror)
            return False
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.5}, name="rzl-page", daemon=True)
        self._thread.start()
        log.info("status page on port %d (open it from the side panel of Home Assistant)", self.port)
        return True

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
