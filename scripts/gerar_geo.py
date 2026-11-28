"""
Baixa (uma vez só) as malhas do IBGE e a tabela de códigos TSE -> IBGE.

O TSE usa um código de município próprio (Brasília = 97012) e o IBGE usa
outro (Brasília = 5300108). O mapa é do IBGE, os votos são do TSE, então
precisamos da tabela de conversão.

Gera:
    data/geo/estados.json            contorno dos 27 estados (propriedade codarea = código IBGE da UF)
    data/geo/municipios/<UF>.json    municípios de cada estado (codarea = código IBGE do município)
    data/geo/tse_ibge.json           {"97012": "5300108", ...}
    data/geo/municipios.json         [["Brasília", "DF", "97012", "5300108"], ...]  (busca por cidade)

Uso:
    python scripts/gerar_geo.py
    python scripts/gerar_geo.py --qualidade intermediaria   # contornos mais detalhados (arquivos maiores)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.request
from pathlib import Path

UF_IBGE = {
    "RO": 11, "AC": 12, "AM": 13, "RR": 14, "PA": 15, "AP": 16, "TO": 17,
    "MA": 21, "PI": 22, "CE": 23, "RN": 24, "PB": 25, "PE": 26, "AL": 27, "SE": 28, "BA": 29,
    "MG": 31, "ES": 32, "RJ": 33, "SP": 35, "PR": 41, "SC": 42, "RS": 43,
    "MS": 50, "MT": 51, "GO": 52, "DF": 53,
}
MALHA = "https://servicodados.ibge.gov.br/api/v3/malhas/{caminho}?formato=application/vnd.geo%2Bjson&qualidade={q}&intrarregiao={intra}"
TSE_IBGE_CSV = "https://raw.githubusercontent.com/betafcc/Municipios-Brasileiros-TSE/master/municipios_brasileiros_tse.csv"
UA = {"User-Agent": "Mozilla/5.0 (trabalho academico - mapa eleitoral)"}


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
        return r.read()


def arredondar(geo: dict, casas: int = 4) -> dict:
    """Corta casas decimais das coordenadas: ~11 m de precisão e arquivo bem menor."""
    def rec(c):
        # algumas coordenadas vêm como número inteiro (ex.: -48), não só float
        return round(c, casas) if isinstance(c, (int, float)) else [rec(x) for x in c]
    for f in geo["features"]:
        f["geometry"]["coordinates"] = rec(f["geometry"]["coordinates"])
    return geo


def salvar(obj, caminho: Path):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")
    print(f"  {caminho}  ({caminho.stat().st_size / 1024:.0f} KB)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", type=Path, default=Path("data/geo"))
    ap.add_argument("--qualidade", default="minima", choices=["minima", "intermediaria", "maxima"])
    ap.add_argument("--so-indice", action="store_true", help="não baixa as malhas, só a tabela/índice de municípios")
    args = ap.parse_args()
    if not args.so_indice:
        malhas(args)
    indice(args)


def malhas(args):
    print("Estados...")
    br = json.loads(get(MALHA.format(caminho="paises/BR", q=args.qualidade, intra="UF")))
    ibge_uf = {str(v): k for k, v in UF_IBGE.items()}
    for f in br["features"]:
        f["properties"]["uf"] = ibge_uf.get(f["properties"]["codarea"])
    salvar(arredondar(br), args.saida / "estados.json")

    print("Municípios por estado...")
    for uf, cod in UF_IBGE.items():
        geo = json.loads(get(MALHA.format(caminho=f"estados/{cod}", q=args.qualidade, intra="municipio")))
        salvar(arredondar(geo), args.saida / "municipios" / f"{uf}.json")



def indice(args):
    print("Tabela TSE -> IBGE e índice de municípios (para a busca por cidade)...")
    linhas = [r for r in csv.DictReader(io.StringIO(get(TSE_IBGE_CSV).decode("utf-8")))
              if r.get("codigo_tse") and r.get("codigo_ibge")]
    mapa = {str(int(r["codigo_tse"])): r["codigo_ibge"] for r in linhas}
    salvar(mapa, args.saida / "tse_ibge.json")
    # [nome, UF, código TSE, código IBGE]
    lista = sorted(([r.get("nome_municipio") or r.get("nome"), r.get("uf"), str(int(r["codigo_tse"])),
                     r["codigo_ibge"]] for r in linhas), key=lambda x: (x[0] or "", x[1] or ""))
    salvar(lista, args.saida / "municipios.json")


if __name__ == "__main__":
    main()
