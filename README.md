# Chuva × Dengue — Goiás (2023 a 2025)

Dois scripts em Python sobre os dados horários das estações automáticas do
**INMET** e as notificações de dengue do **SINAN**:

| Script | Análise | Relatórios gerados |
|---|---|---|
| `analise_chuva_dengue.py` | **descritiva**: gráficos, mapas de calor e mapa interativo comparando chuva e casos | `resultados/relatorio.html` · `relatorios_pdf/relatorio_descritivo.pdf` · `relatorios_docx/relatorio_descritivo.docx` |
| `analise_preditiva.py` | **preditiva**: modelo que prevê os casos das próximas semanas por município e mede quanto a chuva ajuda | `resultados/preditiva/relatorio_preditivo.html` · `relatorios_pdf/relatorio_preditivo.pdf` · `relatorios_docx/relatorio_preditivo.docx` |

A análise preditiva reaproveita as funções de leitura da descritiva e está
documentada na seção [Análise preditiva](#análise-preditiva) mais abaixo.

### Relatórios em HTML, PDF e Word

Cada script gera o relatório nos três formatos a partir do mesmo conteúdo
(`relatorio.py`), então eles têm sempre os mesmos números, textos e gráficos,
na mesma ordem e com o mesmo visual de cartões:

- **HTML** (`resultados/`): para navegar; inclui o mapa interativo embutido e
  links para o PDF e o Word.
- **PDF** (`relatorios_pdf/`, A4): para imprimir ou enviar; usa os mesmos
  gráficos estáticos (PNG), indica onde está o mapa interativo e numera as
  páginas.
- **Word** (`relatorios_docx/`, A4): mesmo conteúdo e visual do PDF, mas
  editável — dá para acrescentar texto, trocar títulos ou copiar tabelas para
  outro documento. Os cartões são tabelas de uma célula, as listas usam o estilo
  de lista do Word e o rodapé tem "página X de Y" (campos atualizados pelo Word).

As pastas `relatorios_pdf/` e `relatorios_docx/` ficam fora do git
(`.gitignore`). Se um PDF ou DOCX estiver aberto num programa que bloqueia o
arquivo, o script avisa e mantém a versão anterior.

## Análise descritiva — como rodar

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python analise_chuva_dengue.py --abrir
```

Leva uns 10 segundos. Tudo vai para a pasta `resultados/`; o ponto de entrada é
`resultados/relatorio.html`; as versões em PDF e Word ficam em
`relatorios_pdf/relatorio_descritivo.pdf` e `relatorios_docx/relatorio_descritivo.docx`.

| Opção | O que faz |
|---|---|
| `--criterio provaveis` | (padrão) casos prováveis = todas as notificações menos as descartadas, como no boletim do Ministério da Saúde |
| `--criterio confirmados` | só `CLASSI_FIN` 10, 11 ou 12 (dengue, com sinais de alarme, grave) |
| `--sem-mapas` | não acessa a internet (pula IBGE): sem mapas e sem incidência por 100 mil hab. |
| `--dados PASTA` / `--saida PASTA` | onde estão os CSVs / onde gravar os resultados |
| `--mostrar` | abre os gráficos em janelas do matplotlib |
| `--abrir` | abre o relatório no navegador ao final |
| `--pasta-pdf PASTA` | onde gravar o PDF (padrão: `relatorios_pdf/`) |
| `--pasta-docx PASTA` | onde gravar o Word (padrão: `relatorios_docx/`) |

### Arquivos de entrada (na mesma pasta do script)

- `INMET_GO_{2023,2024,2025}_UNIFICADO.csv` — dados horários, separador `;`, decimal `,`
- `dengue-go{2023,2024,2025}.csv` — microdados do SINAN (agravo A90)
- `dados_ibge/` — criada automaticamente: malha municipal, contorno do estado e
  população (Censo 2022) baixados da API pública do IBGE na primeira execução e
  reaproveitados depois (funciona offline a partir daí)

## O que é gerado

`resultados/graficos/`

| Arquivo | Conteúdo |
|---|---|
| `01_series_mensais_chuva_dengue.png` | chuva média mensal e casos por mês, em painéis alinhados no tempo |
| `02_series_semanais_defasagem.png` | série semanal; no painel de baixo a chuva é deslocada pela defasagem de maior correlação |
| `03_mapa_calor_mes_ano.png` | mapa de calor mês × ano para chuva e para dengue, lado a lado |
| `04_mapa_calor_chuva_estacoes.png` | chuva mensal por estação (norte → sul), com as falhas de medição em cinza |
| `05_mapa_calor_dengue_municipios.png` | incidência mensal nos 20 municípios com mais casos |
| `06_correlacao_defasagem.png` | correlação chuva × casos para defasagens de 0 a 12 semanas |
| `07_correlacao_regional.png` | a mesma correlação por região (municípios ligados à estação mais próxima) |
| `08_dispersao_chuva_casos.png` | cada mês como um ponto: chuva de *k* meses antes × casos |
| `09_mapas_chuva_dengue_por_ano.png` | mapas: chuva anual interpolada (em cima) e incidência por município (embaixo) |

`resultados/mapa_interativo.html` — dois mapas sincronizados (chuva à esquerda,
dengue à direita). Troque o ano no controle de camadas; passe o mouse num
município para ver casos, incidência e a chuva da estação do INMET mais próxima.
Também há uma camada de "mapa de calor de casos" por ano.

`resultados/tabelas/` — todos os números em CSV (`;` e vírgula decimal, abre direto no Excel):
séries mensal e semanal do estado, correlações, resumo anual, chuva mensal por
estação, cadastro das estações com total anual, casos e incidência por município.

## Metodologia

**Chuva (INMET)**
1. Horário UTC convertido para o horário local (UTC−3) antes de montar os dias.
2. Leituras negativas (ex.: −9999) ou acima de 150 mm/h são descartadas.
3. Um dia só é válido com pelo menos 20 das 24 leituras horárias.
4. Mês válido: ≥ 80% dos dias com dado. O total do período é *média dos dias
   válidos × nº de dias*, o que corrige pequenas falhas.
5. Chuva do estado = média, dia a dia, das estações que mediram naquele dia.
6. Total anual por estação (usado nos mapas): meses sem dado são preenchidos
   com a média do estado, mas só se esses meses somarem até 10% da chuva do
   ano — ou seja, falhas na seca são toleradas e falhas no período chuvoso
   tiram a estação daquele ano.
7. A superfície de chuva nos mapas é interpolada por IDW (inverso do quadrado
   da distância) a partir das estações válidas no ano.

**Dengue (SINAN)**
- Data = `DT_SIN_PRI` (início dos sintomas), que é a mais próxima do momento da
  infecção; local = `ID_MN_RESI` (município de residência).
- Semana epidemiológica = domingo a sábado; semanas incompletas nas pontas da
  série são descartadas (vale também para a chuva).
- Incidência = casos / população do Censo 2022 × 100 mil. Faixas do mapa:
  até 100 (baixa), 100–300 (média), acima de 300 (alta), com subdivisões acima
  de 300 por causa da epidemia de 2024.

**Cruzamento**
- Correlação de Spearman entre a chuva de *k* períodos atrás e os casos do
  período atual, para *k* = 0 a 12 semanas e 0 a 3 meses.
- Regional: cada município é ligado à estação mais próxima com boa cobertura
  (≥ 80% das semanas válidas); regiões com menos de 300 casos ficam de fora.

## Resultado com os dados atuais (casos prováveis)

| Ano | Casos | Chuva no ano (média das estações) | Pico da chuva | Pico de casos |
|---|---|---|---|---|
| 2023 | 71.567 | 1.164 mm | jan/23 | mar/23 |
| 2024 | 334.713 | 1.510 mm | mar/24 | mar/24 |
| 2025 | 104.282 | 1.181 mm | jan/25 | mai/25 |

A correlação entre chuva e casos é máxima com **8 semanas** de defasagem
(Spearman ρ = 0,74) e, na escala mensal, com **2 meses** (ρ = 0,80).

## Limitações

- Várias estações têm muitas falhas (Silvânia, Paraúna, Itapaci, Luziânia e
  Goianésia têm menos de 50% dos dias com dado). O gráfico 04 mostra onde estão as falhas, e
  alguns totais anuais baixos (ex.: Goianésia e Cristalina em 2024) podem ser
  problema do sensor, não seca real.
- Correlação não é causalidade: chuva e dengue têm o mesmo ciclo sazonal, e
  temperatura, sorotipo circulante e imunidade da população também mudam o
  tamanho de cada epidemia. A de 2024, por exemplo, foi muito maior do que a
  chuva sozinha explicaria.
- A população é a do Censo 2022 para os três anos.

---

# Análise preditiva

`analise_preditiva.py` prevê o número de casos de dengue de **1 a 8 semanas à
frente**, por município, e responde três perguntas: dá para prever? a chuva
ajuda? quantos casos e onde nas próximas semanas?

```powershell
.\.venv\Scripts\python analise_preditiva.py --abrir
```

Leva uns 2 minutos (a maior parte é a validação). Precisa ter rodado a
descritiva uma vez com internet, para existir a pasta `dados_ibge/`. Aceita
`--criterio`, `--dados`, `--saida`, `--abrir`, `--pasta-pdf` e `--pasta-docx`, como
a descritiva. O PDF vai para `relatorios_pdf/relatorio_preditivo.pdf` e o Word para
`relatorios_docx/relatorio_preditivo.docx`.

## Como funciona

1. **Base**: uma linha por município × semana epidemiológica × antecedência
   (1 a 8 semanas), ~285 mil linhas. Chuva, temperatura e umidade das estações do
   INMET são interpoladas dia a dia (IDW) para o centróide de cada município.
2. **Variáveis** (todas conhecidas no fim da semana em que a previsão é feita):
   incidência recente do município e do estado, chuva / temperatura / umidade
   em janelas de 0–3, 4–7 e 8–11 semanas atrás, época do ano da semana prevista,
   população, localização e a antecedência.
3. **Alvo**: quanto os casos do município vão crescer ou cair em relação ao
   nível recente dele (média das últimas 4 semanas, suavizada pela taxa do
   estado). Prever a variação, e não o número em si, permite que o que o modelo
   aprendeu em 2023 (ano fraco) continue valendo em 2024 (epidemia).
4. **Modelos**: gradient boosting e regressão de Poisson (ambos com perda de
   Poisson), cada um com três conjuntos de variáveis (sem clima, com chuva, com
   clima completo), contra duas referências ingênuas: *persistência* (a semana
   que vem igual à atual) e *mesma semana do ano anterior*.
5. **Validação walk-forward**: de 2024 a 2025, a cada 13 semanas o modelo é
   re-treinado só com o passado e prevê as 13 semanas seguintes. Nenhuma
   informação do futuro entra no treino.
6. **Previsão final**: o melhor modelo (menor erro com 4 semanas de
   antecedência) é treinado com todos os dados e prevê as 8 semanas seguintes à
   última semana completa. O intervalo de 80% vem dos erros que esse mesmo
   modelo cometeu no walk-forward, para cada antecedência.

## O que é gerado (`resultados/preditiva/`)

| Arquivo | Conteúdo |
|---|---|
| `relatorio_preditivo.html` | resumo, conclusões, previsão semanal, ranking de municípios, mapa e gráficos |
| `mapa_previsao.html` | mapa interativo: casos recentes, previsão e variação por município |
| `graficos/p01_comparacao_modelos.png` | erro de cada modelo por antecedência |
| `graficos/p02_ganho_do_clima.png` | erro sem clima × com chuva × com clima completo |
| `graficos/p03_observado_vs_previsto.png` | casos observados × previstos no teste (1, 4 e 8 semanas) |
| `graficos/p04_importancia_variaveis.png` | importância por permutação de cada grupo de variáveis |
| `graficos/p05_previsao_proximas_semanas.png` | histórico recente e previsão com intervalo de 80% |
| `graficos/p06_mapa_previsao_municipios.png` | incidência das últimas 4 semanas × prevista para as próximas 4 |
| `tabelas/*.csv` | métricas, backtest, importância, previsão do estado e por município |

## Resultados com os dados atuais

Erro médio do total semanal de casos do estado no teste 2024–2025 (% dos casos
da semana; menor é melhor):

| Antecedência | Persistência | Gradient boosting sem clima | com chuva | com clima completo |
|---|---|---|---|---|
| 1 semana | **12,6%** | 23,9% | 19,4% | 15,9% |
| 2 semanas | 21,9% | 27,8% | 23,7% | **21,3%** |
| 4 semanas | 38,6% | 41,1% | 37,0% | **32,7%** |
| 8 semanas | 69,6% | 63,9% | 58,6% | **54,1%** |

- O modelo supera a persistência a partir de 2 semanas de antecedência. Para a
  semana seguinte, repetir o número atual ainda é melhor.
- **A chuva melhora a previsão em todas as antecedências** (com 4 semanas, o
  erro cai de 41% para 37%), e temperatura + umidade melhoram mais um pouco (33%).
- A regressão de Poisson (linear) fica atrás da persistência: a relação entre
  clima, época do ano e casos não é linear.
- Previsão a partir da semana de 21/12/2025: ~11,9 mil casos nas 4 semanas
  seguintes (intervalo de 80%: 7,2 a 17,2 mil), contra 4,9 mil nas 4 anteriores,
  ou seja, início da temporada de 2026.

## Limitações da previsão

- Só 3 anos de dados. No começo de 2024 o modelo só tinha visto 2023 e
  subestimou a epidemia; no começo de 2025, depois de ver 2024, superestimou.
  Mais anos de histórico são o que mais melhoraria o modelo.
- "Época do ano" é o grupo de variáveis mais importante: com poucas temporadas,
  parte do que o modelo aprende é o calendário típico.
- Em uso real, as últimas semanas ainda estão incompletas por atraso de
  notificação; aqui o modelo foi testado com os dados já consolidados.
- Sorotipo circulante e imunidade da população não estão no modelo.
