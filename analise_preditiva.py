#!/usr/bin/env python
"""
Análise preditiva: previsão semanal de casos de dengue por município — Goiás
=============================================================================

Continuação de analise_chuva_dengue.py (descritiva). Responde a três perguntas:
  1. Dá para prever os casos de dengue das próximas semanas?
  2. A chuva (e o resto do clima) melhora essa previsão?
  3. Quantos casos, e onde, são esperados nas próximas semanas?

Como funciona
  - Base: painel município × semana epidemiológica com casos, incidência e
    clima. Chuva, temperatura e umidade das estações do INMET são
    interpoladas dia a dia (IDW) para o centróide de cada município.
  - Variáveis, todas conhecidas no fim da semana t: incidência recente do
    município e do estado, chuva / temperatura / umidade em janelas de 0–3,
    4–7 e 8–11 semanas atrás, época do ano, população e localização.
  - Alvo: casos na semana t + h, h = 1 a 8 semanas à frente. Um único modelo
    atende todas as antecedências (h entra como variável), o que dá uma
    trajetória de previsão contínua e 8x mais exemplos de treino.
  - O modelo prevê quanto os casos vão crescer ou cair em relação ao nível
    recente de cada município (e não o nível em si), por isso funciona tanto
    em anos fracos quanto em anos de epidemia.
  - Modelos: regressão de Poisson (linear) e gradient boosting com perda de
    Poisson, comparados com duas referências ingênuas: persistência
    ("vai continuar igual") e a mesma semana do ano anterior.
  - Validação walk-forward: o modelo é treinado só com o passado e testado
    nas 13 semanas seguintes, avançando trimestre a trimestre de 2024 a 2025.
  - No final, o melhor modelo é treinado com tudo e prevê as próximas
    8 semanas, com intervalo de 80% calibrado pelos erros do walk-forward.

Uso (na pasta dos CSVs; leva ~2 minutos):
    python analise_preditiva.py
    python analise_preditiva.py --abrir       # abre o relatório no fim
"""
from __future__ import annotations

import argparse
import html
import sys
import time
import webbrowser
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.collections import PolyCollection
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.ticker import FuncFormatter
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import PoissonRegressor
from sklearn.metrics import mean_poisson_deviance
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import analise_chuva_dengue as desc
from analise_chuva_dengue import COR, fmt_compacto, fmt_num, rotulo_mes

# ----------------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------------
H_MAX = 8                          # o modelo prevê de 1 a H_MAX semanas à frente
HORIZONTES = (1, 2, 4, 8)          # antecedências mostradas na comparação de modelos
H_PRINCIPAL = 4                    # antecedência usada para escolher o modelo
SEMANAS_BLOCO = 13                 # re-treino trimestral no walk-forward
INICIO_TESTE = pd.Timestamp("2023-12-31")   # semana epidemiológica 1 de 2024
JANELAS = ((0, 3), (4, 7), (8, 11))         # janelas de clima (semanas antes de t)
PESO_ESTADO = 1.0                  # semanas "emprestadas" da taxa estadual no nível de referência
POP_MIN_RANKING = 20_000           # municípios considerados no ranking de prioridade
TOP_N = 10
SEMENTE = 42

VARS_CLIMA = {  # nome: (coluna INMET, agregação diária, mínimo válido, máximo válido)
    "chuva": (desc.COL_PREC, "sum", 0.0, desc.MAX_PREC_HORA),
    "temp": ("TEMPERATURA DO AR - BULBO SECO, HORARIA (°C)", "mean", -5.0, 50.0),
    "umid": ("UMIDADE RELATIVA DO AR, HORARIA (%)", "mean", 1.0, 100.0),
}

GRUPOS = {
    "Casos recentes no município": ["inc_sem0", "inc_sem1", "inc_media_0_3", "inc_media_4_7"],
    "Casos recentes no estado": ["estado_inc_0_3", "estado_tendencia"],
    "Época do ano": ["sazon_sen", "sazon_cos"],
    "População e localização": ["log_pop", "lat", "lon"],
    "Chuva": [f"chuva_{a}_{b}" for a, b in JANELAS],
    "Temperatura": [f"temp_{a}_{b}" for a, b in JANELAS],
    "Umidade": [f"umid_{a}_{b}" for a, b in JANELAS],
}
GRUPOS_CLIMA = ("Chuva", "Temperatura", "Umidade")
# Um único modelo serve a todas as antecedências: "antecedencia" (h) entra como variável.
_BASE = ["antecedencia"] + [c for g in GRUPOS if g not in GRUPOS_CLIMA for c in GRUPOS[g]]
CONJUNTOS = {
    "sem clima": _BASE,
    "com chuva": _BASE + GRUPOS["Chuva"],
    "clima completo": _BASE + GRUPOS["Chuva"] + GRUPOS["Temperatura"] + GRUPOS["Umidade"],
}
TODAS = CONJUNTOS["clima completo"]

MODELOS = {
    "Regressão de Poisson": lambda: make_pipeline(
        StandardScaler(), PoissonRegressor(alpha=0.1, max_iter=3000)),
    "Gradient boosting": lambda: HistGradientBoostingRegressor(
        loss="poisson", learning_rate=0.05, max_iter=250, max_leaf_nodes=31,
        min_samples_leaf=50, l2_regularization=1.0, random_state=SEMENTE),
}
REF_PERSISTENCIA = "Persistência"
REF_SAZONAL = "Mesma semana do ano anterior"

COR_MODELO = {"Gradient boosting": "#6250d6", "Regressão de Poisson": "#1baf7a",
              REF_PERSISTENCIA: "#898781", REF_SAZONAL: "#c3c2b7"}
MARCADOR_MODELO = {"Gradient boosting": "o", "Regressão de Poisson": "s", REF_PERSISTENCIA: "D", REF_SAZONAL: "v"}
COR_CONJUNTO = {"sem clima": "#c3c2b7", "com chuva": "#6da7ec", "clima completo": "#184f95"}
COR_PREV = "#6250d6"          # previsão do modelo (violeta); observado = laranja da dengue
COR_FAIXA = "#dcd8f7"

# Faixas de incidência em 4 semanas (casos / 100 mil hab.)
BINS_INC4 = [0, 10, 30, 60, 120, 250]


# ----------------------------------------------------------------------------
# 1. Clima por município
# ----------------------------------------------------------------------------
def carregar_clima(pasta: Path) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Valores diários por estação (dias × estações) de chuva (soma), temperatura e umidade (médias).
    Dia válido = pelo menos desc.MIN_HORAS_DIA leituras horárias válidas."""
    colunas = ["ESTACAO", "CODIGO (WMO)", "LATITUDE", "LONGITUDE", "Data", "Hora UTC"] + \
              [c for c, *_ in VARS_CLIMA.values()]
    partes = []
    for ano in desc.ANOS:
        arq = pasta / f"INMET_GO_{ano}_UNIFICADO.csv"
        if not arq.exists():
            sys.exit(f"Arquivo não encontrado: {arq}")
        print(f"   lendo {arq.name}")
        partes.append(pd.read_csv(arq, sep=";", decimal=",", encoding="utf-8-sig", usecols=colunas,
                                  low_memory=False))
    df = pd.concat(partes, ignore_index=True)
    hora = pd.to_numeric(df["Hora UTC"].astype(str).str.replace(r"\D", "", regex=True).str[:2],
                         errors="coerce").fillna(0)
    data = pd.to_datetime(df["Data"].astype(str).str.replace("-", "/"), format="%Y/%m/%d", errors="coerce")
    dia = (data + pd.to_timedelta(hora + desc.FUSO_HORAS, unit="h")).dt.normalize()
    dias = pd.date_range(desc.INICIO, desc.FIM, freq="D")

    diario = {}
    for nome, (col, agg, vmin, vmax) in VARS_CLIMA.items():
        v = pd.to_numeric(df[col], errors="coerce")
        v = v.where(v.between(vmin, vmax))
        g = v.groupby([df["CODIGO (WMO)"], dia])
        valor = (g.sum() if agg == "sum" else g.mean()).where(g.count() >= desc.MIN_HORAS_DIA)
        diario[nome] = valor.unstack(0).reindex(dias)
    est = df.groupby("CODIGO (WMO)").agg(nome=("ESTACAO", "last"), lat=("LATITUDE", "last"),
                                         lon=("LONGITUDE", "last"))
    est["nome"] = est["nome"].map(desc.nome_bonito)
    for nome, d in diario.items():
        print(f"   {nome:5s}: {d.notna().to_numpy().mean():.0%} dos dias-estação válidos")
    return diario, est


def distancias_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    la1, lo1 = np.radians(np.asarray(lat1))[:, None], np.radians(np.asarray(lon1))[:, None]
    la2, lo2 = np.radians(np.asarray(lat2))[None, :], np.radians(np.asarray(lon2))[None, :]
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def clima_por_municipio(diario: dict, est: pd.DataFrame, mun: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """IDW diário: cada município recebe a média das estações que mediram naquele dia,
    com peso 1/distância². Resultado: dias × municípios."""
    pesos = 1.0 / np.maximum(distancias_km(mun["lat"], mun["lon"], est["lat"], est["lon"]), 1.0) ** 2
    saida = {}
    for nome, d in diario.items():
        v = d.reindex(columns=est.index).to_numpy()
        ok = ~np.isnan(v)
        num = np.where(ok, v, 0.0) @ pesos.T
        den = ok.astype(float) @ pesos.T
        saida[nome] = pd.DataFrame(np.where(den > 0, num / np.where(den > 0, den, 1), np.nan),
                                   index=d.index, columns=mun.index)
    return saida


def para_semanas(diario_mun: pd.DataFrame, agg: str) -> pd.DataFrame:
    """Diário -> semana epidemiológica (só semanas completas). Chuva vira total da semana."""
    chave = desc.chave_periodo(diario_mun.index, "S")
    dias = pd.Series(1, index=diario_mun.index).groupby(chave).sum()
    media = diario_mun.groupby(chave).mean()
    semanal = media * 7 if agg == "sum" else media
    return semanal.loc[dias.index[dias.to_numpy() == 7]]


# ----------------------------------------------------------------------------
# 2. Painel município × semana
# ----------------------------------------------------------------------------
def _empilhar(df: pd.DataFrame) -> pd.Series:
    s = df.stack()
    s.index.names = ["semana", "cod_mun"]
    return s


def montar_painel(casos_sem: pd.DataFrame, clima_sem: dict, mun: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Variáveis explicativas na semana t (índice: semana t, município). Retorna (painel, incidência semanal)."""
    pop = mun["populacao"].astype(float)
    inc = casos_sem.div(pop, axis=1) * 1e5
    var = {"inc_sem0": np.log1p(inc), "inc_sem1": np.log1p(inc.shift(1))}
    media4 = inc.rolling(4).mean()
    var["inc_media_0_3"] = np.log1p(media4)
    var["inc_media_4_7"] = np.log1p(media4.shift(4))
    for nome, d in clima_sem.items():
        janela4 = d.rolling(4).sum() if VARS_CLIMA[nome][1] == "sum" else d.rolling(4).mean()
        for a, b in JANELAS:
            var[f"{nome}_{a}_{b}"] = janela4.shift(a)
    painel = pd.concat({k: _empilhar(v) for k, v in var.items()}, axis=1)

    estado_inc = casos_sem.sum(axis=1) / pop.sum() * 1e5
    estado4 = np.log1p(estado_inc.rolling(4).mean())
    semana = painel.index.get_level_values("semana")
    painel["estado_inc_0_3"] = estado4.reindex(semana).to_numpy()
    painel["estado_tendencia"] = (estado4 - estado4.shift(4)).reindex(semana).to_numpy()

    cod = painel.index.get_level_values("cod_mun")
    painel["pop"] = pop.reindex(cod).to_numpy()
    painel["log_pop"] = np.log(painel["pop"])
    painel["lat"] = mun["lat"].reindex(cod).to_numpy()
    painel["lon"] = mun["lon"].reindex(cod).to_numpy()
    painel["inc_atual"] = _empilhar(inc).reindex(painel.index).to_numpy()

    # Nível de referência de cada município: média das últimas 4 semanas, "puxada" para a
    # taxa do estado com o peso de PESO_ESTADO semanas (evita base zero em cidades pequenas).
    estado_media4 = estado_inc.rolling(4).mean()
    base = (media4 * 4 + PESO_ESTADO * estado_media4.to_numpy()[:, None]) / (4 + PESO_ESTADO)
    painel["base_inc"] = _empilhar(base).reindex(painel.index).to_numpy()
    return painel, inc


def montar_pilha(painel: pd.DataFrame, inc: pd.DataFrame, casos_sem: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por (semana de origem t, município, antecedência h), h = 1..H_MAX, com o alvo
    (casos e incidência em t + h), a época do ano da semana-alvo e a referência
    'mesma semana do ano anterior'. Linhas sem alguma variável explicativa são removidas.
    O alvo fica NaN quando t + h ainda não aconteceu (são as linhas da previsão final)."""
    partes = []
    for h in range(1, H_MAX + 1):
        d = painel.copy()
        d["antecedencia"] = h
        d["alvo"] = d.index.get_level_values("semana") + pd.Timedelta(weeks=h)
        d["y_inc"] = _empilhar(inc.shift(-h)).reindex(d.index).to_numpy()
        d["y_casos"] = _empilhar(casos_sem.shift(-h)).reindex(d.index).to_numpy()
        d["ref_sazonal"] = _empilhar(inc.shift(52 - h)).reindex(d.index).to_numpy()
        angulo = 2 * np.pi * pd.DatetimeIndex(d["alvo"]).day_of_year.to_numpy() / 365.25
        d["sazon_sen"], d["sazon_cos"] = np.sin(angulo), np.cos(angulo)
        partes.append(d)
    pilha = pd.concat(partes).set_index("antecedencia", drop=False, append=True)
    pilha.index.names = ["semana", "cod_mun", "h"]
    return pilha.dropna(subset=TODAS + ["base_inc"])


# ----------------------------------------------------------------------------
# 3. Modelos e validação walk-forward
# ----------------------------------------------------------------------------
def ajustar(modelo, X, y, peso):
    if hasattr(modelo, "steps"):
        return modelo.fit(X, y, **{f"{modelo.steps[-1][0]}__sample_weight": peso})
    return modelo.fit(X, y, sample_weight=peso)


def _alvo_e_peso(d: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """O modelo prevê a RAZÃO entre a incidência futura e o nível recente do município
    (quanto os casos vão crescer ou cair), e não o nível em si. Poisson na razão com
    peso = população × nível equivale a Poisson nos casos com offset log(população × nível),
    e a razão tem a mesma escala em anos fracos e em anos de epidemia."""
    return d["y_inc"] / d["base_inc"], d["pop"] / 1e5 * d["base_inc"]


def treinar(modelo_nome: str, conjunto: str, treino: pd.DataFrame):
    y, peso = _alvo_e_peso(treino)
    return ajustar(MODELOS[modelo_nome](), treino[CONJUNTOS[conjunto]], y, peso)


def prever_incidencia(m, conjunto: str, d: pd.DataFrame) -> np.ndarray:
    return m.predict(d[CONJUNTOS[conjunto]]) * d["base_inc"].to_numpy()


def treinar_prever(modelo_nome: str, conjunto: str, treino: pd.DataFrame, alvo: pd.DataFrame) -> np.ndarray:
    """Casos previstos para as linhas de `alvo`."""
    m = treinar(modelo_nome, conjunto, treino)
    return prever_incidencia(m, conjunto, alvo) * alvo["pop"].to_numpy() / 1e5


def walk_forward(pilha: pd.DataFrame, configs: list[tuple[str, str]], ultima: pd.Timestamp,
                 referencias: bool = True) -> pd.DataFrame:
    """Previsões fora da amostra (casos) para cada (semana de origem, município, h) do período de teste.
    Em cada bloco de 13 semanas o modelo só vê linhas cujo alvo (t + h) já tinha acontecido
    na semana em que o bloco começa."""
    d = pilha.dropna(subset=["y_inc"])
    origem = d.index.get_level_values("semana")
    blocos = []
    for ini in pd.date_range(INICIO_TESTE, ultima, freq=f"{7 * SEMANAS_BLOCO}D"):
        fim = ini + pd.Timedelta(weeks=SEMANAS_BLOCO)
        treino = d[d["alvo"] <= ini]
        teste = d[(origem >= ini) & (origem < fim)]
        if teste.empty or treino.empty:
            continue
        res = pd.DataFrame({"obs": teste["y_casos"], "alvo": teste["alvo"]}, index=teste.index)
        if referencias:
            res[REF_PERSISTENCIA] = teste["inc_atual"] * teste["pop"] / 1e5
            res[REF_SAZONAL] = teste["ref_sazonal"] * teste["pop"] / 1e5
        for modelo, conjunto in configs:
            res[f"{modelo} | {conjunto}"] = treinar_prever(modelo, conjunto, treino, teste)
        blocos.append(res)
    return pd.concat(blocos)


def _acerto_ranking(sub: pd.DataFrame, col: str) -> float:
    """% dos TOP_N municípios de maior incidência prevista que estavam de fato no TOP_N observado."""
    acertos = []
    for _, g in sub.groupby(level="semana"):
        if g["obs"].sum() == 0:
            continue
        prev = set(g[col].div(g["pop"]).nlargest(TOP_N).index)
        obs = set(g["obs"].div(g["pop"]).nlargest(TOP_N).index)
        acertos.append(len(prev & obs) / TOP_N)
    return float(np.mean(acertos) * 100) if acertos else np.nan


def avaliar(pred_todos: pd.DataFrame, h: int, pop: pd.Series) -> pd.DataFrame:
    """Métricas na antecedência h: no total do estado (soma dos municípios) e por município."""
    pred = pred_todos.xs(h, level="h")
    estado = pred.drop(columns="alvo").groupby(pred["alvo"]).sum()
    obs = estado["obs"]
    pred = pred.assign(pop=pop.reindex(pred.index.get_level_values("cod_mun")).to_numpy())
    grandes = pred[pred["pop"] >= POP_MIN_RANKING]
    linhas = []
    for col in [c for c in pred.columns if c not in ("obs", "pop", "alvo")]:
        modelo, _, conjunto = col.partition(" | ")
        erro = estado[col] - obs
        linhas.append({
            "h": h, "modelo": modelo, "conjunto": conjunto or "—",
            "erro_rel_estado_pct": erro.abs().mean() / obs.mean() * 100,
            "mae_estado": erro.abs().mean(), "rmse_estado": float(np.sqrt((erro ** 2).mean())),
            "mape_estado_pct": (erro.abs() / obs).mean() * 100,
            "vies_estado_pct": erro.mean() / obs.mean() * 100,
            "mae_municipio": (pred[col] - pred["obs"]).abs().mean(),
            "acerto_top10_pct": _acerto_ranking(grandes, col),
            "semanas_teste": len(estado),
        })
    return pd.DataFrame(linhas)


def estado_por_alvo(pred_todos: pd.DataFrame, h: int, col: str) -> pd.DataFrame:
    """Total do estado por semana-alvo, para a antecedência h."""
    pred = pred_todos.xs(h, level="h")
    e = pred[["obs", col]].groupby(pred["alvo"]).sum()
    e.columns = ["obs", "prev"]
    return e


def importancia_grupos(modelo_nome: str, pilha: pd.DataFrame, corte: pd.Timestamp, h: int,
                       repeticoes: int = 5) -> pd.Series:
    """Importância por permutação, fora da amostra: treina com alvos até `corte` e testa nas
    previsões feitas depois dele com antecedência h. Embaralha cada grupo de variáveis junto
    e mede o quanto o desvio de Poisson piora (%)."""
    conjunto = "clima completo"
    d = pilha.dropna(subset=["y_inc"])
    teste = d[(d.index.get_level_values("semana") > corte) & (d["antecedencia"] == h)]
    m = treinar(modelo_nome, conjunto, d[d["alvo"] <= corte])
    peso = teste["pop"] / 1e5
    referencia = mean_poisson_deviance(teste["y_inc"], prever_incidencia(m, conjunto, teste), sample_weight=peso)
    rng = np.random.default_rng(SEMENTE)
    imp = {}
    for grupo, vars_g in GRUPOS.items():
        perdas = []
        for _ in range(repeticoes):
            X = teste.copy()
            X[vars_g] = X[vars_g].to_numpy()[rng.permutation(len(X))]
            perdas.append(mean_poisson_deviance(teste["y_inc"], prever_incidencia(m, conjunto, X), sample_weight=peso))
        imp[grupo] = (np.mean(perdas) - referencia) / referencia * 100
    return pd.Series(imp).sort_values()


# ----------------------------------------------------------------------------
# 4. Gráficos
# ----------------------------------------------------------------------------
FIGURAS: list[tuple[str, str, str]] = []


def salvar(fig, pasta: Path, nome: str, titulo: str, legenda: str) -> None:
    fig.savefig(pasta / nome)
    plt.close(fig)
    FIGURAS.append((nome, titulo, legenda))
    print(f"   graficos/{nome}")


def fig_comparacao_modelos(met: pd.DataFrame, conjunto: str, pasta: Path) -> None:
    fig, ax = plt.subplots(figsize=(10, 5.2))
    hs = sorted(met["h"].unique())
    pos = {h: i for i, h in enumerate(hs)}
    series = [(REF_SAZONAL, "—"), (REF_PERSISTENCIA, "—"),
              ("Regressão de Poisson", conjunto), ("Gradient boosting", conjunto)]
    for modelo, conj in series:
        s = met[(met["modelo"] == modelo) & (met["conjunto"] == conj)].set_index("h")["erro_rel_estado_pct"]
        if s.empty:
            continue
        x = [pos[h] for h in s.index]
        ax.plot(x, s.to_numpy(), color=COR_MODELO[modelo], lw=2, marker=MARCADOR_MODELO[modelo], ms=8,
                markeredgecolor=COR["surface"], markeredgewidth=2, label=modelo, zorder=3)
        ax.annotate(f"{modelo}  {fmt_num(s.iloc[-1], 0)}%", (x[-1], s.iloc[-1]), xytext=(10, 0),
                    textcoords="offset points", va="center", fontsize=8.5, color=COR["ink2"],
                    annotation_clip=False)
    ax.set_xticks(range(len(hs)), [f"{h} sem." for h in hs])
    ax.set_xlim(-0.3, len(hs) - 0.3)
    ax.set_xlabel("antecedência da previsão")
    ax.set_ylabel("erro médio absoluto (% dos casos da semana)")
    ax.set_ylim(0, None)
    ax.set_title(f"Erro da previsão de casos no estado, por antecedência — teste walk-forward 2024–2025 "
                 f"(modelos com {conjunto})")
    ax.legend(loc="center left", bbox_to_anchor=(0, 0.62))
    salvar(fig, pasta, "p01_comparacao_modelos.png", "Qual modelo prevê melhor?",
           "Erro do total de casos do estado em cada semana, prevendo com 1 a 8 semanas de antecedência. "
           "Quanto mais baixo, melhor; as duas linhas cinza são as referências ingênuas.")


def fig_ganho_clima(met: pd.DataFrame, modelo: str, pasta: Path) -> None:
    sub = met[met["modelo"] == modelo]
    hs = sorted(sub["h"].unique())
    largura = 0.26
    fig, ax = plt.subplots(figsize=(10, 5))
    for k, conj in enumerate(CONJUNTOS):
        s = sub[sub["conjunto"] == conj].set_index("h")["erro_rel_estado_pct"].reindex(hs)
        x = np.arange(len(hs)) + (k - 1) * largura
        barras = ax.bar(x, s.to_numpy(), width=largura - 0.03, color=COR_CONJUNTO[conj], label=conj, zorder=2)
        ax.bar_label(barras, labels=[fmt_num(v, 0) for v in s.to_numpy()], padding=2, fontsize=8,
                     color=COR["ink2"])
    ax.set_xticks(range(len(hs)), [f"{h} sem." for h in hs])
    ax.set_xlabel("antecedência da previsão")
    ax.set_ylabel("erro médio absoluto (% dos casos da semana)")
    ax.set_title(f"A chuva e o clima melhoram a previsão? — {modelo}")
    ax.legend(title="variáveis usadas", loc="upper left")
    ax.set_ylim(0, ax.get_ylim()[1] * 1.08)
    salvar(fig, pasta, "p02_ganho_do_clima.png", "A chuva ajuda a prever?",
           "Mesmo modelo treinado sem variáveis de clima, só com chuva e com chuva + temperatura + umidade.")


def _eixo_datas(ax) -> None:
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 4, 7, 10]))
    ax.xaxis.set_major_formatter(FuncFormatter(
        lambda v, _: (lambda d: f"{desc.MESES[d.month - 1]}\n{d.year}" if d.month == 1
                      else desc.MESES[d.month - 1])(mdates.num2date(v))))


def fig_observado_previsto(series: dict[int, pd.DataFrame], titulo_modelo: str, pasta: Path) -> None:
    hs = sorted(series)
    fig, axes = plt.subplots(len(hs), 1, figsize=(12, 2.6 * len(hs) + 0.8), sharex=True,
                             gridspec_kw={"hspace": 0.4})
    axes = np.atleast_1d(axes)
    for ax, h in zip(axes, hs):
        e = series[h]
        erro = (e["prev"] - e["obs"]).abs().mean() / e["obs"].mean() * 100
        ax.plot(e.index, e["obs"], color=COR["dengue"], lw=2, label="observado")
        ax.plot(e.index, e["prev"], color=COR_PREV, lw=2, label="previsto")
        ax.set_title(f"Previsto com {h} semana{'s' if h > 1 else ''} de antecedência — erro médio {fmt_num(erro, 0)}%")
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_compacto(v)))
        ax.set_ylabel("casos / semana")
    axes[0].legend(loc="upper right", ncol=2)
    _eixo_datas(axes[-1])
    fig.text(0.125, 0.0, f"Modelo: {titulo_modelo}. Cada ponto previsto usa só dados disponíveis "
             f"h semanas antes; re-treino a cada {SEMANAS_BLOCO} semanas.", fontsize=8.5, color=COR["muted"])
    salvar(fig, pasta, "p03_observado_vs_previsto.png", "Observado × previsto no período de teste",
           "Total semanal de casos no estado em 2024–2025, previsto sem conhecer o futuro.")


def fig_importancia(imp: pd.Series, modelo: str, pasta: Path) -> None:
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    cores = [COR["chuva"] if g in GRUPOS_CLIMA else COR["neutro"] for g in imp.index]
    barras = ax.barh(imp.index, imp.to_numpy(), color=cores, height=0.62, zorder=2)
    ax.bar_label(barras, labels=[f"{fmt_num(v, 1)}%" for v in imp.to_numpy()], padding=3, fontsize=8.5,
                 color=COR["ink2"])
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.axvline(0, color=COR["axis"], lw=0.8)
    ax.set_xlabel("piora do erro ao embaralhar o grupo (% do desvio de Poisson)")
    ax.set_title(f"O que o modelo usa para prever — {modelo}, 4 semanas à frente, teste em 2025")
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=COR["chuva"]),
                       plt.Rectangle((0, 0), 1, 1, color=COR["neutro"])],
              labels=["clima", "demais variáveis"], loc="lower right")
    salvar(fig, pasta, "p04_importancia_variaveis.png", "Importância das variáveis",
           "Quanto o erro piora quando cada grupo de variáveis é embaralhado (perde a informação). "
           "Barra maior = variável mais útil para o modelo.")


def fig_previsao_estado(hist: pd.Series, prev: pd.DataFrame, pasta: Path) -> None:
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(hist.index, hist.to_numpy(), color=COR["dengue"], lw=2, label="observado", marker="o", ms=3)
    ax.fill_between(prev.index, prev["inf80"], prev["sup80"], color=COR_FAIXA, lw=0, label="intervalo de 80%")
    ligacao = pd.concat([hist.iloc[[-1]], prev["previsto"]])
    ax.plot(ligacao.index, ligacao.to_numpy(), color=COR_PREV, lw=2, marker="o", ms=5,
            markeredgecolor=COR["surface"], label="previsto")
    ax.axvline(hist.index[-1] + pd.Timedelta(days=3.5), color=COR["axis"], lw=0.8)
    ax.annotate("última semana com dados", (hist.index[-1], ax.get_ylim()[1]), xytext=(-6, -4),
                textcoords="offset points", ha="right", va="top", fontsize=8.5, color=COR["ink2"])
    for i in (len(prev) - 1,):  # rótulo só no fim do horizonte
        ax.annotate(fmt_compacto(prev["previsto"].iloc[i]), (prev.index[i], prev["previsto"].iloc[i]),
                    xytext=(0, 8), textcoords="offset points", ha="center", fontsize=8.5, color=COR["ink2"])
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_compacto(v)))
    ax.set_ylim(0, None)
    ax.set_ylabel("casos / semana")
    ax.set_title("Previsão de casos de dengue em Goiás para as próximas semanas")
    ax.legend(loc="upper left")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: rotulo_mes(mdates.num2date(v))))
    salvar(fig, pasta, "p05_previsao_proximas_semanas.png", "Previsão para as próximas semanas",
           "Total semanal de casos no estado: histórico recente e previsão com intervalo de 80%.")


def _cor_inc4(v) -> str:
    if pd.isna(v):
        return COR["sem_dados"]
    return desc.CORES_INC[int(np.searchsorted(BINS_INC4, v, side="right")) - 1]


def fig_mapa_previsao(geo, inc_obs4: pd.Series, inc_prev4: pd.Series, rotulo_obs: str, rotulo_prev: str,
                      pasta: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 6.4), layout="constrained")
    cmap = ListedColormap(desc.CORES_INC)
    norm = BoundaryNorm(BINS_INC4, ncolors=len(desc.CORES_INC), extend="max")
    polys, cods = [], []
    for cod, aneis in geo.poligonos.items():
        for anel in aneis:
            polys.append(anel)
            cods.append(cod)
    for ax, serie, titulo in ((axes[0], inc_obs4, rotulo_obs), (axes[1], inc_prev4, rotulo_prev)):
        valores = np.array([serie.get(c, np.nan) for c in cods])
        pc = PolyCollection(polys, array=np.ma.masked_invalid(valores), cmap=cmap, norm=norm,
                            edgecolors=COR["surface"], linewidths=0.35)
        ax.add_collection(pc)
        desc._desenhar_estado(ax, geo)
        ax.set_title(titulo, loc="center")
    cb = fig.colorbar(pc, ax=axes, shrink=0.75, extend="max", spacing="uniform")
    cb.set_label("casos por 100 mil hab. em 4 semanas")
    cb.outline.set_visible(False)
    salvar(fig, pasta, "p06_mapa_previsao_municipios.png", "Onde os casos são esperados",
           "Incidência nas últimas 4 semanas com dados (esquerda) e prevista para as próximas 4 (direita), "
           "na mesma escala.")


# ----------------------------------------------------------------------------
# 5. Mapa interativo da previsão
# ----------------------------------------------------------------------------
def mapa_interativo(geo, tab_mun: pd.DataFrame, rotulo_prev: str, destino: Path) -> None:
    import folium
    centro = [float(geo.municipios["lat"].mean()), float(geo.municipios["lon"].mean())]
    m = folium.Map(location=centro, zoom_start=7, tiles="OpenStreetMap", control_scale=True)
    feicoes = []
    for cod, aneis in geo.poligonos.items():
        geom = ({"type": "Polygon", "coordinates": [aneis[0].tolist()]} if len(aneis) == 1 else
                {"type": "MultiPolygon", "coordinates": [[a.tolist()] for a in aneis]})
        r = tab_mun.loc[cod] if cod in tab_mun.index else None
        props = {"nome": geo.municipios.at[cod, "nome"] if cod in geo.municipios.index else cod,
                 "obs": "—", "prev": "—", "inc": "—", "var": "—", "_cor": COR["sem_dados"]}
        if r is not None:
            props.update(obs=fmt_num(r["casos_ult4"]), prev=fmt_num(r["casos_prev4"], 0),
                         inc=fmt_num(r["inc_prev4"], 1), _cor=_cor_inc4(r["inc_prev4"]),
                         var=(f"{'+' if r['variacao_pct'] >= 0 else ''}{fmt_num(r['variacao_pct'], 0)}%"
                              if pd.notna(r["variacao_pct"]) else "—"))
        feicoes.append({"type": "Feature", "geometry": geom, "properties": props})
    folium.GeoJson(
        {"type": "FeatureCollection", "features": feicoes},
        style_function=lambda f: {"fillColor": f["properties"]["_cor"], "color": "#ffffff", "weight": 0.6,
                                  "fillOpacity": 0.85},
        highlight_function=lambda f: {"weight": 2.5, "color": COR["ink"]},
        tooltip=folium.GeoJsonTooltip(fields=["nome", "obs", "prev", "inc", "var"],
                                      aliases=["Município", "Casos nas últimas 4 semanas", "Previsão próximas 4 semanas",
                                               "Previsão por 100 mil hab.", "Variação prevista"]),
    ).add_to(m)
    caixa = ("position:fixed;z-index:1000;background:rgba(252,252,251,.94);padding:8px 10px;border-radius:8px;"
             "font:12px/1.45 system-ui,'Segoe UI',sans-serif;color:#0b0b0b;box-shadow:0 0 0 1px rgba(11,11,11,.12)")
    rotulos = [f"{fmt_num(a)} a {fmt_num(b)}" for a, b in zip(BINS_INC4[:-1], BINS_INC4[1:])] + \
              [f"{fmt_num(BINS_INC4[-1])} ou mais"]
    itens = "".join(f'<div style="display:flex;align-items:center;gap:6px"><span style="display:inline-block;'
                    f'width:16px;height:10px;border-radius:2px;background:{c}"></span>{r}</div>'
                    for c, r in zip(desc.CORES_INC, rotulos))
    m.get_root().html.add_child(folium.Element(
        f'<div style="{caixa};top:10px;left:56px;font-weight:600;font-size:14px">Previsão de dengue — {html.escape(rotulo_prev)}</div>'
        f'<div style="{caixa};bottom:52px;left:10px"><b>Casos previstos por 100 mil hab. (4 semanas)</b>'
        f'<div style="margin-top:6px">{itens}</div></div>'))
    m.save(str(destino))
    print(f"   {destino.name}")


# ----------------------------------------------------------------------------
# 6. Relatório
# ----------------------------------------------------------------------------
def gerar_relatorio(destino: Path, ctx: dict) -> None:
    def tile(titulo, valor, detalhe):
        return f'<div class="tile"><h3>{titulo}</h3><p class="big">{valor}</p><p>{detalhe}</p></div>'

    tiles = "".join([
        tile("Modelo escolhido", html.escape(ctx["modelo"]), f"variáveis: {html.escape(ctx['conjunto'])}"),
        tile(f"Erro com {H_PRINCIPAL} semanas de antecedência", f"{fmt_num(ctx['erro_h'], 0)}%",
             f"do total semanal de casos no estado (persistência: {fmt_num(ctx['erro_persist'], 0)}%)"),
        tile("Efeito da chuva na previsão", ctx["efeito_chuva_txt"], ctx["efeito_chuva_det"]),
        tile(f"Próximas {H_PRINCIPAL} semanas", f"{fmt_num(ctx['prev4'], 0)} casos",
             f"intervalo de 80%: {fmt_num(ctx['prev4_inf'], 0)} a {fmt_num(ctx['prev4_sup'], 0)}"),
    ])
    linhas_prev = "".join(
        f"<tr><td>{d:%d/%m/%Y}</td><td>{fmt_num(r['previsto'], 0)}</td>"
        f"<td>{fmt_num(r['inf80'], 0)} – {fmt_num(r['sup80'], 0)}</td></tr>"
        for d, r in ctx["prev_estado"].iterrows())
    linhas_mun = "".join(
        f"<tr><td>{html.escape(r['nome'])}</td><td>{fmt_num(r['populacao'])}</td><td>{fmt_num(r['casos_ult4'])}</td>"
        f"<td>{fmt_num(r['casos_prev4'], 0)}</td><td>{fmt_num(r['inc_prev4'], 1)}</td></tr>"
        for _, r in ctx["top_mun"].iterrows())
    met = ctx["metricas_h"]
    linhas_met = "".join(
        f"<tr><td>{html.escape(r['modelo'])}</td><td>{html.escape(r['conjunto'])}</td>"
        f"<td>{fmt_num(r['erro_rel_estado_pct'], 1)}%</td><td>{fmt_num(r['vies_estado_pct'], 1)}%</td>"
        f"<td>{fmt_num(r['mae_municipio'], 2)}</td><td>{fmt_num(r['acerto_top10_pct'], 0)}%</td></tr>"
        for _, r in met.iterrows())
    figs = "".join(
        f'<figure><h2>{html.escape(t)}</h2><p>{html.escape(leg)}</p>'
        f'<a href="graficos/{a}"><img src="graficos/{a}" alt="{html.escape(t)}"></a></figure>'
        for a, t, leg in FIGURAS)
    pagina = f"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Previsão de dengue — Goiás</title>
<style>
 :root {{ color-scheme: light; --s:#fcfcfb; --p:#f9f9f7; --i:#0b0b0b; --i2:#52514e; --m:#898781; --b:rgba(11,11,11,.10); --g:#e1e0d9; }}
 body {{ margin:0; background:var(--p); color:var(--i); font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }}
 main {{ max-width:1180px; margin:0 auto; padding:32px 20px 64px; }}
 h1 {{ font-size:26px; margin:0 0 4px; }} h2 {{ font-size:18px; margin:0 0 6px; }} h3 {{ margin:0; font-size:14px; color:var(--i2); font-weight:600; }}
 .sub {{ color:var(--i2); margin:0 0 24px; }}
 .tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:16px; margin-bottom:24px; }}
 .tile, figure, .box {{ background:var(--s); border-radius:12px; box-shadow:0 0 0 1px var(--b); padding:18px 20px; margin:0 0 20px; }}
 .tile p {{ margin:0; color:var(--i2); font-size:13px; }} .tile .big {{ font-size:26px; font-weight:650; color:var(--i); margin:6px 0 4px; }}
 figure p, .box p {{ color:var(--i2); margin:0 0 12px; }} img {{ width:100%; height:auto; display:block; }}
 iframe {{ width:100%; height:620px; border:0; border-radius:8px; }}
 .duas {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:20px; }}
 table {{ border-collapse:collapse; width:100%; font-size:14px; }}
 th, td {{ text-align:right; padding:6px 8px; border-bottom:1px solid var(--g); font-variant-numeric:tabular-nums; }}
 th:first-child, td:first-child {{ text-align:left; }} th {{ color:var(--i2); font-weight:600; }}
 ul {{ margin:6px 0 0; padding-left:20px; }} li {{ margin:4px 0; }} .nota {{ color:var(--m); font-size:13px; }}
 a {{ color:#256abf; }}
</style></head><body><main>
<h1>Previsão de casos de dengue — Goiás</h1>
<p class="sub">Modelo treinado com casos do SINAN (residentes, {html.escape(ctx['criterio'])}) e clima das estações do INMET, {desc.ANOS[0]}–{desc.ANOS[-1]}.
Última semana com dados: {ctx['ultima']:%d/%m/%Y}.</p>
<div class="tiles">{tiles}</div>
<div class="box"><h2>Conclusões</h2><ul>{ctx['conclusoes']}</ul></div>
<div class="duas">
 <div class="box"><h2>Previsão semanal para Goiás</h2>
  <table><tr><th>Semana (início)</th><th>Casos previstos</th><th>Intervalo de 80%</th></tr>{linhas_prev}</table></div>
 <div class="box"><h2>Municípios com maior incidência prevista</h2>
  <p>Próximas {H_PRINCIPAL} semanas, municípios com {fmt_num(POP_MIN_RANKING)} habitantes ou mais.</p>
  <table><tr><th>Município</th><th>População</th><th>Casos últ. 4 sem.</th><th>Previsão 4 sem.</th><th>Por 100 mil</th></tr>{linhas_mun}</table></div>
</div>
<figure><h2>Mapa da previsão</h2><p>Passe o mouse num município para ver casos recentes, previsão e variação.
<a href="mapa_previsao.html">Abrir em tela cheia</a>.</p><iframe src="mapa_previsao.html" title="Mapa da previsão"></iframe></figure>
{figs}
<div class="box"><h2>Desempenho no teste ({H_PRINCIPAL} semanas de antecedência)</h2>
<p>Walk-forward 2024–2025. Erro e viés no total do estado; erro por município em casos/semana; acerto no top {TOP_N}: dos {TOP_N} municípios
(≥ {fmt_num(POP_MIN_RANKING)} hab.) com maior incidência prevista, quantos estavam de fato entre os {TOP_N} maiores.</p>
<table><tr><th>Modelo</th><th>Variáveis</th><th>Erro estado</th><th>Viés</th><th>Erro município</th><th>Acerto top {TOP_N}</th></tr>{linhas_met}</table></div>
<div class="box"><h2>Como o modelo funciona</h2><ul>
 <li>Uma linha por município, semana epidemiológica e antecedência (1 a {H_MAX} semanas). Um único modelo atende todas as antecedências;
     a de {H_PRINCIPAL} semanas é a usada para escolher o modelo.</li>
 <li>O modelo prevê quanto os casos do município vão crescer ou cair em relação ao seu nível recente (média das últimas 4 semanas),
     e não o número em si. Assim o que ele aprende num ano fraco continua valendo num ano de epidemia.</li>
 <li>Variáveis: incidência recente do município e do estado, chuva / temperatura / umidade em janelas de 0–3, 4–7 e 8–11 semanas atrás
     (interpoladas das estações do INMET para cada município), época do ano, população e localização.</li>
 <li>Validação walk-forward: a cada {SEMANAS_BLOCO} semanas o modelo é re-treinado só com o passado e prevê as {SEMANAS_BLOCO} semanas seguintes.
     Nenhuma informação do futuro entra no treino.</li>
 <li>O intervalo de 80% da previsão vem dos erros que o próprio modelo cometeu no walk-forward, para cada antecedência.</li>
 <li class="nota">Limitações: só 3 anos de dados (o modelo nunca viu uma epidemia como a de 2024 antes de ela acontecer); em uso real as últimas
     semanas ainda estão incompletas por atraso de notificação; sorotipo circulante e imunidade da população não estão no modelo.</li>
</ul></div>
</main></body></html>"""
    destino.write_text(pagina, encoding="utf-8")


# ----------------------------------------------------------------------------
# Programa principal
# ----------------------------------------------------------------------------
def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Previsão de casos de dengue em Goiás a partir de casos recentes e clima.")
    ap.add_argument("--dados", default=".", help="pasta com os CSVs (padrão: pasta atual)")
    ap.add_argument("--saida", default=None, help="pasta de saída (padrão: <dados>/resultados/preditiva)")
    ap.add_argument("--criterio", choices=["provaveis", "confirmados"], default="provaveis")
    ap.add_argument("--abrir", action="store_true", help="abre o relatório no navegador ao final")
    args = ap.parse_args()

    t0 = time.time()
    desc.configurar_estilo()
    pasta = Path(args.dados).resolve()
    saida = Path(args.saida).resolve() if args.saida else pasta / "resultados" / "preditiva"
    pasta_graf, pasta_tab = saida / "graficos", saida / "tabelas"
    for p in (pasta_graf, pasta_tab):
        p.mkdir(parents=True, exist_ok=True)
    csv = {"sep": ";", "decimal": ",", "encoding": "utf-8-sig"}

    # ---- bases ----
    print("[1/7] Clima — INMET (chuva, temperatura, umidade)")
    diario, est = carregar_clima(pasta)
    print("[2/7] Dengue — SINAN")
    casos = desc.carregar_dengue(pasta, args.criterio)
    print("[3/7] Municípios — IBGE")
    geo = desc.carregar_geo(pasta / "dados_ibge")
    if geo is None:
        sys.exit("A análise preditiva precisa da malha e da população do IBGE: rode uma vez com internet.")
    mun = geo.municipios

    print("[4/7] Montando o painel município × semana")
    clima_mun = clima_por_municipio(diario, est, mun)
    clima_sem = {n: para_semanas(d, VARS_CLIMA[n][1]) for n, d in clima_mun.items()}
    semanas = clima_sem["chuva"].index
    ultima = semanas[-1]
    casos_sem = desc.contar_casos(casos, "S", semanas, por="cod_mun").reindex(columns=mun.index, fill_value=0)
    painel, inc = montar_painel(casos_sem, clima_sem, mun)
    pilha = montar_pilha(painel, inc, casos_sem)
    print(f"   {len(mun)} municípios × {len(semanas)} semanas ({semanas[0]:%d/%m/%Y} a {ultima:%d/%m/%Y}) "
          f"× {H_MAX} antecedências = {fmt_num(len(pilha))} linhas | {len(TODAS)} variáveis")

    # ---- comparação de modelos ----
    print(f"[5/7] Walk-forward 2024–2025: {len(MODELOS)} modelos × {len(CONJUNTOS)} conjuntos de variáveis")
    t = time.time()
    configs = [(m, c) for m in MODELOS for c in CONJUNTOS]
    preds = walk_forward(pilha, configs, ultima)
    met = pd.concat([avaliar(preds, h, mun["populacao"]) for h in range(1, H_MAX + 1)], ignore_index=True)
    met.round(3).to_csv(pasta_tab / "metricas_walk_forward.csv", index=False, **csv)
    print(f"   {time.time() - t:.0f}s")

    candidatos = met[(met["h"] == H_PRINCIPAL) & (met["conjunto"] != "—")]
    melhor = candidatos.loc[candidatos["erro_rel_estado_pct"].idxmin()]
    modelo, conjunto = melhor["modelo"], melhor["conjunto"]
    col_melhor = f"{modelo} | {conjunto}"
    print(f"   escolhido: {modelo} ({conjunto}) — erro {fmt_num(melhor['erro_rel_estado_pct'], 1)}% em h = {H_PRINCIPAL}")

    # ---- intervalos de 80%: erros do modelo escolhido no walk-forward, por antecedência ----
    series_estado = {h: estado_por_alvo(preds, h, col_melhor) for h in range(1, H_MAX + 1)}
    quantis = {}
    for h, e in series_estado.items():
        razao = np.log((e["obs"] + 1) / (e["prev"] + 1))
        quantis[h] = (razao.quantile(0.10), razao.quantile(0.90))
    pd.concat(series_estado, names=["h", "semana_alvo"]).round(1).to_csv(
        pasta_tab / "backtest_estado_modelo_escolhido.csv", **csv)

    # ---- importância das variáveis (treino até 2024, teste em 2025) ----
    imp = importancia_grupos(modelo, pilha, pd.Timestamp("2024-12-29"), H_PRINCIPAL)
    imp.rename("piora_desvio_pct").to_csv(pasta_tab / "importancia_variaveis.csv", **csv)

    # ---- previsão para as próximas semanas ----
    print(f"[6/7] Prevendo as próximas {H_MAX} semanas a partir de {ultima:%d/%m/%Y}")
    origem = pilha.xs(ultima, level="semana")
    casos_prev = treinar_prever(modelo, conjunto, pilha.dropna(subset=["y_inc"]), origem)
    prev_mun = pd.DataFrame({"cod_mun": origem.index.get_level_values("cod_mun"), "alvo": origem["alvo"].to_numpy(),
                             "casos": casos_prev}).pivot(index="cod_mun", columns="alvo", values="casos")
    total = prev_mun.sum()
    prev_estado = pd.DataFrame({"previsto": total,
                                "inf80": [total.iloc[i] * np.exp(quantis[i + 1][0]) for i in range(len(total))],
                                "sup80": [total.iloc[i] * np.exp(quantis[i + 1][1]) for i in range(len(total))]})
    prev_estado.index.name = "inicio_semana"
    prev_estado.round(0).to_csv(pasta_tab / "previsao_estado.csv", **csv)

    ult4 = casos_sem.iloc[-4:].sum()
    prev4 = prev_mun.iloc[:, :4].sum(axis=1)
    tab_mun = pd.DataFrame({"nome": mun["nome"], "populacao": mun["populacao"], "casos_ult4": ult4,
                            "casos_prev4": prev4})
    tab_mun["inc_ult4"] = tab_mun["casos_ult4"] / tab_mun["populacao"] * 1e5
    tab_mun["inc_prev4"] = tab_mun["casos_prev4"] / tab_mun["populacao"] * 1e5
    tab_mun["variacao_pct"] = np.where(tab_mun["casos_ult4"] > 0,
                                       (tab_mun["casos_prev4"] / tab_mun["casos_ult4"] - 1) * 100, np.nan)
    semanas_fut = list(prev_mun.columns)
    tab_mun.join(prev_mun.set_axis([f"prev_{d:%Y-%m-%d}" for d in semanas_fut], axis=1)).sort_values(
        "casos_prev4", ascending=False).round(2).rename_axis("cod_ibge").to_csv(pasta_tab / "previsao_municipios.csv", **csv)

    # ---- gráficos ----
    print("[7/7] Gráficos, mapa e relatório")
    fig_comparacao_modelos(met[met["h"].isin(HORIZONTES)], conjunto, pasta_graf)
    fig_ganho_clima(met[met["h"].isin(HORIZONTES)], modelo, pasta_graf)
    fig_observado_previsto({h: series_estado[h] for h in (1, 4, 8) if h in series_estado},
                           f"{modelo} ({conjunto})", pasta_graf)
    fig_importancia(imp, modelo, pasta_graf)
    hist = casos_sem.sum(axis=1).iloc[-26:]
    fig_previsao_estado(hist, prev_estado, pasta_graf)
    p_obs = f"Observado: {semanas[-4]:%d/%m} a {ultima + pd.Timedelta(days=6):%d/%m/%Y}"
    p_prev = f"Previsto: {semanas_fut[0]:%d/%m} a {semanas_fut[3] + pd.Timedelta(days=6):%d/%m/%Y}"
    fig_mapa_previsao(geo, tab_mun["inc_ult4"], tab_mun["inc_prev4"], p_obs, p_prev, pasta_graf)
    mapa_interativo(geo, tab_mun, p_prev, saida / "mapa_previsao.html")

    # ---- textos do relatório ----
    mh = met[met["h"] == H_PRINCIPAL]

    def erro(mod, conj):
        s = mh[(mh["modelo"] == mod) & (mh["conjunto"] == conj)]["erro_rel_estado_pct"]
        return float(s.iloc[0]) if len(s) else np.nan

    e_sem, e_chuva, e_clima = (erro(modelo, c) for c in CONJUNTOS)
    e_persist = erro(REF_PERSISTENCIA, "—")
    efeito = (e_chuva - e_sem) / e_sem * 100
    if efeito < -2:
        ef_txt, ef_frase = f"−{fmt_num(-efeito, 0)}% de erro", "melhora"
    elif efeito > 2:
        ef_txt, ef_frase = f"+{fmt_num(efeito, 0)}% de erro", "piora"
    else:
        ef_txt, ef_frase = "≈ neutro", "praticamente não muda"
    ganho_persist = (1 - melhor["erro_rel_estado_pct"] / e_persist) * 100
    clima_imp = imp[list(GRUPOS_CLIMA)].sum()
    por_h = met.pivot_table(index=["modelo", "conjunto"], columns="h", values="erro_rel_estado_pct")
    vence = [h for h in por_h.columns if por_h.at[(modelo, conjunto), h] < por_h.at[(REF_PERSISTENCIA, "—"), h]]
    perde = [h for h in por_h.columns if h not in vence]
    if not vence:
        frase_h = "Em nenhuma antecedência o modelo superou a persistência no teste."
    elif not perde:
        frase_h = f"O modelo supera a persistência em todas as antecedências testadas (1 a {H_MAX} semanas)."
    else:
        def faixa(hs):  # [2, 3, ..., 8] -> "de 2 a 8 semanas"; [1] -> "de 1 semana"
            hs = [int(h) for h in hs]
            if len(hs) > 1 and hs == list(range(hs[0], hs[-1] + 1)):
                return f"de {hs[0]} a {hs[-1]} semanas"
            return "de " + ", ".join(map(str, hs)) + (" semana" if hs == [1] else " semanas")
        frase_h = (f"O modelo supera a persistência nas previsões com antecedência {faixa(vence)}; "
                   f"com antecedência {faixa(perde)}, repetir o número atual ainda é melhor. "
                   "A previsão agrega mais valor quanto mais longe se olha.")
    conclusoes = [
        f"Com {H_PRINCIPAL} semanas de antecedência, o <b>{html.escape(modelo)}</b> erra em média "
        f"<b>{fmt_num(melhor['erro_rel_estado_pct'], 0)}%</b> do total semanal de casos do estado, "
        f"{'contra' if ganho_persist > 0 else 'e a persistência erra'} {fmt_num(e_persist, 0)}% da referência "
        f"\"vai continuar igual\" ({'redução' if ganho_persist > 0 else 'aumento'} de {fmt_num(abs(ganho_persist), 0)}%).",
        frase_h,
        f"Acrescentar a chuva às variáveis {ef_frase} a previsão nesse horizonte "
        f"(erro {fmt_num(e_sem, 1)}% sem clima → {fmt_num(e_chuva, 1)}% com chuva → {fmt_num(e_clima, 1)}% com clima completo).",
        f"Na importância por permutação (teste em 2025), os grupos de clima somam {fmt_num(clima_imp, 1)}% de piora do erro; "
        f"o grupo mais importante é <b>{html.escape(imp.index[-1])}</b>.",
        f"Para as próximas {H_PRINCIPAL} semanas o modelo prevê <b>{fmt_num(prev_estado['previsto'].iloc[:4].sum(), 0)} casos</b> "
        f"em Goiás (últimas 4 semanas observadas: {fmt_num(ult4.sum())}).",
    ]
    ctx = {
        "modelo": modelo, "conjunto": conjunto, "erro_h": melhor["erro_rel_estado_pct"], "erro_persist": e_persist,
        "efeito_chuva_txt": ef_txt,
        "efeito_chuva_det": f"{modelo}, {H_PRINCIPAL} sem.: {fmt_num(e_sem, 1)}% sem clima → {fmt_num(e_chuva, 1)}% com chuva",
        "prev4": prev_estado["previsto"].iloc[:4].sum(),
        "prev4_inf": prev_estado["inf80"].iloc[:4].sum(), "prev4_sup": prev_estado["sup80"].iloc[:4].sum(),
        "prev_estado": prev_estado, "ultima": ultima, "criterio": desc.NOME_CRITERIO[args.criterio],
        "top_mun": tab_mun[tab_mun["populacao"] >= POP_MIN_RANKING].nlargest(15, "inc_prev4"),
        "metricas_h": mh.sort_values("erro_rel_estado_pct"),
        "conclusoes": "".join(f"<li>{c}</li>" for c in conclusoes),
    }
    relatorio = saida / "relatorio_preditivo.html"
    gerar_relatorio(relatorio, ctx)

    print("\nResumo")
    print(mh.sort_values("erro_rel_estado_pct")[["modelo", "conjunto", "erro_rel_estado_pct", "vies_estado_pct",
                                                  "acerto_top10_pct"]].round(1).to_string(index=False))
    print(f"\n   Próximas {H_PRINCIPAL} semanas: {fmt_num(ctx['prev4'], 0)} casos "
          f"(80%: {fmt_num(ctx['prev4_inf'], 0)} a {fmt_num(ctx['prev4_sup'], 0)})")
    print(f"   Tempo total: {time.time() - t0:.0f}s")
    print(f"\nRelatório: {relatorio}")
    if args.abrir:
        webbrowser.open(relatorio.as_uri())


if __name__ == "__main__":
    main()
