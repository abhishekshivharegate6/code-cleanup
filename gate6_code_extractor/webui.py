"""
Web UI for gate6-code-extractor.

Launched via:  g6-extract --ui [--port 7652]

Starts a local HTTP server and opens the browser. The developer can then
select endpoints, configure options, and stream the extraction output live.
"""

import json
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Tuple
from urllib.parse import parse_qs, urlparse

# ---------------------------------------------------------------------------
# Global job state  (single-user tool — one job at a time)
# ---------------------------------------------------------------------------

_events_lock = threading.Lock()
_events: List[Tuple[str, str]] = []   # ('line' | 'done', data)
_job_running = threading.Event()
_job_done = threading.Event()
_job_ok = False


def _reset():
    global _events, _job_ok
    with _events_lock:
        _events = []
    _job_running.clear()
    _job_done.clear()
    _job_ok = False


def _run_job(cmd: List[str]) -> None:
    import subprocess
    global _job_ok
    _job_running.set()
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            with _events_lock:
                _events.append(("line", line))
        proc.wait()
        _job_ok = proc.returncode == 0
    except Exception as exc:
        with _events_lock:
            _events.append(("line", f"[ERROR] {exc}"))
        _job_ok = False
    finally:
        status = "ok" if _job_ok else "fail"
        with _events_lock:
            _events.append(("done", status))
        _job_done.set()
        _job_running.clear()


# ---------------------------------------------------------------------------
# Embedded HTML / CSS / JS
# ---------------------------------------------------------------------------

_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>gate6-code-extractor</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#21262d;--border:#30363d;
  --accent:#7c6ff7;--accent-h:#9d93ff;
  --text:#c9d1d9;--muted:#8b949e;
  --green:#3fb950;--yellow:#e3b341;--red:#f85149;--blue:#58a6ff;--purple:#bc8cff;
  --font:'SF Mono','Fira Code','Cascadia Code',Menlo,monospace;
}
html,body{height:100%;overflow:hidden}
body{background:var(--bg);color:var(--text);font-family:var(--font);font-size:12px;line-height:1.5}

.layout{display:grid;grid-template-rows:48px 1fr;grid-template-columns:310px 1fr;height:100vh}

/* Header */
.hdr{grid-column:1/-1;background:var(--bg2);border-bottom:1px solid var(--border);
  display:flex;align-items:center;padding:0 16px;gap:10px}
.hdr-title{font-weight:700;font-size:14px}
.hdr-ver{color:var(--muted);font-size:11px}
.hdr-spacer{flex:1}
.hdr-hint{font-size:10px;color:var(--muted)}

/* Sidebar */
.sidebar{background:var(--bg2);border-right:1px solid var(--border);
  overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:16px}
.sec-lbl{font-size:10px;text-transform:uppercase;letter-spacing:.08em;
  color:var(--muted);padding-bottom:6px;border-bottom:1px solid var(--border);margin-bottom:4px}
.field-group{display:flex;flex-direction:column;gap:9px}
.field{display:flex;flex-direction:column;gap:3px}
.field>label{font-size:10px;color:var(--muted)}
.field input{background:var(--bg3);border:1px solid var(--border);border-radius:5px;
  color:var(--text);font:inherit;font-size:11px;padding:5px 7px;outline:none;width:100%}
.field input:focus{border-color:var(--accent)}
.options{display:flex;flex-direction:column;gap:7px}
.opt{display:flex;align-items:center;gap:8px;cursor:pointer;padding:2px 0}
.opt input[type=checkbox]{accent-color:var(--accent);width:13px;height:13px;cursor:pointer;flex-shrink:0}
.opt span{font-size:11px}
.sidebar-foot{display:flex;flex-direction:column;gap:7px;margin-top:auto;padding-top:8px}

/* Buttons */
.btn{background:var(--accent);border:none;border-radius:6px;color:#fff;cursor:pointer;
  font:inherit;font-size:12px;font-weight:600;padding:8px 14px;transition:background .12s;width:100%}
.btn:hover:not(:disabled){background:var(--accent-h)}
.btn:disabled{background:var(--bg3);color:var(--muted);cursor:not-allowed}
.btn-sm{background:var(--bg3);border:1px solid var(--border);border-radius:5px;
  color:var(--text);cursor:pointer;font:inherit;font-size:11px;padding:4px 9px;
  transition:border-color .12s,color .12s;white-space:nowrap}
.btn-sm:hover{border-color:var(--accent);color:var(--accent)}

/* Main panel */
.main{display:flex;flex-direction:column;overflow:hidden}

/* Endpoint list */
.ep-wrap{flex:1;display:flex;flex-direction:column;overflow:hidden;padding:10px;gap:8px}
.ep-toolbar{display:flex;gap:6px;align-items:center}
.ep-search{flex:1;background:var(--bg2);border:1px solid var(--border);border-radius:5px;
  color:var(--text);font:inherit;font-size:11px;padding:5px 8px;outline:none}
.ep-search:focus{border-color:var(--accent)}
.ep-count{font-size:10px;color:var(--muted);white-space:nowrap;min-width:80px;text-align:right}
.ep-list{flex:1;overflow-y:auto;background:var(--bg2);border:1px solid var(--border);border-radius:6px}
.ep-item{display:flex;align-items:center;gap:8px;padding:5px 9px;
  border-bottom:1px solid var(--border);cursor:pointer}
.ep-item:last-child{border-bottom:none}
.ep-item:hover{background:var(--bg3)}
.ep-item input[type=checkbox]{accent-color:var(--accent);flex-shrink:0;cursor:pointer}
.ep-url{flex:1;font-size:11px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ep-mod{font-size:10px;color:var(--muted);flex-shrink:0;max-width:180px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:right}
.ep-empty{padding:24px;text-align:center;color:var(--muted)}

/* Terminal */
.term-wrap{border-top:1px solid var(--border);display:flex;flex-direction:column;height:230px;flex-shrink:0}
.term-bar{background:var(--bg2);border-bottom:1px solid var(--border);
  display:flex;align-items:center;height:28px;padding:0 10px;gap:8px;flex-shrink:0}
.term-dots{display:flex;gap:5px}
.tdot{width:10px;height:10px;border-radius:50%}
.tdot.r{background:#ff5f57}.tdot.y{background:#febc2e}.tdot.g{background:#28c840}
.indicator{width:7px;height:7px;border-radius:50%;background:var(--muted);flex-shrink:0}
.indicator.running{background:var(--yellow);animation:blink .7s ease-in-out infinite}
.indicator.ok{background:var(--green)}.indicator.fail{background:var(--red)}
@keyframes blink{0%,100%{opacity:1}50%{opacity:.25}}
.term-status-txt{font-size:10px;color:var(--muted)}
.term-spacer{flex:1}
.term-clear{background:none;border:none;color:var(--muted);cursor:pointer;font:inherit;font-size:10px;padding:2px 4px}
.term-clear:hover{color:var(--text)}
#terminal{background:#0a0e14;flex:1;font-size:11px;line-height:1.6;
  overflow-y:auto;padding:6px 12px;white-space:pre-wrap;word-break:break-all}

/* Log line colours */
.c-info{color:#58a6ff}.c-ok{color:#3fb950}.c-warn{color:#e3b341}
.c-fail{color:#f85149}.c-delete{color:#f85149}.c-unused{color:#e3b341}
.c-keep{color:#3fb950}.c-dryrun{color:#e3b341}
.c-trace{color:#3d444d}.c-step{color:#bc8cff;font-weight:700}
.c-abort{color:#f85149;font-weight:700}.c-revert{color:#f85149}
.c-default{color:#c9d1d9}

/* Scrollbar */
::-webkit-scrollbar{width:5px;height:5px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:var(--border);border-radius:3px}
::-webkit-scrollbar-thumb:hover{background:var(--muted)}
</style>
</head>
<body>
<div class="layout">

  <!-- ── Header ── -->
  <header class="hdr">
    <span class="hdr-title">gate6-code-extractor</span>
    <span class="hdr-ver" id="hdr-ver"></span>
    <div class="hdr-spacer"></div>
    <span class="hdr-hint">Run from your project root</span>
  </header>

  <!-- ── Sidebar ── -->
  <aside class="sidebar">

    <div>
      <div class="sec-lbl">Project</div>
      <div class="field-group">
        <div class="field">
          <label>Src Root</label>
          <input type="text" id="src-root" value="src" placeholder="src">
        </div>
        <div class="field">
          <label>Venv Path&nbsp;<span style="color:var(--muted)">(blank = auto-detect)</span></label>
          <input type="text" id="venv" placeholder="venv  or  .venv">
        </div>
        <div class="field">
          <label>Route File&nbsp;<span style="color:var(--muted)">(blank = src/route.py)</span></label>
          <input type="text" id="route-file" placeholder="auto">
        </div>
        <div class="field">
          <label>Entry Module</label>
          <input type="text" id="entry-module" value="api">
        </div>
      </div>
    </div>

    <div>
      <div class="sec-lbl">Options</div>
      <div class="options">
        <label class="opt">
          <input type="checkbox" id="opt-dry-run" checked>
          <span>Dry Run&nbsp;<span style="color:var(--muted)">(no files changed)</span></span>
        </label>
        <label class="opt">
          <input type="checkbox" id="opt-prune-routes" checked>
          <span>Prune Routes</span>
        </label>
        <label class="opt">
          <input type="checkbox" id="opt-rm-imports" checked>
          <span>Remove Unused Imports</span>
        </label>
      </div>
    </div>

    <div class="sidebar-foot">
      <button class="btn-sm" onclick="loadEndpoints()">↺&nbsp;&nbsp;Reload Endpoints</button>
      <button class="btn" id="run-btn" onclick="runExtractor()" disabled>
        ▶&nbsp;&nbsp;Run Extractor
      </button>
    </div>

  </aside>

  <!-- ── Main ── -->
  <main class="main">

    <!-- Endpoint picker -->
    <div class="ep-wrap">
      <div class="ep-toolbar">
        <input class="ep-search" id="ep-search" type="text"
               placeholder="Filter endpoints or modules…" oninput="filterEp()">
        <button class="btn-sm" onclick="selectAll(true)">All</button>
        <button class="btn-sm" onclick="selectAll(false)">None</button>
        <span class="ep-count" id="ep-count">—</span>
      </div>
      <div class="ep-list" id="ep-list">
        <div class="ep-empty">Loading endpoints…</div>
      </div>
    </div>

    <!-- Terminal output -->
    <div class="term-wrap">
      <div class="term-bar">
        <div class="term-dots">
          <div class="tdot r"></div><div class="tdot y"></div><div class="tdot g"></div>
        </div>
        <div class="indicator" id="indicator"></div>
        <span class="term-status-txt" id="term-status">idle</span>
        <div class="term-spacer"></div>
        <button class="term-clear" onclick="clearTerm()">clear</button>
      </div>
      <div id="terminal"></div>
    </div>

  </main>
</div>

<script>
let allEps = [];
let activeES = null;
let isRunning = false;

// ── Bootstrap ────────────────────────────────────────────────────────────────

async function init() {
  try {
    const r = await fetch('/api/version');
    if (r.ok) {
      const d = await r.json();
      document.getElementById('hdr-ver').textContent = 'v' + d.version;
    }
  } catch (_) {}
  loadEndpoints();
}

// ── Endpoints ────────────────────────────────────────────────────────────────

async function loadEndpoints() {
  const srcRoot   = document.getElementById('src-root').value.trim()   || 'src';
  const routeFile = document.getElementById('route-file').value.trim();
  const list = document.getElementById('ep-list');
  list.innerHTML = '<div class="ep-empty">Loading…</div>';

  const params = new URLSearchParams({ src_root: srcRoot });
  if (routeFile) params.set('route_file', routeFile);

  try {
    const r = await fetch('/api/endpoints?' + params);
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      list.innerHTML = `<div class="ep-empty" style="color:var(--red)">${esc(e.error || 'Failed to load endpoints')}</div>`;
      return;
    }
    allEps = await r.json();
    renderEps(allEps);
  } catch (e) {
    list.innerHTML = '<div class="ep-empty" style="color:var(--red)">Network error — is the server still running?</div>';
  }
}

function renderEps(eps) {
  const list = document.getElementById('ep-list');
  if (!eps.length) {
    list.innerHTML = '<div class="ep-empty">No endpoints found. Check Src Root and Route File.</div>';
    updateCount(); return;
  }
  list.innerHTML = eps.map(ep => `
    <label class="ep-item">
      <input type="checkbox" class="ep-cb" value="${esc(ep.url)}" onchange="updateCount()">
      <span class="ep-url">${esc(ep.url)}</span>
      <span class="ep-mod" title="${esc(ep.module)}">${esc(ep.module)}</span>
    </label>`).join('');
  updateCount();
}

function filterEp() {
  const q = document.getElementById('ep-search').value.toLowerCase();
  renderEps(q ? allEps.filter(e => e.url.toLowerCase().includes(q) || e.module.toLowerCase().includes(q)) : allEps);
}

function selectAll(v) {
  document.querySelectorAll('.ep-cb').forEach(cb => cb.checked = v);
  updateCount();
}

function updateCount() {
  const sel   = document.querySelectorAll('.ep-cb:checked').length;
  const total = document.querySelectorAll('.ep-cb').length;
  document.getElementById('ep-count').textContent = `${sel} / ${total} selected`;
  document.getElementById('run-btn').disabled = sel === 0 || isRunning;
}

// ── Terminal ─────────────────────────────────────────────────────────────────

const TAG_CLASS = {
  INFO:'c-info', OK:'c-ok', WARN:'c-warn', FAIL:'c-fail',
  DELETE:'c-delete', UNUSED:'c-unused', KEEP:'c-keep',
  'DRY-RUN':'c-dryrun', TRACE:'c-trace', STEP:'c-step',
  ABORT:'c-abort', REVERT:'c-revert',
};

function lineClass(txt) {
  const m = txt.match(/^\\[([A-Z][A-Z0-9-]*)\\]/);
  return m ? (TAG_CLASS[m[1]] || 'c-default') : 'c-default';
}

function appendLine(txt) {
  const term = document.getElementById('terminal');
  const atBottom = term.scrollHeight - term.scrollTop - term.clientHeight < 40;
  const el = document.createElement('span');
  el.className = lineClass(txt);
  el.textContent = txt + '\\n';
  term.appendChild(el);
  if (atBottom) term.scrollTop = term.scrollHeight;
}

function clearTerm() { document.getElementById('terminal').innerHTML = ''; }

function setStatus(state, txt) {
  document.getElementById('indicator').className = 'indicator ' + state;
  document.getElementById('term-status').textContent = txt;
}

// ── Run ──────────────────────────────────────────────────────────────────────

async function runExtractor() {
  if (isRunning) return;
  const endpoints = [...document.querySelectorAll('.ep-cb:checked')].map(cb => cb.value);
  if (!endpoints.length) return;

  clearTerm();
  isRunning = true;
  document.getElementById('run-btn').disabled = true;
  setStatus('running', 'running…');

  const payload = {
    endpoints,
    src_root:              document.getElementById('src-root').value.trim()    || 'src',
    venv:                  document.getElementById('venv').value.trim(),
    route_file:            document.getElementById('route-file').value.trim(),
    entry_module:          document.getElementById('entry-module').value.trim() || 'api',
    dry_run:               document.getElementById('opt-dry-run').checked,
    prune_routes:          document.getElementById('opt-prune-routes').checked,
    remove_unused_imports: document.getElementById('opt-rm-imports').checked,
  };

  try {
    const r = await fetch('/api/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      appendLine('[ERROR] ' + (e.error || 'Failed to start run'));
      finishRun(false); return;
    }
  } catch (e) {
    appendLine('[ERROR] ' + e.message);
    finishRun(false); return;
  }

  if (activeES) activeES.close();
  activeES = new EventSource('/api/stream');
  activeES.addEventListener('line', e => appendLine(e.data));
  activeES.addEventListener('done', e => {
    const ok = e.data === 'ok';
    setStatus(ok ? 'ok' : 'fail', ok ? 'done ✓' : 'failed ✗');
    finishRun(ok);
  });
  activeES.onerror = () => { if (isRunning) finishRun(false); };
}

function finishRun(ok) {
  isRunning = false;
  if (activeES) { activeES.close(); activeES = null; }
  updateCount();
  if (!ok) setStatus('fail', 'failed ✗');
}

// ── Util ─────────────────────────────────────────────────────────────────────

function esc(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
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
    sys_version = ""

    def log_message(self, *_):
        pass  # silence request logs

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        if p == "/":
            self._send_html()
        elif p == "/api/version":
            self._api_version()
        elif p == "/api/endpoints":
            self._api_endpoints(parse_qs(u.query))
        elif p == "/api/stream":
            self._api_stream()
        else:
            self.send_error(404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/run":
            self._api_run()
        else:
            self.send_error(404)

    # ── helpers ──

    def _send_html(self):
        data = _HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, status: int = 200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length)

    # ── API ──

    def _api_version(self):
        try:
            from importlib.metadata import version
            ver = version("gate6-code-extractor")
        except Exception:
            ver = "dev"
        self._json({"version": ver})

    def _api_endpoints(self, params):
        from gate6_code_extractor.cli import parse_all_routes, parse_route_symbol_map

        src_root_s  = (params.get("src_root")   or ["src"])[0]
        route_s     = (params.get("route_file") or [""])[0]
        src_root    = (_launch_cwd / src_root_s).resolve()
        route_file  = (_launch_cwd / route_s).resolve() if route_s else src_root / "route.py"

        if not route_file.exists():
            self._json({"error": f"Route file not found: {route_file}"}, 404)
            return

        all_routes = parse_all_routes(route_file)
        symbol_map = parse_route_symbol_map(route_file)
        endpoints  = sorted(
            [{"url": url, "class": cls, "module": symbol_map.get(cls, "")}
             for _, cls, url in all_routes],
            key=lambda e: e["url"],
        )
        self._json(endpoints)

    def _api_run(self):
        try:
            params = json.loads(self._read_body())
        except Exception:
            self._json({"error": "Invalid JSON"}, 400)
            return

        if _job_running.is_set():
            self._json({"error": "A job is already running"}, 409)
            return

        endpoints = params.get("endpoints") or []
        if not endpoints:
            self._json({"error": "No endpoints selected"}, 400)
            return

        _reset()

        src_root_s = params.get("src_root", "src")
        route_s    = params.get("route_file", "")
        src_root   = str((_launch_cwd / src_root_s).resolve())
        cmd = [
            sys.executable, "-u", "-m", "gate6_code_extractor",
            "--endpoints", *endpoints,
            "--src-root",    src_root,
            "--entry-module", params.get("entry_module", "api"),
            "--no-entry-prompt",
        ]
        if params.get("venv"):
            cmd += ["--venv", str((_launch_cwd / params["venv"]).resolve())]
        if route_s:
            cmd += ["--route-file", str((_launch_cwd / route_s).resolve())]
        if params.get("dry_run", True):
            cmd.append("--dry-run")
        if params.get("prune_routes", True):
            cmd.append("--prune-routes")
        if params.get("remove_unused_imports", True):
            cmd.append("--remove-unused-imports")

        threading.Thread(target=_run_job, args=(cmd,), daemon=True).start()
        self._json({"status": "started"})

    def _api_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        sent = 0
        try:
            while True:
                with _events_lock:
                    chunk = _events[sent:]

                for event, data in chunk:
                    msg = f"event: {event}\ndata: {data}\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
                    sent += 1
                    if event == "done":
                        return

                if _job_done.is_set():
                    return

                time.sleep(0.08)
        except (BrokenPipeError, ConnectionResetError):
            pass


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

_launch_cwd: Path = Path.cwd()


def launch(port: int = 7652) -> None:
    global _launch_cwd
    _launch_cwd = Path.cwd()
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"[UI]  Web UI  →  {url}")
    print(f"[UI]  Ctrl+C to stop\n")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[UI] Stopped.")
        server.shutdown()
