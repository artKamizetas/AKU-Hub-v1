"""Idade máxima do dado na tela (ui_carga): releitura mais curta na alta."""

import pandas as pd

from ui_carga import (
    MINUTOS_RELEITURA_ALTA, MINUTOS_RELEITURA_BAIXA,
    dados_vencidos, intervalo_releitura,
)

CONFIG = {"demanda": {"janela_alta": [12, 1, 2]}}


def test_intervalo_curto_na_alta():
    for dia in ("2026-12-01", "2027-01-15", "2027-02-28"):
        assert intervalo_releitura(CONFIG, pd.Timestamp(dia)) == pd.Timedelta(
            minutes=MINUTOS_RELEITURA_ALTA)


def test_intervalo_longo_na_baixa():
    for dia in ("2026-11-30", "2027-03-01", "2026-07-10"):
        assert intervalo_releitura(CONFIG, pd.Timestamp(dia)) == pd.Timedelta(
            minutes=MINUTOS_RELEITURA_BAIXA)


def test_intervalo_segue_a_janela_alta_do_config():
    cfg = {"demanda": {"janela_alta": [11]}}
    assert intervalo_releitura(cfg, pd.Timestamp("2026-11-28")) == pd.Timedelta(
        minutes=MINUTOS_RELEITURA_ALTA)


def test_alta_dura_menos_que_o_ttl_do_loader():
    # Se a alta passasse de 60 min, o TTL do cache (1 h) venceria antes e a
    # releitura antecipada nunca dispararia.
    assert MINUTOS_RELEITURA_ALTA < MINUTOS_RELEITURA_BAIXA <= 60


def test_vencido_pela_idade():
    lido = pd.Timestamp("2026-12-05 10:00")
    q = pd.Timedelta(minutes=15)
    assert not dados_vencidos(lido, lido + pd.Timedelta(minutes=14), q)
    assert dados_vencidos(lido, lido + pd.Timedelta(minutes=15), q)


def test_recem_lido_nunca_vence():
    # Garante que a releitura forçada não entra em laço.
    agora = pd.Timestamp("2026-12-05 10:00")
    assert not dados_vencidos(agora, agora, pd.Timedelta(minutes=15))


def test_sem_instante_nao_vence():
    assert not dados_vencidos(None, pd.Timestamp.now(), pd.Timedelta(minutes=15))
