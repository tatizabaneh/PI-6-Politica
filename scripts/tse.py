"""
Funções comuns: endereços dos arquivos do TSE, download com tentativas,
conferência de SHA-512 e leitura de zip REMOTO por partes (HTTP Range).

O zip remoto serve para as fotos: o arquivo de fotos de SP tem centenas de MB,
mas só precisamos de algumas dezenas de fotos. Com Range lemos apenas o índice
do zip e as fotos que interessam, sem baixar o resto.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (trabalho academico - mapa eleitoral)"}
CDN = "https://cdn.tse.jus.br/estatistica/sead"
CKAN = "https://dadosabertos.tse.jus.br/api/3/action/package_show?id={pacote}"

UFS = ["AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB",
       "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO"]


def url_perfil_secao(ano: int, uf: str) -> str:
    return f"{CDN}/odsele/perfil_eleitor_secao/perfil_eleitor_secao_{ano}_{uf}.zip"


def url_votacao_secao(ano: int, uf: str) -> str:
    return f"{CDN}/odsele/votacao_secao/votacao_secao_{ano}_{uf}.zip"


def url_detalhe_secao(ano: int, uf: str) -> str:
    return f"{CDN}/odsele/detalhe_votacao_secao/detalhe_votacao_secao_{ano}_{uf}.zip"


def url_consulta_cand(ano: int) -> str:
    return f"{CDN}/odsele/consulta_cand/consulta_cand_{ano}.zip"


def url_fotos(ano: int, uf: str) -> str:
    return f"{CDN}/eleicoes/eleicoes{ano}/fotos/foto_cand{ano}_{uf}_div.zip"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get_bytes(url: str, timeout=120, tentativas=4) -> bytes:
    for t in range(1, tentativas + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:
            if tentativas == 1:
                raise
            log(f"  falhou ({e}); tentativa {t}/{tentativas}")
            time.sleep(5 * t)
    raise RuntimeError(f"Não consegui baixar {url}")


def get_json(url: str):
    return json.loads(get_bytes(url))


def baixar(url: str, destino: Path, tentativas: int = 4) -> Path:
    for t in range(1, tentativas + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r, \
                    open(destino, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                feito, ultimo = 0, 0.0
                while bloco := r.read(1 << 20):
                    f.write(bloco)
                    feito += len(bloco)
                    if time.time() - ultimo > 5:
                        pct = f"{100 * feito / total:5.1f}%" if total else ""
                        log(f"  baixando {destino.name}: {feito / 1e6:8.1f} MB {pct}")
                        ultimo = time.time()
            return destino
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FileNotFoundError(url) from e
            log(f"  falhou ({e}); tentativa {t}/{tentativas}")
        except Exception as e:  # rede instável: tenta de novo com espera crescente
            log(f"  falhou ({e}); tentativa {t}/{tentativas}")
        time.sleep(5 * t)
    raise RuntimeError(f"Não consegui baixar {url}")


def conferir_sha512(zip_path: Path, url: str) -> None:
    try:
        esperado = get_bytes(url + ".sha512", tentativas=1).decode().split()[0].strip().lower()
    except Exception:
        log("  (sem arquivo .sha512 — pulando conferência)")
        return
    h = hashlib.sha512()
    with open(zip_path, "rb") as f:
        while bloco := f.read(1 << 20):
            h.update(bloco)
    if h.hexdigest() != esperado:
        raise RuntimeError(f"SHA-512 não confere para {zip_path.name} — baixe de novo")
    log("  SHA-512 ok")


def listar_boletins(ano: int, pacote: str | None = None):
    """Lista os bweb_<turno>t_<UF>_*.zip publicados (pela API do portal)."""
    pacote = pacote or f"resultados-{ano}-boletim-de-urna"
    dados = get_json(CKAN.format(pacote=pacote))
    itens = []
    for res in dados["result"]["resources"]:
        url = res.get("url", "")
        # 2018 usa "BWEB_..." (maiúsculas); 2022+ usa "bweb_..."
        # data de geração com 12 dígitos (ddmmaaaahhmm) ou 14 em 2014 (ddmmaaaahhmmss)
        m = re.search(r"bweb_(\d)t_([A-Z]{2})_(\d{12,14})\.zip$", url, re.I)
        if not m:
            continue
        # o nome traz a data de geração (ddmmaaaahhmm). Um boletim de 2026 não pode ter sido
        # gerado antes de 2026: se isso aparece, o portal listou o arquivo de outra eleição.
        ano_geracao = int(m.group(3)[4:8])
        outra_pasta = re.search(r"eleicoes(\d{4})", url)
        if ano_geracao < ano or (outra_pasta and int(outra_pasta.group(1)) != ano):
            log(f"AVISO: ignorando {url.rsplit('/', 1)[-1]} — é de outra eleição (listado por engano no portal)")
            continue
        itens.append({"turno": int(m.group(1)), "uf": m.group(2).upper(), "url": url})
    return sorted(itens, key=lambda x: (x["turno"], x["uf"]))


def abrir_csv_do_zip(z: zipfile.ZipFile, padrao: str = r"\.(csv|txt)$"):
    """Abre (em streaming) o CSV dentro do zip cujo nome casa com `padrao`."""
    nomes = [n for n in z.namelist() if re.search(padrao, n, re.I)]
    if not nomes:
        raise FileNotFoundError(f"nenhum arquivo casando {padrao} no zip")
    return io.TextIOWrapper(z.open(nomes[0]), encoding="latin1", newline="")


# Variações de nome de coluna entre anos (ex.: 2018 tem "SG_ UF" com espaço e "DS_AGREGADAS")
APELIDOS_COLUNAS = {"DS_AGREGADAS": "DS_SECOES_AGREGADAS"}


def colunas_normalizadas(z: zipfile.ZipFile, padrao: str = r"\.(csv|txt)$") -> list[str]:
    """Cabeçalho do CSV com os nomes já corrigidos (sem espaços, apelidos trocados)."""
    cab = abrir_csv_do_zip(z, padrao).readline().replace('"', "").strip().split(";")
    cab = [c.replace(" ", "").strip().upper() for c in cab]
    return [APELIDOS_COLUNAS.get(c, c) for c in cab]


def ler_csv_zip(z: zipfile.ZipFile, desejadas: list[str], padrao: str = r"\.(csv|txt)$", chunksize=None):
    """Lê o CSV do zip só com as colunas desejadas que existirem, usando os nomes normalizados."""
    import pandas as pd
    nomes = colunas_normalizadas(z, padrao)
    usar = [c for c in desejadas if c in nomes]
    return pd.read_csv(abrir_csv_do_zip(z, padrao), sep=";", header=0, names=nomes, usecols=usar,
                       dtype=str, chunksize=chunksize), nomes


# ---------------------------------------------------------------- zip remoto
class _HttpRange(io.RawIOBase):
    """Arquivo somente-leitura que busca os bytes por HTTP Range sob demanda."""

    def __init__(self, url: str):
        self.url, self.pos = url, 0
        req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            if r.status != 206:
                raise OSError("servidor não aceita Range")
            self.size = int(r.headers["Content-Range"].split("/")[-1])

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.size + off}[whence]
        return self.pos

    def readinto(self, b):
        if self.pos >= self.size:
            return 0
        fim = min(self.pos + len(b), self.size) - 1
        for t in range(4):
            try:
                req = urllib.request.Request(self.url, headers={**UA, "Range": f"bytes={self.pos}-{fim}"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    dados = r.read()
                break
            except Exception:
                time.sleep(3 * (t + 1))
        else:
            raise OSError(f"falha lendo {self.url}")
        b[:len(dados)] = dados
        self.pos += len(dados)
        return len(dados)


def zip_remoto(url: str) -> zipfile.ZipFile:
    """ZipFile lido por Range. Lança OSError se o servidor não suportar Range."""
    return zipfile.ZipFile(io.BufferedReader(_HttpRange(url), buffer_size=256 * 1024))
