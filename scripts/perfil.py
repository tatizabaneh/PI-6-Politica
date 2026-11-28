"""
Lê o "Perfil do eleitorado por seção eleitoral" (perfil_eleitor_secao_<ano>_<UF>.zip)
e monta, para cada seção, quantos eleitores há em cada categoria de
gênero, faixa etária, escolaridade, cor/raça e estado civil.

Resultado: uma matriz  seções × categorias  (contagens), usada depois para
ESTIMAR o perfil de quem votou em cada candidato (ver processar.py).
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from tse import abrir_csv_do_zip, log

# (id, nome na tela, coluna de descrição, coluna de código p/ ordenar)
DIMENSOES = [
    ("genero", "Gênero", "DS_GENERO", "CD_GENERO"),
    ("idade", "Faixa etária", "DS_FAIXA_ETARIA", "CD_FAIXA_ETARIA"),
    ("escolaridade", "Escolaridade", "DS_GRAU_ESCOLARIDADE", "CD_GRAU_ESCOLARIDADE"),
    ("raca", "Cor/raça", "DS_RACA_COR", "CD_RACA_COR"),
    ("estado_civil", "Estado civil", "DS_ESTADO_CIVIL", "CD_ESTADO_CIVIL"),
]
CHAVE = ["CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"]
NAO_INFORMADO = re.compile(r"n[ãa]o informad|inv[áa]lid|n[ãa]o divulg|#nulo|n[ãa]o se aplica", re.I)


def _bonito(s: str) -> str:
    s = str(s).strip()
    return s[:1].upper() + s[1:].lower() if s.isupper() else s


def _idade_media(rotulo: str):
    r = rotulo.lower()
    if m := re.search(r"(\d+)\s*a\s*(\d+)", r):
        return (int(m.group(1)) + int(m.group(2))) / 2
    if m := re.search(r"(\d+)\s*anos? ou mais", r):
        return int(m.group(1)) + 2
    if m := re.fullmatch(r"\s*(\d+)\s*anos?\s*", r):
        return int(m.group(1))
    return None


def carregar(zip_path: Path, chunksize: int = 2_000_000):
    """Retorna (indice, matriz, dicionario):
       indice     DataFrame com CHAVE -> posição da linha na matriz
       matriz     np.ndarray float64 (seções × categorias) com contagens
       dicionario lista de dimensões {id, nome, cats, ni (índices 'não informado'), idades?, ini, fim}
    """
    z = zipfile.ZipFile(zip_path)
    cabecalho = abrir_csv_do_zip(z).readline().strip().replace('"', "").split(";")
    qt = "QT_ELEITORES_PERFIL" if "QT_ELEITORES_PERFIL" in cabecalho else \
        next(c for c in cabecalho if c.startswith("QT_ELEITORES"))
    dims = [d for d in DIMENSOES if d[2] in cabecalho]
    usar = CHAVE + [d[2] for d in dims] + [d[3] for d in dims if d[3] in cabecalho] + [qt]
    log(f"  perfil: dimensões {[d[0] for d in dims]}")

    partes = {d[0]: [] for d in dims}
    ordem = {d[0]: {} for d in dims}
    leitor = pd.read_csv(abrir_csv_do_zip(z), sep=";", usecols=usar, dtype=str, chunksize=chunksize)
    for df in leitor:
        df[qt] = df[qt].astype("int64")
        for k in CHAVE:
            df[k] = df[k].astype(int).astype(str)
        for id_, _, ds, cd in dims:
            partes[id_].append(df.groupby(CHAVE + [ds], sort=False)[qt].sum())
            if cd in df:
                for a, b in df[[ds, cd]].drop_duplicates().itertuples(index=False):
                    try:
                        ordem[id_][a] = min(ordem[id_].get(a, 1e9), float(b))
                    except ValueError:
                        pass

    # pivota cada dimensão para (seção × categoria) e junta lado a lado
    blocos, dicionario, ini = [], [], 0
    secoes = None
    for id_, nome, ds, _ in dims:
        s = pd.concat(partes[id_]).groupby(level=[0, 1, 2, 3]).sum()
        tab = s.unstack(ds, fill_value=0)
        cats = sorted(tab.columns, key=lambda c: (ordem[id_].get(c, 1e9), c))
        tab = tab[cats]
        secoes = tab.index if secoes is None else secoes.union(tab.index)
        blocos.append(tab)
        rot = [_bonito(c) for c in cats]
        d = {"id": id_, "nome": nome, "cats": rot, "ini": ini, "fim": ini + len(cats),
             "ni": [i for i, c in enumerate(rot) if NAO_INFORMADO.search(c)]}
        if id_ == "idade":
            d["idades"] = [_idade_media(c) for c in rot]
        dicionario.append(d)
        ini += len(cats)

    matriz = np.hstack([b.reindex(secoes, fill_value=0).to_numpy(dtype="float64") for b in blocos])
    indice = secoes.to_frame(index=False)
    indice["pos"] = np.arange(len(indice))
    log(f"  perfil: {len(indice):,} seções × {matriz.shape[1]} categorias")
    return indice, matriz, dicionario
