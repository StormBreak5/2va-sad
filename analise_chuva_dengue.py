#!/usr/bin/env python
"""
Chuva (INMET) x Dengue (SINAN) - Goiás, 2023 a 2025
====================================================

Lê os CSVs horários das estações automáticas do INMET e as notificações de
dengue do SINAN, coloca os dois na mesma escala de tempo (semana
epidemiológica e mês) e de espaço (estado, estação / município) e gera
gráficos, mapas de calor e um mapa interativo para comparar chuva e casos.

Uso (na pasta dos CSVs):
    python analise_chuva_dengue.py
    python analise_chuva_dengue.py --criterio confirmados
    python analise_chuva_dengue.py --sem-mapas      # sem internet: pula IBGE
    python analise_chuva_dengue.py --abrir          # abre o relatório no fim

Saídas em ./resultados  (detalhes no README.md).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

import relatorio as rel
import numpy as np
import pandas as pd
import matplotlib
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.colors import (BoundaryNorm, LinearSegmentedColormap,
                               ListedColormap, Normalize, PowerNorm,
                               TwoSlopeNorm, to_hex)
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from matplotlib.ticker import FuncFormatter

# ----------------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------------
ANOS = (2023, 2024, 2025)
INICIO = pd.Timestamp(f"{ANOS[0]}-01-01")
FIM = pd.Timestamp(f"{ANOS[-1]}-12-31")

FUSO_HORAS = -3          # INMET registra em UTC; Goiás = UTC-3
MIN_HORAS_DIA = 20       # dia válido: >= 20 das 24 leituras horárias
MIN_COBERTURA = 0.80     # mês válido: >= 80% dos dias com dado
MIN_DIAS_SEMANA = 6      # semana válida: >= 6 dos 7 dias com dado
MAX_PREC_HORA = 150.0    # mm/h acima disso = erro de sensor
MAX_DEFASAGEM_SEM = 12   # defasagens testadas entre chuva e casos (semanas)
MAX_DEFASAGEM_MES = 3    # idem, em meses
MIN_CASOS_REGIAO = 300   # região (estação) com menos casos fica fora da análise regional
MAX_FALTA_ANUAL = 0.10   # total anual da estação: meses sem dado podem somar até 10% da chuva do ano

CLASSI_DESCARTADO = {"5"}
CLASSI_CONFIRMADO = {"10", "11", "12"}  # dengue, c/ sinais de alarme, grave
UF_GOIAS = "52"
NOME_CRITERIO = {"provaveis": "prováveis", "confirmados": "confirmados"}
COL_PREC = "PRECIPITAÇÃO TOTAL, HORÁRIO (mm)"

# Faixas de incidência (casos / 100 mil hab.). 100 e 300 são os limiares de
# baixa / média / alta incidência usados pelo Ministério da Saúde.
BINS_INC = [0, 100, 300, 1000, 2000, 4000]

IBGE_URLS = {
    "malha_municipios.json": "https://servicodados.ibge.gov.br/api/v3/malhas/estados/52"
                             "?formato=application/vnd.geo+json&intrarregiao=municipio&qualidade=intermediaria",
    "malha_estado.json": "https://servicodados.ibge.gov.br/api/v3/malhas/estados/52"
                         "?formato=application/vnd.geo+json&qualidade=intermediaria",
    "populacao_2022.json": "https://servicodados.ibge.gov.br/api/v3/agregados/4709/periodos/2022/variaveis/93"
                           "?localidades=N6%5BN3%5B52%5D%5D",
}

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]

# Paleta: chuva = azul, dengue = laranja (mesma identidade em todos os gráficos)
COR = {
    "surface": "#fcfcfb", "ink": "#0b0b0b", "ink2": "#52514e", "muted": "#898781",
    "grid": "#e1e0d9", "axis": "#c3c2b7", "faixa": "#f1f0ec", "sem_dados": "#d6d4cc",
    "chuva": "#2a78d6", "dengue": "#eb6834", "neutro": "#c3c2b7",
}
COR_ANO = {2023: "#008300", 2024: "#6250d6", 2025: "#e87ba4"}
# Estações nos mapas de chuva: a forma (cheio × vazado) diferencia, não só a cor
MARCA_ESTACAO_USADA = {"s": 20, "color": COR["ink"], "edgecolors": COR["surface"], "linewidths": 1.0}
MARCA_ESTACAO_EXCLUIDA = {"s": 22, "color": COR["surface"], "edgecolors": COR["ink2"], "linewidths": 1.2}
MARCADOR_ANO = {2023: "o", 2024: "s", 2025: "^"}

CMAP_CHUVA = LinearSegmentedColormap.from_list(
    "chuva", ["#eef4fc", "#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"])
CMAP_DENGUE = LinearSegmentedColormap.from_list(
    "dengue", ["#fdf3ee", "#fbd6c3", "#f6ab86", "#ef8355", "#eb6834", "#c24d1c", "#8f3511", "#5e220a"])
CORES_INC = ["#fde7da", "#f9c3a5", "#f39466", "#eb6834", "#c24d1c", "#7f2f0f"]
CMAP_CORR = LinearSegmentedColormap.from_list(
    "corr", ["#0d366b", "#3987e5", "#b7d3f6", "#f0efec", "#f4b6b5", "#e34948", "#8f1d1d"])


# ----------------------------------------------------------------------------
# Utilidades
# ----------------------------------------------------------------------------
def fmt_num(valor, casas: int = 0) -> str:
    """Número no padrão brasileiro: 12345.6 -> '12.345,6'."""
    if valor is None or pd.isna(valor):
        return "—"
    s = f"{valor:,.{casas}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def fmt_compacto(valor) -> str:
    """12345 -> '12 mil'; 1234 -> '1,2 mil'."""
    if valor is None or pd.isna(valor):
        return "—"
    if abs(valor) >= 1e6:
        return f"{fmt_num(valor / 1e6, 1)} mi"
    if abs(valor) >= 1e4:
        return f"{fmt_num(valor / 1e3, 0)} mil"
    if abs(valor) >= 1e3:
        return f"{fmt_num(valor / 1e3, 1).removesuffix(',0')} mil"
    return fmt_num(valor, 0)


def rotulo_mes(data, com_ano: bool = True) -> str:
    data = pd.Timestamp(data)
    return f"{MESES[data.month - 1]}/{str(data.year)[2:]}" if com_ano else MESES[data.month - 1]


def nome_bonito(nome: str) -> str:
    """'SAO MIGUEL DO ARAGUAIA' -> 'Sao Miguel do Araguaia'."""
    minusculas = {"de", "do", "da", "dos", "das", "e"}
    saida = []
    for i, p in enumerate(str(nome).strip().lower().split()):
        if i > 0 and p in minusculas:
            saida.append(p)
        elif p.startswith("("):
            saida.append("(" + p[1:].capitalize())
        else:
            saida.append(p.capitalize())
    return " ".join(saida)


def chave_periodo(indice, freq: str) -> pd.DatetimeIndex:
    """Rótulo do período de cada data.
    'S' = semana epidemiológica (domingo a sábado), rotulada pelo domingo;
    'M' = mês (dia 1); 'A' = ano (1º de janeiro)."""
    indice = pd.DatetimeIndex(indice)
    if freq == "S":
        return indice - pd.to_timedelta((indice.day_of_week + 1) % 7, unit="D")
    if freq == "M":
        return indice.to_period("M").to_timestamp()
    if freq == "A":
        return indice.to_period("Y").to_timestamp()
    raise ValueError(freq)


def spearman(a: pd.Series, b: pd.Series) -> float:
    """Correlação de Spearman (Pearson dos postos) sem depender do SciPy."""
    return a.rank().corr(b.rank())


def configurar_estilo() -> None:
    plt.rcParams.update({
        "figure.facecolor": COR["surface"], "axes.facecolor": COR["surface"],
        "savefig.facecolor": COR["surface"], "savefig.dpi": 150, "savefig.bbox": "tight",
        "font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 9.5, "text.color": COR["ink"],
        "axes.edgecolor": COR["axis"], "axes.labelcolor": COR["ink2"], "axes.titlecolor": COR["ink"],
        "axes.titlesize": 11, "axes.titleweight": "semibold", "axes.titlelocation": "left",
        "axes.titlepad": 10, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "axes.grid.axis": "y", "axes.axisbelow": True,
        "grid.color": COR["grid"], "grid.linewidth": 0.6, "grid.linestyle": "-",
        "xtick.color": COR["axis"], "ytick.color": COR["axis"],
        "xtick.labelcolor": COR["ink2"], "ytick.labelcolor": COR["ink2"],
        "legend.frameon": False, "legend.fontsize": 9,
    })


# ----------------------------------------------------------------------------
# 1. Leitura dos dados
# ----------------------------------------------------------------------------
def carregar_chuva(pasta: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Retorna (diario, estacoes).
    diario: índice = dia (horário local), colunas = código WMO da estação,
            valores = chuva do dia em mm (NaN se o dia tem menos de MIN_HORAS_DIA leituras).
    estacoes: nome, lat, lon, altitude e cobertura de cada estação."""
    colunas = ["ESTACAO", "CODIGO (WMO)", "LATITUDE", "LONGITUDE", "ALTITUDE", "Data", "Hora UTC", COL_PREC]
    partes = []
    for ano in ANOS:
        arq = pasta / f"INMET_GO_{ano}_UNIFICADO.csv"
        if not arq.exists():
            sys.exit(f"Arquivo não encontrado: {arq}")
        print(f"   lendo {arq.name}")
        partes.append(pd.read_csv(arq, sep=";", decimal=",", encoding="utf-8-sig",
                                  usecols=colunas, low_memory=False))
    df = pd.concat(partes, ignore_index=True).rename(columns={
        "ESTACAO": "estacao", "CODIGO (WMO)": "codigo", "LATITUDE": "lat", "LONGITUDE": "lon",
        "ALTITUDE": "alt", "Data": "data", "Hora UTC": "hora", COL_PREC: "prec"})

    df["prec"] = pd.to_numeric(df["prec"], errors="coerce")
    df.loc[(df["prec"] < 0) | (df["prec"] > MAX_PREC_HORA), "prec"] = np.nan  # -9999 etc.

    hora = pd.to_numeric(df["hora"].astype(str).str.replace(r"\D", "", regex=True).str[:2],
                         errors="coerce").fillna(0)
    data = pd.to_datetime(df["data"].astype(str).str.replace("-", "/"), format="%Y/%m/%d", errors="coerce")
    df["dia"] = (data + pd.to_timedelta(hora + FUSO_HORAS, unit="h")).dt.normalize()

    g = df.groupby(["codigo", "dia"])["prec"]
    diario = g.sum().where(g.count() >= MIN_HORAS_DIA).unstack("codigo")
    diario = diario.reindex(pd.date_range(INICIO, FIM, freq="D"))
    diario.index.name = "dia"

    est = df.groupby("codigo").agg(nome=("estacao", "last"), lat=("lat", "last"),
                                   lon=("lon", "last"), alt=("alt", "last"))
    est["nome"] = est["nome"].map(nome_bonito)
    est = est.reindex(diario.columns)
    est["cobertura_dias"] = diario.notna().mean()
    print(f"   {len(est)} estações | {diario.notna().to_numpy().mean():.0%} dos dias-estação com dado válido")
    return diario, est


def carregar_dengue(pasta: Path, criterio: str) -> pd.DataFrame:
    """Uma linha por caso: data de início dos sintomas, município de residência (6 dígitos IBGE), óbito."""
    colunas = ["DT_SIN_PRI", "ID_MN_RESI", "SG_UF", "CLASSI_FIN", "EVOLUCAO"]
    partes = []
    for ano in ANOS:
        arq = pasta / f"dengue-go{ano}.csv"
        if not arq.exists():
            sys.exit(f"Arquivo não encontrado: {arq}")
        print(f"   lendo {arq.name}")
        partes.append(pd.read_csv(arq, usecols=colunas, dtype=str, low_memory=False))
    df = pd.concat(partes, ignore_index=True)
    total = len(df)

    df["data"] = pd.to_datetime(df["DT_SIN_PRI"], format="%Y-%m-%d", errors="coerce")
    classi = df["CLASSI_FIN"].fillna("").str.strip()
    manter = (df["SG_UF"] == UF_GOIAS) & df["data"].between(INICIO, FIM)
    if criterio == "confirmados":
        manter &= classi.isin(CLASSI_CONFIRMADO)
    else:  # casos prováveis = todas as notificações exceto descartadas
        manter &= ~classi.isin(CLASSI_DESCARTADO)
    df = df[manter]

    casos = pd.DataFrame({
        "data": df["data"].to_numpy(),
        "cod_mun": df["ID_MN_RESI"].fillna("").str.strip().str[:6].to_numpy(),
        "obito": (df["EVOLUCAO"] == "2").to_numpy(),   # 2 = óbito por dengue
    })
    print(f"   {fmt_num(total)} notificações lidas -> {fmt_num(len(casos))} casos {NOME_CRITERIO[criterio]} "
          f"entre {INICIO:%d/%m/%Y} e {FIM:%d/%m/%Y}")
    return casos


@dataclass
class Geo:
    municipios: pd.DataFrame              # índice cod_mun (6 díg.): nome, populacao, lat, lon (centroide)
    poligonos: dict[str, list[np.ndarray]]  # cod_mun -> anéis externos [(lon, lat), ...]
    contorno: list[np.ndarray]            # anéis externos do estado
    caminho_estado: MplPath


def _baixar_json(url: str, destino: Path):
    if not destino.exists():
        req = urllib.request.Request(url, headers={"User-Agent": "analise-chuva-dengue/1.0"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            destino.write_bytes(resp.read())
    return json.loads(destino.read_text(encoding="utf-8"))


def _aneis_externos(geometria: dict) -> list[np.ndarray]:
    if geometria["type"] == "Polygon":
        return [np.asarray(geometria["coordinates"][0], dtype=float)]
    return [np.asarray(p[0], dtype=float) for p in geometria["coordinates"]]


def _area_centroide(anel: np.ndarray) -> tuple[float, float, float]:
    x, y = anel[:, 0], anel[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cruz = x * y1 - x1 * y
    area = cruz.sum() / 2
    if abs(area) < 1e-12:
        return 0.0, x.mean(), y.mean()
    return abs(area), ((x + x1) * cruz).sum() / (6 * area), ((y + y1) * cruz).sum() / (6 * area)


def carregar_geo(pasta_cache: Path) -> Geo | None:
    """Malha municipal e população (Censo 2022) do IBGE, com cache local."""
    pasta_cache.mkdir(parents=True, exist_ok=True)
    try:
        malha = _baixar_json(IBGE_URLS["malha_municipios.json"], pasta_cache / "malha_municipios.json")
        estado = _baixar_json(IBGE_URLS["malha_estado.json"], pasta_cache / "malha_estado.json")
        pop = _baixar_json(IBGE_URLS["populacao_2022.json"], pasta_cache / "populacao_2022.json")
    except Exception as erro:  # sem internet, API fora do ar, etc.
        print(f"   [aviso] não foi possível obter dados do IBGE ({erro}).")
        print("           Mapas e incidência por 100 mil hab. serão omitidos.")
        return None

    poligonos = {f["properties"]["codarea"][:6]: _aneis_externos(f["geometry"]) for f in malha["features"]}
    contorno = [anel for f in estado["features"] for anel in _aneis_externos(f["geometry"])]

    linhas = []
    for s in pop[0]["resultados"][0]["series"]:
        loc = s["localidade"]
        linhas.append((loc["id"][:6], loc["nome"].rsplit(" - ", 1)[0],
                       pd.to_numeric(s["serie"].get("2022"), errors="coerce")))
    mun = pd.DataFrame(linhas, columns=["cod_mun", "nome", "populacao"]).set_index("cod_mun")
    mun = mun[mun.index.isin(list(poligonos))]
    centros = {cod: _area_centroide(max(aneis, key=lambda a: _area_centroide(a)[0]))
               for cod, aneis in poligonos.items()}
    mun["lon"] = [centros[c][1] for c in mun.index]
    mun["lat"] = [centros[c][2] for c in mun.index]

    caminho = MplPath.make_compound_path(*[MplPath(a) for a in contorno])
    print(f"   {len(mun)} municípios | população (Censo 2022): {fmt_num(mun['populacao'].sum())}")
    return Geo(mun, poligonos, contorno, caminho)


# ----------------------------------------------------------------------------
# 2. Agregação e cruzamento
# ----------------------------------------------------------------------------
def acumular(diario, freq: str, min_cobertura: float):
    """Chuva acumulada por período. O total é (média dos dias válidos x nº de dias),
    o que corrige pequenas falhas; períodos abaixo da cobertura mínima viram NaN.
    Semanas incompletas (início/fim da série) são descartadas."""
    chave = chave_periodo(diario.index, freq)
    dias = pd.Series(1, index=diario.index).groupby(chave).sum()
    media = diario.groupby(chave).mean()
    cobertura = diario.notna().groupby(chave).sum().div(dias, axis=0)
    total = media.mul(dias, axis=0).where(cobertura >= min_cobertura)
    if freq == "S":
        completas = dias.index[dias.to_numpy() == 7]
        total, cobertura = total.loc[completas], cobertura.loc[completas]
    return total, cobertura


def contar_casos(casos: pd.DataFrame, freq: str, indice, por: str | None = None):
    chave = chave_periodo(casos["data"], freq)
    if por is None:
        return casos.groupby(chave.to_numpy()).size().reindex(indice, fill_value=0)
    tab = casos.groupby([chave.to_numpy(), casos[por].to_numpy()]).size().unstack(fill_value=0)
    return tab.reindex(indice, fill_value=0)


def correlacao_defasada(chuva: pd.Series, casos: pd.Series, max_lag: int) -> pd.DataFrame:
    """Correlação entre a chuva de k períodos atrás e os casos de agora, k = 0..max_lag."""
    linhas = []
    for k in range(max_lag + 1):
        par = pd.concat([chuva.shift(k), casos], axis=1, keys=["chuva", "casos"]).dropna()
        ok = len(par) >= 10
        linhas.append({"defasagem": k, "n": len(par),
                       "spearman": spearman(par["chuva"], par["casos"]) if ok else np.nan,
                       "pearson": par["chuva"].corr(par["casos"]) if ok else np.nan})
    return pd.DataFrame(linhas).set_index("defasagem")


def chuva_anual_estacoes(mensal_est: pd.DataFrame, mensal_estado: pd.Series) -> pd.DataFrame:
    """Total anual por estação. Meses sem dado são preenchidos com a média do
    estado naquele mês, mas só se esses meses somarem no máximo
    MAX_FALTA_ANUAL da chuva do ano (ou seja, falhas na seca são toleradas,
    falhas no período chuvoso invalidam o ano)."""
    anos = mensal_est.index.year
    estado = mensal_estado.reindex(mensal_est.index)
    falta = mensal_est.isna().mul(estado, axis=0).groupby(anos).sum()
    peso_falta = falta.div(estado.groupby(anos).sum(), axis=0)
    total = mensal_est.apply(lambda col: col.fillna(estado)).groupby(anos).sum()
    return total.where(peso_falta <= MAX_FALTA_ANUAL)


def estacao_mais_proxima(mun: pd.DataFrame, est: pd.DataFrame) -> pd.DataFrame:
    """Para cada município, a estação mais próxima (distância de Haversine)."""
    la1, lo1 = np.radians(mun["lat"].to_numpy())[:, None], np.radians(mun["lon"].to_numpy())[:, None]
    la2, lo2 = np.radians(est["lat"].to_numpy())[None, :], np.radians(est["lon"].to_numpy())[None, :]
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    dist = 2 * 6371 * np.arcsin(np.sqrt(a))
    j = dist.argmin(axis=1)
    return pd.DataFrame({"estacao": est.index.to_numpy()[j], "dist_km": dist[np.arange(len(j)), j]},
                        index=mun.index)


def analise_regional(chuva_s_est, casos, geo: Geo, est, semanas):
    """Cada município é ligado à estação mais próxima (com boa cobertura);
    correlaciona a chuva semanal de cada estação com os casos da sua 'região'."""
    cobertura = chuva_s_est.notna().mean()
    boas = cobertura.index[cobertura >= 0.8]
    if len(boas) < 3:
        return None, None
    vinculo = estacao_mais_proxima(geo.municipios, est.loc[boas])
    rotulados = casos.assign(estacao=casos["cod_mun"].map(vinculo["estacao"])).dropna(subset=["estacao"])
    casos_est = contar_casos(rotulados, "S", semanas, por="estacao")

    matriz, info = {}, []
    for cod in boas:
        serie = casos_est[cod] if cod in casos_est else pd.Series(0, index=semanas)
        if serie.sum() < MIN_CASOS_REGIAO:
            continue
        corr = correlacao_defasada(chuva_s_est[cod], serie, MAX_DEFASAGEM_SEM)["spearman"]
        matriz[cod] = corr
        muns = vinculo.index[vinculo["estacao"] == cod]
        info.append({"codigo": cod, "estacao": est.at[cod, "nome"], "lat": est.at[cod, "lat"],
                     "municipios": len(muns), "populacao": geo.municipios.loc[muns, "populacao"].sum(),
                     "casos": int(serie.sum()), "cobertura_semanas": cobertura[cod],
                     "melhor_defasagem_sem": int(corr.idxmax()), "rho_max": corr.max()})
    if not matriz:
        return None, None
    info = pd.DataFrame(info).set_index("codigo").sort_values("lat", ascending=False)
    matriz = pd.DataFrame(matriz).T.loc[info.index]
    return matriz, info


# ----------------------------------------------------------------------------
# 3. Interpolação espacial da chuva (IDW)
# ----------------------------------------------------------------------------
def _merc(lat):
    return np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _merc_inv(y):
    return np.degrees(2 * np.arctan(np.exp(y)) - np.pi / 2)


def criar_grade(geo: Geo, nx: int = 320, ny: int = 320, margem: float = 0.15) -> dict:
    """Grade regular em longitude e em y de Mercator (assim a imagem encaixa sem
    distorção no mapa web); 'dentro' marca os pontos dentro de Goiás."""
    pts = np.vstack(geo.contorno)
    lon_min, lat_min = pts.min(axis=0) - margem
    lon_max, lat_max = pts.max(axis=0) + margem
    lon = np.linspace(lon_min, lon_max, nx)
    lat = _merc_inv(np.linspace(_merc(lat_min), _merc(lat_max), ny))
    LON, LAT = np.meshgrid(lon, lat)
    dentro = geo.caminho_estado.contains_points(np.column_stack([LON.ravel(), LAT.ravel()])).reshape(LAT.shape)
    return {"lon": lon, "lat": lat, "LON": LON, "LAT": LAT, "dentro": dentro}


def idw(grade: dict, xs, ys, vs, potencia: float = 2.0) -> np.ndarray:
    """Inverso da distância ponderada: cada ponto recebe a média das estações,
    com peso 1/d^potencia."""
    LON, LAT = grade["LON"][..., None], grade["LAT"][..., None]
    kx = 111.32 * np.cos(np.radians(grade["lat"].mean()))
    d = np.maximum(np.hypot((LON - xs) * kx, (LAT - ys) * 110.57), 1e-6)
    w = 1.0 / d ** potencia
    return (w * vs).sum(axis=-1) / w.sum(axis=-1)


# ----------------------------------------------------------------------------
# 4. Gráficos
# ----------------------------------------------------------------------------
FIGURAS: list[tuple[str, str, str]] = []   # (arquivo, título, legenda) para o relatório


def salvar(fig, pasta: Path, nome: str, titulo: str, legenda: str, manter_aberta: bool) -> None:
    fig.savefig(pasta / nome)
    FIGURAS.append((nome, titulo, legenda))
    if not manter_aberta:
        plt.close(fig)
    print(f"   graficos/{nome}")


def _sombrear_periodo_chuvoso(ax) -> None:
    """Faixa neutra no período chuvoso típico de Goiás (outubro a abril)."""
    inicios = [INICIO] + [pd.Timestamp(f"{a}-10-01") for a in ANOS]
    for ini in inicios:
        fim = min(pd.Timestamp(f"{ini.year + (ini.month >= 10)}-05-01"), FIM + pd.Timedelta(days=1))
        ax.axvspan(ini, fim, color=COR["faixa"], zorder=0, lw=0)


def _eixo_x_meses(ax) -> None:
    ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 4, 7, 10]))
    ax.xaxis.set_major_formatter(FuncFormatter(
        lambda v, _: (lambda d: f"{MESES[d.month - 1]}\n{d.year}" if d.month == 1 else MESES[d.month - 1])(
            mdates.num2date(v))))
    ax.set_xlim(INICIO, FIM + pd.Timedelta(days=1))


def _rotular_picos_anuais(ax, x, y: pd.Series, fmt) -> None:
    for ano in ANOS:
        sel = y[y.index.year == ano]
        if sel.dropna().empty:
            continue
        i = sel.idxmax()
        pos = y.index.get_loc(i)
        borda = pos == 0  # primeira barra: alinha à esquerda para não invadir o eixo y
        ax.annotate(fmt(sel[i]), (x[pos], sel[i]), xytext=(-12 if borda else 0, 3),
                    textcoords="offset points", ha="left" if borda else "center", va="bottom",
                    fontsize=8.5, color=COR["ink2"])
    ax.set_ylim(0, np.nanmax(y.to_numpy()) * 1.14)


def fig_series_mensais(serie_m: pd.DataFrame, pasta: Path, aberta: bool) -> None:
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7), sharex=True, gridspec_kw={"hspace": 0.32})
    x = serie_m.index + pd.Timedelta(days=15)
    for ax in (ax1, ax2):
        _sombrear_periodo_chuvoso(ax)
        for ano in ANOS[1:]:
            ax.axvline(pd.Timestamp(f"{ano}-01-01"), color=COR["axis"], lw=0.8, zorder=1)
    ax1.bar(x, serie_m["chuva_mm"], width=24, color=COR["chuva"], zorder=2)
    ax2.bar(x, serie_m["casos"], width=24, color=COR["dengue"], zorder=2)
    _rotular_picos_anuais(ax1, x, serie_m["chuva_mm"], lambda v: f"{fmt_num(v)} mm")
    _rotular_picos_anuais(ax2, x, serie_m["casos"], fmt_compacto)
    ax1.set_title("Chuva no mês — média das estações do INMET em Goiás")
    ax1.set_ylabel("mm")
    ax2.set_title("Casos de dengue por mês de início dos sintomas — residentes em Goiás")
    ax2.set_ylabel("casos")
    ax2.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_compacto(v)))
    _eixo_x_meses(ax2)
    fig.text(0.125, 0.005, "Faixas cinza: período chuvoso típico (out–abr). Rótulos: mês de pico de cada ano.",
             fontsize=8.5, color=COR["muted"])
    salvar(fig, pasta, "01_series_mensais_chuva_dengue.png", "Chuva e casos de dengue mês a mês",
           "Os dois painéis compartilham o mesmo eixo de tempo: compare quando a chuva sobe "
           "e quando os casos sobem.", aberta)


def fig_semanal_indexado(serie_s: pd.DataFrame, lag: int, rho: float, pasta: Path, aberta: bool) -> None:
    chuva = serie_s["chuva_mm"].rolling(5, center=True, min_periods=3).mean()
    idx_chuva = chuva / chuva.max() * 100
    idx_casos = serie_s["casos"] / serie_s["casos"].max() * 100
    fig, axes = plt.subplots(2, 1, figsize=(12, 7), sharex=True, gridspec_kw={"hspace": 0.32})
    paineis = [(axes[0], idx_chuva, "Mesma semana: a chuva sobe antes dos casos"),
               (axes[1], idx_chuva.shift(lag),
                f"Chuva deslocada {lag} semanas para a frente (defasagem de maior correlação, ρ = {fmt_num(rho, 2)})")]
    for ax, ch, titulo in paineis:
        _sombrear_periodo_chuvoso(ax)
        ax.plot(ch.index, ch, color=COR["chuva"], lw=2, label="Chuva semanal (média móvel de 5 semanas)")
        ax.plot(idx_casos.index, idx_casos, color=COR["dengue"], lw=2, label="Casos de dengue na semana")
        ax.set_title(titulo)
        ax.set_ylabel("% do máximo do período")
        ax.set_ylim(0, 112)
    axes[0].legend(loc="upper right", ncol=1, fontsize=8.5)
    for ax, ch, _ in paineis:  # rótulo direto no fim de cada linha
        for serie, nome, cor in ((ch, "chuva", COR["chuva"]), (idx_casos, "casos", COR["dengue"])):
            ultimo = serie.dropna()
            ax.annotate(nome, (ultimo.index[-1], ultimo.iloc[-1]), xytext=(4, 0), textcoords="offset points",
                        va="center", fontsize=8.5, color=COR["ink2"], annotation_clip=False)
    _eixo_x_meses(axes[1])
    fig.text(0.125, 0.005, "Cada série está em % do seu próprio máximo para caberem num único eixo. "
             "Semanas epidemiológicas (domingo a sábado).", fontsize=8.5, color=COR["muted"])
    salvar(fig, pasta, "02_series_semanais_defasagem.png", "Semana a semana, com a defasagem",
           f"No painel de baixo a chuva foi empurrada {lag} semanas: é o atraso típico entre a chuva "
           "e a alta de casos (tempo de criação do mosquito + incubação).", aberta)


def _heatmap(ax, matriz: pd.DataFrame, cmap, norm, linhas=None, colunas=None, anotar=None,
             fonte: float = 8.0, gap: float = 1.5):
    valores = matriz.to_numpy(dtype=float)
    nl, nc = valores.shape
    cmap = cmap.copy()
    cmap.set_bad(COR["sem_dados"])
    mesh = ax.pcolormesh(np.arange(nc + 1), np.arange(nl + 1), np.ma.masked_invalid(valores),
                         cmap=cmap, norm=norm, edgecolors=COR["surface"], linewidth=gap)
    ax.set_xlim(0, nc)
    ax.set_ylim(nl, 0)
    ax.set_xticks(np.arange(nc) + 0.5, list(matriz.columns) if colunas is None else colunas)
    ax.set_yticks(np.arange(nl) + 0.5, list(matriz.index) if linhas is None else linhas)
    ax.tick_params(length=0)
    ax.grid(False)
    for lado in ax.spines.values():
        lado.set_visible(False)
    if anotar is not None:
        for i in range(nl):
            for j in range(nc):
                v = valores[i, j]
                if np.isnan(v):
                    continue
                r, g, b, _ = cmap(norm(v))
                escuro = 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.5
                ax.text(j + 0.5, i + 0.5, anotar(v), ha="center", va="center", fontsize=fonte,
                        color="#ffffff" if escuro else COR["ink"])
    return mesh


def fig_heatmap_mes_ano(serie_m: pd.DataFrame, pasta: Path, aberta: bool) -> None:
    def pivot(col):
        t = serie_m[col].to_frame("v").assign(ano=serie_m.index.year, mes=serie_m.index.month)
        return t.pivot(index="ano", columns="mes", values="v").reindex(columns=range(1, 13))

    chuva, casos = pivot("chuva_mm"), pivot("casos")
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 5.6), gridspec_kw={"hspace": 0.55})
    m1 = _heatmap(ax1, chuva, CMAP_CHUVA, Normalize(0, np.nanmax(chuva.to_numpy())),
                  colunas=MESES, anotar=lambda v: fmt_num(v))
    m2 = _heatmap(ax2, casos, CMAP_DENGUE, PowerNorm(0.5, 0, np.nanmax(casos.to_numpy())),
                  colunas=MESES, anotar=fmt_compacto)
    ax1.set_title("Chuva no mês (mm) — média das estações")
    ax2.set_title("Casos de dengue no mês")
    for ax, m, rot in ((ax1, m1, "mm"), (ax2, m2, "casos")):
        cb = fig.colorbar(m, ax=ax, pad=0.01, fraction=0.025)
        cb.outline.set_visible(False)
        cb.set_label(rot)
        cb.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt_compacto(v)))
    fig.text(0.125, 0.0, "Escala de casos em raiz quadrada para que os meses fora da epidemia de 2024 "
             "também mostrem variação.", fontsize=8.5, color=COR["muted"])
    salvar(fig, pasta, "03_mapa_calor_mes_ano.png", "Mapa de calor mês × ano",
           "Mesma grade para chuva e dengue: leia a coluna de um mês nos dois painéis.", aberta)


def fig_heatmap_estacoes(mensal_est: pd.DataFrame, est: pd.DataFrame, pasta: Path, aberta: bool) -> None:
    ordem = est.sort_values("lat", ascending=False).index
    matriz = mensal_est[ordem].T
    linhas = [f"{est.at[c, 'nome']} ({c})" for c in ordem]
    fig, ax = plt.subplots(figsize=(13, 8.2))
    m = _heatmap(ax, matriz, CMAP_CHUVA, PowerNorm(0.6, 0, np.nanpercentile(matriz.to_numpy(), 99.5)),
                 linhas=linhas, colunas=[rotulo_mes(d) for d in matriz.columns], gap=1.0)
    ax.tick_params(axis="x", labelrotation=90, labelsize=7.5)
    ax.tick_params(axis="y", labelsize=8)
    for k in range(12, matriz.shape[1], 12):
        ax.axvline(k, color=COR["ink2"], lw=0.8)
    ax.set_title("Chuva mensal por estação do INMET (mm) — estações de norte (topo) a sul")
    cb = fig.colorbar(m, ax=ax, pad=0.01, fraction=0.02, extend="max")
    cb.outline.set_visible(False)
    cb.set_label("mm no mês")
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=COR["sem_dados"])],
              labels=["sem dados suficientes (< 80% dos dias)"], loc="upper left",
              bbox_to_anchor=(0, -0.09), fontsize=8.5)
    salvar(fig, pasta, "04_mapa_calor_chuva_estacoes.png", "Chuva por estação e mês",
           "Mostra a estação chuvosa em cada ponto do estado e onde há falhas de medição.", aberta)


def fig_heatmap_municipios(casos, geo: Geo, meses, pasta: Path, aberta: bool, top: int = 20) -> None:
    mensal = contar_casos(casos, "M", meses, por="cod_mun")
    top_cod = mensal.sum().sort_values(ascending=False).index[:top]
    top_cod = [c for c in top_cod if c in geo.municipios.index]
    pop = geo.municipios.loc[top_cod, "populacao"]
    incid = mensal[top_cod].div(pop, axis=1).mul(1e5).T
    linhas = [f"{geo.municipios.at[c, 'nome']} ({fmt_compacto(mensal[c].sum())})" for c in top_cod]
    fig, ax = plt.subplots(figsize=(13, 7))
    m = _heatmap(ax, incid, CMAP_DENGUE, PowerNorm(0.5, 0, np.nanmax(incid.to_numpy())),
                 linhas=linhas, colunas=[rotulo_mes(d) for d in incid.columns], gap=1.0)
    ax.tick_params(axis="x", labelrotation=90, labelsize=7.5)
    ax.tick_params(axis="y", labelsize=8.5)
    for k in range(12, incid.shape[1], 12):
        ax.axvline(k, color=COR["ink2"], lw=0.8)
    ax.set_title(f"Incidência mensal de dengue (casos por 100 mil hab.) — {len(top_cod)} municípios "
                 "com mais casos (total de casos entre parênteses)")
    cb = fig.colorbar(m, ax=ax, pad=0.01, fraction=0.02)
    cb.outline.set_visible(False)
    cb.set_label("casos / 100 mil hab. no mês")
    salvar(fig, pasta, "05_mapa_calor_dengue_municipios.png", "Dengue por município e mês",
           "Incidência (e não número bruto) para comparar cidades de tamanhos diferentes.", aberta)


def fig_correlacao(corr_s: pd.DataFrame, pasta: Path, aberta: bool) -> None:
    melhor = corr_s["spearman"].idxmax()
    fig, ax = plt.subplots(figsize=(10, 4.6))
    cores = [COR["chuva"] if k == melhor else COR["neutro"] for k in corr_s.index]
    ax.bar(corr_s.index, corr_s["spearman"], color=cores, width=0.7)
    ax.axhline(0, color=COR["axis"], lw=0.8)
    v = corr_s.at[melhor, "spearman"]
    ax.annotate(f"ρ = {fmt_num(v, 2)}\n{melhor} semanas", (melhor, v), xytext=(0, 4),
                textcoords="offset points", ha="center", va="bottom", fontsize=9, color=COR["ink"])
    ax.set_xticks(corr_s.index)
    ax.set_xlabel("defasagem (semanas): chuva de k semanas atrás × casos da semana")
    ax.set_ylabel("correlação de Spearman (ρ)")
    ax.set_ylim(min(0, corr_s["spearman"].min() - 0.05), 1)
    ax.set_title("Quanto tempo depois da chuva os casos aparecem? — Goiás, semanal")
    salvar(fig, pasta, "06_correlacao_defasagem.png", "Correlação chuva × casos por defasagem",
           "Barra azul = defasagem com maior correlação. ρ perto de 1 = os dois sobem e descem juntos.", aberta)


def fig_correlacao_regional(matriz: pd.DataFrame, info: pd.DataFrame, pasta: Path, aberta: bool) -> None:
    linhas = [f"{r.estacao} — {r.municipios} mun., {fmt_compacto(r.casos)} casos" for r in info.itertuples()]
    lim = max(0.1, np.nanmax(np.abs(matriz.to_numpy())))
    fig, ax = plt.subplots(figsize=(11, 0.42 * len(matriz) + 1.8))
    m = _heatmap(ax, matriz, CMAP_CORR, TwoSlopeNorm(0, -lim, lim), linhas=linhas,
                 colunas=[str(k) for k in matriz.columns])
    for i, (cod, linha) in enumerate(matriz.iterrows()):
        j = int(np.nanargmax(linha.to_numpy()))
        ax.add_patch(plt.Rectangle((j + 0.06, i + 0.06), 0.88, 0.88, fill=False, ec=COR["ink"], lw=1.2))
        r, g, b, _ = CMAP_CORR(TwoSlopeNorm(0, -lim, lim)(linha.iloc[j]))
        ax.text(j + 0.5, i + 0.5, fmt_num(linha.iloc[j], 2), ha="center", va="center", fontsize=7.5,
                color="#ffffff" if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.5 else COR["ink"])
    ax.set_xlabel("defasagem (semanas)")
    ax.set_title("Correlação chuva × dengue por região (municípios ligados à estação mais próxima)")
    cb = fig.colorbar(m, ax=ax, pad=0.01, fraction=0.025)
    cb.outline.set_visible(False)
    cb.set_label("Spearman ρ")
    salvar(fig, pasta, "07_correlacao_regional.png", "Correlação por região do estado",
           "Cada linha é uma estação do INMET e os municípios mais próximos dela; o quadro marcado "
           "é a defasagem de maior correlação naquela região.", aberta)


def fig_dispersao(serie_m: pd.DataFrame, lag_m: int, rho_m: float, pasta: Path, aberta: bool) -> None:
    dados = pd.DataFrame({"chuva": serie_m["chuva_mm"].shift(lag_m), "casos": serie_m["casos"]}).dropna()
    fig, ax = plt.subplots(figsize=(9, 6))
    for ano in ANOS:
        d = dados[dados.index.year == ano]
        ax.scatter(d["chuva"], d["casos"], s=58, color=COR_ANO[ano], marker=MARCADOR_ANO[ano],
                   edgecolors=COR["surface"], linewidths=2, label=str(ano), zorder=3)
    ax.set_yscale("log")
    marcas = [m for m in (1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5)
              if dados["casos"].min() / 1.5 <= m <= dados["casos"].max() * 1.5]
    ax.set_yticks(marcas, [fmt_compacto(m) for m in marcas])
    ax.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
    ax.grid(True, axis="both")
    for ano in ANOS:  # rótulo só no mês de mais casos de cada ano
        d = dados[dados.index.year == ano]
        if d.empty:
            continue
        i = d["casos"].idxmax()
        ax.annotate(rotulo_mes(i), (d.at[i, "chuva"], d.at[i, "casos"]), xytext=(7, 0),
                    textcoords="offset points", va="center", fontsize=8.5, color=COR["ink2"])
    txt = "do mesmo mês" if lag_m == 0 else f"de {lag_m} {'mês' if lag_m == 1 else 'meses'} antes"
    ax.set_xlabel(f"chuva {txt} (mm)")
    ax.set_ylabel("casos de dengue no mês (escala log)")
    ax.set_title(f"Chuva {txt} × casos do mês — Spearman ρ = {fmt_num(rho_m, 2)}")
    ax.legend(title="ano", loc="lower right")
    salvar(fig, pasta, "08_dispersao_chuva_casos.png", "Dispersão mensal chuva × casos",
           "Cada ponto é um mês. Cores e formas indicam o ano.", aberta)


def _desenhar_estado(ax, geo: Geo) -> PathPatch:
    patch = PathPatch(geo.caminho_estado, transform=ax.transData, facecolor="none",
                      edgecolor=COR["ink2"], lw=0.8, zorder=4)
    ax.add_patch(patch)
    pts = np.vstack(geo.contorno)
    ax.set_xlim(pts[:, 0].min() - 0.1, pts[:, 0].max() + 0.1)
    ax.set_ylim(pts[:, 1].min() - 0.1, pts[:, 1].max() + 0.1)
    ax.set_aspect(1 / np.cos(np.radians(pts[:, 1].mean())))
    ax.set_axis_off()
    return patch


def _cor_incidencia(v) -> str | None:
    if pd.isna(v):
        return None
    return CORES_INC[int(np.searchsorted(BINS_INC, v, side="right")) - 1]


def fig_mapas_anuais(geo: Geo, grade: dict, superficies: dict, anual_est, est, incid_ano: pd.DataFrame,
                     norm_chuva, pasta: Path, aberta: bool) -> None:
    fig, axes = plt.subplots(2, len(ANOS), figsize=(13.5, 9.6), layout="constrained")
    cmap_inc = ListedColormap(CORES_INC)
    cmap_inc.set_bad(COR["sem_dados"])
    norm_inc = BoundaryNorm(BINS_INC, ncolors=len(CORES_INC), extend="max")
    polys, cods = [], []
    for cod, aneis in geo.poligonos.items():
        for anel in aneis:
            polys.append(anel)
            cods.append(cod)
    for j, ano in enumerate(ANOS):
        ax = axes[0, j]
        patch = _desenhar_estado(ax, geo)
        mesh = ax.pcolormesh(grade["lon"], grade["lat"], superficies[ano], cmap=CMAP_CHUVA,
                             norm=norm_chuva, shading="nearest", rasterized=True)
        mesh.set_clip_path(patch)
        validas = anual_est.loc[ano].dropna().index
        excluidas = est.index.difference(validas)
        # cheio = entrou na interpolação; vazado = estação existe, mas sem dados suficientes no ano
        ax.scatter(est.loc[validas, "lon"], est.loc[validas, "lat"], **MARCA_ESTACAO_USADA, zorder=6)
        ax.scatter(est.loc[excluidas, "lon"], est.loc[excluidas, "lat"], **MARCA_ESTACAO_EXCLUIDA, zorder=5)
        ax.set_title(f"Chuva acumulada em {ano} · {len(validas)} de {len(est)} estações", loc="center")

        ax = axes[1, j]
        valores = np.array([incid_ano.at[c, ano] if c in incid_ano.index else np.nan for c in cods])
        pc = PolyCollection(polys, array=np.ma.masked_invalid(valores), cmap=cmap_inc, norm=norm_inc,
                            edgecolors=COR["surface"], linewidths=0.35)
        ax.add_collection(pc)
        _desenhar_estado(ax, geo)
        ax.set_title(f"Incidência de dengue em {ano}", loc="center")
    cb1 = fig.colorbar(mesh, ax=axes[0, :], shrink=0.8, pad=0.02)
    cb1.set_label("mm no ano (interpolado das estações)")
    cb1.outline.set_visible(False)
    cb2 = fig.colorbar(pc, ax=axes[1, :], shrink=0.8, pad=0.02, extend="max", spacing="uniform")
    cb2.set_label("casos por 100 mil hab. no ano")
    cb2.outline.set_visible(False)
    marca = lambda m: {"marker": "o", "linestyle": "", "markersize": 7, "markerfacecolor": m["color"],
                       "markeredgecolor": m["edgecolors"], "markeredgewidth": m["linewidths"]}
    fig.legend(handles=[Line2D([], [], **marca(MARCA_ESTACAO_USADA),
                               label="estação usada na interpolação (dados suficientes no ano)"),
                        Line2D([], [], **marca(MARCA_ESTACAO_EXCLUIDA),
                               label="estação sem dados suficientes no ano (fora da interpolação)")],
               loc="outside upper center", ncols=2, fontsize=9, handletextpad=0.4, columnspacing=2.2)
    fig.text(0.0, -0.01, "Uma estação fica fora do ano quando os meses sem medição somam mais de 10% da chuva do ano. "
             "Incidência: até 100 baixa, 100–300 média, acima de 300 alta.", fontsize=8.5, color=COR["muted"])
    salvar(fig, pasta, "09_mapas_chuva_dengue_por_ano.png", "Mapas de calor: chuva × dengue por ano",
           "Linha de cima: chuva interpolada a partir das estações. Linha de baixo: incidência de "
           "dengue por município. Mesma escala nos três anos.", aberta)


# ----------------------------------------------------------------------------
# 5. Mapa interativo (folium)
# ----------------------------------------------------------------------------
def mapa_interativo(geo: Geo, grade: dict, superficies: dict, anual_est, est, casos_ano, incid_ano,
                    norm_chuva, destino: Path) -> bool:
    try:
        import folium
        from folium.plugins import DualMap, HeatMap
    except ImportError:
        print("   [aviso] folium não instalado: mapa interativo omitido (pip install folium)")
        return False

    centro = [float(geo.municipios["lat"].mean()), float(geo.municipios["lon"].mean())]
    m = DualMap(location=centro, zoom_start=6, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", control=False).add_to(m)
    lon, lat, dentro = grade["lon"], grade["lat"], grade["dentro"]
    limites = [[float(lat.min()), float(lon.min())], [float(lat.max()), float(lon.max())]]

    mapa_feicoes = {cod: {"type": "Polygon", "coordinates": [a.tolist() for a in aneis]}
                    if len(aneis) == 1 else
                    {"type": "MultiPolygon", "coordinates": [[a.tolist()] for a in aneis]}
                    for cod, aneis in geo.poligonos.items()}

    for ano in ANOS:
        mostrar = ano == ANOS[-1]
        validas = anual_est.loc[ano].dropna()
        vinculo = estacao_mais_proxima(geo.municipios, est.loc[validas.index]) if len(validas) else None

        # --- lado esquerdo: chuva ---
        fg = folium.FeatureGroup(name=f"Chuva {ano}", show=mostrar)
        rgba = CMAP_CHUVA(norm_chuva(superficies[ano]), bytes=True)
        rgba[..., 3] = np.where(dentro, 255, 0)
        folium.raster_layers.ImageOverlay(image=rgba, bounds=limites, origin="lower", opacity=0.75,
                                          mercator_project=False).add_to(fg)
        for cod, r in est.iterrows():
            v = anual_est.at[ano, cod] if cod in anual_est.columns else np.nan
            dica = f"<b>{html.escape(r['nome'])}</b> ({cod})<br>{ano}: " + (
                f"{fmt_num(v)} mm" if pd.notna(v) else "dados insuficientes")
            folium.CircleMarker([r["lat"], r["lon"]], radius=6 if pd.notna(v) else 4, weight=2,
                                color="#ffffff" if pd.notna(v) else COR["muted"],
                                fill=True, fill_opacity=1 if pd.notna(v) else 0.3,
                                fill_color=to_hex(CMAP_CHUVA(norm_chuva(v))) if pd.notna(v) else COR["sem_dados"],
                                tooltip=dica).add_to(fg)
        fg.add_to(m.m1)

        # --- lado direito: dengue ---
        feicoes = []
        for cod, geom in mapa_feicoes.items():
            nome = geo.municipios.at[cod, "nome"] if cod in geo.municipios.index else cod
            n = casos_ano.at[cod, ano] if cod in casos_ano.index else 0
            inc = incid_ano.at[cod, ano] if cod in incid_ano.index else np.nan
            est_txt, chuva_txt = "—", "—"
            if vinculo is not None and cod in vinculo.index:
                ce = vinculo.at[cod, "estacao"]
                est_txt = f"{est.at[ce, 'nome']} ({fmt_num(vinculo.at[cod, 'dist_km'])} km)"
                chuva_txt = f"{fmt_num(validas[ce])} mm"
            feicoes.append({"type": "Feature", "geometry": geom, "properties": {
                "nome": nome, "casos": fmt_num(n), "incid": fmt_num(inc, 1),
                "estacao": est_txt, "chuva": chuva_txt, "_cor": _cor_incidencia(inc) or COR["sem_dados"]}})
        fg = folium.FeatureGroup(name=f"Dengue {ano} (incidência)", show=mostrar)
        folium.GeoJson(
            {"type": "FeatureCollection", "features": feicoes},
            style_function=lambda f: {"fillColor": f["properties"]["_cor"], "color": "#ffffff",
                                      "weight": 0.6, "fillOpacity": 0.85},
            highlight_function=lambda f: {"weight": 2.5, "color": COR["ink"]},
            tooltip=folium.GeoJsonTooltip(
                fields=["nome", "casos", "incid", "estacao", "chuva"],
                aliases=["Município", f"Casos em {ano}", "Por 100 mil hab.",
                         "Estação INMET mais próxima", f"Chuva em {ano} na estação"]),
        ).add_to(fg)
        fg.add_to(m.m2)

        # mapa de calor de densidade de casos (raiz dos casos, p/ não ofuscar o interior)
        pesos = casos_ano[ano].reindex(geo.municipios.index).fillna(0) ** 0.5
        pontos = [[float(geo.municipios.at[c, "lat"]), float(geo.municipios.at[c, "lon"]),
                   float(p / pesos.max())] for c, p in pesos.items() if p > 0]
        fg = folium.FeatureGroup(name=f"Dengue {ano} (calor de casos)", show=False)
        HeatMap(pontos, radius=22, blur=18, min_opacity=0.25,
                gradient={0.2: "#fbd6c3", 0.45: "#f6ab86", 0.7: "#eb6834", 1.0: "#7f2f0f"}).add_to(fg)
        fg.add_to(m.m2)

    folium.LayerControl(collapsed=False).add_to(m)

    # Títulos e legendas em HTML próprio (as legendas do branca colidem quando há dois mapas na página)
    caixa = ("position:fixed;z-index:1000;background:rgba(252,252,251,.94);padding:8px 10px;border-radius:8px;"
             "font:12px/1.45 system-ui,'Segoe UI',sans-serif;color:#0b0b0b;box-shadow:0 0 0 1px rgba(11,11,11,.12)")
    titulo = caixa + ";top:10px;font-weight:600;font-size:14px"
    legenda = caixa + ";bottom:52px"
    grad = ", ".join(to_hex(CMAP_CHUVA(x)) for x in np.linspace(0, 1, 9))
    meio = (norm_chuva.vmin + norm_chuva.vmax) / 2
    leg_chuva = (
        f'<div style="{legenda};left:10px"><b>Chuva acumulada no ano (mm)</b>'
        f'<div style="height:10px;width:220px;margin-top:6px;border-radius:2px;background:linear-gradient(90deg,{grad})"></div>'
        f'<div style="display:flex;justify-content:space-between;width:220px;color:#52514e">'
        f'<span>{fmt_num(norm_chuva.vmin)}</span><span>{fmt_num(meio)}</span><span>{fmt_num(norm_chuva.vmax)}</span></div>'
        f'<div style="color:#52514e;margin-top:4px">Superfície interpolada (IDW) a partir das estações.<br>'
        f'Círculo cinza = estação sem dados suficientes no ano.</div></div>')
    rotulos = ["até 100 (baixa)", "100 a 300 (média)", "300 a 1.000", "1.000 a 2.000", "2.000 a 4.000", "4.000 ou mais"]
    itens = "".join(
        f'<div style="display:flex;align-items:center;gap:6px"><span style="display:inline-block;width:16px;'
        f'height:10px;border-radius:2px;background:{c}"></span>{r}</div>' for c, r in zip(CORES_INC, rotulos))
    leg_inc = (f'<div style="{legenda};left:calc(50% + 10px)"><b>Incidência no ano (casos / 100 mil hab.)</b>'
               f'<div style="margin-top:6px">{itens}</div></div>')
    m.get_root().html.add_child(folium.Element(
        f'<div style="{titulo};left:56px">Chuva — INMET</div>'
        f'<div style="{titulo};left:calc(50% + 56px)">Dengue — SINAN</div>'
        + leg_chuva + leg_inc))
    m.save(str(destino))
    print(f"   {destino.name}")
    return True


# ----------------------------------------------------------------------------
# 6. Relatório (HTML e PDF a partir do mesmo conteúdo — ver relatorio.py)
# ----------------------------------------------------------------------------
def caminho_exibicao(arquivo: Path, pasta_projeto: Path) -> str:
    """Caminho relativo à pasta do projeto, com barras normais, para citar em textos
    (absoluto se estiver em outro disco)."""
    try:
        return os.path.relpath(Path(arquivo).resolve(), Path(pasta_projeto).resolve()).replace("\\", "/")
    except ValueError:
        return str(Path(arquivo).resolve())


def salvar_relatorios(conteudo: rel.Relatorio, html_destino: Path, pdf_destino: Path,
                      docx_destino: Path) -> dict[str, Path]:
    """Grava o PDF, o Word e o HTML (que ganha links para os outros dois).
    Devolve {'PDF': caminho, 'Word': caminho} com o que foi gerado."""
    gerados = {}
    for nome, destino, gravar, pacote in (("PDF", pdf_destino, rel.salvar_pdf, "reportlab"),
                                          ("Word", docx_destino, rel.salvar_docx, "python-docx")):
        try:
            gravar(conteudo, destino)
            gerados[nome] = destino
        except ImportError:
            print(f"   [aviso] {pacote} não instalado: {nome} não gerado (pip install {pacote})")
        except PermissionError:
            print(f"   [aviso] não deu para gravar {destino.name}: feche o arquivo se ele estiver aberto e rode de novo")
            if destino.exists():
                gerados[nome] = destino
    conteudo.pdf, conteudo.docx = gerados.get("PDF"), gerados.get("Word")
    rel.salvar_html(conteudo, html_destino)
    return gerados


def montar_relatorio(resumo: pd.DataFrame, lag_s: int, rho_s: float, lag_m: int, rho_m: float, criterio: str,
                     mapa_html: Path | None, info_regional, pasta_graf: Path, pasta_tab: Path,
                     pasta_projeto: Path) -> rel.Relatorio:
    destaques = []
    for ano, r in resumo.iterrows():
        inc = (f"<br/>{fmt_num(r['incidencia_100k'], 0)} por 100 mil hab."
               if pd.notna(r.get("incidencia_100k")) else "")
        destaques.append(rel.Destaque(
            titulo=str(ano), valor=fmt_num(r["casos"]), detalhe=f"casos de dengue{inc}",
            valor2=f"{fmt_num(r['chuva_mm'])} mm", detalhe2="chuva no ano (média das estações)",
            rodape=(f"pico de chuva: <b>{r['pico_chuva']}</b> · pico de casos: <b>{r['pico_casos']}</b> · "
                    f"óbitos: <b>{fmt_num(r['obitos'])}</b>")))

    itens = [
        f"Na escala semanal, a correlação entre chuva e casos é máxima com <b>{lag_s} semanas</b> de defasagem "
        f"(Spearman ρ = {fmt_num(rho_s, 2)}).",
        f"Na escala mensal, a melhor defasagem é de <b>{lag_m} {'mês' if lag_m == 1 else 'meses'}</b> "
        f"(ρ = {fmt_num(rho_m, 2)}).",
    ]
    if info_regional is not None:
        med = int(info_regional["melhor_defasagem_sem"].median())
        itens.append(f"Por região (estação mais próxima), a defasagem mediana de maior correlação é de "
                     f"<b>{med} semanas</b> ({len(info_regional)} regiões analisadas).")
    blocos = [rel.Caixa(
        "O que os dados mostram", itens=itens,
        nota="Correlação não é causalidade: chuva e dengue têm o mesmo ciclo sazonal, e temperatura, sorotipo "
             "circulante e imunidade da população também influenciam o tamanho de cada epidemia.")]
    if mapa_html is not None:
        blocos.append(rel.Mapa(
            mapa_html, "Mapa interativo (chuva à esquerda, dengue à direita — sincronizados)",
            descricao="Use o controle de camadas para trocar o ano. Passe o mouse num município para ver casos, "
                      "incidência e a chuva da estação mais próxima.",
            descricao_pdf=f"O mapa interativo, com uma camada por ano e os números de cada município ao passar o "
                          f"mouse, está em <b>{caminho_exibicao(mapa_html, pasta_projeto)}</b> (abra no navegador). "
                          "A versão estática está no gráfico \"Mapas de calor: chuva × dengue por ano\"."))
    blocos += [rel.Figura(pasta_graf / a, t, leg, grande=a.startswith("09_")) for a, t, leg in FIGURAS]
    blocos.append(rel.Caixa("Tabelas", paragrafos=[
        f"Todos os números dos gráficos estão em CSV na pasta <b>{caminho_exibicao(pasta_tab, pasta_projeto)}/</b>."]))
    return rel.Relatorio(
        titulo=f"Chuva × casos de dengue — Goiás, {ANOS[0]} a {ANOS[-1]}",
        subtitulo=f"Estações automáticas do INMET e notificações do SINAN (casos {NOME_CRITERIO[criterio]}, "
                  "por data de início dos sintomas e município de residência).",
        destaques=destaques, blocos=blocos)


# ----------------------------------------------------------------------------
# Programa principal
# ----------------------------------------------------------------------------
def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Relaciona chuva (INMET) e casos de dengue (SINAN) em Goiás.")
    ap.add_argument("--dados", default=".", help="pasta com os CSVs (padrão: pasta atual)")
    ap.add_argument("--saida", default=None, help="pasta de saída (padrão: <dados>/resultados)")
    ap.add_argument("--criterio", choices=["provaveis", "confirmados"], default="provaveis",
                    help="prováveis = todas as notificações menos descartadas (padrão do Ministério da Saúde); "
                         "confirmados = CLASSI_FIN 10, 11 ou 12")
    ap.add_argument("--sem-mapas", action="store_true", help="não baixa dados do IBGE (sem mapas/incidência)")
    ap.add_argument("--mostrar", action="store_true", help="abre as janelas dos gráficos ao final")
    ap.add_argument("--abrir", action="store_true", help="abre o relatório HTML no navegador ao final")
    ap.add_argument("--pasta-pdf", default=None, help="pasta do relatório em PDF (padrão: <dados>/relatorios_pdf)")
    ap.add_argument("--pasta-docx", default=None, help="pasta do relatório em Word (padrão: <dados>/relatorios_docx)")
    args = ap.parse_args()

    if not args.mostrar:
        matplotlib.use("Agg")
    configurar_estilo()
    pasta = Path(args.dados).resolve()
    saida = Path(args.saida).resolve() if args.saida else pasta / "resultados"
    pasta_pdf = Path(args.pasta_pdf).resolve() if args.pasta_pdf else pasta / "relatorios_pdf"
    pasta_docx = Path(args.pasta_docx).resolve() if args.pasta_docx else pasta / "relatorios_docx"
    pasta_graf, pasta_tab = saida / "graficos", saida / "tabelas"
    for p in (pasta_graf, pasta_tab):
        p.mkdir(parents=True, exist_ok=True)

    print("[1/6] Chuva — INMET")
    diario, est = carregar_chuva(pasta)
    print("[2/6] Dengue — SINAN")
    casos = carregar_dengue(pasta, args.criterio)
    print("[3/6] Malha municipal e população — IBGE")
    geo = None if args.sem_mapas else carregar_geo(pasta / "dados_ibge")

    print("[4/6] Agregando e cruzando as bases")
    meses = pd.date_range(INICIO, FIM, freq="MS")
    estado_dia = diario.mean(axis=1)                 # média das estações com dado no dia
    chuva_m, _ = acumular(estado_dia, "M", MIN_COBERTURA)
    chuva_s, _ = acumular(estado_dia, "S", MIN_DIAS_SEMANA / 7)
    mensal_est, _ = acumular(diario, "M", MIN_COBERTURA)
    semanal_est, _ = acumular(diario, "S", MIN_DIAS_SEMANA / 7)
    semanas = chuva_s.index
    anual_est = chuva_anual_estacoes(mensal_est, chuva_m)

    serie_m = pd.DataFrame({"chuva_mm": chuva_m.reindex(meses),
                            "estacoes_validas": mensal_est.notna().sum(axis=1).reindex(meses),
                            "casos": contar_casos(casos, "M", meses),
                            "obitos": contar_casos(casos[casos["obito"]], "M", meses)})
    serie_s = pd.DataFrame({"chuva_mm": chuva_s, "casos": contar_casos(casos, "S", semanas)})
    pop_total = geo.municipios["populacao"].sum() if geo else np.nan
    serie_m["incidencia_100k"] = serie_m["casos"] / pop_total * 1e5

    corr_s = correlacao_defasada(serie_s["chuva_mm"], serie_s["casos"], MAX_DEFASAGEM_SEM)
    corr_m = correlacao_defasada(serie_m["chuva_mm"], serie_m["casos"], MAX_DEFASAGEM_MES)
    lag_s, lag_m = int(corr_s["spearman"].idxmax()), int(corr_m["spearman"].idxmax())
    rho_s, rho_m = corr_s.at[lag_s, "spearman"], corr_m.at[lag_m, "spearman"]

    resumo = serie_m.groupby(serie_m.index.year).agg(
        chuva_mm=("chuva_mm", "sum"), casos=("casos", "sum"), obitos=("obitos", "sum"))
    resumo["incidencia_100k"] = resumo["casos"] / pop_total * 1e5
    resumo["pico_chuva"] = [rotulo_mes(serie_m.loc[serie_m.index.year == a, "chuva_mm"].idxmax()) for a in resumo.index]
    resumo["pico_casos"] = [rotulo_mes(serie_m.loc[serie_m.index.year == a, "casos"].idxmax()) for a in resumo.index]
    resumo.index.name = "ano"

    matriz_reg = info_reg = None
    casos_ano = incid_ano = None
    if geo is not None:
        matriz_reg, info_reg = analise_regional(semanal_est, casos, geo, est, semanas)
        casos_ano = (casos.assign(ano=casos["data"].dt.year).groupby(["cod_mun", "ano"]).size()
                     .unstack(fill_value=0).reindex(index=geo.municipios.index, columns=list(ANOS), fill_value=0))
        incid_ano = casos_ano.div(geo.municipios["populacao"], axis=0) * 1e5

    # ---- tabelas ----
    serie_m.rename_axis("mes").to_csv(pasta_tab / "serie_mensal_estado.csv", sep=";", decimal=",", encoding="utf-8-sig")
    serie_s.rename_axis("inicio_semana").to_csv(pasta_tab / "serie_semanal_estado.csv", sep=";", decimal=",", encoding="utf-8-sig")
    corr_s.to_csv(pasta_tab / "correlacao_defasagem_semanal.csv", sep=";", decimal=",", encoding="utf-8-sig")
    corr_m.to_csv(pasta_tab / "correlacao_defasagem_mensal.csv", sep=";", decimal=",", encoding="utf-8-sig")
    resumo.to_csv(pasta_tab / "resumo_anual.csv", sep=";", decimal=",", encoding="utf-8-sig")
    tab_mensal_est = mensal_est.copy()
    tab_mensal_est.columns = [f"{est.at[c, 'nome']} ({c})" for c in tab_mensal_est.columns]
    tab_mensal_est.rename_axis("mes").to_csv(pasta_tab / "chuva_mensal_por_estacao.csv", sep=";", decimal=",", encoding="utf-8-sig")
    tab_est = est.join(anual_est.T.add_prefix("chuva_mm_"))
    tab_est.rename_axis("codigo").to_csv(pasta_tab / "estacoes.csv", sep=";", decimal=",", encoding="utf-8-sig")
    if geo is not None:
        tab_mun = geo.municipios[["nome", "populacao"]].join(casos_ano.add_prefix("casos_")).join(
            incid_ano.round(1).add_prefix("incidencia_100k_"))
        tab_mun.rename_axis("cod_ibge").to_csv(pasta_tab / "dengue_por_municipio.csv", sep=";", decimal=",", encoding="utf-8-sig")
    if info_reg is not None:
        info_reg.join(matriz_reg.add_prefix("rho_lag_")).to_csv(
            pasta_tab / "correlacao_regional.csv", sep=";", decimal=",", encoding="utf-8-sig")

    print("[5/6] Gráficos e mapas de calor")
    aberta = args.mostrar
    fig_series_mensais(serie_m, pasta_graf, aberta)
    fig_semanal_indexado(serie_s, lag_s, rho_s, pasta_graf, aberta)
    fig_heatmap_mes_ano(serie_m, pasta_graf, aberta)
    fig_heatmap_estacoes(mensal_est, est, pasta_graf, aberta)
    if geo is not None:
        fig_heatmap_municipios(casos, geo, meses, pasta_graf, aberta)
    fig_correlacao(corr_s, pasta_graf, aberta)
    if matriz_reg is not None:
        fig_correlacao_regional(matriz_reg, info_reg, pasta_graf, aberta)
    fig_dispersao(serie_m, lag_m, rho_m, pasta_graf, aberta)

    tem_mapa = False
    if geo is not None:
        grade = criar_grade(geo)
        superficies = {}
        for ano in ANOS:
            v = anual_est.loc[ano].dropna()
            superficies[ano] = idw(grade, est.loc[v.index, "lon"].to_numpy(), est.loc[v.index, "lat"].to_numpy(),
                                   v.to_numpy()) if len(v) >= 3 else np.full(grade["LAT"].shape, np.nan)
        todos = anual_est.to_numpy()
        norm_chuva = Normalize(np.floor(np.nanmin(todos) / 100) * 100, np.ceil(np.nanmax(todos) / 100) * 100)
        fig_mapas_anuais(geo, grade, superficies, anual_est, est, incid_ano, norm_chuva, pasta_graf, aberta)
        print("[6/6] Mapa interativo")
        tem_mapa = mapa_interativo(geo, grade, superficies, anual_est, est, casos_ano, incid_ano,
                                   norm_chuva, saida / "mapa_interativo.html")
    else:
        print("[6/6] Mapa interativo omitido (sem dados do IBGE)")

    relatorio = saida / "relatorio.html"
    conteudo = montar_relatorio(resumo, lag_s, rho_s, lag_m, rho_m, args.criterio,
                                saida / "mapa_interativo.html" if tem_mapa else None, info_reg,
                                pasta_graf, pasta_tab, pasta)
    gerados = salvar_relatorios(conteudo, relatorio, pasta_pdf / "relatorio_descritivo.pdf",
                                pasta_docx / "relatorio_descritivo.docx")

    print("\nResumo")
    for ano, r in resumo.iterrows():
        print(f"   {ano}: {fmt_num(r['casos']):>9} casos | chuva {fmt_num(r['chuva_mm']):>6} mm | "
              f"pico chuva {r['pico_chuva']} | pico casos {r['pico_casos']}")
    print(f"   Defasagem de maior correlação: {lag_s} semanas (ρ = {fmt_num(rho_s, 2)}) | "
          f"{lag_m} mês(es) (ρ = {fmt_num(rho_m, 2)})")
    print(f"\nRelatório: {relatorio}")
    for nome, caminho in gerados.items():
        print(f"{nome + ':':10s} {caminho}")
    if args.abrir:
        webbrowser.open(relatorio.as_uri())
    if args.mostrar:
        plt.show()


if __name__ == "__main__":
    main()
