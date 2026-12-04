"""Índice local de componentes e datasheets, em ~/.pcbsim/componentes/.

    indice.sqlite                               componentes, datasheets e texto das páginas
    datasheets/<fabricante>/<MPN>-<sha8>.pdf    os PDFs (cópia para uso próprio: fora do git)

Cresce com o uso: só entram as peças dos projetos que se importam ou abrem, com o que
o esquemático diz delas (campos Datasheet, MPN, Manufacturer, LCSC e Description), e
as datasheets que se pedem (`pcbsim componentes --descarregar` ou a ferramenta MCP
`ler_datasheet`). O texto de cada página fica num índice de pesquisa (SQLite FTS5, ou
LIKE se o SQLite não o tiver) para a IA encontrar e ler os valores quando escreve a
ficha de uma peça. A simulação nunca lê este índice.

Nada vem de APIs comerciais: os termos do Octopart/Nexar e da Mouser proíbem guardar
os dados. `PCBSIM_CASA` muda o ~/.pcbsim, como no espaço de trabalho.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import logging
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import __version__
from .biblioteca import valor_si
from .netlist import Component, Netlist

LIMITE_PDF = 50 * 1024 * 1024  # bytes
TEMPO_LIMITE_S = 60
MAX_PAGINAS = 20  # por leitura (ler_datasheet)
MAX_PAGINAS_TEXTO = 1000  # páginas de um PDF que entram no índice (um manual de 1500 páginas demorava minutos)
MAX_CARACTERES = 120_000  # por leitura
AGENTE = f"Mozilla/5.0 (compatible; pcbsim/{__version__})"

# Nomes dos campos do KiCad, sem acentos, espaços nem pontuação (ex.: "Manufacturer Part Number").
_MPN = {"mpn", "manufacturerpartnumber", "manufacturerpart", "manufacturerpn", "mfrpn", "mfrpartnumber", "mfrpart",
        "mfgpn", "mfgpartnumber", "manfpartnumber", "partnumber", "pn"}
_FABRICANTE = {"manufacturer", "manufacturername", "mfr", "mfg", "manf", "fabricante"}
_LCSC = {"lcsc", "lcscpart", "lcscpartnumber", "lcscpn", "jlcpcbpart", "jlcpcbpartnumber", "jlcpart"}
_DESCRICAO = {"description", "descricao", "kidescription"}
# Sufixos de embalagem que não mudam a peça (bobina, sem chumbo).
_SUFIXO = re.compile(r"(#TRPBF|#PBF|[-/]T/?R|[-/]REEL|/R7)$")

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS componente (
    mpn_norm TEXT PRIMARY KEY,
    mpn TEXT NOT NULL,
    fabricante TEXT NOT NULL DEFAULT '',
    descricao TEXT NOT NULL DEFAULT '',
    lcsc TEXT NOT NULL DEFAULT '',
    footprint TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    ficha TEXT NOT NULL DEFAULT '',
    atualizado TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS datasheet (
    mpn_norm TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    ficheiro TEXT NOT NULL,
    paginas INTEGER NOT NULL DEFAULT 0,
    obtido_em TEXT NOT NULL,
    erro TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pagina (
    mpn_norm TEXT NOT NULL,
    n INTEGER NOT NULL,
    texto TEXT NOT NULL,
    PRIMARY KEY (mpn_norm, n)
);
CREATE TABLE IF NOT EXISTS falha (
    mpn_norm TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    erro TEXT NOT NULL,
    quando TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS uso (
    mpn_norm TEXT NOT NULL,
    projeto TEXT NOT NULL,
    referencia TEXT NOT NULL,
    PRIMARY KEY (mpn_norm, projeto, referencia)
);
"""


class ErroComponentes(Exception):
    pass


def raiz() -> Path:
    """~/.pcbsim/componentes (PCBSIM_CASA muda o ~/.pcbsim)."""
    casa = Path(os.environ.get("PCBSIM_CASA") or Path.home() / ".pcbsim").expanduser()
    return casa / "componentes"


def mpn_norm(texto: str) -> str:
    """Chave de um MPN: maiúsculas, sem espaços e sem sufixos de embalagem (#PBF, -TR...)."""
    return _SUFIXO.sub("", re.sub(r"\s+", "", (texto or "").upper()))


def _chave_campo(nome: str) -> str:
    nome = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", nome.lower())


@dataclass
class Dados:
    """O que o esquemático diz de uma peça."""

    mpn: str
    fabricante: str = ""
    descricao: str = ""
    lcsc: str = ""
    url: str = ""
    footprint: str = ""


def dados_de(comp: Component, pasta_kicad: Path | None = None) -> Dados | None:
    """Dados de uma peça do esquemático, ou None se não há nada que valha guardar
    (ex.: uma resistência de 10k sem MPN nem datasheet)."""
    campos: dict[str, str] = {}
    for k, v in comp.fields.items():
        if isinstance(v, str) and v.strip() and v.strip() != "~":
            campos.setdefault(_chave_campo(k), v.strip())

    def um(nomes: set[str]) -> str:
        return next((v for k, v in campos.items() if k in nomes), "")

    mpn, fab, lcsc, desc = um(_MPN), um(_FABRICANTE), um(_LCSC), um(_DESCRICAO)
    url = _url(campos.get("datasheet", ""), pasta_kicad)
    if not (mpn or url or fab or lcsc):
        return None
    if not mpn:
        valor = (comp.value or "").strip()
        if not valor or valor == "~" or valor_si(valor) is not None:
            return None  # valor genérico (10k, 100nF): sem MPN não é uma peça concreta
        mpn = valor
    return Dados(mpn, fab, desc, lcsc, url, comp.footprint or "")


def _url(texto: str, pasta: Path | None) -> str:
    """O campo Datasheet: um endereço http(s) ou o caminho absoluto de um PDF que existe."""
    t = (texto or "").strip()
    if not t or t == "~":
        return ""
    if re.match(r"^https?://", t, re.I):
        return t
    if t.lower().startswith("www."):
        return "https://" + t
    if t.lower().startswith("file://"):
        t = urllib.parse.unquote(t[7:])
    if pasta is not None:
        t = t.replace("${KIPRJMOD}", str(pasta)).replace("$(KIPRJMOD)", str(pasta))
    p = Path(t).expanduser()
    if not p.is_absolute() and pasta is not None:
        p = pasta / p
    if p.suffix.lower() == ".pdf" and p.is_file():
        return str(p.resolve())
    return t


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _seguro(nome: str) -> str:
    s = re.sub(r"[^A-Za-z0-9.+-]+", "_", nome.strip()).strip("._")
    return s[:80] or "sem-nome"


def _fts5_disponivel() -> bool:
    try:
        sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        return True
    except sqlite3.OperationalError:
        return False


class Indice:
    """O índice em `pasta` (por omissão ~/.pcbsim/componentes). Usar com `with`."""

    def __init__(self, pasta: str | Path | None = None):
        self.pasta = Path(pasta) if pasta is not None else raiz()
        self.pasta.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.pasta / "indice.sqlite")
        self.con.row_factory = sqlite3.Row
        self.con.executescript(_ESQUEMA)
        self.fts = _fts5_disponivel()
        if self.fts:
            self.con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS busca USING fts5(mpn_norm UNINDEXED, n UNINDEXED, texto, "
                             "tokenize = 'unicode61 remove_diacritics 2')")
            self._acertar_busca()

    def __enter__(self) -> "Indice":
        return self

    def __exit__(self, *_) -> None:
        self.fechar()

    def fechar(self) -> None:
        self.con.close()

    # --- escrever ---------------------------------------------------------------------

    def registar(self, nl: Netlist, projeto: str | Path, pecas: dict[str, str] | None = None,
                 pasta_kicad: Path | None = None) -> list[str]:
        """Guarda as peças de um projeto (e onde se usam). Devolve os MPN guardados.

        `projeto` identifica a placa (o caminho do esquemático); `pecas` é ref -> id da
        ficha do pcbsim que a reconhece (`Ambiente.pecas`)."""
        projeto = str(projeto)
        juntas: dict[str, dict] = {}
        for comp in nl.components.values():
            d = dados_de(comp, pasta_kicad)
            if d is None:
                continue
            chave = mpn_norm(d.mpn)
            if not chave:
                continue
            j = juntas.setdefault(chave, {"dados": d, "refs": [], "ficha": ""})
            j["refs"].append(comp.ref)
            for campo in ("fabricante", "descricao", "lcsc", "url", "footprint"):
                if not getattr(j["dados"], campo) and getattr(d, campo):
                    setattr(j["dados"], campo, getattr(d, campo))
            if pecas and not j["ficha"]:
                j["ficha"] = pecas.get(comp.ref, "")
        agora = _agora()
        with self.con:
            self.con.execute("DELETE FROM uso WHERE projeto = ?", (projeto,))
            for chave, j in juntas.items():
                d = j["dados"]
                self.con.execute(
                    """INSERT INTO componente (mpn_norm, mpn, fabricante, descricao, lcsc, footprint, url, ficha, atualizado)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (mpn_norm) DO UPDATE SET
                         mpn = excluded.mpn,
                         fabricante = CASE WHEN excluded.fabricante != '' THEN excluded.fabricante ELSE componente.fabricante END,
                         descricao = CASE WHEN excluded.descricao != '' THEN excluded.descricao ELSE componente.descricao END,
                         lcsc = CASE WHEN excluded.lcsc != '' THEN excluded.lcsc ELSE componente.lcsc END,
                         footprint = CASE WHEN excluded.footprint != '' THEN excluded.footprint ELSE componente.footprint END,
                         url = CASE WHEN excluded.url != '' THEN excluded.url ELSE componente.url END,
                         ficha = CASE WHEN excluded.ficha != '' THEN excluded.ficha ELSE componente.ficha END,
                         atualizado = excluded.atualizado""",
                    (chave, d.mpn, d.fabricante, d.descricao, d.lcsc, d.footprint, d.url, j["ficha"], agora),
                )
                self.con.executemany("INSERT OR IGNORE INTO uso VALUES (?, ?, ?)", [(chave, projeto, r) for r in j["refs"]])
                self._buscar_componente(chave)
        return [j["dados"].mpn for j in juntas.values()]

    def obter(self, mpn: str, url: str | None = None, ficheiro: str | Path | None = None, forcar: bool = False) -> dict:
        """A datasheet de um componente: descarrega-a (ou copia `ficheiro`) se ainda não
        está no índice, guarda o PDF e o texto das páginas. Devolve o componente."""
        chave = mpn_norm(mpn)
        if not chave:
            raise ErroComponentes("falta o MPN")
        comp = self.componente(chave)
        if comp is None and not (url or ficheiro):
            raise ErroComponentes(f"{mpn} não está no índice (ainda não apareceu em nenhum projeto aberto); "
                                  "dá o url da datasheet ou o ficheiro PDF")
        if comp is not None and comp["datasheet"] and not (ficheiro or forcar) and (not url or url == comp["datasheet"]["url"]):
            return comp
        if comp is None:
            with self.con:
                self.con.execute("INSERT INTO componente (mpn_norm, mpn, atualizado) VALUES (?, ?, ?)", (chave, mpn.strip(), _agora()))
                self._buscar_componente(chave)
            comp = self.componente(chave)
        origem = str(ficheiro) if ficheiro else (url or comp["url"])
        if not origem:
            raise ErroComponentes(f"{comp['mpn']}: o esquemático não tem o campo Datasheet; dá o url da datasheet ou o ficheiro PDF")
        try:
            dados = _ler_origem(origem)
            if b"%PDF-" not in dados[:1024]:
                raise ErroComponentes(f"{origem} não deu um PDF ({_que_e(dados)}); descarrega a datasheet no browser e dá o ficheiro")
        except ErroComponentes as e:
            with self.con:
                self.con.execute("INSERT OR REPLACE INTO falha VALUES (?, ?, ?, ?)", (chave, origem, str(e), _agora()))
            raise
        self._guardar_pdf(chave, comp, dados, "" if ficheiro else origem)
        if url and not comp["url"]:
            with self.con:
                self.con.execute("UPDATE componente SET url = ? WHERE mpn_norm = ?", (url, chave))
        return self.componente(chave)

    def _guardar_pdf(self, chave: str, comp: dict, dados: bytes, url: str) -> None:
        sha = hashlib.sha256(dados).hexdigest()
        rel = Path("datasheets") / _seguro(comp["fabricante"] or "sem-fabricante") / f"{_seguro(comp['mpn'])}-{sha[:8]}.pdf"
        destino = self.pasta / rel
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_name(destino.name + ".tmp")
        tmp.write_bytes(dados)
        os.replace(tmp, destino)
        paginas, erro = texto_pdf(dados)
        antigo = self.con.execute("SELECT ficheiro FROM datasheet WHERE mpn_norm = ?", (chave,)).fetchone()
        with self.con:
            self.con.execute("DELETE FROM pagina WHERE mpn_norm = ?", (chave,))
            if self.fts:
                self.con.execute("DELETE FROM busca WHERE mpn_norm = ? AND n > 0", (chave,))
            self.con.execute("INSERT OR REPLACE INTO datasheet VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (chave, sha, url, rel.as_posix(), len(paginas), _agora(), erro))
            for n, texto in enumerate(paginas, 1):
                self.con.execute("INSERT INTO pagina VALUES (?, ?, ?)", (chave, n, texto))
                if self.fts:
                    self.con.execute("INSERT INTO busca VALUES (?, ?, ?)", (chave, n, texto))
            self.con.execute("DELETE FROM falha WHERE mpn_norm = ?", (chave,))
        if antigo and antigo["ficheiro"] != rel.as_posix():
            (self.pasta / antigo["ficheiro"]).unlink(missing_ok=True)

    def _buscar_componente(self, chave: str) -> None:
        """A linha 0 da pesquisa: MPN, fabricante, descrição, LCSC e footprint."""
        if not self.fts:
            return
        r = self.con.execute("SELECT * FROM componente WHERE mpn_norm = ?", (chave,)).fetchone()
        self.con.execute("DELETE FROM busca WHERE mpn_norm = ? AND n = 0", (chave,))
        self.con.execute("INSERT INTO busca VALUES (?, 0, ?)", (chave, _texto_componente(r)))

    def _acertar_busca(self) -> None:
        """Refaz a pesquisa FTS5 se ficou diferente das tabelas (ex.: índice escrito por
        um Python sem FTS5)."""
        n_busca = self.con.execute("SELECT count(*) FROM busca").fetchone()[0]
        n_tabelas = self.con.execute("SELECT (SELECT count(*) FROM componente) + (SELECT count(*) FROM pagina)").fetchone()[0]
        if n_busca == n_tabelas:
            return
        with self.con:
            self.con.execute("DELETE FROM busca")
            for r in self.con.execute("SELECT * FROM componente").fetchall():
                self.con.execute("INSERT INTO busca VALUES (?, 0, ?)", (r["mpn_norm"], _texto_componente(r)))
            self.con.execute("INSERT INTO busca SELECT mpn_norm, n, texto FROM pagina")

    # --- ler --------------------------------------------------------------------------

    def componente(self, mpn: str) -> dict | None:
        r = self.con.execute("SELECT * FROM componente WHERE mpn_norm = ?", (mpn_norm(mpn),)).fetchone()
        return self._completo(r) if r else None

    def _completo(self, r: sqlite3.Row) -> dict:
        c = dict(r)
        ds = self.con.execute("SELECT * FROM datasheet WHERE mpn_norm = ?", (c["mpn_norm"],)).fetchone()
        c["datasheet"] = None
        if ds:
            c["datasheet"] = dict(ds)
            c["datasheet"]["ficheiro"] = str(self.pasta / ds["ficheiro"])
        f = self.con.execute("SELECT url, erro, quando FROM falha WHERE mpn_norm = ?", (c["mpn_norm"],)).fetchone()
        c["falha"] = dict(f) if f else None
        projetos: dict[str, list[str]] = {}
        for u in self.con.execute("SELECT projeto, referencia FROM uso WHERE mpn_norm = ? ORDER BY projeto", (c["mpn_norm"],)):
            projetos.setdefault(u["projeto"], []).append(u["referencia"])
        c["projetos"] = [{"projeto": p, "referencias": sorted(refs, key=_natural)} for p, refs in projetos.items()]
        return c

    def listar(self, projeto: str | Path | None = None) -> list[dict]:
        """Todos os componentes, ou só os de um projeto (por MPN)."""
        if projeto is None:
            rs = self.con.execute("SELECT * FROM componente ORDER BY mpn_norm").fetchall()
        else:
            rs = self.con.execute("SELECT * FROM componente WHERE mpn_norm IN (SELECT mpn_norm FROM uso WHERE projeto = ?) "
                                  "ORDER BY mpn_norm", (str(projeto),)).fetchall()
        return [self._completo(r) for r in rs]

    def procurar(self, texto: str, mpn: str = "", limite: int = 20) -> list[dict]:
        """Componentes cujo MPN, fabricante, descrição ou datasheet tem todas as palavras
        de `texto` (numa mesma página). Com `mpn`, procura só na datasheet desse."""
        termos = [t for t in re.findall(r"[^\s\"']+", texto or "") if re.search(r"\w", t)]
        if not termos:
            return [self.componente(mpn)] if mpn and self.componente(mpn) else []
        filtro = mpn_norm(mpn) if mpn else ""
        if self.fts:
            consulta = " ".join('"' + t.replace('"', '""') + '"*' for t in termos)
            sql = "SELECT mpn_norm, n, snippet(busca, 2, '[', ']', ' … ', 16) AS trecho FROM busca WHERE busca MATCH ?"
            args: list = [consulta]
            if filtro:
                sql += " AND mpn_norm = ?"
                args.append(filtro)
            try:
                linhas = self.con.execute(sql + " ORDER BY bm25(busca) LIMIT 300", args).fetchall()
            except sqlite3.OperationalError as e:
                raise ErroComponentes(f"pesquisa inválida ({e})") from None
            achados = [(r["mpn_norm"], r["n"], r["trecho"]) for r in linhas]
        else:
            achados = self._procurar_like(termos, filtro)
        por_comp: dict[str, list[dict]] = {}
        for chave, n, trecho in achados:
            pags = por_comp.setdefault(chave, [])
            if n > 0 and len(pags) < 8:
                pags.append({"n": n, "trecho": " ".join(trecho.split())})
        out = []
        for chave, pags in list(por_comp.items())[:limite]:
            r = self.con.execute("SELECT * FROM componente WHERE mpn_norm = ?", (chave,)).fetchone()
            if r is None:
                continue
            c = self._completo(r)
            c["paginas_encontradas"] = pags
            out.append(c)
        return out

    def _procurar_like(self, termos: list[str], filtro: str) -> list[tuple[str, int, str]]:
        """Pesquisa sem FTS5: LIKE em cada termo (mais lenta, chega para centenas de PDFs)."""
        like = [f"%{t}%" for t in termos]
        cond = " AND ".join(["texto LIKE ?"] * len(like))
        out: list[tuple[str, int, str]] = []
        sql_c = ("SELECT mpn_norm, (mpn || ' ' || fabricante || ' ' || descricao || ' ' || lcsc || ' ' || footprint) AS texto "
                 "FROM componente")
        sql_p = "SELECT mpn_norm, n, texto FROM pagina"
        args_f = [filtro] if filtro else []
        for r in self.con.execute(f"SELECT * FROM ({sql_c}) WHERE {cond}" + (" AND mpn_norm = ?" if filtro else ""), like + args_f):
            out.append((r["mpn_norm"], 0, r["texto"]))
        for r in self.con.execute(f"SELECT * FROM ({sql_p}) WHERE {cond}" + (" AND mpn_norm = ?" if filtro else "") +
                                  " ORDER BY mpn_norm, n", like + args_f):
            out.append((r["mpn_norm"], r["n"], _trecho(r["texto"], termos[0])))
        return out

    def ler(self, mpn: str, paginas: str = "") -> tuple[dict, list[tuple[int, str]]]:
        """O texto das `paginas` ("1-3,7") da datasheet de um componente já obtida."""
        c = self.componente(mpn)
        if c is None:
            raise ErroComponentes(f"{mpn} não está no índice")
        ds = c["datasheet"]
        if not ds:
            raise ErroComponentes(f"{c['mpn']}: a datasheet ainda não foi descarregada")
        if not ds["paginas"]:
            raise ErroComponentes(f"{c['mpn']}: não há texto no PDF ({ds['erro'] or 'pode ser só imagens'}); abre {ds['ficheiro']}")
        nums = intervalo(paginas or "1-3", ds["paginas"])
        marcas = ",".join("?" * len(nums))
        rs = self.con.execute(f"SELECT n, texto FROM pagina WHERE mpn_norm = ? AND n IN ({marcas}) ORDER BY n",
                              [c["mpn_norm"], *nums]).fetchall()
        return c, [(r["n"], r["texto"]) for r in rs]


def _texto_componente(r) -> str:
    return " ".join(x for x in (r["mpn"], r["fabricante"], r["descricao"], r["lcsc"], r["footprint"]) if x)


def _trecho(texto: str, termo: str, lado: int = 70) -> str:
    i = texto.lower().find(termo.lower())
    if i < 0:
        return texto[: 2 * lado]
    a, b = max(0, i - lado), min(len(texto), i + len(termo) + lado)
    return ("… " if a else "") + texto[a:i] + "[" + texto[i: i + len(termo)] + "]" + texto[i + len(termo): b] + (" …" if b < len(texto) else "")


def _natural(ref: str):
    m = re.match(r"([A-Za-z_#]*)(\d*)", ref)
    return (m.group(1), int(m.group(2) or 0), ref) if m else (ref, 0, ref)


def intervalo(texto: str, total: int) -> list[int]:
    """"1-3,7" -> [1, 2, 3, 7]; "5-" vai até ao fim. No máximo MAX_PAGINAS páginas."""
    nums: list[int] = []
    for parte in (texto or "").replace(" ", "").split(","):
        if not parte:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d*))?", parte)
        if not m:
            raise ErroComponentes(f"páginas {texto!r}: usa números e intervalos, ex.: \"1-3,7\"")
        a = int(m.group(1))
        b = a if m.group(2) is None else (int(m.group(2)) if m.group(2) else total)
        for n in range(max(a, 1), min(b, total) + 1):
            if n not in nums:
                nums.append(n)
    if not nums:
        raise ErroComponentes(f"páginas {texto!r}: a datasheet tem {total} página(s)")
    return nums[:MAX_PAGINAS]


def texto_pdf(dados: bytes) -> tuple[list[str], str]:
    """O texto de cada página de um PDF, e o erro se não deu para o ler."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return [], "falta o pypdf (pip install 'pypdf[crypto]')"
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        leitor = PdfReader(io.BytesIO(dados))
        if leitor.is_encrypted:
            leitor.decrypt("")
        paginas = []
        for i, p in enumerate(leitor.pages):
            if i >= MAX_PAGINAS_TEXTO:
                return paginas, f"só as primeiras {MAX_PAGINAS_TEXTO} páginas (de {len(leitor.pages)}) têm texto no índice"
            try:
                paginas.append(_limpo(p.extract_text() or ""))
            except Exception:  # noqa: BLE001 — uma página partida não estraga as outras
                paginas.append("")
        return paginas, ""
    except Exception as e:  # noqa: BLE001 — PDF partido, cifrado com palavra-passe...
        return [], f"não consegui ler o PDF ({type(e).__name__}: {e})"


def _limpo(texto: str) -> str:
    texto = texto.replace("\x00", "")
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


def _que_e(dados: bytes) -> str:
    inicio = dados[:512].lstrip().lower()
    if inicio.startswith((b"<!doctype html", b"<html")) or b"<html" in inicio:
        return "uma página HTML"
    return f"{len(dados)} bytes que não são um PDF" if dados else "uma resposta vazia"


def _ler_origem(origem: str) -> bytes:
    """Os bytes de um URL http(s) ou de um ficheiro local."""
    if re.match(r"^https?://", origem, re.I):
        return descarregar(origem)
    p = Path(origem).expanduser()
    if not p.is_file():
        raise ErroComponentes(f"{origem!r} não é um endereço http(s) nem um ficheiro que exista")
    if p.stat().st_size > LIMITE_PDF:
        raise ErroComponentes(f"{p.name} tem mais de {LIMITE_PDF // 2**20} MB")
    return p.read_bytes()


def descarregar(url: str) -> bytes:
    """Descarrega um URL (máx. LIMITE_PDF). Se o Python não tiver os certificados do
    sistema (acontece no macOS), tenta com o curl, que usa os do sistema."""
    pedido = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": "application/pdf,*/*;q=0.8"})
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_LIMITE_S) as r:
            if int(r.headers.get("Content-Length") or 0) > LIMITE_PDF:
                raise ErroComponentes(f"{url}: o ficheiro tem mais de {LIMITE_PDF // 2**20} MB")
            dados = r.read(LIMITE_PDF + 1)
    except urllib.error.HTTPError as e:
        raise ErroComponentes(f"{url}: o servidor respondeu {e.code} ({e.reason})") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLCertVerificationError) and shutil.which("curl"):
            return _curl(url)
        raise ErroComponentes(f"{url}: não consegui ligar ({e.reason})") from None
    except (TimeoutError, OSError, http.client.HTTPException) as e:
        raise ErroComponentes(f"{url}: a descarga falhou ({type(e).__name__}: {e})") from None
    if len(dados) > LIMITE_PDF:
        raise ErroComponentes(f"{url}: o ficheiro tem mais de {LIMITE_PDF // 2**20} MB")
    return dados


def _curl(url: str) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "datasheet.pdf"
        r = subprocess.run(["curl", "-fsSL", "--max-time", str(TEMPO_LIMITE_S), "--max-filesize", str(LIMITE_PDF),
                            "-A", AGENTE, "-o", str(f), url], capture_output=True, text=True)
        if r.returncode != 0 or not f.exists():
            raise ErroComponentes(f"{url}: a descarga falhou ({r.stderr.strip() or f'curl saiu com {r.returncode}'})")
        return f.read_bytes()


def registar_seguro(nl: Netlist, sch: Path, pecas: dict[str, str] | None = None) -> str:
    """Guarda as peças de um projeto no índice sem nunca falhar (o índice é um extra).
    Devolve o erro, se houve."""
    try:
        with Indice() as ind:
            ind.registar(nl, Path(sch).resolve(), pecas, Path(sch).resolve().parent)
        return ""
    except Exception as e:  # noqa: BLE001
        return f"não consegui atualizar o índice de componentes ({type(e).__name__}: {e})"


def descrever(c: dict, com_projetos: bool = True) -> str:
    """Uma linha (ou mais) de texto para a IA ou o terminal."""
    partes = [c["mpn"]]
    if c["fabricante"]:
        partes.append(c["fabricante"])
    if c["descricao"]:
        partes.append(c["descricao"])
    linhas = [" · ".join(partes)]
    if c["ficha"]:
        linhas.append(f"  ficha do pcbsim: {c['ficha']}")
    ds = c["datasheet"]
    if ds:
        estado = f"{ds['paginas']} página(s)" if ds["paginas"] else f"sem texto ({ds['erro'] or 'só imagens?'})"
        linhas.append(f"  datasheet: {ds['ficheiro']} ({estado})")
    elif c["url"]:
        linhas.append(f"  datasheet por descarregar: {c['url']}")
    else:
        linhas.append("  sem datasheet (o esquemático não tem o campo Datasheet)")
    if c.get("falha"):
        linhas.append(f"  última descarga falhou: {c['falha']['erro']}")
    if c["lcsc"]:
        linhas.append(f"  LCSC: {c['lcsc']}")
    if com_projetos:
        for p in c["projetos"]:
            linhas.append(f"  em {Path(p['projeto']).stem}: {', '.join(p['referencias'])}")
    for pg in c.get("paginas_encontradas", []):
        linhas.append(f"  p. {pg['n']}: {pg['trecho']}")
    return "\n".join(linhas)
