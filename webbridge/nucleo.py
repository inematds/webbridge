"""Núcleo do WebBridge: web_read, web_map, cache compartilhado e registro de cada coleta."""
import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import time
import zlib
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import trafilatura

from . import rede

IDADE_PADRAO = 3600
LIMITE_MAPA = 500
PRAZO_MAPA = 60      # segundos para o mapa inteiro
GUARDAR = 30 * 86400  # cópias e registros mais velhos que isso são apagados
RASTREIO = {"fbclid", "gclid", "mc_cid", "mc_eid"}


def pasta():
    return Path(os.environ.get("WEBBRIDGE_HOME") or Path.home() / ".local/share/webbridge")


def normalizar(url):
    """Mesma página, mesma chave: sem fragmento, rastreio ou porta padrão."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    if p.username is not None:
        raise ValueError("URL com credenciais não é aceita.")
    if p.port and p.port != {"http": 80, "https": 443}.get(p.scheme.lower()):
        host += f":{p.port}"
    # Filtra sem decodificar: recodificar a query mudaria o endereço pedido.
    query = "&".join(par for par in p.query.split("&")
                     if par and not par.lower().startswith("utm_")
                     and par.split("=")[0].lower() not in RASTREIO)
    return urlunsplit((p.scheme.lower(), host, p.path or "/", query, ""))


def _banco():
    pasta().mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(pasta() / "cache.db", timeout=15)
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS paginas(
            url TEXT PRIMARY KEY, quando REAL, hash TEXT, registro TEXT);
        CREATE INDEX IF NOT EXISTS paginas_hash ON paginas(hash);
        CREATE TABLE IF NOT EXISTS coletas(
            quando REAL, ferramenta TEXT, url TEXT, metodo TEXT,
            ms INTEGER, ok INTEGER, erro TEXT);
    """)
    return db


def _anotar(ferramenta, url, metodo, inicio, erro=None):
    # Endereço com usuário e senha é recusado, e também não pode ir para o disco.
    url = re.sub(r"(//)[^/?#]*@", r"\1", url)
    with closing(_banco()) as db, db:
        db.execute("INSERT INTO coletas VALUES(?,?,?,?,?,?,?)",
                   (time.time(), ferramenta, url, metodo,
                    int((time.monotonic() - inicio) * 1000), int(erro is None), erro))


def _baixar(url):
    final, status, corpo, headers = rede.ler(url, verificar=rede.verificar_robots)
    if status != 200:
        raise ValueError(f"Página retornou HTTP {status}.")
    return final, corpo, headers


def extrair(html, url):
    saida = trafilatura.extract(html, url=url, output_format="markdown",
                                include_links=True, include_tables=True)
    if not saida or not saida.strip():
        raise ValueError("Sem texto principal no HTML recebido (a página pode depender de JavaScript).")
    meta = trafilatura.extract_metadata(html, default_url=url)
    return {"url": url, "title": getattr(meta, "title", None),
            "author": getattr(meta, "author", None),
            "date": getattr(meta, "date", None), "markdown": saida.strip()}


def web_read(url, max_age=IDADE_PADRAO):
    """Markdown de uma página. Usa o cache se ele tiver menos de max_age segundos."""
    inicio = time.monotonic()
    chave, metodo = url, "http+trafilatura"
    try:
        chave = normalizar(url)
        with closing(_banco()) as db:
            linha = db.execute("SELECT quando, registro FROM paginas WHERE url=?",
                               (chave,)).fetchone()
        if linha and time.time() - linha[0] < max_age:
            registro = json.loads(linha[1])
            registro.update(cache=True, idade_s=int(time.time() - linha[0]))
            _anotar("web_read", chave, "cache", inicio)
            return registro
        final, corpo, headers = _baixar(chave)
        if headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
            raise ValueError("O conteúdo recebido não é HTML.")
        charset = headers.get_content_charset()
        if charset:
            try:
                corpo = corpo.decode(charset, errors="replace")
            except LookupError:
                pass
        registro = extrair(corpo, final)
        marca = hashlib.sha256(registro["markdown"].encode()).hexdigest()
        with closing(_banco()) as db, db:
            igual = db.execute("SELECT url FROM paginas WHERE hash=? AND url<>? LIMIT 1",
                               (marca, chave)).fetchone()
            registro["duplicate_of"] = igual[0] if igual else None
            for tabela in ("paginas", "coletas"):
                db.execute(f"DELETE FROM {tabela} WHERE quando < ?", (time.time() - GUARDAR,))
            db.execute("INSERT OR REPLACE INTO paginas VALUES(?,?,?,?)",
                       (chave, time.time(), marca, json.dumps(registro, ensure_ascii=False)))
        _anotar("web_read", chave, metodo, inicio)
        return {**registro, "cache": False, "idade_s": 0}
    except (OSError, ValueError) as erro:
        _anotar("web_read", chave, metodo, inicio, str(erro))
        raise


def _xml(corpo):
    if corpo[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(corpo)) as arquivo:
                corpo = arquivo.read(rede.LIMIT + 1)
        except (zlib.error, EOFError, OSError) as erro:
            raise ValueError("Sitemap compactado está corrompido.") from erro
        if len(corpo) > rede.LIMIT:
            raise ValueError("Sitemap acima do limite de tamanho.")
    # DTD abre a porta para expansão de entidades; feed e sitemap não precisam dela.
    if b"<!DOCTYPE" in corpo or b"<!ENTITY" in corpo or b"\x00" in corpo:
        raise ValueError("XML com DTD ou codificação não suportada.")
    try:
        return ET.fromstring(corpo)
    except ET.ParseError as erro:
        raise ValueError("XML inválido.") from erro


def _nome(node):
    return node.tag.rsplit("}", 1)[-1].lower()


def ler_mapa(corpo, base):
    """(páginas, subsitemaps) de um sitemap, RSS ou Atom."""
    raiz = _xml(corpo)
    tipo = _nome(raiz)
    if tipo not in {"urlset", "sitemapindex", "rss", "feed", "rdf"}:
        raise ValueError("Não é sitemap, RSS nem Atom.")
    paginas, filhos = [], []
    for item in raiz.iter():
        if _nome(item) not in {"url", "sitemap", "item", "entry"}:
            continue
        campos = {}
        for c in item:
            if _nome(c) == "link" and c.get("href"):
                if c.get("rel", "alternate") == "alternate":
                    campos["link"] = c.get("href")
            elif c.text and c.text.strip():
                campos.setdefault(_nome(c), c.text.strip())
        alvo = campos.get("loc") or campos.get("link")
        if not alvo:
            continue
        alvo = urljoin(base, alvo)
        if urlsplit(alvo).scheme not in {"http", "https"}:
            continue
        if _nome(item) == "sitemap":
            filhos.append(alvo)
        else:
            paginas.append({"url": alvo, "title": campos.get("title"),
                            "date": campos.get("lastmod") or campos.get("pubdate")
                            or campos.get("updated") or campos.get("date")})
    return paginas, filhos


def _candidatos(url):
    """O próprio endereço, o que o robots.txt declara e os caminhos comuns."""
    p = urlsplit(url)
    raiz = f"{p.scheme}://{p.netloc}"
    lista = [url] if p.path not in {"", "/"} else []
    try:
        _, status, corpo, _ = rede.ler(raiz + "/robots.txt", limite=512 * 1024)
        if status == 200:
            for linha in corpo.decode("utf-8-sig", errors="replace").splitlines():
                campo, _, valor = linha.partition(":")
                if campo.strip().lower() == "sitemap" and valor.strip():
                    lista.append(valor.strip())
    except (OSError, ValueError):
        pass
    lista += [raiz + c for c in ("/sitemap.xml", "/feed", "/rss.xml", "/atom.xml", "/feed.xml")]
    return list(dict.fromkeys(lista))


def web_map(url, limit=100):
    """Endereços que o próprio site publica em sitemap, RSS ou Atom."""
    inicio = time.monotonic()
    try:
        url = normalizar(url)
        rede.destino(url)
        limit = max(1, min(int(limit), LIMITE_MAPA))
        achadas, fontes, falhas = {}, [], []
        candidatos, filhos, vistos = _candidatos(url), [], set()
        declarados, filhos_falharam = set(), False
        while len(achadas) < limit and len(vistos) < 12 and time.monotonic() - inicio < PRAZO_MAPA:
            # Os subsitemaps vêm antes; achada uma fonte, não sonda mais os caminhos comuns.
            fila = filhos or ([] if fontes else candidatos)
            if not fila:
                break
            alvo = fila.pop(0)
            if alvo in vistos:
                continue
            vistos.add(alvo)
            try:
                final, corpo, _ = _baixar(alvo)
                paginas, novos = ler_mapa(corpo, final)
            except (OSError, ValueError, EOFError) as erro:
                falhas.append(f"{alvo}: {erro}")
                filhos_falharam = filhos_falharam or alvo in declarados
                continue
            if not paginas and not novos:
                continue
            fontes.append(final)
            filhos += novos
            declarados.update(novos)
            for pagina in paginas:
                achadas.setdefault(pagina["url"], pagina)
        if not fontes or (not achadas and falhas):
            raise ValueError("Nenhum sitemap ou feed legível. " + "; ".join(falhas[:3]))
        _anotar("web_map", url, "sitemap/feed", inicio)
        return {"url": url, "sources": fontes, "total": min(len(achadas), limit), "errors": falhas[:5] if filhos_falharam else [],
                "pages": list(achadas.values())[:limit]}
    except (OSError, ValueError) as erro:
        _anotar("web_map", url, "sitemap/feed", inicio, str(erro))
        raise


def estatisticas():
    """Quantas coletas, por método, taxa de sucesso e tempo médio."""
    with closing(_banco()) as db:
        linhas = db.execute("""SELECT ferramenta, metodo, COUNT(*), SUM(ok), CAST(AVG(ms) AS INTEGER)
                               FROM coletas GROUP BY ferramenta, metodo""").fetchall()
        paginas = db.execute("SELECT COUNT(*) FROM paginas").fetchone()[0]
    return {"paginas_no_cache": paginas,
            "coletas": [{"ferramenta": f, "metodo": m, "total": n, "ok": ok, "ms_medio": ms}
                        for f, m, n, ok, ms in linhas]}
