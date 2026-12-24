// Client of the app's HTTP API (part C). Paths are relative: the ingress path is not known.
let token = "";

async function read(path) {
  const r = await fetch("./" + path, { cache: "no-store" });
  const body = await r.json();
  if (path === "api/state") token = body.token;
  return { status: r.status, body };
}

async function send(path, body) {
  const png = body instanceof Blob;
  const r = await fetch("./" + path, {
    method: "POST",
    headers: { "Content-Type": png ? "image/png" : "application/json", "X-RZL-Token": token },
    body: png ? body : JSON.stringify(body),
  });
  return { status: r.status, body: await r.json() };
}

export { read, send };
