import math
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

import processamento_dados as P


@pytest.mark.parametrize("valor, tipo, esperado", [
    (-2.53071, "lat", -2.53071),
    (2.53071, "lat", -2.53071),            # sinal ausente
    (-253071, "lat", -2.53071),            # sem separador decimal
    ("-2,53071", "lat", -2.53071),         # vírgula decimal
    ("--44,32009", "lon", -44.32009),      # sinal duplicado
    ("02°29'29.3572\"", "lat", -(2 + 29 / 60 + 29.3572 / 3600)),
    ("44°12'37.9''", "lon", -(44 + 12 / 60 + 37.9 / 3600)),
    ("2°28'43,5''", "lat", -(2 + 28 / 60 + 43.5 / 3600)),
])
def test_limpar_coordenada_validas(valor, tipo, esperado):
    assert P.limpar_coordenada(valor, tipo) == pytest.approx(esperado, abs=1e-6)


@pytest.mark.parametrize("valor", [None, np.nan, "", "-", "abc", 0])
def test_limpar_coordenada_invalidas(valor):
    assert math.isnan(P.limpar_coordenada(valor, "lat"))


@pytest.mark.parametrize("valor, esperado", [
    (datetime(2017, 9, 4), "2017-09-04"),
    ("05/03/2022", "2022-03-05"),          # dd/mm
    ("8/22/2022", "2022-08-22"),           # mm/dd quando dd/mm é impossível
])
def test_parse_data_validas(valor, esperado):
    assert P.parse_data(valor) == pd.Timestamp(esperado)


@pytest.mark.parametrize("valor", ["30/28/2018", "31/04/2022", "10/8/0202", "-", None])
def test_parse_data_invalidas(valor):
    assert pd.isna(P.parse_data(valor))


@pytest.mark.parametrize("valor, esperado", [
    (7.1, 7.1), ("7,1", 7.1), (0, 0.0), ("NA*", None), ("NM", None), ("******", None),
])
def test_limpar_numero(valor, esperado):
    res = P.limpar_numero(valor)
    assert (math.isnan(res) if esperado is None else res == esperado)


def test_tipo_agua_usa_mediana_do_rio_quando_falta_salinidade():
    df = pd.DataFrame({
        "rio": ["RIO A", "RIO A", "RIO A", "RIO B"],
        "salinidade": [20.0, 22.0, np.nan, np.nan],
    })
    out = P.classificar_tipo_agua(df)
    assert out["tipo_agua"].tolist() == ["salobra", "salobra", "salobra", "doce"]
    assert out.loc[2, "tipo_agua_origem"] == "mediana de salinidade do rio"
    assert out.loc[3, "tipo_agua_origem"] == "padrão (sem salinidade)"
    assert out["classe_conama"].tolist() == [1, 1, 1, 2]


def test_padronizar_choveu():
    assert P.padronizar_choveu("não") == "Não"
    assert P.padronizar_choveu("SIM") == "Sim"
    assert pd.isna(P.padronizar_choveu("-"))


def test_imputar_rios_marca_e_mede_distancia():
    df = pd.DataFrame({
        "rio": ["RIO A", "RIO B", np.nan],
        "latitude": [-2.50, -2.60, -2.501],
        "longitude": [-44.20, -44.30, -44.20],
    })
    out = P.imputar_rios(df)
    assert out.loc[2, "rio"] == "RIO A"
    assert out["rio_imputado"].tolist() == [False, False, True]
    assert out.loc[2, "dist_imputacao_km"] == pytest.approx(0.111, abs=1e-3)


def test_etl_reproduz_csv_versionado(tmp_path):
    """O CSV do repositório precisa ser exatamente o que o script gera."""
    saida = tmp_path / "out.csv"
    P.executar_etl(caminho_saida=str(saida), caminho_descartes=str(tmp_path / "desc.csv"))
    gerado = pd.read_csv(saida)
    versionado = pd.read_csv(P.CAMINHO_SAIDA)
    pd.testing.assert_frame_equal(gerado, versionado)
