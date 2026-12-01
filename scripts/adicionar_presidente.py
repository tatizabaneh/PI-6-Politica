"""
Acrescenta a votação de PRESIDENTE aos dados de um ano já processado pela
"Votação por seção eleitoral" (ex.: 2014), sem reprocessar os outros cargos.

Por quê: nesse formato o TSE põe o presidente num arquivo à parte, único para o
Brasil (votacao_secao_<ano>_BR.zip); os arquivos por estado não têm presidente.

O que faz:
  1. baixa votacao_secao_<ano>_BR.zip e separa as linhas por estado e turno;
  2. para cada estado, agrega os votos de presidente por município (e estima o
     perfil, se houver o perfil do eleitorado por seção daquele ano);
  3. encaixa o cargo "1" nos JSONs que já existem (data/<ano>/<turno>t/<UF>.json e perfil/);
     estados sem 2º turno de governador ganham um arquivo de 2º turno só com presidente.
  O exterior (ZZ) é pulado se já existir (veio do boletim de urna).

Depois rode:  python scripts/gerar_resumo.py --ano 2014
Uso:          python scripts/adicionar_presidente.py --ano 2014 [--sem-perfil] [--ufs AC,DF]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from baixar_e_processar import mapa_partidos  # noqa: E402
from processar import COLUNAS_SECAO, SemDados, processar_zip, salvar_json  # noqa: E402
from tse import UFS, baixar, ler_csv_zip, log, url_perfil_secao, url_votacao_secao  # noqa: E402


def ler(caminho: Path):
    return json.loads(caminho.read_text(encoding="utf-8")) if caminho.exists() else None


def separar_por_estado(zip_br: Path, pasta: Path, ufs: set[str]) -> dict:
    """Divide o arquivo do Brasil em um zip por (UF, turno), no mesmo formato do original."""
    arquivos, escritores = {}, {}
    leitor, _ = ler_csv_zip(zipfile.ZipFile(zip_br), COLUNAS_SECAO, chunksize=1_000_000)
    for i, df in enumerate(leitor):
        df = df[df["CD_CARGO"] == "1"]
        for (uf, turno), parte in df.groupby(["SG_UF", "NR_TURNO"]):
            if uf not in ufs:
                continue
            chave = (uf, int(turno))
            if chave not in escritores:
                f = open(pasta / f"pres_{uf}_{turno}.csv", "w", encoding="latin1", newline="")
                arquivos[chave] = f
                escritores[chave] = csv.writer(f, delimiter=";", quoting=csv.QUOTE_ALL)
                escritores[chave].writerow(list(parte.columns))
            escritores[chave].writerows(parte.astype(str).values.tolist())
        log(f"  separando: bloco {i + 1}")
    zips = {}
    for chave, f in arquivos.items():
        f.close()
        uf, turno = chave
        zp = pasta / f"votacao_secao_pres_{uf}_{turno}.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(f.name, arcname=f"votacao_secao_pres_{uf}_{turno}.csv")
        Path(f.name).unlink()
        zips[chave] = zp
    return zips


def encaixar(base: Path, uf: str, turno: int, novo: dict, perfil_novo: dict | None, aptos_1t: dict):
    """Junta o cargo 1 de `novo` ao JSON existente do estado (ou cria, se não existir)."""
    arq = base / f"{turno}t" / f"{uf}.json"
    atual = ler(arq)
    # comparecimento = todos os votos de presidente (nominais + brancos + nulos): cada eleitor vota uma vez
    for cd, m in novo["municipios"].items():
        b = m["c"].get("1")
        if not b:
            continue
        b["comp"] = sum(b["votos"].values())
        ref = (atual or {}).get("municipios", {}).get(cd, {}).get("c", {}).get("3") or aptos_1t.get(cd)
        b["aptos"] = (ref or {}).get("aptos", b.get("aptos", 0)) or b["comp"]
    t = {"aptos": 0, "comp": 0, "votos": {}}
    for m in novo["municipios"].values():
        b = m["c"].get("1")
        if b:
            t["aptos"] += b["aptos"]
            t["comp"] += b["comp"]
            for k, v in b["votos"].items():
                t["votos"][k] = t["votos"].get(k, 0) + v
    t["votos"] = dict(sorted(t["votos"].items(), key=lambda kv: -kv[1]))

    if atual is None:
        atual = {**{k: novo[k] for k in ("ano", "turno", "uf")}, "cargos": {}, "candidatos": {}, "total": {}, "municipios": {}}
    atual["cargos"]["1"] = novo["cargos"].get("1", "Presidente")
    atual["candidatos"]["1"] = novo["candidatos"].get("1", {})
    atual["total"]["1"] = t
    for cd, m in novo["municipios"].items():
        if "1" not in m["c"]:
            continue
        destino = atual["municipios"].setdefault(cd, {"nome": m["nome"], "c": {}})
        destino["c"]["1"] = m["c"]["1"]
    salvar_json(atual, arq)

    if not perfil_novo:
        return
    arq_p = base / f"{turno}t" / "perfil" / f"{uf}.json"
    p_atual = ler(arq_p)
    if p_atual is None:  # não havia perfil deste estado/turno: usa o novo inteiro
        muns = perfil_novo.pop("municipios")
        perfil_novo["porMunicipio"] = True
        for cd, m in muns.items():
            salvar_json(m, arq_p.parent / uf / f"{cd}.json")
        salvar_json(perfil_novo, arq_p)
        return
    if [d["cats"] for d in p_atual["dims"]] != [d["cats"] for d in perfil_novo["dims"]]:
        log(f"  AVISO: categorias do perfil de {uf} mudaram; perfil de presidente não encaixado")
        return
    p_atual["uf"]["c"]["1"] = perfil_novo["uf"]["c"].get("1", {})
    for cd, m in perfil_novo["municipios"].items():
        c1 = m["c"].get("1")
        if not c1:
            continue
        if p_atual.get("porMunicipio"):
            arq_m = arq_p.parent / uf / f"{cd}.json"
            pm = ler(arq_m) or {"lugar": m["lugar"], "c": {}}
            pm["c"]["1"] = c1
            salvar_json(pm, arq_m)
        else:
            p_atual.setdefault("municipios", {}).setdefault(cd, {"lugar": m["lugar"], "c": {}})["c"]["1"] = c1
    salvar_json(p_atual, arq_p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ano", type=int, default=2014)
    ap.add_argument("--saida", type=Path, default=Path("data"))
    ap.add_argument("--ufs", help="só alguns estados (padrão: todos)")
    ap.add_argument("--sem-perfil", action="store_true")
    args = ap.parse_args()

    base = args.saida / str(args.ano)
    ufs = {u.strip().upper() for u in args.ufs.split(",")} if args.ufs else set(UFS)
    if (base / "1t" / "ZZ.json").exists():
        ufs.discard("ZZ")
    partidos = mapa_partidos(args.saida, args.ano)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        zip_br = tmp / f"votacao_secao_{args.ano}_BR.zip"
        log(f"Baixando presidente {args.ano} (arquivo único do Brasil)")
        baixar(url_votacao_secao(args.ano, "BR"), zip_br)
        zips = separar_por_estado(zip_br, tmp, ufs)
        zip_br.unlink()

        feitos = []
        for uf in sorted({u for u, _ in zips}):
            perfil = None
            if not args.sem_perfil:
                pz = tmp / f"perfil_{uf}.zip"
                try:
                    baixar(url_perfil_secao(args.ano, uf), pz)
                    from perfil import carregar
                    perfil = carregar(pz)
                except Exception as e:
                    log(f"  {uf}: sem perfil do eleitorado ({e})")
                finally:
                    pz.unlink(missing_ok=True)
            um_t = ler(base / "1t" / f"{uf}.json") or {}
            aptos_1t = {cd: m["c"].get("3") for cd, m in um_t.get("municipios", {}).items()}
            for turno in (1, 2):
                zp = zips.get((uf, turno))
                if not zp:
                    continue
                try:
                    novo, p = processar_zip(zp, ["1"], perfil, turno=turno, partidos=partidos)
                except SemDados:
                    continue
                novo["ano"] = args.ano
                encaixar(base, uf, turno, novo, p, aptos_1t)
                feitos.append(f"{uf} {turno}º")
                log(f"  {uf} {turno}º turno: presidente encaixado")
    log(f"Presidente acrescentado em: {', '.join(feitos) or 'nenhum'}")
    if not feitos:
        sys.exit(1)


if __name__ == "__main__":
    main()
