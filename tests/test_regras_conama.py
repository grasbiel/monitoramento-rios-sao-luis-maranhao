import math

import numpy as np
import pytest

import regras_conama as R


@pytest.mark.parametrize("sal, tipo", [
    (0.0, "doce"), (0.5, "doce"), (0.51, "salobra"), (29.9, "salobra"), (30.0, "salina"),
    (35.0, "salina"), (np.nan, None), (None, None),
])
def test_tipo_agua_art2(sal, tipo):
    assert R.tipo_agua(sal) == tipo


def test_classes_art42():
    assert R.LIMITES["doce"]["classe"] == 2
    assert R.LIMITES["salobra"]["classe"] == 1
    assert R.LIMITES["salina"]["classe"] == 1


@pytest.mark.parametrize("ph, tipo, status", [
    (6.2, "doce", R.STATUS_OK),      # aceito em água doce (6–9)…
    (6.2, "salobra", R.STATUS_FORA), # …mas fora em salobra (6,5–8,5)
    (8.8, "salina", R.STATUS_FORA),
    (np.nan, "doce", R.STATUS_SEM),
])
def test_status_ph(ph, tipo, status):
    assert R.status_ph(ph, tipo) == status


def test_od_salina_exige_6():
    assert R.status_od(5.5, "salobra") == R.STATUS_OK
    assert R.status_od(5.5, "salina") == R.STATUS_FORA
    assert R.status_od(0.0, "doce") == R.STATUS_FORA   # 0 é medição (anoxia), não ausência


def test_turbidez_so_tem_limite_em_agua_doce():
    assert R.status_turbidez(150, "doce") == R.STATUS_FORA
    assert R.status_turbidez(150, "salobra") == R.STATUS_NA
    assert R.status_turbidez(np.nan, "salina") == R.STATUS_NA
    assert R.status_turbidez(np.nan, "doce") == R.STATUS_SEM


def test_problemas_amostra():
    row = {"ph": 6.2, "od": 4.0, "turbidez": 150.0}
    assert R.problemas_amostra(row, "doce") == ["OD", "Turbidez"]
    assert R.problemas_amostra(row, "salobra") == ["pH", "OD"]
    assert R.problemas_amostra({"ph": np.nan, "od": np.nan, "turbidez": np.nan}, "doce") == []


@pytest.mark.parametrize("ph, esperado", [(7.0, 3.7), (7.8, 2.0), (8.2, 1.0), (9.0, 0.5)])
def test_nitrogenio_doce_depende_do_ph(ph, esperado):
    assert R.nitrogenio_max("doce", ph) == esperado
    assert R.nitrogenio_max("salobra", ph) == 0.40


def test_limites_json_serializavel():
    import json
    js = json.loads(json.dumps(R.limites_para_json()))
    assert js["salobra"]["turbMax"] is None and js["doce"]["turbMax"] == 100.0
