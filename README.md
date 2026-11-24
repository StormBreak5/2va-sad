# Chuva × Dengue — Goiás (2023 a 2025)

Script em Python que cruza os dados horários de chuva das estações automáticas do
**INMET** com as notificações de dengue do **SINAN** e gera gráficos, mapas de
calor e um mapa interativo para comparar as duas coisas no tempo e no espaço.

## Como rodar

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python analise_chuva_dengue.py --abrir
```

Leva uns 10 segundos. Tudo vai para a pasta `resultados/`; o ponto de entrada é
`resultados/relatorio.html`.

| Opção | O que faz |
|---|---|
| `--criterio provaveis` | (padrão) casos prováveis = todas as notificações menos as descartadas, como no boletim do Ministério da Saúde |
| `--criterio confirmados` | só `CLASSI_FIN` 10, 11 ou 12 (dengue, com sinais de alarme, grave) |
| `--sem-mapas` | não acessa a internet (pula IBGE): sem mapas e sem incidência por 100 mil hab. |
| `--dados PASTA` / `--saida PASTA` | onde estão os CSVs / onde gravar os resultados |
| `--mostrar` | abre os gráficos em janelas do matplotlib |
| `--abrir` | abre o relatório no navegador ao final |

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
