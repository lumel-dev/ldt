"""`ldt md` — pasar HTML a Markdown antes de leerlo, para no pagar el markup en tokens.

Un HTML real es casi todo markup: `<script>`, estilos inline, SVGs, clases de Tailwind. Para
*leer el contenido* (documentacion, un articulo, un mail, la respuesta de un scraper) el
Markdown dice lo mismo en el 5-20 % de los tokens. Para *depurar una UI o escribir
selectores* es al reves: lo que importa es justo lo que se tira. Eso esta en el skill.

Dos modos:
- main (default): el contenido principal. Sale del landmark de la propia pagina (`<main>`,
  `role=main` o un unico `<article>`), o del `<body>` si no tiene, y en los dos casos sin
  nav/header/footer/aside ni banners de cookies.
- full: la pagina entera (sin script/style/svg/head). Para landings, listados o paginas
  donde lo que importa esta repartido.

No se usa una heuristica de "contenido principal" (trafilatura, readability): se probo
trafilatura y parte listas, arma mal los links relativos (`docs.python.org/os.path.html` en
vez de `/3/library/...`) y en un listado como Hacker News tira los links y deja una palabra
por renglon. Elegir un subarbol que la pagina misma declara y sacar lo que es chrome no
reescribe nada: lo que queda es fiel.

Si main saca casi nada de una pagina que tiene texto, cae solo a full y lo avisa: un
resultado vacio que parece "la pagina no dice nada" es peor que gastar unos tokens de mas.

Si la URL responde Markdown propio al pedirlo (`Accept: text/markdown`), se usa ese.
"""

from __future__ import annotations

import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin

from ldt import core

# Por debajo de esto, "main" se considera fallido si la pagina completa tiene bastante mas.
MAIN_MIN_CHARS = 500
FULL_MIN_CHARS = 2000
# Una pagina con menos texto que esto y con <script> casi seguro la arma JS en el cliente.
SPA_MAX_CHARS = 200
SPA_MIN_HTML = 5 * 1024
# Lo que el Bash de un agente muestra antes de cortar; por encima conviene `-o`.
STDOUT_SOFT_LIMIT = 25000

FILE_SUFFIXES = (".html", ".htm", ".xhtml", ".xml", ".mhtml", ".txt")

DROP_TAGS = ("script", "style", "noscript", "svg", "template", "iframe", "head", "canvas", "object", "embed")


def _deps():
    try:
        from bs4 import BeautifulSoup, UnicodeDammit  # noqa: F401
        from markdownify import markdownify  # noqa: F401
    except ImportError as exc:
        core.die(
            f"falta {exc.name}: pip install --user markdownify  (o `ldt doctor --install`)"
        )


def tokens(chars: int) -> int:
    """Estimacion gruesa (~4 caracteres por token). Alcanza para comparar, no para facturar."""
    return round(chars / 4)


def _kb(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n >= 10 * 1024 else f"{n / 1024:.1f} KB"


def _ssl_context():
    # El Python de Windows no siempre encuentra las CA del sistema; certifi si.
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _fetch(url: str, timeout: float) -> tuple[bytes, str, str]:
    # Sin Accept-Encoding: urllib no descomprime gzip solo. text/markdown primero: cada vez
    # mas sitios de documentacion (Next.js, Vercel, Cloudflare) devuelven su propio
    # Markdown si se lo piden, y ese es mejor que cualquier conversion.
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; ldt-md)",
            "Accept": "text/markdown,text/html;q=0.9,application/xhtml+xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as resp:
            return resp.read(), resp.geturl(), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        core.die(f"{url} respondio {exc.code}")
    except urllib.error.URLError as exc:
        core.die(f"no se pudo abrir {url}: {exc.reason}")


def _load(a) -> tuple[bytes, str, str | None, bool]:
    """(html, etiqueta de la fuente, url base para resolver links, si ya vino en Markdown)."""
    src = a.source
    if src == "-":
        return sys.stdin.buffer.read(), "stdin", a.base_url, False
    path = Path(src)
    if not path.is_absolute():
        path = Path(a.cwd) / path
    if path.is_file():
        return path.read_bytes(), str(path), a.base_url, False
    if src.startswith("/") and path.parent.is_dir():
        core.die(f"no existe el archivo: {src}")  # /home/x.html en POSIX, no una ruta del server
    # `docs.python.org/3/re.html` es una URL; `notas.html` es un archivo que no existe.
    domain_path = re.match(r"^[\w-]+(\.[\w-]+)+/", src)
    bare_domain = re.fullmatch(r"[\w-]+(\.[\w-]+)+", src) and path.suffix.lower() not in FILE_SUFFIXES
    if "://" in src or src.startswith(("/", "localhost")) or domain_path or bare_domain:
        from ldt.cmds.http import resolve_url

        a.port = None
        url = resolve_url(a, src)
        raw, final, ctype = _fetch(url, a.timeout)
        return raw, final, final, ctype.lower().startswith("text/markdown")
    core.die(f"no existe el archivo ni parece una URL: {src}")


def _decode(raw: bytes) -> str:
    from bs4 import UnicodeDammit

    return UnicodeDammit(raw, is_html=True).unicode_markup or raw.decode("utf-8", errors="replace")


def _tidy(md: str) -> str:
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


LAYOUT_BLOCKS = ["p", "div", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"]
CHROME_TAGS = ("nav", "header", "footer", "aside")
CHROME_ROLES = ("navigation", "banner", "contentinfo", "complementary", "search")
COOKIE_HINT = re.compile(r"cookie|consent|gdpr", re.IGNORECASE)


def _soup(html: str, base: str | None, keep_images: bool, keep_links: bool):
    """El HTML limpio: sin lo que nunca es contenido, con los links listos para Markdown."""
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(html, "lxml" if _has_lxml() else "html.parser")
    for tag in soup(list(DROP_TAGS)):
        tag.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    if not keep_images:
        for img in soup("img"):
            img.decompose()
    # Los mails y el HTML viejo arman el layout con tablas. Convertidas a Markdown quedan
    # como una tabla de una celda con todo el mail adentro, sin titulos ni parrafos. Una
    # tabla sin <th> que tiene bloques en las celdas es layout: se aplana a divs.
    for table in reversed(soup.find_all("table")):
        if table.find("th") is None and table.find(LAYOUT_BLOCKS) is not None:
            for cell in table.find_all(["thead", "tbody", "tfoot", "tr", "td"]):
                cell.name = "div"
                cell.attrs = {}
            table.name = "div"
            table.attrs = {}
    for a in soup("a"):
        href = (a.get("href") or "").strip()
        # Un ancla de la misma pagina o un javascript: no lleva a ningun lado fuera del
        # documento: solo gasta tokens. Lo mismo el title, que markdownify copia entero.
        if not keep_links or not href or href.startswith(("#", "javascript:")):
            a.unwrap()
            continue
        if base:
            a["href"] = urljoin(base, href)
        a.attrs = {"href": a["href"]}
    return soup


def _md(node) -> str:
    from markdownify import markdownify

    return _tidy(markdownify(str(node), heading_style="ATX", bullets="-"))


def to_full(soup) -> str:
    return _md(soup.body or soup)


def main_node(soup):
    """(nodo con el contenido principal, de donde salio). Recorta la sopa en el lugar."""
    for sel in ("main", "[role=main]", "article"):
        found = soup.select(sel)
        if len(found) == 1:
            node, how = found[0], "landmark"
            break
    else:
        node, how = soup.body or soup, "sin-chrome"
    for tag in node(list(CHROME_TAGS)):
        # Un <header> dentro de un <article> suele ser el titulo: ese se queda.
        if tag.name == "header" and tag.find(["h1", "h2"]):
            continue
        tag.decompose()
    for tag in node.select(",".join(f"[role={r}]" for r in CHROME_ROLES)):
        tag.decompose()
    for tag in node.find_all(attrs={"id": COOKIE_HINT}) + node.find_all(class_=COOKIE_HINT):
        if not tag.decomposed:
            tag.decompose()
    return node, how


def _has_lxml() -> bool:
    try:
        import lxml  # noqa: F401

        return True
    except ImportError:
        return False


def _n(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def cmd_md(a):
    _deps()
    raw, label, base, native = _load(a)
    if native:
        return _emit(a, raw.decode("utf-8", errors="replace"), {
            "source": label, "mode": "native", "extractor": "server",
            "html_bytes": len(raw), "md_chars": len(raw), "full_chars": len(raw),
            "html_tokens": tokens(len(raw)), "md_tokens": tokens(len(raw)),
            "full_tokens": tokens(len(raw)), "saved_pct": 0, "warnings": [],
        }, f"md: el server devolvio Markdown propio ({_kb(len(raw))}, ~{_n(tokens(len(raw)))} tokens) [native]")
    html = _decode(raw)
    links = not a.no_links

    full = to_full(_soup(html, base, a.images, links))
    md, mode, how = full, "full", "markdownify"
    warnings = []
    if not a.full:
        # Otra sopa: main_node recorta la suya en el lugar.
        node, how = main_node(_soup(html, base, a.images, links))
        main = _md(node)
        if len(main) < MAIN_MIN_CHARS and len(full) > FULL_MIN_CHARS:
            warnings.append(f"el contenido principal salio casi vacio ({_n(len(main))} caracteres): se uso la pagina completa")
            how = "markdownify"
        else:
            md, mode = main, "main"

    if len(full) < SPA_MAX_CHARS and len(raw) > SPA_MIN_HTML and "<script" in html.lower():
        warnings.append(
            "casi no hay texto en el HTML: la pagina la arma JS en el cliente. "
            "Para leerla, `ldt browser check <url>` y despues `ldt browser snapshot`"
        )

    stats = {
        "source": label,
        "mode": mode,
        "extractor": how,
        "html_bytes": len(raw),
        "md_chars": len(md),
        "full_chars": len(full),
        "html_tokens": tokens(len(html)),
        "md_tokens": tokens(len(md)),
        "full_tokens": tokens(len(full)),
        "saved_pct": round(100 * (1 - len(md) / max(len(html), 1))),
        "warnings": warnings,
    }
    line = (
        f"md: {_kb(len(raw))} de HTML -> {_kb(len(md.encode()))} de Markdown "
        f"(~{_n(stats['html_tokens'])} -> ~{_n(stats['md_tokens'])} tokens, -{stats['saved_pct']}%) [{mode}]"
    )
    if mode == "main" and len(full) > len(md) * 1.5:
        line += f"  (la pagina completa son ~{_n(stats['full_tokens'])} tokens: --full)"
    _emit(a, md, stats, line)


def _emit(a, md: str, stats: dict, line: str) -> None:
    warnings = stats["warnings"]

    if a.output:
        out_path = Path(a.output)
        if not out_path.is_absolute():
            out_path = Path(a.cwd) / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
        stats["output"] = str(out_path)
        text = "\n".join([line, f"-> {out_path}", *(f"aviso: {w}" for w in warnings)])
        core.out(stats, a.json, text)
        return

    if a.json:
        core.out({**stats, "markdown": md}, True)
        return
    # El Markdown va limpio a stdout (se puede redirigir); el resumen y los avisos a stderr.
    sys.stdout.write(md)
    print(line, file=sys.stderr)
    for w in warnings:
        print(f"aviso: {w}", file=sys.stderr)
    if len(md) > STDOUT_SOFT_LIMIT:
        print(f"aviso: {_n(len(md))} caracteres; para leerlo por partes, -o <archivo.md>", file=sys.stderr)


def register(sub):
    p = sub.add_parser(
        "md",
        help="HTML (archivo, URL o stdin) a Markdown, para leer contenido gastando menos tokens",
        description=(
            "Convierte HTML a Markdown. Por defecto se queda con el contenido principal "
            "(el <main> de la pagina, sin navegacion ni footer); --full convierte la pagina entera. Sirve para LEER contenido; "
            "no para depurar una UI ni para escribir selectores: ahi hace falta el HTML."
        ),
    )
    p.add_argument("source", help="archivo .html, URL (o /ruta del server local) o - para stdin")
    p.add_argument("-o", "--output", help="escribir el Markdown a un archivo y mostrar solo el resumen")
    p.add_argument("--full", action="store_true", help="la pagina entera, no solo el contenido principal")
    p.add_argument("--no-links", action="store_true", help="dejar solo el texto de los links (ahorra en paginas con muchos)")
    p.add_argument("--images", action="store_true", help="conservar las imagenes (por defecto se tiran)")
    p.add_argument("--base-url", help="URL base para resolver links relativos de un archivo o stdin")
    p.add_argument("--timeout", type=float, default=30, help="segundos para bajar una URL (default 30)")
    p.set_defaults(func=cmd_md)
