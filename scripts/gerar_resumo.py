"""
Junta os JSONs por estado em data/<ano>/resumo.json e calcula o RESULTADO REAL.

Regras usadas (cargos majoritários):
  * Presidente  -> apurado no Brasil inteiro (inclui exterior, UF "ZZ").
  * Governador  -> apurado no estado.
  * Senador     -> apurado no estado, maioria simples, 1 ou 2 vagas conforme o ano.
  * Presidente/Governador: se existe 2º turno carregado para aquele escopo, o
    eleito é o mais votado do 2º turno. Se não, é eleito no 1º turno quem tem
    mais de 50% dos votos válidos; senão fica "vai ao 2º turno" com os 2 primeiros.
  (Deputados são proporcionais — quociente eleitoral — e não entram nessa conta.)

Também grava o código IBGE dentro de cada município dos JSONs por estado,
para o mapa conseguir casar os votos com o desenho.

Uso:
    python scripts/gerar_resumo.py --ano 2026
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

# Senado renova 2/3 (2 vagas) e 1/3 (1 vaga) alternadamente
VAGAS_SENADO = {2010: 2, 2014: 1, 2018: 2, 2022: 1, 2026: 2, 2030: 1}
ESCOPO = {"1": "BR", "3": "UF", "5": "UF"}
NOMES_CARGOS = {"1": "Presidente", "3": "Governador", "5": "Senador", "6": "Deputado Federal",
                "7": "Deputado Estadual", "8": "Deputado Distrital"}
NOME_UF = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceará",
    "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
    "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais", "PA": "Pará",
    "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro",
    "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
    "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins", "ZZ": "Exterior",
}


def validos(votos: dict) -> dict:
    return {k: v for k, v in votos.items() if k not in ("B", "N")}


def ranking(votos: dict) -> list[str]:
    return [k for k, _ in sorted(validos(votos).items(), key=lambda kv: -kv[1])]


def somar(destino: dict, origem: dict):
    destino["aptos"] = destino.get("aptos", 0) + origem.get("aptos", 0)
    destino["comp"] = destino.get("comp", 0) + origem.get("comp", 0)
    v = destino.setdefault("votos", {})
    for k, n in origem["votos"].items():
        v[k] = v.get(k, 0) + n


def decidir(cargo: str, por_turno: dict, vagas_sen: int) -> dict:
    """por_turno = {1: {"votos": {...}}, 2: {...}} para UM escopo."""
    t1 = por_turno.get(1, {}).get("votos", {})
    if cargo == "5":
        return {"eleitos": ranking(t1)[:vagas_sen], "turno": 1, "situacao": "eleito(s) por maioria simples"}
    t2 = por_turno.get(2, {}).get("votos", {})
    if validos(t2):
        return {"eleitos": ranking(t2)[:1], "turno": 2, "situacao": "eleito no 2º turno"}
    r = ranking(t1)
    if not r:
        return {"eleitos": [], "turno": None, "situacao": "sem dados"}
    total = sum(validos(t1).values())
    if t1[r[0]] * 2 > total:
        return {"eleitos": r[:1], "turno": 1, "situacao": "eleito no 1º turno"}
    return {"eleitos": [], "finalistas": r[:2], "turno": 2,
            "situacao": "foi ao 2º turno (dados do 2º turno ainda não carregados)"}


def perfil_brasil(pasta: Path):
    """Soma os perfis de presidente de todos os estados em perfil/BR.json.
    As categorias podem variar entre estados, então a soma é feita pelo rótulo."""
    arqs = [a for a in sorted(pasta.glob("*.json")) if a.stem != "BR"]
    if not arqs:
        return
    dims, lugar, cands = {}, {}, {}
    for a in arqs:
        p = json.loads(a.read_text(encoding="utf-8"))
        for d in p["dims"]:
            alvo = dims.setdefault(d["id"], {"id": d["id"], "nome": d["nome"], "cats": [], "idades": {}})
            for i, c in enumerate(d["cats"]):
                if c not in alvo["cats"]:
                    alvo["cats"].append(c)
                if "idades" in d:
                    alvo["idades"][c] = d["idades"][i]

        def acumula(dest, arr):
            for d in p["dims"]:
                for i, c in enumerate(d["cats"]):
                    dest[(d["id"], c)] = dest.get((d["id"], c), 0) + arr[d["ini"] + i]
        if p["uf"]["lugar"]:
            acumula(lugar, p["uf"]["lugar"])
        for nr, arr in p["uf"]["c"].get("1", {}).items():
            acumula(cands.setdefault(nr, {}), arr)

    lista, ini = [], 0
    for d in dims.values():
        if d["id"] == "idade":
            d["cats"].sort(key=lambda c: d["idades"].get(c) or 999)
        n = len(d["cats"])
        item = {"id": d["id"], "nome": d["nome"], "cats": d["cats"], "ini": ini, "fim": ini + n,
                "ni": [i for i, c in enumerate(d["cats"]) if re.search(r"n[ãa]o informad|inv[áa]lid", c, re.I)]}
        if d["id"] == "idade":
            item["idades"] = [d["idades"].get(c) for c in d["cats"]]
        lista.append(item)
        ini += n

    def vetor(acc):
        return [acc.get((d["id"], c), 0) for d in lista for c in d["cats"]]
    out = {"dims": lista, "uf": {"lugar": vetor(lugar), "c": {"1": {nr: vetor(a) for nr, a in cands.items()}}},
           "municipios": {}}
    (pasta / "BR.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"OK: {pasta / 'BR.json'} ({len(arqs)} estados)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ano", type=int, default=2026)
    ap.add_argument("--dados", type=Path, default=Path("data"))
    args = ap.parse_args()

    pasta_ano = args.dados / str(args.ano)
    tse_ibge = {}
    arq_map = args.dados / "geo" / "tse_ibge.json"
    if arq_map.exists():
        tse_ibge = json.loads(arq_map.read_text(encoding="utf-8"))
    else:
        print("AVISO: data/geo/tse_ibge.json não existe — rode scripts/gerar_geo.py antes")

    resumo = {
        "ano": args.ano, "turnos": [], "cargos": {}, "escopo": ESCOPO,
        "vagas": {"1": 1, "3": 1, "5": VAGAS_SENADO.get(args.ano, 1)},
        "nomesUF": NOME_UF,
        "ufs": {},          # UF -> {turno: {cargo: {aptos, comp, votos}}}
        "brasil": {},       # turno -> {cargo: {...}}  (só presidente faz sentido)
        "candidatos": {},   # cargo -> escopo("BR"|UF) -> nr -> [nome, partido]
        "resultado": {},    # cargo -> escopo -> {eleitos, turno, situacao}
    }
    sem_ibge = []

    for pasta_t in sorted(pasta_ano.glob("[12]t")):
        turno = int(pasta_t.name[0])
        resumo["turnos"].append(turno)
        for arq in sorted(pasta_t.glob("*.json")):
            d = json.loads(arq.read_text(encoding="utf-8"))
            uf = d["uf"]
            # código IBGE em cada município (ZZ = exterior não tem)
            mudou = False
            for cd, m in d["municipios"].items():
                ibge = tse_ibge.get(str(int(cd)))
                if ibge and m.get("ibge") != ibge:
                    m["ibge"] = ibge
                    mudou = True
                elif not ibge and uf != "ZZ":
                    sem_ibge.append(f"{uf} {cd} {m['nome']}")

            # limpa nomes de cargo vazios/NaN (ex.: exterior de 2014) e regrava o arquivo do estado
            limpos = {c: (n if isinstance(n, str) and n == n and n.strip() else NOMES_CARGOS.get(c, f"Cargo {c}"))
                      for c, n in d["cargos"].items()}
            if limpos != d["cargos"]:
                d["cargos"] = limpos
                mudou = True
            resumo["cargos"].update(limpos)
            for cands in d["candidatos"].values():   # nome/partido NaN -> texto vazio
                for nr, (nome, partido) in list(cands.items()):
                    ok = [x if isinstance(x, str) else "" for x in (nome, partido)]
                    if ok != [nome, partido]:
                        cands[nr] = ok
                        mudou = True
            if mudou:
                arq.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            # deputados ficam só no arquivo do estado (são milhares de nomes)
            resumo["ufs"].setdefault(uf, {})[turno] = {c: t for c, t in d["total"].items() if c in ESCOPO}
            for cargo, cands in d["candidatos"].items():
                if cargo not in ESCOPO:
                    continue
                escopo = "BR" if ESCOPO.get(cargo) == "BR" else uf
                resumo["candidatos"].setdefault(cargo, {}).setdefault(escopo, {}).update(cands)
            for cargo, tot in d["total"].items():
                if ESCOPO.get(cargo) == "BR":
                    somar(resumo["brasil"].setdefault(turno, {}).setdefault(cargo, {}), tot)

    if not resumo["turnos"]:  # ex.: ano municipal, ou boletins ainda não baixados — não é erro
        print(f"Nada em {pasta_ano}/1t ou 2t — resumo de {args.ano} não gerado")
        return

    for cargo in resumo["cargos"]:
        if cargo not in ESCOPO:
            continue  # deputados: só "mais votado", sem resultado real
        if ESCOPO[cargo] == "BR":
            alvos = {"BR": {t: v[cargo] for t, v in resumo["brasil"].items() if cargo in v}}
        else:
            alvos = {uf: {t: v[cargo] for t, v in por_t.items() if cargo in v}
                     for uf, por_t in resumo["ufs"].items() if uf != "ZZ"}
        resumo["resultado"][cargo] = {
            esc: decidir(cargo, pt, resumo["vagas"]["5"]) for esc, pt in alvos.items() if pt
        }

    # Se já existe a lista oficial de candidatos (scripts/candidatos.py), a situação
    # "Eleito" do TSE prevalece sobre o cálculo acima.
    arq_cand = args.dados / "candidatos" / f"{args.ano}.json"
    if arq_cand.exists():
        oficiais = json.loads(arq_cand.read_text(encoding="utf-8"))
        for cargo in ESCOPO:
            for esc, cands in oficiais.get(cargo, {}).items():
                eleitos = [nr for nr, c in cands.items() if c.get("sit", "").lower().startswith("eleito")]
                if eleitos:
                    r = resumo["resultado"].setdefault(cargo, {}).setdefault(esc, {})
                    r.update({"eleitos": eleitos, "situacao": "eleito (resultado oficial do TSE)"})
                    r.pop("finalistas", None)

    for turno in resumo["turnos"]:
        perfil_brasil(pasta_ano / f"{turno}t" / "perfil")

    (pasta_ano / "resumo.json").write_text(
        json.dumps(resumo, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    print(f"OK: {pasta_ano / 'resumo.json'}  turnos={resumo['turnos']}  ufs={len(resumo['ufs'])}")

    # índice de anos disponíveis (o HTML lê este arquivo primeiro)
    indice_arq = args.dados / "indice.json"
    indice = json.loads(indice_arq.read_text()) if indice_arq.exists() else {"anos": []}
    indice["anos"] = sorted(set(indice["anos"]) | {args.ano}, reverse=True)
    indice_arq.write_text(json.dumps(indice), encoding="utf-8")

    if sem_ibge:
        print(f"AVISO: {len(sem_ibge)} município(s) sem código IBGE (não vão aparecer no mapa):")
        for s in sem_ibge[:20]:
            print("   ", s)


if __name__ == "__main__":
    main()
