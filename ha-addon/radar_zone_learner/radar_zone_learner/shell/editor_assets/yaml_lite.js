// Small YAML reader and writer for actions (part C). The server receives JSON only. Read: maps, lists, scalars, quotes, flow [..] {..},
// comments, text blocks (| and >). Refused with a sentence: anchors, tags (!secret), tabs, several documents, repeated keys.
class YamlError extends Error {
  constructor(text, line) { super(line ? "Line " + line + ": " + text : text); this.line = line; }
}

const INT = /^[-+]?(0|[1-9][0-9]*)$/, FLOAT = /^[-+]?([0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)([eE][-+]?[0-9]+)?$/;

function plain(s, line) {
  if (s === "" || s === "~" || /^(null|Null|NULL)$/.test(s)) return null;
  if (/^(true|True|TRUE|yes|Yes|YES|on|On|ON)$/.test(s)) return true;              // as Home Assistant reads it
  if (/^(false|False|FALSE|no|No|NO|off|Off|OFF)$/.test(s)) return false;
  if (INT.test(s) && Number.isSafeInteger(+s)) return +s;
  if (FLOAT.test(s) && /[.eE]/.test(s) && Number.isFinite(+s)) return +s;
  if (/^[&*]/.test(s)) throw new YamlError("anchors (& and *) are not supported here.", line);
  if (s[0] === "!") throw new YamlError("tags such as !secret or !input are not supported here.", line);
  if (/^[@`%]/.test(s)) throw new YamlError("put text that starts with " + s[0] + " in quotes.", line);
  return s;
}

// YAML knows the space and the tab only: a no-break space is part of the text.
const trim = (s) => s.replace(/^[ \t\n]+|[ \t\n]+$/g, "");
const trimEnd = (s) => s.replace(/[ \t]+$/, "");

// Without a comment and the blanks at the end; a # inside quotes stays.
function stripComment(s) {
  let q = null;
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (q === '"' && c === "\\") i++;
    else if (q) { if (c === q) q = null; }
    else if ((c === '"' || c === "'") && (i === 0 || /[\s[{,:-]/.test(s[i - 1]))) q = c;
    else if (c === "#" && (i === 0 || /[ \t]/.test(s[i - 1]))) return trimEnd(s.slice(0, i));
  }
  return trimEnd(s);
}

const ESC = { n: "\n", t: "\t", r: "\r", "0": "\0", '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", e: "\x1b", a: "\x07", v: "\v", " ": " " };

// A quoted text from s[i]: [text, index after it].
function quoted(s, i, line) {
  const q = s[i];
  let out = "";
  for (let j = i + 1; j < s.length; j++) {
    const c = s[j];
    if (c === q) {
      if (q === "'" && s[j + 1] === "'") { out += "'"; j++; continue; }
      return [out, j + 1];
    }
    if (q === '"' && c === "\\") {
      const e = s[++j], n = { x: 2, u: 4, U: 8 }[e];
      if (n) {
        const hex = s.slice(j + 1, j + 1 + n);
        if (!/^[0-9a-fA-F]+$/.test(hex) || hex.length !== n || parseInt(hex, 16) > 0x10ffff) throw new YamlError("bad escape \\" + e + ".", line);
        out += String.fromCodePoint(parseInt(hex, 16)); j += n;
      } else if (e in ESC) out += ESC[e];
      else throw new YamlError("bad escape \\" + (e || "") + ".", line);
    } else out += c;
  }
  throw new YamlError("a quote is not closed.", line);
}

function put(map, key, value, line) {
  const k = String(key);
  if (k === "__proto__") throw new YamlError("this key is not allowed.", line);
  if (Object.prototype.hasOwnProperty.call(map, k)) throw new YamlError("\u201c" + k + "\u201d is there twice.", line);
  map[k] = value;
}

function flow(s, line) {
  let i = 0;
  const ws = () => { while (/\s/.test(s[i] || "")) i++; };
  function value(depth) {
    if (depth > 20) throw new YamlError("this is nested too deeply.", line);
    ws();
    const c = s[i];
    if (c === undefined) throw new YamlError("a bracket is not closed.", line);
    if (c === '"' || c === "'") { const [t, j] = quoted(s, i, line); i = j; return t; }
    if (c === "[") {
      const out = []; i++;
      for (;;) {
        ws();
        if (s[i] === "]") { i++; return out; }
        out.push(value(depth + 1)); ws();
        if (s[i] === ",") i++;
        else if (s[i] === undefined) throw new YamlError("a bracket is not closed.", line);
        else if (s[i] !== "]") throw new YamlError("a comma or ] is missing in the list.", line);
      }
    }
    if (c === "{") {
      if (s[i + 1] === "{" || s[i + 1] === "%") throw new YamlError("put templates like {{ zone }} in quotes.", line);
      const out = {}; i++;
      for (;;) {
        ws();
        if (s[i] === "}") { i++; return out; }
        if (s[i] === undefined) throw new YamlError("a bracket is not closed.", line);
        let k;
        if (s[i] === '"' || s[i] === "'") { const [t, j] = quoted(s, i, line); k = t; i = j; }
        else { const j = i; while (i < s.length && !/[:,{}[\]]/.test(s[i])) i++; k = s.slice(j, i).trim(); }
        ws();
        if (s[i] !== ":" || k === "") throw new YamlError("a colon is missing inside { }.", line);
        i++; ws();
        put(out, k, s[i] === "," || s[i] === "}" ? null : value(depth + 1), line); ws();
        if (s[i] === ",") i++;
        else if (s[i] === undefined) throw new YamlError("a bracket is not closed.", line);
        else if (s[i] !== "}") throw new YamlError("a comma or } is missing.", line);
      }
    }
    const j = i;
    while (i < s.length && !/[,\]}[{]/.test(s[i])) i++;
    const t = trim(s.slice(j, i));
    if (t === "") throw new YamlError("a value is missing in the brackets.", line);
    return plain(t, line);
  }
  const v = value(0); ws();
  if (i < s.length) throw new YamlError("there is something after the closing bracket.", line);
  return v;
}

// "key: rest" -> [key, rest], or null.
function splitKey(s, line) {
  if (s[0] === '"' || s[0] === "'") {
    const [k, j] = quoted(s, 0, line), m = /^\s*:(\s+|$)/.exec(s.slice(j));
    return m ? [k, s.slice(j + m[0].length)] : null;
  }
  if (/^[[{]/.test(s)) return null;
  const m = /:(\s+|$)/.exec(s);
  return m && m.index > 0 ? [s.slice(0, m.index).trim(), s.slice(m.index + m[0].length)] : null;
}

function parseYaml(text) {
  const raw = String(text).replace(/^\ufeff/, "").replace(/\r\n?/g, "\n").split("\n");
  const lines = raw.map((t, i) => {
    const ind = /^ */.exec(t)[0].length;
    return { n: i + 1, ind, raw: t, s: stripComment(t.slice(ind)) };
  });
  let p = 0;
  const skip = () => { while (p < lines.length && lines[p].s === "") p++; };

  function scalar(s, line, ind) {
    const block = /^([|>])([+-]?)$/.exec(s);
    if (block) return textBlock(block[1], block[2], ind);
    if (/^[|>][0-9+-]+$/.test(s)) throw new YamlError("this kind of text block is not supported; use | or >.", line);
    if (s[0] === '"' || s[0] === "'") {
      const [t, j] = quoted(s, 0, line);
      if (s.slice(j).trim() !== "") throw new YamlError("there is something after the closing quote.", line);
      return t;
    }
    if (s[0] === "[" || s[0] === "{") {
      let all = s, last = null;                                                  // brackets may go on over several lines
      for (;;) {
        try { return flow(all, line); } catch (e) {
          if (!/not closed/.test(e.message)) throw e;
          last = e;
        }
        if (p >= lines.length) throw last;
        all += " " + lines[p++].s;
      }
    }
    if (/:\s/.test(s) || s.endsWith(":")) throw new YamlError("put text that contains a colon in quotes.", line);
    return plain(s, line);
  }

  function textBlock(kind, chomp, ind) {
    const out = [];
    let width = null;
    while (p < lines.length) {
      const l = lines[p];
      if (trim(l.raw) === "") { out.push(""); p++; continue; }
      if (l.ind <= ind) break;
      if (width === null) width = l.ind;
      if (l.ind < width) throw new YamlError("this line of the text is indented less than the first one.", l.n);
      out.push(l.raw.slice(width)); p++;
    }
    while (out.length && out[out.length - 1] === "") out.pop();
    let t = "";
    if (kind === "|") t = out.join("\n");
    else {                                                                       // folded: the breaks beside a line that is indented further stay
      let blank = 0, further = null;                                            // further: of the line before; null: there is none
      for (const l of out) {
        if (l === "") { blank++; continue; }
        const more = /^[ \t]/.test(l), kept = further !== null && (more || further);
        t += (further !== null && !blank && !kept ? " " : "\n".repeat(blank + (kept ? 1 : 0))) + l;
        blank = 0; further = more;
      }
    }
    return t + (chomp === "-" || !out.length ? "" : "\n");
  }

  function node(ind, depth) {
    if (depth > 20) throw new YamlError("this is nested too deeply.", lines[p].n);
    return /^-(\s|$)/.test(lines[p].s) ? list(ind, depth) : map(ind, depth);
  }

  function under(ind, listToo, depth) {                                          // the value on the lines below a "key:" or a "-"
    skip();
    if (p >= lines.length) return null;
    const l = lines[p];
    if (l.ind > ind || (listToo && l.ind === ind && /^-(\s|$)/.test(l.s))) return value(l.ind, depth + 1);
    return null;
  }

  function value(ind, depth) {
    const l = lines[p];
    if (/^-(\s|$)/.test(l.s) || splitKey(l.s, l.n)) return node(ind, depth);
    p++;
    return scalar(l.s, l.n, ind - 1);
  }

  function list(ind, depth) {
    const out = [];
    for (skip(); p < lines.length && lines[p].ind === ind && /^-(\s|$)/.test(lines[p].s); skip()) {
      const l = lines[p], rest = l.s.slice(1), pad = /^\s*/.exec(rest)[0].length, s = trim(rest);
      if (s === "") { p++; out.push(under(ind, false, depth)); continue; }
      if (/^-(\s|$)/.test(s) || splitKey(s, l.n)) {                               // "- key: value": a map that starts on this line
        lines[p] = { n: l.n, ind: ind + 1 + pad, raw: " ".repeat(ind + 1 + pad) + s, s };
        out.push(node(ind + 1 + pad, depth + 1));
      } else { p++; out.push(scalar(s, l.n, ind)); }
    }
    if (p < lines.length && lines[p].ind > ind) throw new YamlError("this line is indented differently from the ones above.", lines[p].n);
    return out;
  }

  function map(ind, depth) {
    const out = {};
    for (skip(); p < lines.length && lines[p].ind === ind; skip()) {
      const l = lines[p];
      if (/^-(\s|$)/.test(l.s)) break;
      if (l.s === "?" || l.s.startsWith("? ")) throw new YamlError("this form of a key is not supported.", l.n);
      const kv = splitKey(l.s, l.n);
      if (!kv) throw new YamlError("\u201ckey: value\u201d is expected here.", l.n);
      if (/^[&*!]/.test(l.s)) plain(l.s, l.n);
      p++;
      put(out, kv[0], kv[1] === "" ? under(ind, true, depth) : scalar(kv[1], l.n, ind), l.n);
    }
    if (p < lines.length && lines[p].ind > ind) throw new YamlError("this line is indented differently from the ones above.", lines[p].n);
    return out;
  }

  for (const l of lines) {
    if (/^\s*\t/.test(l.raw)) throw new YamlError("use spaces, not tabs, at the beginning of a line.", l.n);
  }
  skip();
  if (p < lines.length && lines[p].ind === 0 && lines[p].s === "---") { p++; skip(); }
  if (p >= lines.length) return null;
  const v = value(lines[p].ind, 0);
  skip();
  if (p < lines.length) {
    throw new YamlError(/^(---|\.\.\.)$/.test(lines[p].s) ? "only one document is supported." : "this line does not fit to the ones above.", lines[p].n);
  }
  return v;
}

// JSON or YAML, whichever it is.
function parseAny(text) {
  const t = String(text).trim();
  if (/^[[{]/.test(t)) {
    try {
      const v = JSON.parse(t);
      if (JSON.stringify(v).includes('"__proto__"')) throw new YamlError("the key __proto__ is not allowed.");
      return v;
    } catch (e) { if (e instanceof YamlError) throw e; }
  }
  return parseYaml(text);
}

function dumpScalar(v) {
  if (v === null || v === undefined) return "null";
  if (typeof v !== "string") return String(v);
  let same = false;
  try { same = plain(v, 0) === v; } catch (e) { same = false; }
  // [0-9:]+ with a colon is a number of base 60 for Home Assistant's reader, a date is a date: both must stay text
  if (same && v === v.trim() && !/^[-?:,[\]{}#&*!|>'"%@`]/.test(v) && !/: |:$| #|[\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(v)
      && !/^[-+.\d][\d_.:eE+-]*$/.test(v) && !/^0[xob]/i.test(v) && !/^\d{4}-\d/.test(v) && !/^(y|n|=|<<|\.inf|\.nan|---|\.\.\.)$/i.test(v)) return v;
  return JSON.stringify(v).replace(/[\x7f-\x9f\u2028\u2029]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
}

function dumpYaml(v, ind = 0) {
  const pad = " ".repeat(ind);
  if (Array.isArray(v)) {
    if (!v.length) return pad + "[]\n";
    return v.map((x) => {
      if (x !== null && typeof x === "object" && Object.keys(x).length) return pad + "- " + dumpYaml(x, ind + 2).slice(ind + 2);
      return pad + "- " + inline(x) + "\n";
    }).join("");
  }
  if (v !== null && typeof v === "object") {
    const keys = Object.keys(v);
    if (!keys.length) return pad + "{}\n";
    return keys.map((k) => {
      const x = v[k], head = pad + dumpScalar(k) + ":";
      if (x !== null && typeof x === "object" && Object.keys(x).length) return head + "\n" + dumpYaml(x, ind + 2);
      return head + " " + inline(x) + "\n";
    }).join("");
  }
  return pad + dumpScalar(v) + "\n";
}

function inline(x) { return Array.isArray(x) ? "[]" : x !== null && typeof x === "object" ? "{}" : dumpScalar(x); }

export { parseYaml, parseAny, dumpYaml, YamlError };
