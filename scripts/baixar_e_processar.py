"""
Baixa os Boletins de Urna do TSE estado por estado e já agrega cada um.

Fluxo para cada arquivo:  baixa o .zip -> confere o SHA-512 -> agrega por
município -> salva data/<ano>/<turno>t/<UF>.json -> APAGA o .zip.
Assim o disco nunca guarda mais que um zip por vez (o maior, SP, tem ~1 GB).

A lista de arquivos vem da API do portal de dados abertos (CKAN), então
não é preciso copiar link por link do site.

Exemplos:
    python scripts/baixar_e_processar.py                       # 2026, todos os estados, todos os turnos publicados
    python scripts/baixar_e_processar.py --ufs DF,GO,AC        # só alguns estados (bom para testar)
    python scripts/baixar_e_processar.py --turnos 2            # só o 2º turno
    python scripts/baixar_e_processar.py --ano 2022            # outra eleição (mesmo formato de dataset)
    python scripts/baixar_e_processar.py --listar              # só mostra o que existe, sem baixar
    python scripts/baixar_e_processar.py --manter-zips         # guarda os zips em ./zips

Depois rode:  python scripts/gerar_resumo.py --ano 2026
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from processar import CARGOS_PADRAO, processar_zip, salvar  # noqa: E402

API = "https://dadosabertos.tse.jus.br/api/3/action/package_show?id={pacote}"
PADRAO_ARQ = re.compile(r"bweb_(\d)t_([A-Z]{2})_\d+\.zip$")
UA = {"User-Agent": "Mozilla/5.0 (trabalho academico - mapa eleitoral)"}


def listar_recursos(ano: int, pacote: str | None = None):
    pacote = pacote or f"resultados-{ano}-boletim-de-urna"
    req = urllib.request.Request(API.format(pacote=pacote), headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        dados = json.load(r)
    itens = []
    for res in dados["result"]["resources"]:
        url = res.get("url", "")
        m = PADRAO_ARQ.search(url)
        if m:  # ignora os .sha512 e qualquer outro anexo
            itens.append({"turno": int(m.group(1)), "uf": m.group(2), "url": url, "nome": res.get("name", "")})
    return sorted(itens, key=lambda x: (x["turno"], x["uf"]))


def baixar(url: str, destino: Path, tentativas: int = 4) -> Path:
    for t in range(1, tentativas + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r, open(destino, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                feito, ultimo = 0, 0.0
                while bloco := r.read(1 << 20):
                    f.write(bloco)
                    feito += len(bloco)
                    if time.time() - ultimo > 2:
                        pct = f"{100 * feito / total:5.1f}%" if total else ""
                        print(f"\r  baixando {feito / 1e6:8.1f} MB {pct}", end="", file=sys.stderr)
                        ultimo = time.time()
            print(file=sys.stderr)
            return destino
        except Exception as e:  # rede instável: tenta de novo com espera crescente
            print(f"\n  falhou ({e}); tentativa {t}/{tentativas}", file=sys.stderr)
            time.sleep(5 * t)
    raise SystemExit(f"Não consegui baixar {url}")


def conferir_sha512(zip_path: Path, url: str) -> None:
    try:
        req = urllib.request.Request(url + ".sha512", headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r:
            esperado = r.read().decode().split()[0].strip().lower()
    except Exception:
        print("  (sem arquivo .sha512 — pulando conferência)", file=sys.stderr)
        return
    h = hashlib.sha512()
    with open(zip_path, "rb") as f:
        while bloco := f.read(1 << 20):
            h.update(bloco)
    if h.hexdigest() != esperado:
        raise SystemExit(f"SHA-512 não confere para {zip_path.name} — baixe de novo")
    print("  SHA-512 ok", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ano", type=int, default=2026)
    ap.add_argument("--pacote", help="id do dataset no portal, se fugir do padrão resultados-<ano>-boletim-de-urna")
    ap.add_argument("--ufs", help="lista separada por vírgula, ex.: DF,GO,ZZ (ZZ = exterior)")
    ap.add_argument("--turnos", help="ex.: 1 ou 1,2")
    ap.add_argument("--cargos", default=",".join(CARGOS_PADRAO))
    ap.add_argument("--saida", type=Path, default=Path("data"))
    ap.add_argument("--manter-zips", action="store_true")
    ap.add_argument("--refazer", action="store_true", help="reprocessa mesmo se o JSON já existir")
    ap.add_argument("--listar", action="store_true")
    args = ap.parse_args()

    itens = listar_recursos(args.ano, args.pacote)
    if args.ufs:
        alvo = {u.strip().upper() for u in args.ufs.split(",")}
        itens = [i for i in itens if i["uf"] in alvo]
    if args.turnos:
        alvo_t = {int(t) for t in args.turnos.split(",")}
        itens = [i for i in itens if i["turno"] in alvo_t]

    print(f"{len(itens)} arquivo(s) encontrados para {args.ano}", file=sys.stderr)
    if args.listar:
        for i in itens:
            print(f"{i['turno']}º turno  {i['uf']}  {i['url']}")
        return

    pasta_zips = Path("zips") if args.manter_zips else Path(tempfile.mkdtemp(prefix="bweb_"))
    pasta_zips.mkdir(exist_ok=True)
    for n, i in enumerate(itens, 1):
        json_destino = args.saida / str(args.ano) / f"{i['turno']}t" / f"{i['uf']}.json"
        if json_destino.exists() and not args.refazer:
            print(f"[{n}/{len(itens)}] {i['uf']} {i['turno']}º turno já processado — pulando", file=sys.stderr)
            continue
        print(f"[{n}/{len(itens)}] {i['uf']} {i['turno']}º turno", file=sys.stderr)
        zip_path = pasta_zips / i["url"].rsplit("/", 1)[-1]
        if not zip_path.exists():
            baixar(i["url"], zip_path)
            conferir_sha512(zip_path, i["url"])
        dados = processar_zip(zip_path, args.cargos.split(","))
        print(f"  -> {salvar(dados, args.saida)}", file=sys.stderr)
        if not args.manter_zips:
            zip_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
