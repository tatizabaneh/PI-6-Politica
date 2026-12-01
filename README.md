# Mapa das Eleições — o que cada lugar votou × quem realmente ganhou

Site estático (um `index.html`) com dados abertos do TSE, da Câmara e do Senado.

**Aba "Mapa da eleição"** — para Brasil, estado ou município:
- o mais votado ali × quem foi eleito de verdade (presidente, governador, senador), com fotos;
- votação detalhada, deputados mais votados e bancada eleita;
- **eleitor padrão**: perfil de quem votou ali (gênero, idade, escolaridade, cor/raça) e o perfil
  **estimado** dos eleitores de cada candidato;
- representação em exercício: Câmara e Senado (Brasil), senadores/deputados/assembleia (estado),
  prefeito e câmara municipal (cidade).

**Aba "Quem me representa"** — digite uma cidade e veja presidente, governador, prefeito,
senadores, deputados federais e estaduais e vereadores em exercício, e os eleitos na eleição do mapa.

## De onde vem cada coisa

| Informação | Fonte | Script |
|---|---|---|
| Votos por seção | TSE — Resultados › Boletim de urna (2018+) ou Votação por seção eleitoral (2014) | `baixar_e_processar.py` |
| Perfil do eleitorado por seção | TSE — Eleitorado › Perfil do eleitorado por seção | `baixar_e_processar.py` |
| Candidatos, eleitos e fotos (cada eleição geral do mapa + 2024) | TSE — Candidatos | `candidatos.py` |
| Deputados federais em exercício | API da Câmara (`/api/v2/deputados`) | `representantes.py` |
| Senadores em exercício | API do Senado (`/senador/lista/atual`) | `representantes.py` |
| Contornos e códigos de município | IBGE (malhas) + tabela TSE↔IBGE | `gerar_geo.py` |

Quem está no cargo **hoje** (nov/2026): presidente, governadores e deputados estaduais eleitos em
**2022**; prefeitos e vereadores eleitos em **2024**; deputados federais e senadores pelas APIs.
Os eleitos em 2026 tomam posse em 2027 e aparecem separados. Substituições (vice que assumiu,
suplente) e trocas de partido depois da eleição não aparecem nos dados do TSE.

## Como é estimado o "eleitor padrão" de um candidato

O voto é secreto: ninguém sabe quem votou em quem. Mas sabemos, **para cada seção**, o perfil
de quem está inscrito nela (TSE) e quantos votos cada candidato teve nela (boletim de urna).
O perfil estimado dos eleitores do candidato X é a média dos perfis das seções, ponderada pelos
votos de X em cada seção (seções agregadas na mesma urna são somadas). Isso é uma *inferência
ecológica*: mostra tendências (X foi melhor em seções mais jovens), não o voto de indivíduos.
Dentro de uma cidade pequena as seções se parecem, então as diferenças entre candidatos ficam
pequenas; elas aparecem mais no estado e no Brasil.

Cor/raça só passou a ser coletada recentemente e grande parte do eleitorado ainda aparece como
"não informado"; o site mostra a porcentagem informada.

## Várias eleições (2014, 2018, 2022, 2026)

Rode o workflow uma vez para cada ano (campo **ano**). Cada execução baixa os boletins
daquele ano e, se ainda não existirem, os candidatos e as fotos dele. O seletor "Ano" do
site passa a mostrar todos os anos processados. Para anos antigos, o perfil do eleitorado por
seção pode não existir (aí o "eleitor padrão" fica indisponível) e cor/raça só existe a partir de 2024.

## Rodar pelo GitHub Actions

1. *Settings → Actions → General → Workflow permissions →* **Read and write permissions**.
2. *Actions → Atualizar dados do TSE → Run workflow*. Opções:
   - **ufs**: vazio = todos os estados + exterior (`ZZ`); para testar, `DF,GO`;
   - **boletins**: baixa boletins de urna + perfil do eleitorado;
   - **candidatos**: atualiza candidatos/eleitos/fotos de 2022, 2024 e do ano (roda sozinho na 1ª vez);
   - **refazer**: reprocessa o que já existe.
3. *Settings → Pages →* branch `main`, pasta `/ (root)`.

Estados já processados são pulados. Um estado processado no formato antigo (sem perfil) é
refeito automaticamente. Se a execução passar do limite de 6 h do GitHub, rode em lotes
(ex.: `SP` sozinho, depois `MG,RJ,BA`, depois o resto).

## Rodar no computador

```bash
pip install -r scripts/requirements.txt
python scripts/gerar_geo.py                 # uma vez (malhas + índice de cidades)
python scripts/representantes.py            # Câmara e Senado
python scripts/candidatos.py                # candidatos/eleitos/fotos 2022, 2024, 2026
python scripts/baixar_e_processar.py --ufs DF,GO
python scripts/gerar_resumo.py --ano 2026
python -m http.server 8000                  # abra http://localhost:8000
```

## Arquivos gerados

```
data/indice.json                         anos disponíveis
data/<ano>/resumo.json                   totais por estado + vencedores
data/<ano>/<1t|2t>/<UF>.json             votos por município (majoritários + top 10 deputados)
data/<ano>/<1t|2t>/perfil/<UF>.json      perfil de quem votou + estimativa por candidato
data/<ano>/<1t|2t>/perfil/BR.json        idem, Brasil (presidente)
data/candidatos/<ano>.json               candidatos/eleitos das eleições gerais
data/candidatos/2024/<UF>.json           prefeitos e vereadores eleitos
data/fotos/<ano>/<id>.jpg                fotos reduzidas
data/representantes/camara.json|senado.json
data/geo/...                             malhas, tabela TSE↔IBGE, índice de cidades
```

## Alterar os dados

Edite o JSON e rode `python scripts/gerar_resumo.py --ano <ano>` para recalcular totais e
vencedores. Os limites (deputados por cidade, candidatos com perfil por cidade) ficam no topo de
`scripts/processar.py`.
