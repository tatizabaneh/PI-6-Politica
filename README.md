# Mapa das Eleições — o que cada lugar votou × quem realmente ganhou

Mapa interativo (estilo politicometro) com os Boletins de Urna do TSE.
Para cada estado/município e cada cargo (Presidente, Governador, Senador) mostra
o **mais votado ali** ao lado de **quem foi eleito de verdade** (Brasil para
presidente, estado para governador e senador) e se os dois coincidem.

## Como os dados ficam pequenos

Os boletins de urna brutos passam de 10 GB (só o DF tem 550 MB de CSV) e não
cabem no GitHub (limite de 100 MB por arquivo). Por isso o pipeline:

1. baixa **um estado por vez** pela API do portal de dados abertos (sem clicar link por link);
2. lê o CSV **direto de dentro do zip**, em pedaços;
3. soma os votos por **município × cargo × candidato**;
4. salva um JSON pequeno (o DF, 1 município, vira ~2 KB; SP, com 645, fica em algumas centenas de KB) e **apaga o zip**.

Só os JSONs agregados vão para o repositório.

```
index.html                         o mapa (Leaflet, sem build)
data/indice.json                   anos disponíveis
data/<ano>/resumo.json             totais por estado + vencedores calculados
data/<ano>/<1t|2t>/<UF>.json       votos por município
data/geo/                          malhas do IBGE + tabela de códigos TSE -> IBGE
scripts/baixar_e_processar.py      baixa e agrega (um estado por vez)
scripts/processar.py               agrega um zip que você já tem
scripts/gerar_geo.py               baixa as malhas do IBGE (uma vez)
scripts/gerar_resumo.py            junta tudo e decide quem ganhou
.github/workflows/atualizar-dados.yml   roda tudo nos servidores do GitHub
```

## Opção A — tudo pelo GitHub (não usa seu computador)

1. Crie um repositório e suba estes arquivos.
2. **Settings → Actions → General → Workflow permissions →** marque *Read and write permissions*.
3. Aba **Actions → Atualizar dados do TSE → Run workflow**.
   Para testar, rode primeiro com `ufs = DF,GO`; depois deixe vazio para todos os estados + exterior (ZZ).
4. **Settings → Pages →** *Deploy from a branch*, `main`, pasta `/ (root)`.
   O mapa fica em `https://SEU_USUARIO.github.io/SEU_REPO/`.

Quando o TSE publicar o 2º turno, rode o workflow de novo: ele pula o que já
foi processado e só baixa o que é novo.

## Opção B — no seu computador

```bash
pip install -r scripts/requirements.txt
python scripts/gerar_geo.py                          # uma vez
python scripts/baixar_e_processar.py --ufs DF,GO     # ou sem --ufs para todos
python scripts/gerar_resumo.py --ano 2026
python -m http.server 8000                           # abra http://localhost:8000
```

Um zip que você já baixou: `python scripts/processar.py bweb_1t_DF_051020261403.zip`.
Ver o que existe sem baixar: `python scripts/baixar_e_processar.py --listar`.

> Abrir o `index.html` com duplo clique (file://) não funciona: o navegador bloqueia
> a leitura dos JSONs. Use o GitHub Pages ou o `http.server`.

## Ler os dados de outro lugar

No topo do `<script>` do `index.html`, `CONFIG.DATA_BASE` diz de onde vêm os JSONs:

- `"./data"` — mesmo repositório publicado no GitHub Pages;
- `"https://raw.githubusercontent.com/SEU_USUARIO/SEU_REPO/main/data"` — direto do repositório;
- `"https://cdn.jsdelivr.net/gh/SEU_USUARIO/SEU_REPO@main/data"` — via CDN (mais rápido, cache de ~12 h).

Ou sem editar nada: `index.html?dados=https://...`.

## Regras do "resultado real" (`gerar_resumo.py`)

| Cargo | Onde é decidido | Regra |
|---|---|---|
| Presidente | Brasil (inclui exterior) | 2º turno se existir; senão >50% dos válidos no 1º |
| Governador | Estado | igual ao presidente |
| Senador | Estado | maioria simples, **2 vagas em 2026** (1 em 2022) |

Se só o 1º turno estiver carregado e ninguém passou de 50%, aparece "foi ao 2º turno"
com os dois finalistas. Deputados são eleitos por quociente eleitoral, então não entram
nessa comparação (dá para agregá-los com `--cargos 1,3,5,6,7,8`, mas o mapa só mostra os majoritários).

## Alterar os dados

- **Corrigir algo à mão:** edite o JSON em `data/<ano>/<turno>t/<UF>.json` e rode
  `python scripts/gerar_resumo.py --ano <ano>` para recalcular totais e vencedores.
- **Mudar a agregação** (outros cargos, outro nível): ajuste `processar.py` e rode o
  workflow com *refazer* marcado.
- **Nível escola/local de votação:** o boletim traz `NR_LOCAL_VOTACAO`, mas não o nome
  da escola; o nome vem do dataset "Eleitorado — Locais de votação" do mesmo portal.
  O perfil do eleitor (idade, escolaridade etc.) não está no boletim de urna; está no
  dataset "Perfil do eleitorado por seção".

Fontes: TSE — Portal de Dados Abertos (boletins de urna); IBGE — API de malhas;
tabela TSE↔IBGE: github.com/betafcc/Municipios-Brasileiros-TSE.
