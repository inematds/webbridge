"""Roda sem internet: a rede é trocada por páginas fixas."""
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from email.message import Message
from http.server import ThreadingHTTPServer
from unittest import mock

from webbridge import nucleo, rede, servidor

PARAGRAFO = "O WebBridge guarda a leitura para que o próximo agente não precise baixar de novo. " * 5
HTML = (f"<html><head><title>Cache entre agentes</title></head><body><nav>Menu</nav>"
        f"<article><h1>Cache entre agentes</h1><p>{PARAGRAFO}</p></article></body></html>").encode()
SITEMAP = (b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           b"<url><loc>https://exemplo.com/a</loc><lastmod>2026-12-01</lastmod></url>"
           b"<url><loc>https://exemplo.com/b</loc></url></urlset>")
RSS = (b"<rss><channel><item><title>Um</title><link>https://exemplo.com/um</link>"
       b"</item></channel></rss>")
ATOM = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Dois</title>'
        b'<link href="/dois"/></entry></feed>')


def cabecalho(tipo):
    m = Message()
    m["Content-Type"] = tipo
    return m


class Base(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.paginas = {}
        self.baixadas = []

        def falso(url, **_):
            self.baixadas.append(url)
            if url not in self.paginas:
                return url, 404, b"", cabecalho("text/plain")
            tipo, corpo = self.paginas[url]
            return url, 200, corpo, cabecalho(tipo)

        for alvo in (mock.patch.dict("os.environ", {"WEBBRIDGE_HOME": pasta.name}),
                     mock.patch.object(rede, "ler", falso),
                     mock.patch.object(rede, "destino", lambda url: None)):
            alvo.start()
            self.addCleanup(alvo.stop)


class Leitura(Base):
    def test_segunda_leitura_vem_do_cache(self):
        self.paginas["https://exemplo.com/a"] = ("text/html; charset=utf-8", HTML)
        primeira = nucleo.web_read("https://exemplo.com/a?utm_source=x#topo")
        segunda = nucleo.web_read("https://EXEMPLO.com:443/a")
        self.assertIn("próximo agente", primeira["markdown"])
        self.assertNotIn("Menu", primeira["markdown"])
        self.assertEqual((primeira["cache"], segunda["cache"]), (False, True))
        self.assertEqual(len(self.baixadas), 1)

    def test_max_age_zero_baixa_de_novo(self):
        self.paginas["https://exemplo.com/a"] = ("text/html", HTML)
        nucleo.web_read("https://exemplo.com/a")
        nucleo.web_read("https://exemplo.com/a", max_age=0)
        self.assertEqual(len(self.baixadas), 2)

    def test_conteudo_repetido_e_marcado(self):
        self.paginas["https://exemplo.com/a"] = ("text/html", HTML)
        self.paginas["https://exemplo.com/copia"] = ("text/html", HTML)
        nucleo.web_read("https://exemplo.com/a")
        outra = nucleo.web_read("https://exemplo.com/copia")
        self.assertEqual(outra["duplicate_of"], "https://exemplo.com/a")

    def test_falha_entra_nas_estatisticas(self):
        with self.assertRaises(ValueError):
            nucleo.web_read("https://exemplo.com/sumiu")
        linha = nucleo.estatisticas()["coletas"][0]
        self.assertEqual((linha["total"], linha["ok"]), (1, 0))


class Mapa(Base):
    def test_sitemap_index(self):
        self.paginas["https://exemplo.com/sitemap.xml"] = ("application/xml", (
            b"<sitemapindex><sitemap><loc>https://exemplo.com/s1.xml</loc></sitemap></sitemapindex>"))
        self.paginas["https://exemplo.com/s1.xml"] = ("application/xml", SITEMAP)
        mapa = nucleo.web_map("https://exemplo.com")
        self.assertEqual([p["url"] for p in mapa["pages"]],
                         ["https://exemplo.com/a", "https://exemplo.com/b"])

    def test_rss_e_atom(self):
        self.assertEqual(nucleo.ler_mapa(RSS, "https://exemplo.com/")[0][0]["title"], "Um")
        self.assertEqual(nucleo.ler_mapa(ATOM, "https://exemplo.com/")[0][0]["url"],
                         "https://exemplo.com/dois")

    def test_dtd_recusado(self):
        with self.assertRaises(ValueError):
            nucleo.ler_mapa(b'<!DOCTYPE x [<!ENTITY a "b">]><urlset/>', "https://exemplo.com/")

    def test_limite(self):
        self.paginas["https://exemplo.com/sitemap.xml"] = ("application/xml", SITEMAP)
        self.assertEqual(nucleo.web_map("https://exemplo.com", limit=1)["total"], 1)


class Correcoes(Base):
    def test_gzip_corrompido_e_filho_fora_do_ar(self):
        with self.assertRaises(ValueError):
            nucleo.ler_mapa(b"\x1f\x8b\x08\x00lixo-lixo-lixo", "https://exemplo.com/")
        self.paginas["https://exemplo.com/sitemap.xml"] = ("application/xml", (
            b"<sitemapindex><sitemap><loc>https://exemplo.com/x.xml</loc></sitemap></sitemapindex>"))
        with self.assertRaises(ValueError):
            nucleo.web_map("https://exemplo.com")

    def test_senha_nao_vai_para_o_disco(self):
        with self.assertRaises(ValueError):
            nucleo.web_read("https://u:segredo@exemplo.com/a")
        self.assertNotIn(b"segredo", b"".join(
            f.read_bytes() for f in nucleo.pasta().glob("cache.db*")))

    def test_query_nao_muda(self):
        self.assertEqual(nucleo.normalizar("https://a.com/?x=%E9&flag&utm_id=1"),
                         "https://a.com/?x=%E9&flag")

    def test_mcp_sobrevive_a_entrada_ruim(self):
        saida = io.StringIO()
        servidor.mcp([b"\xff\xfe\n", b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}',
                      b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"nada"}}'], saida)
        erros = [json.loads(l).get("error", {}).get("code") for l in saida.getvalue().splitlines()]
        self.assertEqual(erros, [-32700, None, -32602])


class RedePrivada(unittest.TestCase):
    def test_recusa_enderecos_internos(self):
        for url in ("http://127.0.0.1/", "http://192.168.0.1/", "http://169.254.169.254/",
                    "file:///etc/passwd", "http://[64:ff9b::a9fe:a9fe]/", "http://[::127.0.0.1]/", "http://exemplo.com:8010/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                rede.destino(url)


class Acesso(Base):
    def test_mcp(self):
        self.paginas["https://exemplo.com/a"] = ("text/html", HTML)
        pedidos = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                   {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "web_read", "arguments": {"url": "https://exemplo.com/a"}}}]
        saida = io.StringIO()
        servidor.mcp([json.dumps(p) for p in pedidos], saida)
        lista, leitura = map(json.loads, saida.getvalue().splitlines())
        self.assertEqual([t["name"] for t in lista["result"]["tools"]], ["web_read", "web_map"])
        self.assertIn("próximo agente", leitura["result"]["content"][0]["text"])

    def test_api_local_e_bloqueio_de_origem(self):
        http = ThreadingHTTPServer(("127.0.0.1", 0), servidor.API)
        servidor.API.log_message = lambda *a: None
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        base = f"http://127.0.0.1:{http.server_address[1]}/v1/stats"
        self.assertEqual(urllib.request.urlopen(base).status, 200)
        for extra in ({"Origin": "https://mal.example"}, {"Host": "mal.example"}):
            with self.assertRaises(urllib.error.HTTPError) as erro:
                urllib.request.urlopen(urllib.request.Request(base, headers=extra))
            self.assertEqual(erro.exception.code, 403)
            erro.exception.close()


if __name__ == "__main__":
    unittest.main()
