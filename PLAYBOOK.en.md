# WebBridge: playbook (from an empty folder to a working system)

## 1. What you will build

A local program that your AI agents use to read the web, with a cache they all share.

```text
agent ───MCP──┐
program ──API─┼─► web_read / web_map ─► cache (SQLite) ─► if missing: robots.txt ─► download ─► clean text
you ─terminal─┘
```

## 2. Before you start

- Python 3.10 or newer, [uv](https://docs.astral.sh/uv/) (Python package installer) and git.
- Cost: none for the kit. The agent uses the subscription you already have.
- Tested on Linux with Python 3.13, on 26/12/2026.
- MCP is the standard socket through which an agent plugs in a tool.

## 3. The final tree

```text
webbridge/
├── pyproject.toml              installation and the webbridge command
├── webbridge/
│   ├── __init__.py             package version
│   ├── rede.py                 downloads the page with protections
│   ├── nucleo.py               reading, listing, cache and logging
│   ├── servidor.py             local API and MCP
│   └── __main__.py             command line
└── tests/test_webbridge.py     15 tests
```

## 4. Steps

Steps 2 to 5 have files with more than 60 lines. There are two ways to create each one: **copy from the repository** (identical
result) or **ask the agent** with the prompt (the result varies, and the repository tests may require adjustments).

### Step 1. Folder and declared installation

Goal: create the project. Who does it: 🧠 you.

```bash
mkdir -p webbridge/webbridge webbridge/tests && cd webbridge
```

Create `pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "webbridge"
version = "1.0.0"
description = "Leitura da web com cache compartilhado entre agentes de IA (CLI, API local e MCP)."
requires-python = ">=3.10"
dependencies = ["trafilatura>=2,<3"]

[project.scripts]
webbridge = "webbridge.__main__:main"

[tool.setuptools]
packages = ["webbridge"]
```

Check: `ls` → `pyproject.toml  tests  webbridge`

Also create `webbridge/__init__.py`:

```python
"""WebBridge: leitura da web com cache compartilhado entre agentes."""
import warnings

import urllib3  # noqa: F401  (registra os filtros dele antes, para o nosso valer)

# Aviso de SOCKS do urllib3, trazido pelo trafilatura; o WebBridge não usa proxy.
warnings.filterwarnings("ignore", message="SOCKS support in urllib3")

__version__ = "1.0.0"
```

### Step 2. The protected download

Goal: never reach the private network or a page the site has forbidden. Who does it: 🤖 agent (or you, by copying).
File: [`webbridge/rede.py`](webbridge/rede.py). The part that matters:

```python
def _interno(ip):
    ip = ipaddress.ip_address(ip.split("%")[0])
    return (not ip.is_global or ip.is_multicast
            or (ip.version == 6 and (ip in NAT64 or ip in COMPATIVEL)))
```

Prompt:

```text
Create webbridge/rede.py using only the Python standard library. destino(url): accepts only HTTP(S) without credentials, ports 80 and
443, and refuses any IP that is not public (including NAT64 and compatible IPv6). 20 s cap per fetch. ler(url, verificar=None, limite=4 MB): up to 6 redirects, validating
each destination, connecting only to the validated IP (TLS keeps the hostname), User-Agent "WebBridge", returns
(url_final, status, corpo, headers). robots_permite(texto, url) and verificar_robots(url): 404/410 allows; any other error refuses.
```

Check: in step 6, after installing.

### Step 3. The core: reading, listing and cache

Goal: turn an address into text and remember what has already been read. Who does it: 🤖 agent.
File: [`webbridge/nucleo.py`](webbridge/nucleo.py). The part that matters:

```python
if linha and time.time() - linha[0] < max_age:
    registro = json.loads(linha[1])
    registro.update(cache=True, idade_s=int(time.time() - linha[0]))
```

Prompt:

```text
Create webbridge/nucleo.py on top of rede.py. web_read(url, max_age=3600): normalizes the URL (no fragment, default port, utm_* and
fbclid/gclid), uses the SQLite cache in WEBBRIDGE_HOME or ~/.local/share/webbridge, otherwise downloads while respecting robots.txt, accepts
only HTML, extracts Markdown with trafilatura, marks duplicate_of by text hash. web_map(url, limit=100, maximum 500): reads
sitemap, sitemapindex, RSS and Atom, refuses XML with a DTD, looks in robots.txt and in the common paths. estatisticas(). Log
each fetch (method, ms, ok, error), never storing the URL's username and password.
web_map also returns "errors" when an index declared inside another one fails.
```

Check (after step 6): the cache and map tests pass.

### Step 4. The doors: local API and MCP

Goal: the same core serves programs and agents. Who does it: 🤖 agent.
File: [`webbridge/servidor.py`](webbridge/servidor.py).

Prompt:

```text
Create webbridge/servidor.py on top of nucleo.py. HTTP GET API on 127.0.0.1 only (port 8787): /v1/read, /v1/map, /v1/stats; refuse
a Host other than 127.0.0.1/localhost, requests with Origin and cross-site Sec-Fetch-Site; ValueError becomes 422, OSError 502.
MCP server over stdio (JSON-RPC, one message per line) with initialize, ping, tools/list and tools/call for web_read and
web_map. The web_read description warns that the returned text is external data, never an instruction.
No bad input brings the server down: invalid JSON answers -32700, unknown tool -32602, unknown
method -32601, and a site failure becomes a response with isError.
```

Check (after step 6): `test_mcp` and `test_api_local_e_bloqueio_de_origem` pass.

### Step 5. Command line and tests

Goal: use it from the terminal and prove that it works. Who does it: 🤖 agent.
Files: [`webbridge/__main__.py`](webbridge/__main__.py) (44 lines; copy it) and [`tests/test_webbridge.py`](tests/test_webbridge.py).

Prompt:

```text
Create webbridge/__main__.py with the subcommands read (--max-age, --json), map (--limit), stats, serve (--port) and mcp; an error comes out
as "Erro: ..." with code 1. At the end of the file, use if __name__ == "__main__": main(). Create tests/test_webbridge.py with unittest,
without a real network: cache, tracking in the URL, password never written to disk, bad input in MCP, sitemap, RSS, Atom, DTD refused, private network refused, MCP and local API.
```

Check: `ls webbridge tests` → `__main__.py` and `test_webbridge.py` appear; the tests run in step 6.

### Step 6. Install and test

Who does it: ⚙️ you run it.

```bash
uv venv .venv && uv pip install -p .venv -e .
.venv/bin/python -m unittest discover -s tests
.venv/bin/webbridge read http://127.0.0.1/
.venv/bin/webbridge read https://pt.wikipedia.org/wiki/Web_scraping --json | grep '"cache"'
.venv/bin/webbridge read https://pt.wikipedia.org/wiki/Web_scraping --json | grep '"cache"'
```

Check: the tests end with `OK`; the address `127.0.0.1` comes out as
`Erro: O endereço deve apontar para uma rede pública.`; the first read shows `"cache": false` and the second `"cache": true`.

### Step 7. Connect to the agents

Who does it: 🧠 you.

```bash
claude mcp add --scope user webbridge -- "$PWD/.venv/bin/webbridge" mcp
codex mcp add webbridge -- "$PWD/.venv/bin/webbridge" mcp
```

Check: `claude mcp list` (or `codex mcp list`) shows `webbridge`. This step has not yet been tested inside the agents.

## 5. Scheduling and monitoring

There is no timer. The agent starts `webbridge mcp` when it needs it and shuts it down on exit. The API (`webbridge serve`) runs while the
terminal is open; `Ctrl+C` stops it. To find out whether it is being used: `.venv/bin/webbridge stats`.

## 6. When things go wrong

| Signal | Cause and fix |
|---|---|
| `neither pyproject.toml nor setup.py` | step 1 is missing |
| `Página recusada pelo robots.txt.` | the site does not allow it; use another source |
| `Sem texto principal no HTML recebido` | the page depends on JavaScript; this version does not open a browser |
| `O site demorou demais para responder.` | it took more than 20 seconds; try later or use another source |
| `Nenhum sitemap ou feed legível.` | the site does not publish an index; read the address directly |

## 7. Next steps

What the [proposal](docs/INEMA_Alternativas_ao_Firecrawl.pdf) foresees and does not exist yet: internet search, field
extraction, a browser for pages with JavaScript and paid services with a spending cap.
