"""
ETL — dados brutos (data/raw/dados_brutos.xlsx) → base tratada (data/processed/dados_tratados_tcc.csv).

Este script é a ÚNICA fonte do CSV consumido pelo app Streamlit e por
gerar_dados_painel.py. Rode-o sempre que os dados brutos mudarem:

    python processamento_dados.py

Convenções da base tratada
--------------------------
* Valor ausente é NaN (célula vazia no CSV). O valor 0 é uma MEDIÇÃO real
  (ex.: OD = 0 mg/L em água anóxica) e é avaliado normalmente.
* `rio_original` guarda o nome informado no Excel; `rio_imputado` = True indica
  que o nome foi preenchido por vizinho mais próximo (KNN) a partir das
  coordenadas, e `dist_imputacao_km` a distância até o ponto de referência.
* Registros descartados são gravados em data/processed/registros_descartados.csv
  com o motivo, para documentar a metodologia.
"""
import os
import re
import unicodedata
from datetime import date, datetime

import numpy as np
import pandas as pd
from sklearn.neighbors import KNeighborsClassifier

# 1. CONFIGURAÇÕES
CAMINHO_ENTRADA = "data/raw/dados_brutos.xlsx"
CAMINHO_SAIDA = "data/processed/dados_tratados_tcc.csv"
CAMINHO_DESCARTES = "data/processed/registros_descartados.csv"

MUNICIPIO_ALVO = "SAO LUIS"
ANO_MIN, ANO_MAX = 2000, 2100

# Limites "grosseiros" (Maranhão) usados para corrigir a escala das coordenadas
CHECK_LAT_MIN, CHECK_LAT_MAX = -4.0, -1.0
CHECK_LON_MIN, CHECK_LON_MAX = -46.0, -42.0

# Geofencing final (Ilha de São Luís)
FINAL_LAT_MIN, FINAL_LAT_MAX = -2.80, -2.30
FINAL_LON_MIN, FINAL_LON_MAX = -44.50, -44.00

# Limites CONAMA 357/2005 (água doce, classe 2)
PH_MIN, PH_MAX = 6.0, 9.0
OD_MIN = 5.0
TURB_MAX = 100.0

MAPA_COLUNAS = {
    "Nome Municipio": "municipio",
    "Nome do Corpo D'Água": "rio",
    "Data da Coleta (dd/mm/aaaa)": "data",
    "Hora (hh:mm)": "hora",
    "Posição horizontal da coleta (latitude)": "latitude",
    "Posição vertical da coleta (longitude)": "longitude",
    "Choveu nas ultimas 24 horas (Sim - Não)": "choveu",
    # Parâmetros principais
    "pH": "ph",
    "Oxigênio dissolvido (mg/L 02)": "od",
    "Turbidez (NTU)": "turbidez",
    # Parâmetros secundários
    "Temperatura da água (°C)": "temperatura_agua",
    "Condutividade Elétrica Específica (25°C) (µS/cm a 25°C)": "condutividade",
    "Sólidos Dissolvidos (mg/L)": "solidos_dissolvidos",
    "Sólidos em suspensão (mg/L)": "solidos_suspensao",
    "Fósforo Total\n (mg/L de P)": "fosforo",
    "Nitrogênio Amoniacal\n (mg/L de N)": "nitrogenio",
    "Salinidade (‰)": "salinidade",
}

COLS_NUM = ["ph", "od", "turbidez", "temperatura_agua", "condutividade",
            "solidos_dissolvidos", "solidos_suspensao", "fosforo", "nitrogenio", "salinidade"]

STATUS_OK, STATUS_FORA, STATUS_SEM = "Dentro do Padrão", "Fora do Padrão", "Sem Dado"


# 2. FUNÇÕES DE LIMPEZA
def padronizar_texto(texto):
    """Remove acentos e espaços extras e converte para maiúsculas. Vazio → NaN."""
    if pd.isna(texto):
        return np.nan
    texto = re.sub(r"\s+", " ", str(texto)).upper().strip()
    texto = unicodedata.normalize("NFKD", texto).encode("ASCII", "ignore").decode("ASCII")
    return texto if texto not in {"", "-", "NAN", "N.A.", "0", "UNDEFINED"} else np.nan


def parse_data(valor):
    """
    Converte a data da coleta. Células já em data são aceitas como estão; textos
    são lidos como dd/mm/aaaa e, se isso for impossível (ex.: 8/22/2022),
    como mm/dd/aaaa. Datas inválidas (31/04, 30/28) ou com ano absurdo → NaT.
    """
    if pd.isna(valor):
        return pd.NaT
    if isinstance(valor, (datetime, date, pd.Timestamp)):
        ts = pd.Timestamp(valor)
    else:
        txt = str(valor).strip()
        ts = pd.NaT
        for fmt in ("%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d"):
            try:
                ts = pd.Timestamp(datetime.strptime(txt, fmt))
                break
            except ValueError:
                continue
    if pd.isna(ts) or not (ANO_MIN <= ts.year <= ANO_MAX):
        return pd.NaT
    return ts.normalize()


def _para_float(valor):
    """Lê um número que pode vir com vírgula decimal, sinais repetidos ou lixo."""
    txt = str(valor).strip().replace(",", ".")
    txt = re.sub(r"[^0-9.\-]", "", txt)
    negativo = "-" in txt
    txt = txt.replace("-", "")
    if txt.count(".") > 1:  # ex.: 2.523.12 → mantém só o primeiro ponto
        inteiro, resto = txt.split(".", 1)
        txt = inteiro + "." + resto.replace(".", "")
    try:
        num = float(txt)
    except ValueError:
        return np.nan
    return -num if negativo else num


def _dms_para_decimal(txt):
    """02°29'29.35\" → 2.49149 (graus decimais, sem sinal). None se não for DMS."""
    if "°" not in txt:
        return None
    nums = re.findall(r"\d+(?:\.\d+)?", txt.replace(",", "."))
    if not nums:
        return None
    graus = float(nums[0])
    minutos = float(nums[1]) if len(nums) > 1 else 0.0
    segundos = float(nums[2]) if len(nums) > 2 else 0.0
    if minutos >= 60 or segundos >= 60:
        return None
    return graus + minutos / 60 + segundos / 3600


def limpar_coordenada(valor, tipo="lat"):
    """
    Converte uma coordenada (decimal ou graus-minutos-segundos) para graus
    decimais negativos (hemisférios Sul/Oeste) e corrige a escala de valores
    digitados sem o separador decimal (ex.: -253071 → -2.53071).
    Retorna NaN se o valor não puder ser colocado no Maranhão.
    """
    if pd.isna(valor):
        return np.nan

    if isinstance(valor, (int, float, np.number)):
        coord = float(valor)
    else:
        txt = str(valor).strip()
        dms = _dms_para_decimal(txt)
        coord = dms if dms is not None else _para_float(txt)

    if pd.isna(coord) or coord == 0:
        return np.nan

    coord = -abs(coord)
    limite_abs, faixa = (4.0, (CHECK_LAT_MIN, CHECK_LAT_MAX)) if tipo == "lat" \
        else (46.0, (CHECK_LON_MIN, CHECK_LON_MAX))

    while abs(coord) > limite_abs:
        coord /= 10.0

    return coord if faixa[0] < coord < faixa[1] else np.nan


def limpar_numero(valor):
    """Valores de laboratório: aceita vírgula decimal; 'NA*', 'NM', '***' etc. → NaN."""
    if pd.isna(valor):
        return np.nan
    if isinstance(valor, (int, float, np.number)):
        return float(valor)
    txt = str(valor).strip().replace(",", ".")
    try:
        return float(txt)
    except ValueError:
        return np.nan


def padronizar_choveu(valor):
    txt = padronizar_texto(valor)
    if txt == "SIM":
        return "Sim"
    if txt == "NAO":
        return "Não"
    return np.nan


def status_parametro(valor, ok):
    if pd.isna(valor):
        return STATUS_SEM
    return STATUS_OK if ok(valor) else STATUS_FORA


def problemas_amostra(row):
    """Lista de parâmetros fora do padrão CONAMA (parâmetro sem dado não reprova)."""
    problemas = []
    if pd.notna(row["ph"]) and not (PH_MIN <= row["ph"] <= PH_MAX):
        problemas.append("pH")
    if pd.notna(row["od"]) and row["od"] < OD_MIN:
        problemas.append("OD")
    if pd.notna(row["turbidez"]) and row["turbidez"] > TURB_MAX:
        problemas.append("Turbidez")
    return problemas


def imputar_rios(df):
    """Preenche rios sem nome com o rio do ponto rotulado mais próximo (KNN, k=1)."""
    df["rio_imputado"] = df["rio"].isna()
    df["dist_imputacao_km"] = np.nan
    treino = df[~df["rio_imputado"]]
    alvo = df[df["rio_imputado"]]
    if treino.empty or alvo.empty:
        return df

    knn = KNeighborsClassifier(n_neighbors=1)
    knn.fit(treino[["latitude", "longitude"]].values, treino["rio"].values)
    df.loc[alvo.index, "rio"] = knn.predict(alvo[["latitude", "longitude"]].values)

    dist_graus, _ = knn.kneighbors(alvo[["latitude", "longitude"]].values)
    df.loc[alvo.index, "dist_imputacao_km"] = (dist_graus[:, 0] * 111.0).round(3)  # ~111 km/grau no Equador
    return df


# 3. PIPELINE
def executar_etl(caminho_entrada=CAMINHO_ENTRADA, caminho_saida=CAMINHO_SAIDA,
                 caminho_descartes=CAMINHO_DESCARTES):
    print("INICIANDO PROCESSAMENTO")
    if not os.path.exists(caminho_entrada):
        raise SystemExit(f"🚨 ERRO: Arquivo não encontrado: {caminho_entrada}")

    df_bruto = pd.read_excel(caminho_entrada)
    cols = [c for c in MAPA_COLUNAS if c in df_bruto.columns]
    faltando = [c for c in MAPA_COLUNAS if c not in df_bruto.columns]
    if faltando:
        print(f"⚠️  Colunas ausentes no Excel (serão ignoradas): {faltando}")
    df = df_bruto[cols].rename(columns=MAPA_COLUNAS)
    df.insert(0, "linha_excel", df_bruto.index + 2)  # cabeçalho = linha 1

    df["municipio"] = df["municipio"].apply(padronizar_texto)
    df = df[df["municipio"] == MUNICIPIO_ALVO].copy()
    if df.empty:
        raise SystemExit(f"ERRO CRÍTICO: filtro '{MUNICIPIO_ALVO}' removeu tudo. Verifique o Excel.")
    print(f"Registros de {MUNICIPIO_ALVO}: {len(df)}")

    df["rio_original"] = df["rio"]
    df["rio"] = df["rio"].apply(padronizar_texto)
    df["data_original"] = df["data"].astype(str)
    df["data"] = df["data"].apply(parse_data)
    df["lat_original"] = df["latitude"].astype(str)
    df["lon_original"] = df["longitude"].astype(str)
    df["latitude"] = df["latitude"].apply(lambda v: limpar_coordenada(v, "lat"))
    df["longitude"] = df["longitude"].apply(lambda v: limpar_coordenada(v, "lon"))
    if "choveu" in df.columns:
        df["choveu"] = df["choveu"].apply(padronizar_choveu)
    for col in COLS_NUM:
        if col in df.columns:
            df[col] = df[col].apply(limpar_numero)

    # Descartes, com motivo
    motivo = pd.Series("", index=df.index)
    motivo[df["data"].isna()] = "data inválida"
    sem_coord = df["latitude"].isna() | df["longitude"].isna()
    motivo[(motivo == "") & sem_coord] = "coordenada inválida"
    fora = ~df["latitude"].between(FINAL_LAT_MIN, FINAL_LAT_MAX) | \
        ~df["longitude"].between(FINAL_LON_MIN, FINAL_LON_MAX)
    motivo[(motivo == "") & fora] = "fora da Ilha de São Luís"

    descartes = df[motivo != ""].assign(motivo=motivo[motivo != ""])
    df = df[motivo == ""].copy()

    print("Descartes por motivo:")
    for m, n in descartes["motivo"].value_counts().items():
        print(f"   - {m}: {n}")
    print(f"Registros válidos: {len(df)}")

    df = imputar_rios(df)
    if df["rio_imputado"].any():
        d = df.loc[df["rio_imputado"], "dist_imputacao_km"]
        print(f"Rios imputados por KNN: {int(df['rio_imputado'].sum())} "
              f"(distância mediana {d.median():.2f} km, máxima {d.max():.2f} km)")

    # Classificação CONAMA
    probs = df.apply(problemas_amostra, axis=1)
    df["indice_problemas"] = probs.apply(len)
    df["lista_problemas"] = probs.apply(", ".join)
    df["resultado_final"] = np.where(df["indice_problemas"] == 0, "Aprovado", "Reprovado")
    df["status_ph"] = df["ph"].apply(lambda v: status_parametro(v, lambda x: PH_MIN <= x <= PH_MAX))
    df["status_od"] = df["od"].apply(lambda v: status_parametro(v, lambda x: x >= OD_MIN))
    df["status_turbidez"] = df["turbidez"].apply(lambda v: status_parametro(v, lambda x: x <= TURB_MAX))

    df = df.drop(columns=["data_original", "lat_original", "lon_original"])
    df = df.sort_values(["data", "rio", "linha_excel"]).reset_index(drop=True)
    df["data"] = df["data"].dt.strftime("%Y-%m-%d")

    os.makedirs(os.path.dirname(caminho_saida), exist_ok=True)
    df.to_csv(caminho_saida, index=False)
    descartes[["linha_excel", "motivo", "rio_original", "data_original",
               "lat_original", "lon_original"]].to_csv(caminho_descartes, index=False)

    print(f"✅ {len(df)} amostras salvas em {caminho_saida}")
    print(f"   {len(descartes)} descartes documentados em {caminho_descartes}")
    return df


if __name__ == "__main__":
    executar_etl()
