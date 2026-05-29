# gate6-code-extractor

`gate6-code-extractor` is a Python toolkit with two commands:

1. `g6-extract`: remove unreachable Python files from a Flask-RESTful monolith while keeping selected endpoints or folders.
2. `g6-parity`: run API parity checks between local and remote environments from curl commands in a shell script.

Both tools support CLI and browser-based Web UI modes.

## Requirements

- Python 3.9+
- `curl` (for parity checks)

## Install

```bash
pip install gate6-code-extractor
```

## Commands

- `g6-extract` -> extraction and cleanup
- `g6-parity` -> API parity validation

---

## 1) Extractor (`g6-extract`)

Use this when you want to keep a subset of endpoints or modules and remove unreachable code.

### CLI Quick Start

```bash
# 1) Discover all route endpoints first
g6-extract --list-endpoints --src-root src

# 2) Dry run by endpoint list
g6-extract \
    --endpoints /customer_list /invoice_list \
    --src-root src \
    --prune-routes \
    --remove-unused-imports \
    --dry-run

# 3) Apply changes for real
g6-extract \
    --endpoints /customer_list /invoice_list \
    --src-root src \
    --prune-routes \
    --remove-unused-imports \
    --no-entry-prompt
```

### More Extractor Examples

```bash
# Keep endpoints by regex
g6-extract \
    --endpoint-pattern ".*_app$" \
    --src-root src \
    --prune-routes \
    --remove-unused-imports \
    --dry-run

# Keep specific source folders instead of endpoint URLs
g6-extract \
    --targets src/controllers/appCustomers src/models/customer \
    --src-root src \
    --prune-routes \
    --dry-run

# Custom route file and entry module
g6-extract \
    --endpoints /customer_list \
    --src-root src \
    --route-file src/route.py \
    --entry-module api \
    --dry-run
```

### Extractor Web UI

```bash
# Starts local UI server and opens browser
g6-extract --ui

# Custom UI port (default: 7652)
g6-extract --ui --port 7652
```

In the extractor UI you can:

- Load and search endpoints.
- Select endpoints to keep.
- Toggle `dry-run`, `prune-routes`, and `remove-unused-imports`.
- Stream live extraction logs in a terminal panel.

---

## 2) Parity (`g6-parity`)

Use this when you want to compare local vs remote API behavior from existing curl test scripts.

### Example curl shell script

Create a file such as `tests/endpoints.sh`:

```bash
#!/usr/bin/env bash

BASE_URL="https://api.example.com"

curl -X GET "$BASE_URL/customer_list"
curl -X GET "$BASE_URL/invoice_list?limit=10"
curl -X POST "$BASE_URL/customer" \
    -H "Content-Type: application/json" \
    -d '{"name":"Test User"}'
```

### CLI Quick Start

```bash
g6-parity \
    --sh tests/endpoints.sh \
    --local http://localhost:5000 \
    --remote https://api.prod.example.com
```

### More Parity Examples

```bash
# If your shell script uses $BASE_URL, override it before parsing
g6-parity \
    --sh tests/endpoints.sh \
    --local http://localhost:5000 \
    --remote https://api.prod.example.com \
    --sh-base https://api.staging.example.com

# Ignore SSL verification and use exact full-body comparison
g6-parity \
    --sh tests/endpoints.sh \
    --local http://localhost:5000 \
    --remote https://api.prod.example.com \
    --ignore-ssl \
    --exact

# Save raw local/remote response outputs for debugging
g6-parity \
    --sh tests/endpoints.sh \
    --local http://localhost:5000 \
    --remote https://api.prod.example.com \
    --save-dir parity_debug
```

### Parity Web UI

```bash
# Starts local UI server and opens browser
g6-parity --ui

# Custom UI port (default: 7653)
g6-parity --ui --port 7653
```

In the parity UI you can:

- Provide shell script path, local URL, and remote URL.
- Toggle `ignore-ssl` and `exact` modes.
- Watch pass/fail progress live.
- Expand each request to inspect diff details and response bodies.

---

## Suggested workflow

```bash
# 1) Extract only desired endpoints (safe preview)
g6-extract --endpoints /customer_list /invoice_list --src-root src --prune-routes --remove-unused-imports --dry-run

# 2) Apply extraction
g6-extract --endpoints /customer_list /invoice_list --src-root src --prune-routes --remove-unused-imports --no-entry-prompt

# 3) Validate behavior against deployed environment
g6-parity --sh tests/endpoints.sh --local http://localhost:5000 --remote https://api.prod.example.com
```

## Notes

- Always run `--dry-run` first before applying deletions.
- `g6-extract` writes run logs under `cleanup_logs` by default.
- `g6-parity` exits `0` when all tests pass, `1` when any test fails.
