"""
Gera o JSON consumido pelo painel React (Direção B — Operational Panel).

Lê data/processed/dados_tratados_tcc.csv e deriva os agregados no mesmo
formato do `window.WQ` do handoff de design:
  meta · rios[] · parametros[] · anos[] · geo[]

Regra de conformidade (CONAMA 357/2005): a classificação vem pronta do ETL
(colunas status_* e indice_problemas), com limites conforme o tipo de água de
cada amostra — ver regras_conama.py.

Saída: frontend/public/dashboard-data.json
"""
import json
import os
import unicodedata

import numpy as np
import pandas as pd

import regras_conama as R

CAMINHO_CSV = "data/processed/dados_tratados_tcc.csv"
CAMINHO_SAIDA = "frontend/public/dashboard-data.json"



def titulo_rio(nome: str) -> str:
    """RIO JAGUAREMA -> Jaguarema ; RIO DOS CACHORROS -> Dos Cachorros."""
    if not isinstance(nome, str):
        return "Desconhecido"
    txt = nome.strip().upper()
    if txt.startswith("RIO "):
        txt = txt[4:]
    return txt.title()


def saude_de(conf: float) -> str:
    if conf >= 60:
        return "good"
    if conf >= 40:
        return "mid"
    return "bad"


def carregar() -> pd.DataFrame:
    df = pd.read_csv(CAMINHO_CSV)
    df["data"] = pd.to_datetime(df["data"], format="mixed", errors="coerce", dayfirst=True)
    df = df.dropna(subset=["data"])
    df["ano"] = df["data"].dt.year.astype(int)

    for col in ["ph", "od", "turbidez", "latitude", "longitude"]:
        df[col] = pd.to_numeric(df.get(col), errors="coerce")

    df["rio_nome"] = df["rio"].apply(titulo_rio)
    return df


def calcular_meta(df: pd.DataFrame, rios: list) -> dict:
    total = len(df)
    conformes = int(df["_conforme"].sum())
    conformidade = round(conformes / total * 100, 1) if total else 0.0

    # rio mais crítico (menor conformidade)
    critico = min(rios, key=lambda r: r["conf"]) if rios else None

    # parâmetro vilão = mais não-conformidades
    viol = {
        "pH": int((df["status_ph"] == R.STATUS_FORA).sum()),
        "Oxigênio Dissolvido": int((df["status_od"] == R.STATUS_FORA).sum()),
        "Turbidez": int((df["status_turbidez"] == R.STATUS_FORA).sum()),
    }
    vilao_nome = max(viol, key=viol.get)
    vilao_reprovas = viol[vilao_nome]

    return {
        "local": "Ilha de São Luís — Maranhão",
        "norma": "Resolução CONAMA 357/2005",
        "periodo": f"{int(df['ano'].min())} – {int(df['ano'].max())}",
        "amostras": total,
        "rios": df["rio_nome"].nunique(),
        "conformidade": conformidade,
        "reprovadas": total - conformes,
        "criticoNome": f"Rio {critico['nome']}" if critico else "—",
        "criticoConf": critico["conf"] if critico else 0.0,
        "vilao": vilao_nome,
        "vilaoReprovas": vilao_reprovas,
        "vilaoPct": round(vilao_reprovas / total * 100) if total else 0,
    }


def calcular_rios(df: pd.DataFrame) -> list:
    out = []
    for nome, g in df.groupby("rio_nome"):
        n = len(g)
        conf = round(g["_conforme"].sum() / n * 100, 1) if n else 0.0
        od_med = g["od"].mean()
        turb_med = g["turbidez"].mean()
        ph_med = g["ph"].mean()
        out.append({
            "nome": nome,
            "n": n,
            "conf": conf,
            "od": round(float(od_med), 2) if pd.notna(od_med) else None,
            "turb": round(float(turb_med), 1) if pd.notna(turb_med) else None,
            "ph": round(float(ph_med), 2) if pd.notna(ph_med) else None,
            "saude": saude_de(conf),
        })
    return sorted(out, key=lambda r: r["conf"], reverse=True)


def calcular_parametros(df: pd.DataFrame) -> list:
    def bloco(col_status):
        st = df[col_status]
        return {
            "conforme": int((st == R.STATUS_OK).sum()),
            "naoConforme": int((st == R.STATUS_FORA).sum()),
            "semDado": int((st == R.STATUS_SEM).sum()),
            "naoAplica": int((st == R.STATUS_NA).sum()),
        }

    ph, od, tb = bloco("status_ph"), bloco("status_od"), bloco("status_turbidez")
    viol = {"pH": ph["naoConforme"], "OD": od["naoConforme"], "Turbidez": tb["naoConforme"]}
    pior = max(viol, key=viol.get)

    return [
        {"nome": "pH", **ph, "limite": R.descricao_limite("ph"), "unidade": "", "vilao": pior == "pH"},
        {"nome": "Oxigênio Dissolvido", "curto": "OD", **od, "limite": R.descricao_limite("od"),
         "unidade": "mg/L", "vilao": pior == "OD"},
        {"nome": "Turbidez", **tb, "limite": R.descricao_limite("turbidez"), "unidade": "UNT",
         "vilao": pior == "Turbidez"},
    ]


def calcular_anos(df: pd.DataFrame) -> list:
    out = []
    for ano, g in df.groupby("ano"):
        n = len(g)
        conf = round(g["_conforme"].sum() / n * 100) if n else 0
        od_med = g["od"].mean()
        out.append({
            "ano": str(int(ano)),
            "conf": conf,
            "n": n,
            "od": round(float(od_med), 2) if pd.notna(od_med) else None,
        })
    return sorted(out, key=lambda a: a["ano"])


def calcular_geo(df: pd.DataFrame, rios: list) -> list:
    """Normaliza lat/long reais para 0–1 (x=oeste→leste, y=norte→sul)."""
    saude_por_rio = {r["nome"]: r["saude"] for r in rios}
    coords = df.dropna(subset=["latitude", "longitude"])
    if coords.empty:
        return []

    lon_min, lon_max = coords["longitude"].min(), coords["longitude"].max()
    lat_min, lat_max = coords["latitude"].min(), coords["latitude"].max()
    dlon = (lon_max - lon_min) or 1
    dlat = (lat_max - lat_min) or 1

    out = []
    for nome, g in coords.groupby("rio_nome"):
        x = float((g["longitude"].mean() - lon_min) / dlon)   # oeste→leste
        y = float((lat_max - g["latitude"].mean()) / dlat)    # norte→sul
        out.append({
            "nome": nome,
            "n": len(g),
            "x": round(x, 3),
            "y": round(y, 3),
            "saude": saude_por_rio.get(nome, "mid"),
        })
    return out


def calcular_samples(df: pd.DataFrame) -> list:
    """Amostras individuais (enxutas) para o frontend recalcular agregados ao filtrar."""
    coords = df.dropna(subset=["latitude", "longitude"])
    lon_min, lon_max = coords["longitude"].min(), coords["longitude"].max()
    lat_min, lat_max = coords["latitude"].min(), coords["latitude"].max()

    def jnum(v, dec):
        return round(float(v), dec) if pd.notna(v) else None

    out = []
    for _, r in df.iterrows():
        out.append({
            "rio": r["rio_nome"],
            "tipo": r["tipo_agua"],
            "ano": int(r["ano"]),
            "ph": jnum(r["ph"], 2),
            "od": jnum(r["od"], 2),
            "turb": jnum(r["turbidez"], 1),
            "lat": round(float(r["latitude"]), 6) if pd.notna(r["latitude"]) else None,
            "lon": round(float(r["longitude"]), 6) if pd.notna(r["longitude"]) else None,
        })
    return out, {
        "lonMin": float(lon_min), "lonMax": float(lon_max),
        "latMin": float(lat_min), "latMax": float(lat_max),
    }


def main():
    if not os.path.exists(CAMINHO_CSV):
        raise SystemExit(f"CSV não encontrado: {CAMINHO_CSV}. Rode processamento_dados.py antes.")

    df = carregar()
    df["_conforme"] = df["indice_problemas"] == 0

    rios = calcular_rios(df)
    samples, bounds = calcular_samples(df)
    payload = {
        "meta": calcular_meta(df, rios),
        "rios": rios,
        "parametros": calcular_parametros(df),
        "anos": calcular_anos(df),
        "geo": calcular_geo(df, rios),
        "samples": samples,
        "bounds": bounds,
        "limites": R.limites_para_json(),
    }

    os.makedirs(os.path.dirname(CAMINHO_SAIDA), exist_ok=True)
    with open(CAMINHO_SAIDA, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)

    print(f"✅ Painel de dados gerado: {CAMINHO_SAIDA}")
    print(f"   {payload['meta']['amostras']} amostras · {payload['meta']['rios']} rios "
          f"· conformidade {payload['meta']['conformidade']}%")


if __name__ == "__main__":
    main()
