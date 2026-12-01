"""
Candidatos, eleitos e fotos (conjunto "Candidatos <ano>" do TSE).

Gera:
  data/candidatos/<ano>.json           eleições gerais (presidente, governador, senador, deputados)
        {"<cargo>": {"<BR ou UF>": {"<número>": {"n": nome de urna, "p": partido,
                                                 "sq": id TSE, "sit": situação, "f": foto}}}}
        todos os candidatos a presidente/governador/senador + deputados ELEITOS, com fotos
        (vale para qualquer eleição geral: 2014, 2018, 2022, 2026...)
  data/candidatos/<ano>/<UF>.json      eleições municipais (ex.: 2024): prefeito e vereadores ELEITOS
        {"<código TSE do município>": {"11": {...prefeito}, "13": {...vereadores}}}
  data/fotos/<ano>/<sq>.jpg            fotos reduzidas (~160 px), só de quem aparece no site

As fotos são lidas do zip do TSE por partes (HTTP Range): o zip de SP tem
centenas de MB, mas só baixamos as fotos que interessam.

Uso:
    python scripts/candidatos.py                         # 2014 a 2026 (gerais e municipais)
    python scripts/candidatos.py --anos 2018 --refazer   # refaz um ano que já existe
    python scripts/candidatos.py --anos 2026 --sem-fotos
Anos já processados são pulados (use --refazer para baixar de novo).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tse import abrir_csv_do_zip, baixar, log, url_consulta_cand, url_fotos, zip_remoto  # noqa: E402

GERAIS = {"1", "3", "5", "6", "7", "8"}
MAJORITARIOS = {"1", "3", "5"}
MUNICIPAIS = {"11", "13"}  # prefeito, vereador
COLS = ["NR_TURNO", "SG_UF", "SG_UE", "CD_CARGO", "SQ_CANDIDATO", "NR_CANDIDATO",
        "NM_URNA_CANDIDATO", "NM_CANDIDATO", "SG_PARTIDO", "DS_SIT_TOT_TURNO", "DS_SITUACAO_CANDIDATURA"]
ELEITO = re.compile(r"^ELEITO", re.I)


def ler_candidatos(zip_path: Path) -> pd.DataFrame:
    z = zipfile.ZipFile(zip_path)
    nomes = [n for n in z.namelist() if n.lower().endswith(".csv")]
    brasil = [n for n in nomes if "BRASIL" in n.upper()]
    alvo = brasil[:1] or nomes
    partes = []
    for nome in alvo:
        cab = abrir_csv_do_zip(z, re.escape(nome)).readline().replace('"', "").strip().split(";")
        usar = [c for c in COLS if c in cab]
        for df in pd.read_csv(abrir_csv_do_zip(z, re.escape(nome)), sep=";", usecols=usar,
                              dtype=str, chunksize=500_000):
            partes.append(df)
    df = pd.concat(partes, ignore_index=True)
    df["NR_TURNO"] = df["NR_TURNO"].astype(int)
    # quem foi ao 2º turno aparece duas vezes: fica a linha do último turno (situação final)
    df = df.sort_values("NR_TURNO").drop_duplicates("SQ_CANDIDATO", keep="last")
    df["ELEITO"] = df["DS_SIT_TOT_TURNO"].fillna("").str.match(ELEITO)
    return df


def registro(r) -> dict:
    nome = r.NM_URNA_CANDIDATO if isinstance(r.NM_URNA_CANDIDATO, str) else r.NM_CANDIDATO
    sit = r.DS_SIT_TOT_TURNO if isinstance(r.DS_SIT_TOT_TURNO, str) else ""
    return {"n": nome, "p": r.SG_PARTIDO, "sq": r.SQ_CANDIDATO, "sit": sit.capitalize()}


def salvar_json(obj, caminho: Path):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log(f"  {caminho} ({caminho.stat().st_size / 1024:.0f} KB)")


def baixar_fotos(ano: int, pedidos: dict[str, set[str]], destino: Path, permitir_zip_inteiro: bool):
    """pedidos = {"SP": {sq, ...}, "BR": {...}} -> salva destino/<sq>.jpg"""
    from PIL import Image
    destino.mkdir(parents=True, exist_ok=True)
    salvas = 0
    for uf, sqs in sorted(pedidos.items()):
        faltam = {sq for sq in sqs if not (destino / f"{sq}.jpg").exists()}
        if not faltam:
            continue
        url = url_fotos(ano, uf)
        tmp = None
        try:
            try:
                z = zip_remoto(url)
            except OSError:
                if not permitir_zip_inteiro:
                    log(f"  fotos {ano} {uf}: servidor sem Range; pulando (use --zip-inteiro)")
                    continue
                tmp = Path(tempfile.mkstemp(suffix=".zip")[1])
                baixar(url, tmp)
                z = zipfile.ZipFile(tmp)
        except Exception as e:
            log(f"  fotos {ano} {uf}: indisponível ({e})")
            continue
        indice = {}
        for n in z.namelist():
            m = re.search(r"(\d{9,})", n.rsplit("/", 1)[-1])
            if m and n.lower().endswith((".jpg", ".jpeg", ".png")):
                indice[m.group(1)] = n
        for sq in faltam:
            if sq not in indice:
                continue
            try:
                img = Image.open(io.BytesIO(z.read(indice[sq]))).convert("RGB")
                img.thumbnail((160, 200))
                img.save(destino / f"{sq}.jpg", "JPEG", quality=78, optimize=True)
                salvas += 1
            except Exception as e:
                log(f"  foto {sq}: {e}")
        log(f"  fotos {ano} {uf}: {len(faltam)} pedidas")
        if tmp:
            tmp.unlink(missing_ok=True)
    log(f"  {salvas} foto(s) nova(s) em {destino}")


def processar_ano(ano: int, completo: bool, saida: Path, fotos: bool, zip_inteiro: bool):
    with tempfile.TemporaryDirectory() as tmp:
        zp = Path(tmp) / f"consulta_cand_{ano}.zip"
        log(f"Candidatos {ano}: baixando lista")
        baixar(url_consulta_cand(ano), zp)
        df = ler_candidatos(zp)
    cargos = set(df["CD_CARGO"].unique())
    pedidos = defaultdict(set)
    pasta_fotos = saida / "fotos" / str(ano)

    def com_foto(reg, uf_foto):
        reg["f"] = f"fotos/{ano}/{reg['sq']}.jpg"
        pedidos[uf_foto].add(reg["sq"])

    if cargos & GERAIS:
        out = {}
        sel = df[df["CD_CARGO"].isin(GERAIS)]
        if completo:  # todos os majoritários aptos + deputados eleitos
            apto = sel["DS_SITUACAO_CANDIDATURA"].fillna("APTO").str.upper().str.startswith("APTO") \
                if "DS_SITUACAO_CANDIDATURA" in sel else True
            sel = sel[(sel["CD_CARGO"].isin(MAJORITARIOS) & apto) | sel["ELEITO"]]
        else:
            sel = sel[sel["ELEITO"]]
        for r in sel.itertuples(index=False):
            ue = "BR" if r.CD_CARGO == "1" else r.SG_UF
            reg = registro(r)
            # fotos: majoritários sempre; deputados só no ano do mapa
            # (os deputados federais/senadores em exercício já têm foto pela API da Câmara/Senado)
            if completo or r.CD_CARGO != "6":
                com_foto(reg, "BR" if r.CD_CARGO == "1" else r.SG_UF)
            out.setdefault(r.CD_CARGO, {}).setdefault(ue, {})[r.NR_CANDIDATO] = reg
        salvar_json(out, saida / "candidatos" / f"{ano}.json")

    if cargos & MUNICIPAIS:
        sel = df[df["CD_CARGO"].isin(MUNICIPAIS) & df["ELEITO"]]
        por_uf = defaultdict(dict)
        for r in sel.itertuples(index=False):
            mun = str(int(r.SG_UE))
            reg = registro(r)
            if r.CD_CARGO == "11":
                com_foto(reg, r.SG_UF)
            por_uf[r.SG_UF].setdefault(mun, {}).setdefault(r.CD_CARGO, {})[r.NR_CANDIDATO] = reg
        for uf, dados in por_uf.items():
            salvar_json(dados, saida / "candidatos" / str(ano) / f"{uf}.json")

    if fotos and pedidos:
        baixar_fotos(ano, pedidos, pasta_fotos, zip_inteiro)
        # tira o campo "f" de quem ficou sem foto, para o site não buscar arquivo inexistente
        for arq in [saida / "candidatos" / f"{ano}.json", *(saida / "candidatos" / str(ano)).glob("*.json")]:
            if not arq.exists():
                continue
            d = json.loads(arq.read_text(encoding="utf-8"))

            def limpar(o):
                if isinstance(o, dict):
                    if "sq" in o and "f" in o and not (saida / o["f"]).exists():
                        del o["f"]
                    for v in o.values():
                        limpar(v)
            limpar(d)
            arq.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anos", default="2014,2016,2018,2020,2022,2024,2026")
    ap.add_argument("--saida", type=Path, default=Path("data"))
    ap.add_argument("--sem-fotos", action="store_true")
    ap.add_argument("--refazer", action="store_true", help="processa de novo anos que já existem")
    ap.add_argument("--zip-inteiro", action="store_true",
                    help="se o servidor não aceitar Range, baixa o zip de fotos inteiro (pode ser GBs)")
    args = ap.parse_args()
    for ano in sorted({int(a) for a in args.anos.split(",") if a.strip()}):
        municipal = (ano - 2022) % 4 == 2
        pronto = (args.saida / "candidatos" / str(ano)).is_dir() if municipal \
            else (args.saida / "candidatos" / f"{ano}.json").exists()
        if pronto and not args.refazer:
            log(f"Candidatos {ano}: já existe — pulando (use --refazer para baixar de novo)")
            continue
        try:
            processar_ano(ano, not municipal, args.saida, not args.sem_fotos, args.zip_inteiro)
        except FileNotFoundError as e:
            log(f"AVISO: {ano} não encontrado no TSE ({e})")
        except Exception as e:  # um ano com problema não impede os outros
            log(f"AVISO: falha nos candidatos de {ano} ({e}); seguindo com os outros anos")

if __name__ == "__main__":
    main()
