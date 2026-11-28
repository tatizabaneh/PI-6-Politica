"""
Agrega um arquivo de Boletim de Urna (bweb_*.zip do TSE) por MUNICÍPIO.

O CSV de um estado pode ter vários GB (SP passa de 5 GB descompactado),
então ele é lido direto de dentro do .zip, em pedaços (chunks), sem
descompactar no disco. A saída é um JSON pequeno (dezenas/centenas de KB).

Uso isolado (arquivo que você já baixou):
    python scripts/processar.py caminho/bweb_1t_DF_051020261403.zip
    python scripts/processar.py arquivo.zip --cargos 1,3,5,6 --saida data

Saída: data/<ANO>/<turno>t/<UF>.json
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd

# 1 Presidente, 3 Governador, 5 Senador, 6 Dep. Federal, 7 Dep. Estadual, 8 Dep. Distrital
CARGOS_PADRAO = ["1", "3", "5"]

COLUNAS = [
    "ANO_ELEICAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NM_MUNICIPIO",
    "NR_ZONA", "NR_SECAO", "CD_CARGO_PERGUNTA", "DS_CARGO_PERGUNTA",
    "DS_TIPO_VOTAVEL", "NR_VOTAVEL", "NM_VOTAVEL", "SG_PARTIDO",
    "QT_VOTOS", "QT_APTOS", "QT_COMPARECIMENTO",
]

# Códigos que o TSE usa no NR_VOTAVEL para branco e nulo
CHAVE_TIPO = {"Branco": "B", "Nulo": "N"}


def _abrir_csv(caminho_zip: Path):
    z = zipfile.ZipFile(caminho_zip)
    nomes = [n for n in z.namelist() if n.lower().endswith(".csv")]
    if not nomes:
        raise SystemExit(f"Nenhum CSV dentro de {caminho_zip}")
    return io.TextIOWrapper(z.open(nomes[0]), encoding="latin1", newline="")


def processar_zip(caminho_zip: Path, cargos=CARGOS_PADRAO, chunksize=1_000_000) -> dict:
    cargos = [str(c) for c in cargos]
    votos_partes, secoes_partes, cand_partes, mun_partes = [], [], [], []
    meta = {}

    leitor = pd.read_csv(
        _abrir_csv(caminho_zip), sep=";", usecols=COLUNAS, dtype=str,
        chunksize=chunksize, quotechar='"',
    )
    for i, df in enumerate(leitor):
        df = df[df["CD_CARGO_PERGUNTA"].isin(cargos)]
        if df.empty:
            continue
        if not meta:
            meta = {
                "ano": int(df["ANO_ELEICAO"].iloc[0]),
                "turno": int(df["NR_TURNO"].iloc[0]),
                "uf": df["SG_UF"].iloc[0],
            }
        df = df.assign(
            QT_VOTOS=df["QT_VOTOS"].astype("int64"),
            QT_APTOS=df["QT_APTOS"].astype("int64"),
            QT_COMPARECIMENTO=df["QT_COMPARECIMENTO"].astype("int64"),
        )
        # Branco/nulo viram chaves "B"/"N"; o resto é o número do candidato.
        # (Voto de legenda não existe para cargos majoritários; para deputado
        #  ele fica com o número do partido, que é o comportamento esperado.)
        chave = df["DS_TIPO_VOTAVEL"].map(CHAVE_TIPO).fillna(df["NR_VOTAVEL"])
        df = df.assign(CHAVE=chave)

        votos_partes.append(
            df.groupby(["CD_CARGO_PERGUNTA", "CD_MUNICIPIO", "CHAVE"], sort=False)["QT_VOTOS"].sum()
        )
        # Aptos/comparecimento vêm repetidos em toda linha da seção -> 1 por seção e cargo
        secoes_partes.append(
            df.drop_duplicates(["CD_CARGO_PERGUNTA", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"])
            [["CD_CARGO_PERGUNTA", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO", "QT_APTOS", "QT_COMPARECIMENTO"]]
        )
        nominais = df[~df["DS_TIPO_VOTAVEL"].isin(CHAVE_TIPO.keys())]
        cand_partes.append(
            nominais.drop_duplicates(["CD_CARGO_PERGUNTA", "NR_VOTAVEL"])
            [["CD_CARGO_PERGUNTA", "DS_CARGO_PERGUNTA", "NR_VOTAVEL", "NM_VOTAVEL", "SG_PARTIDO"]]
        )
        mun_partes.append(df.drop_duplicates("CD_MUNICIPIO")[["CD_MUNICIPIO", "NM_MUNICIPIO"]])
        print(f"  chunk {i + 1}: {len(df):,} linhas úteis", file=sys.stderr)

    if not votos_partes:
        raise SystemExit(f"Nenhuma linha dos cargos {cargos} em {caminho_zip}")

    votos = pd.concat(votos_partes).groupby(level=[0, 1, 2]).sum()
    secoes = pd.concat(secoes_partes).drop_duplicates(
        ["CD_CARGO_PERGUNTA", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"])
    comp = secoes.groupby(["CD_CARGO_PERGUNTA", "CD_MUNICIPIO"])[["QT_APTOS", "QT_COMPARECIMENTO"]].sum()
    cand = pd.concat(cand_partes).drop_duplicates(["CD_CARGO_PERGUNTA", "NR_VOTAVEL"])
    muns = pd.concat(mun_partes).drop_duplicates("CD_MUNICIPIO")

    # ---------- monta o JSON ----------
    out = {
        **meta,
        "cargos": {},        # "1": "Presidente"
        "candidatos": {},    # "1": {"22": ["NOME", "PARTIDO"]}
        "total": {},         # "1": {"aptos":.., "comp":.., "votos": {"22": n, "B": n, "N": n}}
        "municipios": {},    # "97012": {"nome": "BRASÍLIA", "c": {"1": {"aptos","comp","votos"}}}
    }
    for r in cand.itertuples(index=False):
        out["cargos"][r.CD_CARGO_PERGUNTA] = r.DS_CARGO_PERGUNTA
        out["candidatos"].setdefault(r.CD_CARGO_PERGUNTA, {})[r.NR_VOTAVEL] = [r.NM_VOTAVEL, r.SG_PARTIDO]

    nomes = dict(zip(muns["CD_MUNICIPIO"], muns["NM_MUNICIPIO"]))
    for cd_mun, nome in nomes.items():
        out["municipios"][cd_mun] = {"nome": nome, "c": {}}

    for (cargo, mun), row in comp.iterrows():
        bloco = out["municipios"][mun]["c"].setdefault(cargo, {"votos": {}})
        bloco["aptos"] = int(row.QT_APTOS)
        bloco["comp"] = int(row.QT_COMPARECIMENTO)

    for (cargo, mun, chave), qt in votos.items():
        out["municipios"][mun]["c"].setdefault(cargo, {"votos": {}})["votos"][chave] = int(qt)

    # total do estado = soma dos municípios
    for mun in out["municipios"].values():
        for cargo, b in mun["c"].items():
            t = out["total"].setdefault(cargo, {"aptos": 0, "comp": 0, "votos": {}})
            t["aptos"] += b.get("aptos", 0)
            t["comp"] += b.get("comp", 0)
            for k, v in b["votos"].items():
                t["votos"][k] = t["votos"].get(k, 0) + v

    # ordena votos do maior para o menor (facilita ler o JSON na mão)
    def ordenar(d):
        return dict(sorted(d.items(), key=lambda kv: -kv[1]))
    for t in out["total"].values():
        t["votos"] = ordenar(t["votos"])
    for mun in out["municipios"].values():
        for b in mun["c"].values():
            b["votos"] = ordenar(b["votos"])
    return out


def salvar(dados: dict, raiz: Path) -> Path:
    destino = raiz / str(dados["ano"]) / f"{dados['turno']}t" / f"{dados['uf']}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return destino


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zips", nargs="+", type=Path)
    ap.add_argument("--cargos", default=",".join(CARGOS_PADRAO),
                    help="códigos separados por vírgula (padrão 1,3,5 = presidente, governador, senador)")
    ap.add_argument("--saida", type=Path, default=Path("data"))
    args = ap.parse_args()
    for z in args.zips:
        print(f"Processando {z} ...", file=sys.stderr)
        dados = processar_zip(z, args.cargos.split(","))
        print(f"  -> {salvar(dados, args.saida)}", file=sys.stderr)


if __name__ == "__main__":
    main()
