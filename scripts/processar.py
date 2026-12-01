"""
Agrega um Boletim de Urna (bweb_*.zip do TSE) por MUNICÍPIO e, se receber o
perfil do eleitorado por seção, ESTIMA o "eleitor padrão" de cada candidato.

Votos:  data/<ANO>/<turno>t/<UF>.json
Perfil: data/<ANO>/<turno>t/perfil/<UF>.json

Como funciona a estimativa do perfil (o voto é secreto!):
  cada urna tem um perfil conhecido (quantos homens/mulheres, faixas de idade,
  escolaridade... entre os eleitores daquela seção). O perfil estimado dos
  eleitores do candidato X é a média desses perfis ponderada pelos votos que X
  teve em cada urna. Ex.: se X teve muitos votos em seções com eleitorado jovem,
  o perfil estimado dele fica mais jovem. É uma "inferência ecológica": mostra
  tendências, não o voto de indivíduos.

Uso isolado (arquivos já baixados):
    python scripts/processar.py bweb_1t_DF_....zip --perfil perfil_eleitor_secao_2026_DF.zip
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tse import abrir_csv_do_zip, colunas_normalizadas, ler_csv_zip, log  # noqa: E402

# 1 Presidente, 3 Governador, 5 Senador, 6 Dep. Federal, 7 Dep. Estadual, 8 Dep. Distrital
NOMES_CARGOS = {"1": "Presidente", "3": "Governador", "5": "Senador", "6": "Deputado Federal",
                "7": "Deputado Estadual", "8": "Deputado Distrital", "11": "Prefeito", "13": "Vereador"}
MAJORITARIOS = ["1", "3", "5"]
DEPUTADOS = ["6", "7", "8"]
CARGOS_PADRAO = MAJORITARIOS + DEPUTADOS
TOP_DEPUTADOS_MUN = 10      # deputados guardados por município (o total do estado guarda todos)
VERSAO_PERFIL = 2           # 2 = todos os candidatos + deputados, um arquivo por município

COLUNAS = [
    "ANO_ELEICAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NM_MUNICIPIO",
    "NR_ZONA", "NR_SECAO", "CD_CARGO_PERGUNTA", "DS_CARGO_PERGUNTA",
    "DS_TIPO_VOTAVEL", "NR_VOTAVEL", "NM_VOTAVEL", "SG_PARTIDO",
    "QT_VOTOS", "QT_APTOS", "QT_COMPARECIMENTO", "DS_SECOES_AGREGADAS",
]
SECAO = ["CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"]


def _sec_id(df: pd.DataFrame) -> np.ndarray:
    """município + zona + seção num único inteiro (ex.: 97012 / 1 / 23 -> 9701200010023)."""
    return (df["CD_MUNICIPIO"].astype("int64").to_numpy() * 100_000_000
            + df["NR_ZONA"].astype("int64").to_numpy() * 10_000 + df["NR_SECAO"].astype("int64").to_numpy())


def _chave(df: pd.DataFrame) -> pd.Series:
    """Branco -> B, Nulo -> N, Legenda -> L<partido>, nominal -> número do candidato."""
    tipo = df["DS_TIPO_VOTAVEL"].str.lower()
    ch = df["NR_VOTAVEL"].copy()
    ch[tipo.str.startswith("branco")] = "B"
    ch[tipo.str.startswith("nulo")] = "N"
    leg = tipo.str.startswith("legenda")
    ch[leg] = "L" + df.loc[leg, "NR_VOTAVEL"]
    return ch


class SemDados(Exception):
    """O arquivo não tem votos para o turno/cargos pedidos (ex.: estado sem 2º turno)."""


# "Votação por seção eleitoral" (usada até 2014, quando não havia boletim de urna na web)
COLUNAS_SECAO = ["ANO_ELEICAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NM_MUNICIPIO", "NR_ZONA", "NR_SECAO",
                 "CD_CARGO", "DS_CARGO", "NR_VOTAVEL", "NM_VOTAVEL", "QT_VOTOS"]


def carregar_comparecimento(zip_path: Path, turno: int) -> pd.DataFrame:
    """detalhe_votacao_secao_<ano>_<UF>.zip -> aptos e comparecimento por seção e cargo."""
    z = zipfile.ZipFile(zip_path)
    df, _ = ler_csv_zip(z, ["NR_TURNO", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO", "CD_CARGO", "QT_APTOS", "QT_COMPARECIMENTO"])
    df = df[df["NR_TURNO"].astype(int) == turno]
    for k in SECAO:
        df[k] = df[k].astype(int).astype(str)
    df = df.rename(columns={"CD_CARGO": "CD_CARGO_PERGUNTA"})
    for k in ("QT_APTOS", "QT_COMPARECIMENTO"):
        df[k] = df[k].astype("int64")
    return df.drop(columns=["NR_TURNO"]).drop_duplicates(SECAO + ["CD_CARGO_PERGUNTA"])


def _adaptar_secao(df: pd.DataFrame, partidos: dict | None, comparecimento: pd.DataFrame | None) -> pd.DataFrame:
    """Converte uma fatia de votacao_secao para as mesmas colunas do boletim de urna."""
    df = df.rename(columns={"CD_CARGO": "CD_CARGO_PERGUNTA", "DS_CARGO": "DS_CARGO_PERGUNTA"})
    for k in SECAO:
        df[k] = df[k].astype(int).astype(str)
    nr = df["NR_VOTAVEL"].astype(str)
    tipo = pd.Series("Nominal", index=df.index)
    tipo[nr == "95"] = "Branco"
    tipo[nr.isin(["96", "97"])] = "Nulo"          # 97 = voto anulado/apurado em separado
    tipo[df["CD_CARGO_PERGUNTA"].isin(DEPUTADOS) & (nr.str.len() == 2) & ~nr.isin(["95", "96", "97"])] = "Legenda"
    df["DS_TIPO_VOTAVEL"] = tipo
    # este formato não traz o partido: os 2 primeiros dígitos do número são o número do partido
    df["SG_PARTIDO"] = nr.str[:2].map(partidos or {}).fillna("")
    if comparecimento is not None and not comparecimento.empty:
        df = df.merge(comparecimento, on=SECAO + ["CD_CARGO_PERGUNTA"], how="left")
    for k in ("QT_APTOS", "QT_COMPARECIMENTO"):
        df[k] = df[k].fillna(0) if k in df else 0
    return df


# Boletim de urna de 2014: arquivo .txt SEM cabeçalho; ordem das colunas segundo o LEIAME_BUWEB.pdf
LAYOUT_BU_2014 = [
    "DT_GERACAO", "HH_GERACAO", "CD_PLEITO", "CD_ELEICAO", "SG_UF", "CD_CARGO_PERGUNTA", "DS_CARGO_PERGUNTA",
    "NR_ZONA", "NR_SECAO", "NR_LOCAL_VOTACAO", "NR_PARTIDO", "SG_PARTIDO", "CD_MUNICIPIO", "NM_MUNICIPIO",
    "DT_BU_RECEBIDO", "QT_APTOS", "QT_ABSTENCOES", "QT_COMPARECIMENTO", "CD_TIPO_ELEICAO", "CD_TIPO_URNA",
    "DS_TIPO_URNA", "NR_VOTAVEL", "NM_VOTAVEL", "QT_VOTOS", "CD_TIPO_VOTAVEL", "NR_URNA_EFETIVADA",
    "CD_CARGA_1_URNA_EFETIVADA", "CD_CARGA_2_URNA_EFETIVADA", "DT_CARGA_URNA_EFETIVADA",
    "CD_FLASHCARD_URNA_EFETIVADA", "DS_CARGO_PERGUNTA_SECAO",
]
TIPO_VOTAVEL_2014 = {"1": "Nominal", "2": "Branco", "3": "Nulo", "4": "Legenda"}


def _sem_cabecalho(z) -> int:
    """Se a 1ª linha começa com uma data (dd/mm/aaaa), o arquivo não tem cabeçalho: devolve nº de colunas."""
    linha = abrir_csv_do_zip(z).readline().replace('"', "").strip()
    campos = linha.split(";")
    return len(campos) if re.fullmatch(r"\d{2}/\d{2}/\d{4}", campos[0]) else 0


def processar_zip(caminho_zip: Path, cargos=CARGOS_PADRAO, perfil=None, chunksize=1_000_000,
                  turno: int | None = None, partidos: dict | None = None, comparecimento=None):
    cargos = [str(c) for c in cargos]
    z = zipfile.ZipFile(caminho_zip)
    ncols_2014 = _sem_cabecalho(z)
    formato_secao = False
    if ncols_2014:
        # ano e turno vêm do nome do arquivo (bweb_1t_AC_14102014131600.zip)
        m = re.search(r"bweb_(\d)t_[A-Z]{2}_\d{4}(\d{4})", Path(caminho_zip).name, re.I)
        turno_arq, ano_arq = (m.group(1), m.group(2)) if m else ("1", "")
        nomes = (LAYOUT_BU_2014 + [f"EXTRA_{i}" for i in range(40)])[:ncols_2014]
        leitor = pd.read_csv(abrir_csv_do_zip(z), sep=";", header=None, names=nomes, dtype=str,
                             usecols=[c for c in COLUNAS + ["CD_TIPO_VOTAVEL", "DT_GERACAO"] if c in nomes], chunksize=chunksize)
    else:
        cab = colunas_normalizadas(z)
        formato_secao = "CD_CARGO_PERGUNTA" not in cab and "CD_CARGO" in cab
        leitor, _ = ler_csv_zip(z, COLUNAS_SECAO if formato_secao else COLUNAS, chunksize=chunksize)

    votos_p, secoes_p, cand_p, mun_p, urnas_p, vsec_p = [], [], [], [], [], []
    meta = {}
    for i, df in enumerate(leitor):
        if ncols_2014:
            # sem o ano no nome do arquivo, usa o ano da data de geração (dd/mm/aaaa)
            df["ANO_ELEICAO"] = ano_arq or df["DT_GERACAO"].str[-4:]
            df["NR_TURNO"] = turno_arq
            df["DS_TIPO_VOTAVEL"] = df["CD_TIPO_VOTAVEL"].map(TIPO_VOTAVEL_2014).fillna("Nominal")
            df["DS_CARGO_PERGUNTA"] = df["DS_CARGO_PERGUNTA"].str.title()
        if turno is not None:
            df = df[df["NR_TURNO"].astype(int) == turno]
        if formato_secao:
            df = df[df["CD_CARGO"].isin(cargos)]
            if df.empty:
                continue
            df = _adaptar_secao(df, partidos, comparecimento)
        df = df[df["CD_CARGO_PERGUNTA"].isin(cargos)]
        if df.empty:
            continue
        if not meta:
            meta = {"ano": int(df["ANO_ELEICAO"].iloc[0]), "turno": int(df["NR_TURNO"].iloc[0]),
                    "uf": df["SG_UF"].iloc[0]}
        for k in SECAO:
            df[k] = df[k].astype(int).astype(str)
        for k in ("QT_VOTOS", "QT_APTOS", "QT_COMPARECIMENTO"):
            df[k] = df[k].astype("int64")
        df["CHAVE"] = _chave(df)

        votos_p.append(df.groupby(["CD_CARGO_PERGUNTA", "CD_MUNICIPIO", "CHAVE"], sort=False)["QT_VOTOS"].sum())
        secoes_p.append(df.drop_duplicates(["CD_CARGO_PERGUNTA"] + SECAO)
                        [["CD_CARGO_PERGUNTA"] + SECAO + ["QT_APTOS", "QT_COMPARECIMENTO"]])
        nom = df[df["DS_TIPO_VOTAVEL"].str.lower().str.startswith("nominal")]
        cand_p.append(nom.drop_duplicates(["CD_CARGO_PERGUNTA", "NR_VOTAVEL"])
                      [["CD_CARGO_PERGUNTA", "DS_CARGO_PERGUNTA", "NR_VOTAVEL", "NM_VOTAVEL", "SG_PARTIDO"]])
        mun_p.append(df.drop_duplicates("CD_MUNICIPIO")[["CD_MUNICIPIO", "NM_MUNICIPIO"]])
        if perfil is not None:
            u = df.groupby(SECAO, sort=False).agg(
                COMP=("QT_COMPARECIMENTO", "max"),
                AGREG=("DS_SECOES_AGREGADAS", "first") if "DS_SECOES_AGREGADAS" in df else ("NR_SECAO", "first"))
            urnas_p.append(u)
            # votos nominais por seção, em números (bem mais leve na memória que texto)
            nom = df[df["CHAVE"].str[0].str.isdigit()]
            vsec_p.append(pd.DataFrame({
                "cargo": nom["CD_CARGO_PERGUNTA"].astype("int8").to_numpy(),
                "sec": _sec_id(nom), "chave": nom["CHAVE"].astype("int32").to_numpy(),
                "v": nom["QT_VOTOS"].astype("int32").to_numpy(),
            }).groupby(["cargo", "sec", "chave"], sort=False)["v"].sum())
        log(f"  chunk {i + 1}: {len(df):,} linhas úteis")

    if not votos_p and formato_secao:
        raise SemDados(f"sem votos{' no ' + str(turno) + 'º turno' if turno else ''} em {Path(caminho_zip).name}")
    if not votos_p:
        raise RuntimeError(f"nenhuma linha dos cargos {cargos} em {Path(caminho_zip).name} "
                           f"(confira se o arquivo é mesmo da eleição certa)")

    votos = pd.concat(votos_p).groupby(level=[0, 1, 2]).sum()
    secoes = pd.concat(secoes_p).drop_duplicates(["CD_CARGO_PERGUNTA"] + SECAO)
    comp = secoes.groupby(["CD_CARGO_PERGUNTA", "CD_MUNICIPIO"])[["QT_APTOS", "QT_COMPARECIMENTO"]].sum()
    cand = pd.concat(cand_p).drop_duplicates(["CD_CARGO_PERGUNTA", "NR_VOTAVEL"])
    muns = pd.concat(mun_p).drop_duplicates("CD_MUNICIPIO")

    out = {**meta, "cargos": {}, "candidatos": {}, "total": {}, "municipios": {}}
    for r in cand.itertuples(index=False):
        nome = r.DS_CARGO_PERGUNTA if isinstance(r.DS_CARGO_PERGUNTA, str) and r.DS_CARGO_PERGUNTA.strip() else None
        out["cargos"][r.CD_CARGO_PERGUNTA] = nome or NOMES_CARGOS.get(r.CD_CARGO_PERGUNTA, f"Cargo {r.CD_CARGO_PERGUNTA}")
        txt = lambda x: x if isinstance(x, str) and x != "#NULO#" else ""  # noqa: E731
        out["candidatos"].setdefault(r.CD_CARGO_PERGUNTA, {})[r.NR_VOTAVEL] = [txt(r.NM_VOTAVEL), txt(r.SG_PARTIDO)]
    for cd, nome in zip(muns["CD_MUNICIPIO"], muns["NM_MUNICIPIO"]):
        out["municipios"][cd] = {"nome": nome, "c": {}}
    for (cargo, mun), row in comp.iterrows():
        b = out["municipios"][mun]["c"].setdefault(cargo, {"votos": {}})
        b["aptos"], b["comp"] = int(row.QT_APTOS), int(row.QT_COMPARECIMENTO)
    for (cargo, mun, ch), qt in votos.items():
        out["municipios"][mun]["c"].setdefault(cargo, {"votos": {}})["votos"][ch] = int(qt)

    for m in out["municipios"].values():
        for cargo, b in m["c"].items():
            t = out["total"].setdefault(cargo, {"aptos": 0, "comp": 0, "votos": {}})
            t["aptos"] += b.get("aptos", 0)
            t["comp"] += b.get("comp", 0)
            for k, v in b["votos"].items():
                t["votos"][k] = t["votos"].get(k, 0) + v

    def ordenar(d, limite=None):
        itens = sorted(d.items(), key=lambda kv: -kv[1])
        if limite:  # deputados por município: só os N mais votados (+ brancos/nulos)
            nominais = [kv for kv in itens if kv[0][0].isdigit()][:limite]
            itens = nominais + [kv for kv in itens if kv[0] in ("B", "N")]  # legenda só no total do estado
        return dict(itens)
    def validos(votos):  # nominais + legenda (base do percentual dos deputados)
        return sum(n for k, n in votos.items() if k not in ("B", "N"))
    for cargo, t in out["total"].items():
        if cargo in DEPUTADOS:
            t["validos"] = validos(t["votos"])
        t["votos"] = ordenar(t["votos"])
    for m in out["municipios"].values():
        for cargo, b in m["c"].items():
            if cargo in DEPUTADOS:
                b["validos"] = validos(b["votos"])
            b["votos"] = ordenar(b["votos"], TOP_DEPUTADOS_MUN if cargo in DEPUTADOS else None)
    # nomes só dos deputados que aparecem em algum lugar (o arquivo fica bem menor)
    for cargo in DEPUTADOS:
        if cargo in out["candidatos"]:
            usados = set(out["total"][cargo]["votos"])
            out["candidatos"][cargo] = {k: v for k, v in out["candidatos"][cargo].items() if k in usados}

    perfil_out = None
    if perfil is not None and vsec_p:
        perfil_out = estimar_perfil(perfil, pd.concat(urnas_p), pd.concat(vsec_p), out)
    return out, perfil_out


def estimar_perfil(perfil, urnas: pd.DataFrame, vsec: pd.Series, out: dict) -> dict:
    indice, P, dims = perfil
    urnas = urnas[~urnas.index.duplicated()].reset_index()
    urnas["u"] = np.arange(len(urnas))
    urnas["sec"] = _sec_id(urnas)

    # cada urna = seção principal + seções agregadas a ela (ex.: "73 / 74")
    linhas = []
    for r in urnas.itertuples(index=False):
        linhas.append((r.u, r.CD_MUNICIPIO, r.NR_ZONA, r.NR_SECAO))
        ag = str(r.AGREG)
        if ag and ag != r.NR_SECAO and "NULO" not in ag.upper():
            for s in ag.split("/"):
                s = s.strip()
                if s.isdigit():
                    linhas.append((r.u, r.CD_MUNICIPIO, r.NR_ZONA, str(int(s))))
    mapa = pd.DataFrame(linhas, columns=["u"] + SECAO).merge(indice, on=SECAO, how="inner")
    A = sparse.csr_matrix((np.ones(len(mapa)), (mapa["u"], mapa["pos"])), shape=(len(urnas), len(indice)))
    Pu = np.asarray(A @ P)                      # perfil (contagens) de cada urna

    # converte para proporções dentro de cada dimensão
    S = np.zeros_like(Pu)
    for d in dims:
        bloco = Pu[:, d["ini"]:d["fim"]]
        soma = bloco.sum(axis=1, keepdims=True)
        S[:, d["ini"]:d["fim"]] = np.divide(bloco, soma, out=np.zeros_like(bloco), where=soma > 0)
    tem_perfil = (Pu[:, dims[0]["ini"]:dims[0]["fim"]].sum(axis=1) > 0).astype(float)

    # --- "quem votou" em cada município: urnas pesadas pelo comparecimento
    peso = urnas["COMP"].to_numpy(float)
    if peso.sum() == 0:   # formato sem comparecimento: usa os votos da urna (1º cargo) como peso
        vv = vsec.groupby(level=[0, 1]).sum()
        primeiro = vv.index.get_level_values(0).min()
        por_sec = vv.xs(primeiro, level=0)
        peso = urnas["sec"].map(por_sec).fillna(0).to_numpy(float)
    mun_cod = pd.Categorical(urnas["CD_MUNICIPIO"])
    Wm = sparse.csr_matrix((peso * tem_perfil, (mun_cod.codes, urnas["u"])),
                           shape=(len(mun_cod.categories), len(urnas)))
    Em = np.asarray(Wm @ S)

    # --- cada candidato em cada município: urnas pesadas pelos votos dele
    v = vsec.groupby(level=[0, 1, 2]).sum().reset_index()
    v = v.merge(urnas[["sec", "u", "CD_MUNICIPIO"]], on="sec", how="inner")
    chaves_df = v[["cargo", "CD_MUNICIPIO", "chave"]]
    grupos = chaves_df.groupby(["cargo", "CD_MUNICIPIO", "chave"], sort=False).ngroup().to_numpy()
    chaves = chaves_df.assign(g=grupos).drop_duplicates("g").sort_values("g")
    W = sparse.csr_matrix((v["v"].to_numpy(float) * tem_perfil[v["u"].to_numpy()], (grupos, v["u"])),
                          shape=(len(chaves), len(urnas)))
    E = np.asarray(W @ S)
    cobertura = float(W.sum() / max(v["v"].sum(), 1))

    inteiro = lambda x: [int(round(a)) for a in x]  # noqa: E731

    def permil(x):  # proporção por dimensão em milésimos (arquivo menor; a tela só usa proporções)
        r = []
        for d in dims:
            b = x[d["ini"]:d["fim"]]
            t = b.sum() or 1
            r += [int(round(1000 * a / t)) for a in b]
        return r

    res = {"versao": VERSAO_PERFIL, "dims": dims, "cobertura": round(cobertura, 4),
           "uf": {"lugar": inteiro(Em.sum(axis=0)), "c": {}}, "municipios": {}}
    for j, cd in enumerate(mun_cod.categories):
        res["municipios"][cd] = {"lugar": inteiro(Em[j]), "c": {}}

    # estado: todos os candidatos de todos os cargos (contagens, para somar no Brasil)
    cargos_g = chaves["cargo"].to_numpy()
    chave_g = chaves["chave"].to_numpy()
    tot = pd.DataFrame(E).groupby([cargos_g, chave_g]).sum()
    for (cargo, ch), row in tot.iterrows():
        res["uf"]["c"].setdefault(str(cargo), {})[str(ch)] = inteiro(row.to_numpy())
    # município: todos os majoritários; deputados só os que aparecem na votação da cidade (top 10)
    for g, (cargo, mun, ch) in enumerate(zip(cargos_g, chaves["CD_MUNICIPIO"].to_numpy(), chave_g)):
        cargo, ch = str(cargo), str(ch)
        b = out["municipios"].get(mun, {}).get("c", {}).get(cargo)
        if b and ch in b["votos"]:
            res["municipios"][mun]["c"].setdefault(cargo, {})[ch] = permil(E[g])
    log(f"  perfil estimado: {cobertura:.1%} dos votos em urnas com perfil conhecido")
    return res


def salvar_json(obj, caminho: Path) -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    return caminho


def salvar(dados: dict, perfil_out: dict | None, raiz: Path) -> Path:
    base = raiz / str(dados["ano"]) / f"{dados['turno']}t"
    if perfil_out:
        # um arquivo por município (a tela só baixa a cidade clicada) + o do estado
        muns = perfil_out.pop("municipios")
        pasta = base / "perfil" / dados["uf"]
        for cd, m in muns.items():
            salvar_json(m, pasta / f"{cd}.json")
        perfil_out["porMunicipio"] = True
        salvar_json(perfil_out, base / "perfil" / f"{dados['uf']}.json")
    return salvar_json(dados, base / f"{dados['uf']}.json")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip", type=Path)
    ap.add_argument("--perfil", type=Path, help="perfil_eleitor_secao_<ano>_<UF>.zip (opcional)")
    ap.add_argument("--cargos", default=",".join(CARGOS_PADRAO))
    ap.add_argument("--saida", type=Path, default=Path("data"))
    args = ap.parse_args()
    perfil = None
    if args.perfil:
        from perfil import carregar
        perfil = carregar(args.perfil)
    dados, p = processar_zip(args.zip, args.cargos.split(","), perfil)
    log(f"  -> {salvar(dados, p, args.saida)}")


if __name__ == "__main__":
    main()
