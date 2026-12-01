"""
Baixa os Boletins de Urna do TSE estado por estado e já agrega cada um.

Para cada estado:
  1. baixa o perfil do eleitorado por seção (para estimar o "eleitor padrão");
  2. para cada turno: baixa o boletim de urna -> confere SHA-512 -> agrega ->
     salva data/<ano>/<turno>t/<UF>.json e data/<ano>/<turno>t/perfil/<UF>.json;
  3. APAGA os zips. O disco nunca guarda mais que um estado por vez.

Exemplos:
    python scripts/baixar_e_processar.py                       # 2026, todos os estados e turnos publicados
    python scripts/baixar_e_processar.py --ufs DF,GO,AC        # só alguns estados
    python scripts/baixar_e_processar.py --turnos 2            # só o 2º turno
    python scripts/baixar_e_processar.py --sem-perfil          # mais rápido, sem eleitor padrão
    python scripts/baixar_e_processar.py --listar              # mostra o que existe, sem baixar

Depois rode:  python scripts/gerar_resumo.py --ano 2026
"""
from __future__ import annotations

import argparse
import re
import sys
import tempfile
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from processar import CARGOS_PADRAO, processar_zip, salvar  # noqa: E402
from tse import baixar, conferir_sha512, listar_boletins, log, url_perfil_secao  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ano", type=int, default=2026)
    ap.add_argument("--pacote", help="id do dataset, se fugir do padrão resultados-<ano>-boletim-de-urna")
    ap.add_argument("--ufs", help="lista separada por vírgula, ex.: DF,GO,ZZ (ZZ = exterior)")
    ap.add_argument("--turnos", help="ex.: 1 ou 1,2")
    ap.add_argument("--cargos", default=",".join(CARGOS_PADRAO))
    ap.add_argument("--saida", type=Path, default=Path("data"))
    ap.add_argument("--sem-perfil", action="store_true", help="não baixa o perfil do eleitorado")
    ap.add_argument("--manter-zips", action="store_true")
    ap.add_argument("--refazer", action="store_true", help="reprocessa mesmo se o JSON já existir")
    ap.add_argument("--listar", action="store_true")
    ap.add_argument("--url", action="append", default=[], metavar="UF=LINK",
                    help="link do boletim para um estado (substitui o do portal). Ex.: --url RS=https://cdn.tse.jus.br/.../bweb_1t_RS_....zip")
    args = ap.parse_args()

    if (args.ano - 2022) % 4 == 2:  # 2016, 2020, 2024, 2028...
        # sai sem erro, para o workflow ainda salvar os candidatos baixados no passo anterior
        log(f"{args.ano} é eleição MUNICIPAL (prefeito e vereador). O mapa processa só eleições gerais "
            f"(2018, 2022, 2026...). Prefeitos e vereadores de {args.ano} entram pelo passo de candidatos.")
        return
    try:
        itens = listar_boletins(args.ano, args.pacote)
    except Exception as e:
        sys.exit(f"Não achei os boletins de urna de {args.ano} no portal do TSE ({e}). "
                 f"Confira se existe o conjunto 'Resultados - {args.ano} - Boletim de Urna'.")
    for extra in args.url:  # links informados à mão têm prioridade
        uf, link = extra.split("=", 1)
        m = re.search(r"bweb_(\d)t_", link)
        turno = int(m.group(1)) if m else 1
        itens = [i for i in itens if not (i["uf"] == uf.upper() and i["turno"] == turno)]
        itens.append({"turno": turno, "uf": uf.strip().upper(), "url": link.strip()})
    if args.ufs:
        alvo = {u.strip().upper() for u in args.ufs.split(",")}
        itens = [i for i in itens if i["uf"] in alvo]
    if args.turnos:
        alvo_t = {int(t) for t in args.turnos.split(",")}
        itens = [i for i in itens if i["turno"] in alvo_t]
    log(f"{len(itens)} boletim(ns) encontrados para {args.ano}")
    if args.listar:
        for i in itens:
            print(f"{i['turno']}º turno  {i['uf']}  {i['url']}")
        return

    pasta = Path("zips") if args.manter_zips else Path(tempfile.mkdtemp(prefix="tse_"))
    pasta.mkdir(exist_ok=True)

    def ja_feito(i):
        base = args.saida / str(args.ano) / f"{i['turno']}t"
        ok = (base / f"{i['uf']}.json").exists()
        if not args.sem_perfil:
            ok = ok and (base / "perfil" / f"{i['uf']}.json").exists()
        return ok and not args.refazer

    feitos, falhas = [], []
    itens.sort(key=lambda i: (i["uf"], i["turno"]))
    for uf, grupo in groupby(itens, key=lambda i: i["uf"]):
        pendentes = [i for i in grupo if not ja_feito(i)]
        if not pendentes:
            log(f"{uf}: já processado — pulando")
            continue

        perfil = None
        perfil_zip = pasta / f"perfil_eleitor_secao_{args.ano}_{uf}.zip"
        if not args.sem_perfil:
            try:
                if not perfil_zip.exists():
                    log(f"{uf}: baixando perfil do eleitorado por seção")
                    baixar(url_perfil_secao(args.ano, uf), perfil_zip)
                from perfil import carregar
                perfil = carregar(perfil_zip)
            except Exception as e:  # sem perfil o mapa funciona, só fica sem "eleitor padrão"
                log(f"  AVISO: perfil de {uf} indisponível ({e}); seguindo sem ele")

        for i in pendentes:
            log(f"{uf} {i['turno']}º turno")
            bu_zip = pasta / i["url"].rsplit("/", 1)[-1]
            try:
                if not bu_zip.exists():
                    baixar(i["url"], bu_zip)
                    conferir_sha512(bu_zip, i["url"])
                dados, p = processar_zip(bu_zip, args.cargos.split(","), perfil)
                if dados["ano"] != args.ano:
                    raise RuntimeError(f"o arquivo é da eleição de {dados['ano']}, não de {args.ano}")
                log(f"  -> {salvar(dados, p, args.saida)}")
                feitos.append(f"{uf} {i['turno']}º")
            except BaseException as e:  # um estado com problema não derruba os outros
                if isinstance(e, KeyboardInterrupt):
                    raise
                log(f"  ERRO em {uf} {i['turno']}º turno: {e}")
                falhas.append(f"{uf} {i['turno']}º turno: {e}")
            finally:
                if not args.manter_zips:
                    bu_zip.unlink(missing_ok=True)
        if not args.manter_zips:
            perfil_zip.unlink(missing_ok=True)

    log(f"\nProcessados: {', '.join(feitos) or 'nenhum'}")
    if falhas:
        log("FALHARAM (os demais foram salvos normalmente):")
        for f in falhas:
            log(f"  - {f}")
        if not feitos:
            sys.exit(1)


if __name__ == "__main__":
    main()
