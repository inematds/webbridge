import argparse
import json
import sys

from . import nucleo, servidor


def main():
    ap = argparse.ArgumentParser(prog="webbridge", description="Leitura da web com cache compartilhado.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read", help="lê uma página em Markdown")
    r.add_argument("url")
    r.add_argument("--max-age", type=int, default=nucleo.IDADE_PADRAO)
    r.add_argument("--json", action="store_true")
    m = sub.add_parser("map", help="lista páginas de um sitemap ou feed")
    m.add_argument("url")
    m.add_argument("--limit", type=int, default=100)
    sub.add_parser("stats", help="tempo e taxa de sucesso das coletas")
    s = sub.add_parser("serve", help="API em 127.0.0.1")
    s.add_argument("--port", type=int, default=servidor.PORTA)
    sub.add_parser("mcp", help="servidor MCP por stdio")
    a = ap.parse_args()
    try:
        if a.cmd == "serve":
            return servidor.servir(a.port)
        if a.cmd == "mcp":
            return servidor.mcp()
        if a.cmd == "read":
            d = nucleo.web_read(a.url, a.max_age)
            if not a.json:
                return print(d["markdown"])
        elif a.cmd == "map":
            d = nucleo.web_map(a.url, a.limit)
        else:
            d = nucleo.estatisticas()
        print(json.dumps(d, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as erro:
        sys.exit(f"Erro: {erro}")


if __name__ == "__main__":
    main()
