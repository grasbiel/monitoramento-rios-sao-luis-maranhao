"""
Regras da Resolução CONAMA nº 357/2005 usadas no projeto — FONTE ÚNICA.

ETL, gerador do JSON do painel React e app Streamlit importam daqui; o painel
React recebe os mesmos valores pelo campo `limites` do JSON.

Tipo de água (Art. 2º, pela salinidade):
    doce     salinidade ≤ 0,5 ‰
    salobra  0,5 ‰ < salinidade < 30 ‰
    salina   salinidade ≥ 30 ‰

Classe aplicada (Art. 42 — corpos ainda sem enquadramento aprovado):
    águas doces → classe 2 ; águas salobras e salinas → classe 1

⚠️  Conferir os valores abaixo com o texto oficial da resolução antes de citar
    no TCC (os artigos estão indicados em cada bloco).
"""
import math

SAL_DOCE_MAX = 0.5
SAL_SALINA_MIN = 30.0

TIPOS = ("doce", "salobra", "salina")

# None = a resolução não fixa limite numérico para o parâmetro nesse tipo de água
LIMITES = {
    "doce": {                      # Art. 15 (classe 2) c/c Art. 14
        "classe": 2, "artigo": "Art. 15",
        "ph": (6.0, 9.0),
        "od_min": 5.0,             # mg/L O2
        "turb_max": 100.0,         # UNT
        "fosforo_max": 0.1,        # mg/L P — ambiente lótico
        "sdt_max": 500.0,          # sólidos dissolvidos totais, mg/L
        "nitrogenio_max": "pH",    # nitrogênio amoniacal total: depende do pH (ver abaixo)
    },
    "salobra": {                   # Art. 21 (classe 1)
        "classe": 1, "artigo": "Art. 21",
        "ph": (6.5, 8.5),
        "od_min": 5.0,
        "turb_max": None,
        "fosforo_max": 0.124,
        "sdt_max": None,
        "nitrogenio_max": 0.40,
    },
    "salina": {                    # Art. 18 (classe 1)
        "classe": 1, "artigo": "Art. 18",
        "ph": (6.5, 8.5),
        "od_min": 6.0,
        "turb_max": None,
        "fosforo_max": 0.062,
        "sdt_max": None,
        "nitrogenio_max": 0.40,
    },
}

# Nitrogênio amoniacal total em água doce classe 2 (mg/L N), em função do pH
NITROGENIO_DOCE_POR_PH = ((7.5, 3.7), (8.0, 2.0), (8.5, 1.0), (math.inf, 0.5))

STATUS_OK = "Dentro do Padrão"
STATUS_FORA = "Fora do Padrão"
STATUS_SEM = "Sem Dado"
STATUS_NA = "Não Aplicável"   # parâmetro sem limite para o tipo de água


def _vazio(v):
    return v is None or (isinstance(v, float) and math.isnan(v))


def tipo_agua(salinidade):
    """Classifica a amostra pela salinidade (‰). Sem salinidade → None."""
    if _vazio(salinidade):
        return None
    if salinidade <= SAL_DOCE_MAX:
        return "doce"
    if salinidade < SAL_SALINA_MIN:
        return "salobra"
    return "salina"


def nitrogenio_max(tipo, ph=None):
    lim = LIMITES[tipo]["nitrogenio_max"]
    if lim != "pH":
        return lim
    if _vazio(ph):
        return None
    return next(v for teto, v in NITROGENIO_DOCE_POR_PH if ph <= teto)


def status_ph(valor, tipo):
    if _vazio(valor):
        return STATUS_SEM
    lo, hi = LIMITES[tipo]["ph"]
    return STATUS_OK if lo <= valor <= hi else STATUS_FORA


def status_od(valor, tipo):
    if _vazio(valor):
        return STATUS_SEM
    return STATUS_OK if valor >= LIMITES[tipo]["od_min"] else STATUS_FORA


def status_turbidez(valor, tipo):
    lim = LIMITES[tipo]["turb_max"]
    if lim is None:
        return STATUS_NA
    if _vazio(valor):
        return STATUS_SEM
    return STATUS_OK if valor <= lim else STATUS_FORA


# Parâmetros que compõem o índice de conformidade da amostra
PARAMETROS_INDICE = (("pH", "ph", status_ph), ("OD", "od", status_od), ("Turbidez", "turbidez", status_turbidez))


def problemas_amostra(row, tipo):
    """Parâmetros fora do padrão (sem dado ou não aplicável não reprovam)."""
    return [nome for nome, col, fn in PARAMETROS_INDICE if fn(row[col], tipo) == STATUS_FORA]


def limites_para_json():
    """Limites serializáveis para o painel React."""
    out = {}
    for tipo, lim in LIMITES.items():
        out[tipo] = {
            "classe": lim["classe"], "artigo": lim["artigo"],
            "phMin": lim["ph"][0], "phMax": lim["ph"][1],
            "odMin": lim["od_min"], "turbMax": lim["turb_max"],
        }
    return out


def descricao_limite(param, tipos=TIPOS):
    """Texto curto do limite de um parâmetro, agrupando tipos de água com o mesmo limite."""
    grupos = {}
    for t in tipos:
        lim = LIMITES[t]
        if param == "ph":
            txt = f"{lim['ph'][0]:g}–{lim['ph'][1]:g}"
        elif param == "od":
            txt = f"≥ {lim['od_min']:g} mg/L"
        elif param == "turbidez":
            txt = "sem limite" if lim["turb_max"] is None else f"≤ {lim['turb_max']:g} UNT"
        else:
            raise ValueError(param)
        grupos.setdefault(txt.replace(".", ","), []).append(t)
    return " · ".join(f"{'/'.join(ts)} {txt}" for txt, ts in grupos.items())
