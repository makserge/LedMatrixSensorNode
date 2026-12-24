// Client of the app's HTTP API (part C). Paths are relative: the ingress path is not known.
let token = "";
const LOST = "Connection to the app lost, trying again; your changes are kept in this browser.";

// A failure of the network or an answer that is not ours (a proxy's error page) comes back as status 0.
async function ask(path, options, ms) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await fetch("./" + path, { cache: "no-store", ...options, signal: ctl.signal });
    const body = await r.json();
    if (typeof body !== "object" || body === null) throw new Error("not an answer of the app");
    if (path === "api/state" && body.token) token = body.token;
    return { status: r.status, body };
  } catch (e) {
    return { status: 0, body: { ok: false, error: "lost", text: LOST } };
  } finally {
    clearTimeout(timer);
  }
}

const read = (path, ms = 15000) => ask(path, {}, ms);

// The app makes a new token when it restarts: get it and try once more. The caller's data are not touched.
async function send(path, body) {
  const png = body instanceof Blob;
  const data = png ? body : JSON.stringify(body);
  const once = () => ask(path, { method: "POST", body: data,
    headers: { "Content-Type": png ? "image/png" : "application/json", "X-RZL-Token": token } }, 30000);
  let r = await once();
  if (r.status === 403 && r.body.error === "token") {
    const s = await read("api/state");
    if (s.status === 200) r = await once();
  }
  return r;
}

export { read, send, LOST };
