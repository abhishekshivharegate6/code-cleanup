#!/usr/bin/env python3
"""
g6-parity  —  API parity tester for gate6-code-extractor.

Reads a .sh file of curl commands, fires each against both a LOCAL and a
REMOTE server, then compares HTTP status codes and JSON response structure.

Usage:
    g6-parity --sh tests/endpoints.sh \\
               --local  http://localhost:5000 \\
               --remote https://api.prod.example.com

    # If the sh file uses a $BASE_URL variable:
    g6-parity --sh tests/endpoints.sh \\
               --local  http://localhost:5000 \\
               --remote https://api.prod.example.com \\
               --sh-base http://staging.example.com

Exit code: 0 all pass, 1 any fail.
"""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse


# ---------------------------------------------------------------------------
# ANSI colours
# ---------------------------------------------------------------------------

_NO_COLOR = not sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return text if _NO_COLOR else f"\033[{code}m{text}\033[0m"


green   = lambda t: _c("32",    t)
red     = lambda t: _c("31",    t)
yellow  = lambda t: _c("33",    t)
cyan    = lambda t: _c("36",    t)
magenta = lambda t: _c("35",    t)
dim     = lambda t: _c("2",     t)
bold    = lambda t: _c("1",     t)
green_b = lambda t: _c("1;32",  t)
red_b   = lambda t: _c("1;31",  t)


def _color_code(s: str) -> str:
    """Color a status code string by HTTP class."""
    if s == "ERR":
        return red_b(s)
    try:
        n = int(s)
        if 200 <= n < 300:
            return green(s)
        if 300 <= n < 400:
            return cyan(s)
        if 400 <= n < 500:
            return yellow(s)
        return red(s)
    except ValueError:
        return s


def _color_method(m: str) -> str:
    """Return a fixed-width (6-char) colored HTTP method string."""
    padded = f"{m:<6}"
    fn = {"GET": cyan, "POST": green, "PUT": yellow, "PATCH": yellow, "DELETE": red}.get(m, dim)
    return fn(padded)


# ---------------------------------------------------------------------------
# Parsing curl commands out of a shell script
# ---------------------------------------------------------------------------

_FLAGS_WITH_ARG = {
    "-H", "--header",
    "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
    "-o", "--output",
    "-u", "--user",
    "-A", "--user-agent",
    "-e", "--referer",
    "-F", "--form",
    "--connect-timeout", "--max-time", "-m",
    "-x", "--proxy",
    "--cert", "--key", "--cacert",
    "-X", "--request",
    "--resolve", "--cookie", "-b",
    "--write-out", "-w",
    "--retry", "--limit-rate",
}


def _in_open_quote(text: str) -> bool:
    """Return True if text ends inside an unclosed single- or double-quoted string."""
    in_sq = False
    in_dq = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and not in_sq:
            i += 2
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        i += 1
    return in_sq or in_dq


def extract_sh_vars(sh_text: str) -> dict:
    """Extract simple VAR="value" or VAR='value' assignments from a shell script."""
    result: dict = {}
    for m in re.finditer(r'^([A-Za-z_]\w*)="([^"]*)"', sh_text, re.MULTILINE):
        result[m.group(1)] = m.group(2)
    for m in re.finditer(r"^([A-Za-z_]\w*)='([^']*)'", sh_text, re.MULTILINE):
        result[m.group(1)] = m.group(2)
    return result


def parse_curl_commands(sh_text: str) -> List[str]:
    """Return each curl invocation as a single string (continuations joined)."""
    # Join \ line continuations first
    joined = re.sub(r"\\\n\s*", " ", sh_text)
    cmds = []
    current: Optional[str] = None

    for line in joined.splitlines():
        stripped = line.strip()

        if current is None:
            # Start a new command when we see a curl line
            if re.search(r"\bcurl\b", stripped) and not stripped.startswith("#"):
                current = stripped
        else:
            # We're inside an open quoted string (e.g. multi-line -d body)
            current += "\n" + stripped

        if current is not None and not _in_open_quote(current):
            cmds.append(current)
            current = None

    if current:
        cmds.append(current)

    return cmds


def extract_url(curl_cmd: str) -> Optional[str]:
    """Find the URL positional argument inside a curl command."""
    try:
        tokens = shlex.split(curl_cmd)
    except ValueError:
        m = re.search(r"https?://\S+", curl_cmd)
        return m.group(0).strip("'\"") if m else None

    skip = False
    for token in tokens:
        if skip:
            skip = False
            continue
        if token in _FLAGS_WITH_ARG:
            skip = True
            continue
        if token.startswith("-"):
            continue
        if token == "curl":
            continue
        if token.startswith("http://") or token.startswith("https://"):
            return token
    return None


def extract_method(curl_cmd: str) -> str:
    m = re.search(r"(?:-X|--request)\s+([A-Z]+)", curl_cmd)
    return m.group(1) if m else "GET"


def make_label(curl_cmd: str, url: str) -> str:
    p = urlparse(url)
    path = p.path or "/"
    qs   = ("?" + p.query) if p.query else ""
    return f"{extract_method(curl_cmd)} {path}{qs}"


def rewrite_url(original: str, new_base: str) -> str:
    """Swap scheme + host of *original* with those of *new_base*."""
    o = urlparse(original)
    b = urlparse(new_base)
    return urlunparse(o._replace(scheme=b.scheme, netloc=b.netloc))


# ---------------------------------------------------------------------------
# Running curl
# ---------------------------------------------------------------------------

_SENTINEL = "__G6PARITYSTATUS__"


def _build_cmd(curl_cmd: str, new_url: str, original_url: str, ignore_ssl: bool) -> str:
    cmd = curl_cmd.replace(original_url, new_url, 1)
    # Drop flags that would break stdout capture
    cmd = re.sub(r"\s+(?:-o|--output)\s+\S+", "", cmd)
    cmd = re.sub(r"\s+(?:-w|--write-out)\s+\S+", "", cmd)
    cmd = re.sub(r"(?<!\S)(?:-s|--silent)\b", "", cmd)
    # Build extra flags to inject right after 'curl'
    extra = "-s"
    if ignore_ssl:
        extra += " -k"
    extra += f' --write-out "\\n{_SENTINEL}%{{http_code}}"'
    cmd = re.sub(r"\bcurl\b", f"curl {extra}", cmd, count=1)
    return cmd


def run_curl(
    curl_cmd: str,
    base_url: str,
    original_url: str,
    timeout: int,
    ignore_ssl: bool,
    sh_vars: Optional[dict] = None,
) -> Tuple[int, str, str]:
    """
    Execute the curl command against *base_url*.
    Returns (http_status, body, stderr).  Status -1 signals a local error.
    """
    new_url = rewrite_url(original_url, base_url)
    cmd = _build_cmd(curl_cmd, new_url, original_url, ignore_ssl)

    # Write to a temp bash script so multi-line -d bodies and shell variable
    # expansion both work without any quoting gymnastics.
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".sh", delete=False)
    try:
        tmp.write("#!/usr/bin/env bash\n")
        for k, v in (sh_vars or {}).items():
            tmp.write(f'{k}="{v}"\n')
        tmp.write(cmd)
        tmp.write("\n")
        tmp.close()
        os.chmod(tmp.name, 0o755)
        r = subprocess.run(
            ["bash", tmp.name],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return -1, "", f"timeout after {timeout}s"
    finally:
        os.unlink(tmp.name)

    out = r.stdout
    if _SENTINEL in out:
        body, _, code_s = out.rpartition(f"\n{_SENTINEL}")
        try:
            return int(code_s.strip()), body.strip(), r.stderr.strip()
        except ValueError:
            pass
    return -1, out.strip(), r.stderr.strip()


# ---------------------------------------------------------------------------
# JSON shape extraction + diffing
# ---------------------------------------------------------------------------

def json_shape(obj: Any) -> Any:
    """Replace every scalar value with its type name, keeping structure."""
    if isinstance(obj, dict):
        return {k: json_shape(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [json_shape(obj[0])] if obj else []
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, int):
        return "int"
    if isinstance(obj, float):
        return "float"
    if isinstance(obj, str):
        return "str"
    if obj is None:
        return "null"
    return type(obj).__name__


def diff_shapes(a: Any, b: Any, path: str = "") -> List[str]:
    """Return a list of human-readable differences between two shapes."""
    diffs: List[str] = []
    loc = path or "(root)"

    if type(a) != type(b):
        # null acts as a wildcard — skip
        if a == "null" or b == "null":
            return []
        diffs.append(f"    {loc}: type mismatch — local={a!r}  remote={b!r}")
        return diffs

    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            child = f"{path}.{k}" if path else k
            if k not in a:
                diffs.append(f"    {child}: key missing in local")
            elif k not in b:
                diffs.append(f"    {child}: key missing in remote")
            else:
                diffs.extend(diff_shapes(a[k], b[k], child))
    elif isinstance(a, list):
        if a and b:
            diffs.extend(diff_shapes(a[0], b[0], f"{path}[*]"))
        elif bool(a) != bool(b):
            diffs.append(f"    {loc}: one side is an empty list")
    else:
        # Both are type-name strings
        if a != b and a != "null" and b != "null":
            diffs.append(f"    {loc}: {a!r} vs {b!r}")
    return diffs


# ---------------------------------------------------------------------------
# Compare one endpoint — returns result, does not print
# ---------------------------------------------------------------------------

def compare(
    local:  Tuple[int, str, str],
    remote: Tuple[int, str, str],
    exact:  bool,
) -> Tuple[bool, str, List[str]]:
    """
    Returns (passed, status_txt, diffs).
    status_txt  — human-readable status line  e.g. "200 == 200" or "200 != 404"
    diffs       — list of shape diff strings (empty when passed)
    """
    l_status, l_body, l_err = local
    r_status, r_body, r_err = remote

    status_ok = (l_status == r_status) and l_status != -1
    body_diffs: List[str] = []
    shape_ok = True

    if l_status == -1 or r_status == -1:
        shape_ok = False
    elif exact:
        shape_ok = l_body == r_body
        if not shape_ok:
            body_diffs = ["  bodies differ (exact mode)"]
    else:
        try:
            l_json = json.loads(l_body)
            r_json = json.loads(r_body)
            body_diffs = diff_shapes(json_shape(l_json), json_shape(r_json))
            shape_ok = len(body_diffs) == 0
        except json.JSONDecodeError:
            shape_ok = l_body == r_body
            if not shape_ok:
                body_diffs = ["  non-JSON bodies differ"]

    passed = status_ok and shape_ok

    l_s = str(l_status) if l_status != -1 else "ERR"
    r_s = str(r_status) if r_status != -1 else "ERR"
    if status_ok:
        status_txt = dim(f"{l_s} == {r_s}")
    else:
        status_txt = f"{_color_code(l_s)} {dim('!=')} {_color_code(r_s)}"

    if l_status == -1 and l_err:
        body_diffs.insert(0, f"  {red('local  error:')} {l_err}")
    if r_status == -1 and r_err:
        body_diffs.insert(0, f"  {red('remote error:')} {r_err}")

    return passed, status_txt, body_diffs


# ---------------------------------------------------------------------------
# Progress bar  (two-line live display using ANSI cursor control)
# ---------------------------------------------------------------------------

def _progress(current: int, total: int, passed: int, failed: int, label: str = "") -> None:
    bar_width = 30
    filled    = int(bar_width * current / total) if total else 0
    bar       = "█" * filled + "░" * (bar_width - filled)
    pct       = f"{int(100 * current / total) if total else 0:3d}%"
    stats     = f"{green(str(passed) + ' ✓')}  {red(str(failed) + ' ✗')}"
    line1     = f"  [{bar}]  {pct}  {current}/{total}  {stats}"
    line2     = f"  {dim('→')} {dim(label[:66])}" if label else ""
    if not _NO_COLOR:
        sys.stdout.write(f"\x1b[2A\r{line1:<82}\n{line2:<82}\n")
        sys.stdout.flush()
    else:
        sys.stdout.write(f"\r  [{bar}]  {current}/{total}  {passed}✓  {failed}✗   ")
        sys.stdout.flush()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--ui",   action="store_true",
                   help="Launch the web UI in your browser")
    p.add_argument("--port", type=int, default=7653, metavar="PORT",
                   help="Port for the web UI (default: 7653)")
    p.add_argument("--sh",       default=None, metavar="FILE",
                   help="Shell script containing curl commands to test")
    p.add_argument("--local",    default=None, metavar="URL",
                   help="Local server base URL  (e.g. http://localhost:5000)")
    p.add_argument("--remote",   default=None, metavar="URL",
                   help="Remote/deployed server base URL")
    p.add_argument("--timeout",  type=int, default=30, metavar="SEC",
                   help="Per-request timeout in seconds (default: 30)")
    p.add_argument("--ignore-ssl", action="store_true",
                   help="Skip SSL certificate verification (-k)")
    p.add_argument("--exact",    action="store_true",
                   help="Compare full response bodies, not just JSON shape")
    p.add_argument("--sh-base",  metavar="URL", default=None,
                   help="Base URL baked into the sh file. "
                        "Replaces $BASE_URL / ${BASE_URL} before parsing.")
    p.add_argument("--save-dir", metavar="DIR", default=None,
                   help="Save raw responses to this directory for debugging")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.ui:
        from gate6_code_extractor.parity_webui import launch
        launch(port=args.port)
        return

    if not args.sh or not args.local or not args.remote:
        print("ERROR: --sh, --local and --remote are required (or use --ui).", file=sys.stderr)
        sys.exit(1)

    sh_path = Path(args.sh)
    if not sh_path.exists():
        print(f"ERROR: sh file not found: {sh_path}", file=sys.stderr)
        sys.exit(1)

    sh_text = sh_path.read_text(encoding="utf-8")
    sh_vars = extract_sh_vars(sh_text)

    # Expand BASE_URL: prefer --sh-base flag, fall back to value found in script
    sh_base = args.sh_base or sh_vars.get("BASE_URL")
    if sh_base:
        sh_text = sh_text.replace("${BASE_URL}", sh_base)
        sh_text = sh_text.replace("$BASE_URL",   sh_base)

    cmds = parse_curl_commands(sh_text)
    if not cmds:
        print("ERROR: no curl commands found in the sh file.", file=sys.stderr)
        sys.exit(1)

    save_dir = Path(args.save_dir) if args.save_dir else None
    if save_dir:
        save_dir.mkdir(parents=True, exist_ok=True)

    n   = len(cmds)
    W   = 72

    n_label   = f"{n} endpoint{'s' if n != 1 else ''}"
    mode_str  = "exact body" if args.exact else "JSON shape"
    ssl_str   = f"  {dim('·')}  no-ssl-verify" if args.ignore_ssl else ""

    print()
    print(f"  {bold(cyan('g6-parity'))}  {dim('—  API parity tester')}")
    print(f"  {'═' * W}")
    print(f"  {dim('local')}   {dim('→')}  {cyan(args.local)}")
    print(f"  {dim('remote')}  {dim('→')}  {cyan(args.remote)}")
    print(f"  {dim('mode')}    {dim('→')}  {mode_str}  {dim('·')}  timeout {args.timeout}s  {dim('·')}  {n_label}{ssl_str}")
    print(f"  {'─' * W}")
    print()

    # Each entry: (label, passed, status_txt, diffs)
    results      = []
    passed_count = 0
    skipped      = 0
    start_time   = time.time()

    # Reserve two lines for the live progress display
    if not _NO_COLOR:
        sys.stdout.write("\n\n")
        sys.stdout.flush()

    for i, cmd in enumerate(cmds):
        url = extract_url(cmd)

        if not url:
            _progress(i, n, passed_count, i - passed_count - skipped, f"({i+1}/{n}) — skipping, no URL found")
            skipped += 1
            results.append((f"(no URL) {cmd[:50]}", False, "", [yellow("could not extract URL")], "", "", cmd))
            continue

        label = make_label(cmd, url)
        _progress(i, n, passed_count, i - passed_count - skipped, label)

        l_result = run_curl(cmd, args.local,  url, args.timeout, args.ignore_ssl, sh_vars)
        r_result = run_curl(cmd, args.remote, url, args.timeout, args.ignore_ssl, sh_vars)

        if save_dir:
            slug = re.sub(r"[^a-zA-Z0-9_-]", "_", label)[:60]
            (save_dir / f"{i:03d}_{slug}_local.txt").write_text(
                f"STATUS: {l_result[0]}\n\n{l_result[1]}\n\nSTDERR:\n{l_result[2]}",
                encoding="utf-8",
            )
            (save_dir / f"{i:03d}_{slug}_remote.txt").write_text(
                f"STATUS: {r_result[0]}\n\n{r_result[1]}\n\nSTDERR:\n{r_result[2]}",
                encoding="utf-8",
            )

        ok, status_txt, diffs = compare(l_result, r_result, args.exact)
        results.append((label, ok, status_txt, diffs, l_result[1], r_result[1], cmd))
        if ok:
            passed_count += 1

    elapsed = time.time() - start_time
    _progress(n, n, passed_count, n - passed_count - skipped, "")

    if _NO_COLOR:
        print()  # end the single-line progress

    tested = n - skipped
    failed = tested - passed_count

    # ── Results table ───────────────────────────────────────────────────────
    # Column layout (all widths in visible chars):
    #   2  leading spaces
    #   3  row number  " 1."
    #   2  gap
    #   1  icon ✓/✗
    #   2  gap
    #   6  method (fixed, e.g. "GET   " / "POST  ")
    #   1  gap
    #  44  path (truncated)
    #   2  gap
    #   ~  status
    MAX_PATH   = 44
    DIFF_INDENT = " " * 17   # visually aligns diffs under the path column

    print()
    print(f"  {bold('Results')}")
    print(f"  {'─' * W}")
    def _fmt_body(b: str) -> str:
        try:
            return json.dumps(json.loads(b), indent=2)
        except Exception:
            return b

    for idx, (label, ok, status_txt, diffs, l_body, r_body, curl_cmd) in enumerate(results, 1):
        icon  = green("✓") if ok else red("✗")
        parts = label.split(" ", 1)
        if len(parts) == 2:
            method, path = parts
            path_disp = path if len(path) <= MAX_PATH else path[:MAX_PATH - 1] + "…"
            path_pad  = f"{path_disp:<{MAX_PATH}}"
            path_col  = dim(path_pad) if ok else path_pad
            m_col     = _color_method(method)
            print(f"  {dim(f'{idx:>2}.')}  {icon}  {m_col} {path_col}  {status_txt}")
        else:
            lbl = label if len(label) <= MAX_PATH + 8 else label[:MAX_PATH + 7] + "…"
            print(f"  {dim(f'{idx:>2}.')}  {icon}  {dim('------')} {lbl}")
        print(f"{DIFF_INDENT}{dim('curl →')} {dim(curl_cmd[:120])}")
        for d in diffs:
            print(f"{DIFF_INDENT}{yellow(d.strip())}")
        if not ok and (l_body or r_body):
            print(f"{DIFF_INDENT}{dim('local  →')}")
            for line in _fmt_body(l_body).splitlines()[:40]:
                print(f"{DIFF_INDENT}  {cyan(line)}")
            print(f"{DIFF_INDENT}{dim('remote →')}")
            for line in _fmt_body(r_body).splitlines()[:40]:
                print(f"{DIFF_INDENT}  {magenta(line)}")
    print(f"  {'─' * W}")

    # ── Summary ─────────────────────────────────────────────────────────────
    parts = [
        f"{tested} tested",
        green_b(f"{passed_count} passed") if passed_count else dim("0 passed"),
        red_b(f"{failed} failed")         if failed       else dim("0 failed"),
    ]
    if skipped:
        parts.append(yellow(f"{skipped} skipped"))

    elapsed_str = f"{elapsed:.1f}s" if elapsed < 60 else f"{int(elapsed//60)}m {elapsed%60:.0f}s"
    print()
    print(f"  {'  │  '.join(parts)}  {dim('·')}  {dim(elapsed_str)}")
    print(f"  {'═' * W}")
    print()

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
