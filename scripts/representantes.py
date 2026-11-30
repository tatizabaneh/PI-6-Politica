"""
Parlamentares EM EXERCÍCIO hoje, direto das APIs oficiais:

  Câmara dos Deputados  https://dadosabertos.camara.leg.br/api/v2/deputados
  Senado Federal        https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json

Gera data/representantes/camara.json e data/representantes/senado.json:
    {"atualizado": "2026-11-28", "membros": [{"n","p","uf","f","id"}, ...]}

Rode sempre que quiser atualizar (o workflow roda a cada execução; é rápido).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tse import get_json, log  # noqa: E402

CAMARA = "https://dadosabertos.camara.leg.br/api/v2/deputados?itens=100&ordem=ASC&ordenarPor=nome"
SENADO = "https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json"


def https(url):
    """fotos com http:// são bloqueadas em sites https (GitHub Pages)"""
    return url.replace("http://", "https://", 1) if isinstance(url, str) else url


def camara():
    membros, url = [], CAMARA
    while url:
        pag = get_json(url)
        for d in pag["dados"]:
            membros.append({"n": d["nome"], "p": d["siglaPartido"], "uf": d["siglaUf"],
                            "f": https(d.get("urlFoto")), "id": d["id"]})
        url = next((l["href"] for l in pag.get("links", []) if l.get("rel") == "next"), None)
    return membros


def senado():
    raiz = get_json(SENADO)["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"]
    if isinstance(raiz, dict):
        raiz = [raiz]
    membros = []
    for p in raiz:
        i = p["IdentificacaoParlamentar"]
        membros.append({"n": i.get("NomeParlamentar"), "p": i.get("SiglaPartidoParlamentar"),
                        "uf": i.get("UfParlamentar"), "f": https(i.get("UrlFotoParlamentar")),
                        "id": i.get("CodigoParlamentar")})
    return membros


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", type=Path, default=Path("data/representantes"))
    args = ap.parse_args()
    args.saida.mkdir(parents=True, exist_ok=True)
    hoje = dt.date.today().isoformat()
    for nome, fn in (("camara", camara), ("senado", senado)):
        try:
            membros = fn()
        except Exception as e:  # API fora do ar: mantém o arquivo anterior
            log(f"AVISO: {nome} indisponível ({e}); mantendo dados anteriores")
            continue
        arq = args.saida / f"{nome}.json"
        arq.write_text(json.dumps({"atualizado": hoje, "membros": membros}, ensure_ascii=False,
                                  separators=(",", ":")), encoding="utf-8")
        log(f"{arq}: {len(membros)} membros")


if __name__ == "__main__":
    main()
