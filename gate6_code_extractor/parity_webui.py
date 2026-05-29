"""
Web UI for g6-parity.

Launched via:  g6-parity --ui [--port 7653]

Starts a local HTTP server and opens the browser. Each test result streams
in live so you can watch pass/fail as requests complete.
"""

import json
import re
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

# ---------------------------------------------------------------------------
# Global job state  (single-user tool — one job at a time)
# ---------------------------------------------------------------------------

_lock         = threading.Lock()
_events:  List[Tuple[str, str]] = []   # (event_name, json_data)
_running  = threading.Event()
_done     = threading.Event()


def _reset() -> None:
    global _events
    with _lock:
        _events = []
    _running.clear()
    _done.clear()


def _emit(event: str, data: Any) -> None:
    with _lock:
        _events.append((event, json.dumps(data)))


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


# ---------------------------------------------------------------------------
# Parity job — runs in a background thread, emits SSE events
# ---------------------------------------------------------------------------

def _pretty_body(body: str) -> str:
    try:
        return json.dumps(json.loads(body), indent=2)
    except Exception:
        return body


def _run_job(params: Dict) -> None:
    from gate6_code_extractor.parity import (
        parse_curl_commands, extract_url, make_label,
        run_curl, compare, extract_sh_vars,
    )

    _running.set()
    try:
        sh_path = Path(params["sh"])
        if not sh_path.exists():
            _emit("error", {"message": f"File not found: {sh_path}"})
            return

        sh_text  = sh_path.read_text(encoding="utf-8")
        sh_vars  = extract_sh_vars(sh_text)
        sh_base  = params.get("sh_base", "") or sh_vars.get("BASE_URL", "")
        if sh_base:
            sh_text = sh_text.replace("${BASE_URL}", sh_base)
            sh_text = sh_text.replace("$BASE_URL",   sh_base)

        cmds = parse_curl_commands(sh_text)
        if not cmds:
            _emit("error", {"message": "No curl commands found in the sh file."})
            return

        local      = params["local"]
        remote     = params["remote"]
        timeout    = int(params.get("timeout", 30))
        ignore_ssl = bool(params.get("ignore_ssl", False))
        exact      = bool(params.get("exact", False))

        _emit("start", {"total": len(cmds)})

        passed_count = 0
        failed_count = 0

        for i, cmd in enumerate(cmds):
            url = extract_url(cmd)
            if not url:
                _emit("result", {
                    "index":        i,
                    "label":        f"(no URL) {cmd[:60]}",
                    "passed":       False,
                    "skipped":      True,
                    "status":       "",
                    "diffs":        ["could not extract URL from curl command"],
                    "curl_cmd":     cmd,
                    "local_body":   "",
                    "remote_body":  "",
                    "local_err":    "",
                    "remote_err":   "",
                })
                failed_count += 1
                continue

            label    = make_label(cmd, url)
            l_result = run_curl(cmd, local,  url, timeout, ignore_ssl, sh_vars)
            r_result = run_curl(cmd, remote, url, timeout, ignore_ssl, sh_vars)

            ok, status_txt, diffs = compare(l_result, r_result, exact)

            l_s = str(l_result[0]) if l_result[0] != -1 else "ERR"
            r_s = str(r_result[0]) if r_result[0] != -1 else "ERR"

            _emit("result", {
                "index":        i,
                "label":        label,
                "passed":       ok,
                "skipped":      False,
                "local_status":  l_s,
                "remote_status": r_s,
                "status":       _strip_ansi(status_txt),
                "diffs":        [_strip_ansi(d).strip() for d in diffs],
                "curl_cmd":     cmd,
                "local_body":   _pretty_body(l_result[1]),
                "remote_body":  _pretty_body(r_result[1]),
                "local_err":    l_result[2],
                "remote_err":   r_result[2],
            })

            if ok:
                passed_count += 1
            else:
                failed_count += 1

        _emit("done", {
            "total":   len(cmds),
            "passed":  passed_count,
            "failed":  failed_count,
        })

    except Exception as exc:
        _emit("error", {"message": str(exc)})
    finally:
        _running.clear()
        _done.set()


# ---------------------------------------------------------------------------
# Embedded HTML
# ---------------------------------------------------------------------------

_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>g6-parity</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#21262d;--border:#30363d;
  --accent:#7c6ff7;--accent-h:#9d93ff;
  --text:#c9d1d9;--muted:#8b949e;
  --green:#3fb950;--yellow:#e3b341;--red:#f85149;--blue:#58a6ff;
  --font:'SF Mono','Fira Code','Cascadia Code',Menlo,monospace;
}
html,body{height:100%;overflow:hidden}
body{background:var(--bg);color:var(--text);font-family:var(--font);font-size:12px;line-height:1.5}

.layout{display:grid;grid-template-rows:48px 1fr;grid-template-columns:290px 1fr;height:100vh}

/* Header */
.hdr{grid-column:1/-1;background:var(--bg2);border-bottom:1px solid var(--border);
  display:flex;align-items:center;padding:0 16px;gap:10px}
.hdr-title{font-weight:700;font-size:14px}
.hdr-ver{color:var(--muted);font-size:11px}
.hdr-spacer{flex:1}
.hdr-hint{font-size:10px;color:var(--muted)}

/* Sidebar */
.sidebar{background:var(--bg2);border-right:1px solid var(--border);
  overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:14px}
.sec-lbl{font-size:10px;text-transform:uppercase;letter-spacing:.08em;
  color:var(--muted);padding-bottom:6px;border-bottom:1px solid var(--border);margin-bottom:4px}
.field{display:flex;flex-direction:column;gap:3px}
.field>label{font-size:10px;color:var(--muted)}
.field input[type=text],.field input[type=number]{background:var(--bg3);border:1px solid var(--border);
  border-radius:5px;color:var(--text);font:inherit;font-size:11px;padding:5px 7px;outline:none;width:100%}
.field input:focus{border-color:var(--accent)}
.opt{display:flex;align-items:center;gap:8px;cursor:pointer;padding:2px 0}
.opt input[type=checkbox]{accent-color:var(--accent);width:13px;height:13px;cursor:pointer;flex-shrink:0}
.opt span{font-size:11px}
.sidebar-foot{margin-top:auto;padding-top:8px}
.btn{background:var(--accent);border:none;border-radius:6px;color:#fff;cursor:pointer;
  font:inherit;font-size:12px;font-weight:600;padding:8px 14px;transition:background .12s;width:100%}
.btn:hover:not(:disabled){background:var(--accent-h)}
.btn:disabled{background:var(--bg3);color:var(--muted);cursor:not-allowed}

/* Main */
.main{display:flex;flex-direction:column;overflow:hidden;padding:12px;gap:10px}

/* Progress */
.progress-wrap{flex-shrink:0}
.progress-bar-bg{background:var(--bg3);border-radius:4px;height:8px;overflow:hidden;margin-bottom:6px}
.progress-bar-fill{height:100%;background:var(--accent);border-radius:4px;transition:width .2s}
.progress-stats{display:flex;gap:16px;font-size:11px;color:var(--muted)}
.stat-pass{color:var(--green)}.stat-fail{color:var(--red)}.stat-total{color:var(--muted)}

/* Results table */
.results-wrap{flex:1;overflow-y:auto;background:var(--bg2);border:1px solid var(--border);border-radius:6px}
.result-row{border-bottom:1px solid var(--border)}
.result-row:last-child{border-bottom:none}
.result-main{display:flex;align-items:center;gap:8px;padding:6px 10px;cursor:pointer}
.result-main:hover{background:var(--bg3)}
.badge{border-radius:4px;font-size:10px;font-weight:700;padding:2px 6px;flex-shrink:0}
.badge-pass{background:#1a3a24;color:var(--green)}
.badge-fail{background:#3a1a1a;color:var(--red)}
.badge-skip{background:#2a2a1a;color:var(--yellow)}
.result-label{flex:1;font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.result-status{font-size:10px;flex-shrink:0}
.status-ok{color:var(--muted)}.status-fail{color:var(--red)}
.result-diffs{padding:4px 10px 8px 36px;display:none}
.result-diffs.open{display:block}
.diff-line{font-size:10px;color:var(--yellow);padding:1px 0}
.err-line{font-size:10px;color:var(--red);padding:1px 0}
.chevron{font-size:9px;color:var(--muted);flex-shrink:0;transition:transform .15s}
.chevron.open{transform:rotate(90deg)}
.resp-panels{display:none;grid-template-columns:1fr 1fr;gap:8px;padding:4px 10px 10px}
.resp-panels.open{display:grid}
.resp-panel{background:var(--bg);border:1px solid var(--border);border-radius:4px;overflow:hidden;min-width:0}
.resp-panel-hdr{padding:4px 8px;font-size:10px;font-weight:700;border-bottom:1px solid var(--border);display:flex;gap:8px;align-items:center}
.resp-panel-hdr.local{color:var(--blue)}.resp-panel-hdr.remote{color:var(--green)}
.resp-panel-code{font-size:10px;opacity:.7}
.resp-panel-body{padding:8px;font-size:10px;overflow:auto;max-height:260px;white-space:pre;color:var(--text);line-height:1.4;font-family:var(--font)}
.resp-panel-empty{padding:8px;font-size:10px;color:var(--muted);font-style:italic}
.curl-block{display:none;margin:4px 10px 0;background:var(--bg);border:1px solid var(--border);border-radius:4px;overflow:hidden}
.curl-block.open{display:block}
.curl-block-hdr{padding:3px 8px;font-size:10px;font-weight:700;color:var(--muted);border-bottom:1px solid var(--border)}
.curl-block-body{padding:8px;font-size:10px;white-space:pre-wrap;word-break:break-all;color:var(--blue);font-family:var(--font);line-height:1.5}

/* Empty state */
.empty{display:flex;align-items:center;justify-content:center;height:100%;color:var(--muted);font-size:11px}

/* Scrollbar */
::-webkit-scrollbar{width:5px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:var(--border);border-radius:3px}
</style>
</head>
<body>
<div class="layout">

  <!-- Header -->
  <header class="hdr">
    <span class="hdr-title">g6-parity</span>
    <span class="hdr-ver" id="hdr-ver"></span>
    <div class="hdr-spacer"></div>
    <span class="hdr-hint">Run from your project root</span>
  </header>

  <!-- Sidebar -->
  <aside class="sidebar">
    <div>
      <div class="sec-lbl">Test Script</div>
      <div class="field">
        <label>Sh / Bash File Path</label>
        <input type="text" id="sh" placeholder="tests/endpoints.sh">
      </div>
    </div>

    <div>
      <div class="sec-lbl">Servers</div>
      <div class="field" style="margin-bottom:8px">
        <label>Local URL</label>
        <input type="text" id="local" placeholder="http://localhost:5000">
      </div>
      <div class="field">
        <label>Remote URL</label>
        <input type="text" id="remote" placeholder="https://api.prod.example.com">
      </div>
    </div>

    <div>
      <div class="sec-lbl">Advanced</div>
      <div class="field" style="margin-bottom:8px">
        <label>Sh Base URL <span style="color:var(--muted)">(replaces $BASE_URL)</span></label>
        <input type="text" id="sh-base" placeholder="optional">
      </div>
      <div class="field">
        <label>Timeout (sec)</label>
        <input type="number" id="timeout" value="30" min="1" style="width:80px">
      </div>
    </div>

    <div>
      <div class="sec-lbl">Options</div>
      <label class="opt">
        <input type="checkbox" id="opt-ignore-ssl">
        <span>Ignore SSL errors&nbsp;<span style="color:var(--muted)">(-k)</span></span>
      </label>
      <label class="opt">
        <input type="checkbox" id="opt-exact">
        <span>Exact body match</span>
      </label>
    </div>

    <div class="sidebar-foot">
      <button class="btn" id="run-btn" onclick="runParity()">▶&nbsp;&nbsp;Run Parity</button>
    </div>
  </aside>

  <!-- Main -->
  <main class="main">
    <div class="progress-wrap">
      <div class="progress-bar-bg"><div class="progress-bar-fill" id="bar" style="width:0%"></div></div>
      <div class="progress-stats">
        <span class="stat-total" id="stat-total">—</span>
        <span class="stat-pass"  id="stat-pass"></span>
        <span class="stat-fail"  id="stat-fail"></span>
      </div>
    </div>

    <div class="results-wrap" id="results">
      <div class="empty" id="empty-msg">Configure and run a parity test to see results.</div>
    </div>
  </main>

</div>

<script>
let total = 0;
let passed = 0;
let failed = 0;
let activeES = null;
let isRunning = false;

async function init() {
  try {
    const r = await fetch('/api/version');
    if (r.ok) {
      const d = await r.json();
      document.getElementById('hdr-ver').textContent = 'v' + d.version;
    }
  } catch(_) {}
}

function setRunning(v) {
  isRunning = v;
  document.getElementById('run-btn').disabled = v;
  document.getElementById('run-btn').textContent = v ? '⏳  Running…' : '▶  Run Parity';
}

async function runParity() {
  if (isRunning) return;

  const sh     = document.getElementById('sh').value.trim();
  const local  = document.getElementById('local').value.trim();
  const remote = document.getElementById('remote').value.trim();

  if (!sh || !local || !remote) {
    alert('Sh File, Local URL and Remote URL are required.');
    return;
  }

  // Reset
  total = passed = failed = 0;
  document.getElementById('bar').style.width = '0%';
  document.getElementById('stat-total').textContent = '—';
  document.getElementById('stat-pass').textContent  = '';
  document.getElementById('stat-fail').textContent  = '';
  const results = document.getElementById('results');
  results.innerHTML = '<div class="empty" id="empty-msg">Running…</div>';

  setRunning(true);

  const payload = {
    sh,
    local,
    remote,
    sh_base:    document.getElementById('sh-base').value.trim(),
    timeout:    parseInt(document.getElementById('timeout').value) || 30,
    ignore_ssl: document.getElementById('opt-ignore-ssl').checked,
    exact:      document.getElementById('opt-exact').checked,
  };

  try {
    const r = await fetch('/api/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      results.innerHTML = `<div class="empty" style="color:var(--red)">${esc(e.error || 'Failed to start')}</div>`;
      setRunning(false);
      return;
    }
  } catch(e) {
    results.innerHTML = `<div class="empty" style="color:var(--red)">${esc(e.message)}</div>`;
    setRunning(false);
    return;
  }

  if (activeES) activeES.close();
  activeES = new EventSource('/api/stream');

  activeES.addEventListener('start', e => {
    const d = JSON.parse(e.data);
    total = d.total;
    document.getElementById('empty-msg')?.remove();
    updateStats(0, 0, 0);
  });

  activeES.addEventListener('result', e => {
    const d = JSON.parse(e.data);
    if (d.passed) passed++; else failed++;
    updateStats(passed + failed, passed, failed);
    renderResult(d);
  });

  activeES.addEventListener('done', e => {
    const d = JSON.parse(e.data);
    updateStats(d.total, d.passed, d.failed);
    document.getElementById('bar').style.width = '100%';
    finish();
  });

  activeES.addEventListener('error_msg', e => {
    const d = JSON.parse(e.data);
    document.getElementById('results').innerHTML =
      `<div class="empty" style="color:var(--red)">${esc(d.message)}</div>`;
    finish();
  });

  activeES.onerror = () => { if (isRunning) finish(); };
}

function finish() {
  isRunning = false;
  if (activeES) { activeES.close(); activeES = null; }
  setRunning(false);
}

function updateStats(current, p, f) {
  const pct = total > 0 ? Math.round(100 * current / total) : 0;
  document.getElementById('bar').style.width = pct + '%';
  document.getElementById('stat-total').textContent = `${current} / ${total} tested`;
  document.getElementById('stat-pass').textContent  = p > 0 ? `${p} passed` : '';
  document.getElementById('stat-fail').textContent  = f > 0 ? `${f} failed` : '';
}

function renderResult(d) {
  const wrap = document.getElementById('results');
  const hasDiffs   = d.diffs && d.diffs.length > 0;
  const hasBodies  = d.local_body || d.remote_body || d.local_err || d.remote_err;
  const hasCurl    = !!d.curl_cmd;
  const hasDetail  = hasDiffs || hasBodies || hasCurl;

  const badgeClass = d.skipped ? 'badge-skip' : (d.passed ? 'badge-pass' : 'badge-fail');
  const badgeText  = d.skipped ? 'SKIP' : (d.passed ? 'PASS' : 'FAIL');

  const statusClass = (d.local_status === d.remote_status) ? 'status-ok' : 'status-fail';
  const statusTxt   = d.status || (d.local_status && d.remote_status
    ? `${d.local_status} ${d.local_status === d.remote_status ? '==' : '!='} ${d.remote_status}`
    : '');

  const chevron = hasDetail
    ? `<span class="chevron" id="chev-${d.index}">▶</span>`
    : '<span style="width:12px;display:inline-block"></span>';

  const curlHtml = hasCurl ? `<div class="curl-block" id="curl-${d.index}">
    <div class="curl-block-hdr">curl</div>
    <pre class="curl-block-body">${esc(d.curl_cmd)}</pre>
  </div>` : '';

  const diffsHtml = hasDiffs ? `<div class="result-diffs" id="diffs-${d.index}">
    ${d.diffs.map(line =>
      line.toLowerCase().includes('error')
        ? `<div class="err-line">${esc(line)}</div>`
        : `<div class="diff-line">${esc(line)}</div>`
    ).join('')}
  </div>` : '';

  const localContent  = d.local_body  || d.local_err  || '';
  const remoteContent = d.remote_body || d.remote_err || '';
  const respHtml = hasBodies ? `<div class="resp-panels" id="resp-${d.index}">
    <div class="resp-panel">
      <div class="resp-panel-hdr local">Local <span class="resp-panel-code">${esc(d.local_status || '')}</span></div>
      ${localContent
        ? `<pre class="resp-panel-body">${esc(localContent)}</pre>`
        : '<div class="resp-panel-empty">no response</div>'}
    </div>
    <div class="resp-panel">
      <div class="resp-panel-hdr remote">Remote <span class="resp-panel-code">${esc(d.remote_status || '')}</span></div>
      ${remoteContent
        ? `<pre class="resp-panel-body">${esc(remoteContent)}</pre>`
        : '<div class="resp-panel-empty">no response</div>'}
    </div>
  </div>` : '';

  const row = document.createElement('div');
  row.className = 'result-row';
  row.id = `row-${d.index}`;
  row.innerHTML = `
    <div class="result-main" onclick="toggleDiffs(${d.index})">
      ${chevron}
      <span class="badge ${badgeClass}">${badgeText}</span>
      <span class="result-label" title="${esc(d.label)}">${esc(d.label)}</span>
      <span class="result-status ${statusClass}">${esc(statusTxt)}</span>
    </div>
    ${curlHtml}${diffsHtml}${respHtml}`;

  wrap.appendChild(row);

  // Auto-scroll to bottom only if already near bottom
  if (wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight < 60) {
    wrap.scrollTop = wrap.scrollHeight;
  }
}

function toggleDiffs(index) {
  const curl  = document.getElementById(`curl-${index}`);
  const diffs = document.getElementById(`diffs-${index}`);
  const resp  = document.getElementById(`resp-${index}`);
  const chev  = document.getElementById(`chev-${index}`);
  if (!curl && !diffs && !resp) return;
  const open = !chev.classList.contains('open');
  if (curl)  curl.classList.toggle('open', open);
  if (diffs) diffs.classList.toggle('open', open);
  if (resp)  resp.classList.toggle('open', open);
  if (chev)  chev.classList.toggle('open', open);
}

function esc(s) {
  return String(s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;')
    .replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

init();
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class _Handler(BaseHTTPRequestHandler):
    server_version = ""
    sys_version    = ""

    def log_message(self, *_): pass

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            self._html()
        elif p == "/api/version":
            self._version()
        elif p == "/api/stream":
            self._stream()
        else:
            self.send_error(404)

    def do_POST(self):
        if urlparse(self.path).path == "/api/run":
            self._run()
        else:
            self.send_error(404)

    # ── helpers ─────────────────────────────────────────────────────────────

    def _html(self):
        data = _HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    # ── API ──────────────────────────────────────────────────────────────────

    def _version(self):
        try:
            from importlib.metadata import version
            ver = version("gate6-code-extractor")
        except Exception:
            ver = "dev"
        self._json({"version": ver})

    def _run(self):
        try:
            params = json.loads(self._body())
        except Exception:
            self._json({"error": "Invalid JSON"}, 400)
            return

        if _running.is_set():
            self._json({"error": "A job is already running"}, 409)
            return

        if not params.get("sh") or not params.get("local") or not params.get("remote"):
            self._json({"error": "sh, local and remote are required"}, 400)
            return

        _reset()
        threading.Thread(target=_run_job, args=(params,), daemon=True).start()
        self._json({"status": "started"})

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        sent = 0
        try:
            while True:
                with _lock:
                    chunk = _events[sent:]
                for event, data in chunk:
                    # map internal "error" event to "error_msg" to avoid browser onerror
                    ev_name = "error_msg" if event == "error" else event
                    msg = f"event: {ev_name}\ndata: {data}\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
                    sent += 1
                    if event == "done":
                        return
                if _done.is_set():
                    return
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError):
            pass


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def launch(port: int = 7653) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    url    = f"http://127.0.0.1:{port}/"
    print(f"[UI]  g6-parity UI  →  {url}")
    print(f"[UI]  Ctrl+C to stop\n")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[UI] Stopped.")
        server.shutdown()
