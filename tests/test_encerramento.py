"""
Colégio "Encerrando": sai da produção e da reposição, libera a gaveta e só
libera a desativação no Bling com o estoque todo zerado.
"""

import pandas as pd
import pytest

from etl import demanda, logistica, reposicao
from etl.encerramento import resumo_encerramento
from etl.fabrica import processar_fabrica
from pedidos import estados
from pedidos.repositorio import TAB_PEDIDO
from tests.conftest import (
    REP_CAM_P, REP_DEP_CD, REP_DEP_MOSSORO, REP_DEP_NATAL, REP_OUT_P)
from tests.test_pedidos_repositorio import RepoFake


@pytest.fixture
def pico(hoje):
    return pd.Timestamp(year=hoje.year, month=1, day=10)


def _estoque(dados, linhas):
    return {**dados, "estoque": pd.DataFrame(
        linhas, columns=["ID_produto", "ID_deposito", "saldoFisico"])}


def _encerra(config, colegio):
    config["colegios"] = {**config["colegios"], colegio: {
        **config["colegios"].get(colegio, {}), "encerrando": True}}
    return config


def test_sem_producao_mesmo_com_estoque_negativo(dados_reposicao, config_reposicao, hoje):
    dados, config = dados_reposicao, config_reposicao
    prox = (hoje + pd.DateOffset(months=1)).replace(day=1)
    config["planejamento"]["rodadas_datas"] = [
        (prox + pd.DateOffset(months=m)).strftime("%Y-%m-%d") for m in (0, 4, 8)]
    dados["estoque"]["saldoFisico"] = -50
    assert (processar_fabrica(dados, config)["SugestaoProducao"] > 0).all()
    df = processar_fabrica(dados, _encerra(config, "COL"))
    por_colegio = df.groupby("Colegio")["SugestaoProducao"].sum()
    assert len(df) == 4 and por_colegio["COL"] == 0 and por_colegio["OUT"] > 0


def test_correcao_manual_nao_ressuscita_o_colegio(dados, config):
    config["fabrica"]["correcao_manual"] = 10
    assert demanda.calcular_demanda_mensal_por_sku(dados, _encerra(config, "COL")).empty


def test_nao_mexe_na_demanda_dos_outros(dados_reposicao, config_reposicao):
    def out(config):
        d = demanda.calcular_demanda_mensal_por_sku(dados_reposicao, config)
        return d.loc[d["ID_produto"] == REP_OUT_P, "DemandaMensalProjetada"].tolist()
    antes = out(config_reposicao)
    assert antes and out(_encerra(config_reposicao, "COL")) == antes


def test_loja_recolhe_tudo_mesmo_no_sortimento(dados_reposicao, config_reposicao, pico):
    dados = _estoque(dados_reposicao, [
        (REP_CAM_P, REP_DEP_NATAL, 7), (REP_CAM_P, REP_DEP_CD, 100), (REP_OUT_P, REP_DEP_CD, 100)])
    df = logistica.processar_logistica(dados, _encerra(config_reposicao, "COL"), data_hoje=pico)
    col = df[df["Colegio"] == "COL"]
    assert len(col) == 1
    assert col["Excesso"].iloc[0] == 7 and col["Separar"].sum() == 0 and col["Falta"].sum() == 0
    assert col["MotivoExcesso"].iloc[0] == "Colégio encerrando"
    assert df.loc[df["Colegio"] == "OUT", "Separar"].sum() > 0


@pytest.mark.parametrize("saldo_loja", [0, 7])
def test_gaveta_liberada_com_ou_sem_saldo_na_loja(dados_reposicao, config_reposicao, pico, saldo_loja):
    rep = config_reposicao["reposicao"]
    rep["lojas"]["Natal"]["gavetas"] = 2
    rep["mapa_gavetas"] = {"Natal": ["CAM", "OUT", "ANTIGO"]}
    config = _encerra(config_reposicao, "COL")
    dados = _estoque(dados_reposicao, [(REP_CAM_P, REP_DEP_NATAL, saldo_loja)])
    df = logistica.processar_logistica(dados, config, data_hoje=pico)
    fora = logistica.modelos_encerrando(dados, config)
    assert fora == {"CAM", "CAL"}
    m = logistica.mapa_de_gavetas(df, "Natal", reposicao.parametros(config), fora)
    assert set(m["Modelo"]) == {"OUT", "ANTIGO"}


def test_resumo_so_libera_com_tudo_zerado(dados_reposicao, config_reposicao):
    def resumo(linhas):
        return resumo_encerramento(_estoque(dados_reposicao, linhas), config_reposicao, "COL")

    r = resumo([(REP_CAM_P, REP_DEP_NATAL, 5), (REP_CAM_P, REP_DEP_CD, 9),
                (REP_CAM_P, REP_DEP_MOSSORO, -5), (REP_OUT_P, REP_DEP_CD, 99)])
    assert r["pecas_loja"] == {"Natal": 5, "Mossoró": 0} and r["pecas_cd"] == 9
    assert r["skus_negativos"] == 1 and r["produtos_ativos"] == 3 and not r["pode_desativar"]
    assert not resumo([(REP_CAM_P, REP_DEP_CD, -1)])["pode_desativar"]
    assert resumo([(REP_CAM_P, REP_DEP_CD, 0)])["pode_desativar"]


def test_pedidos_do_colegio_ignora_cancelado_e_outros():
    repo = RepoFake()
    repo.tabelas[TAB_PEDIDO] = [
        {"id": "1", "colegio": "LMN", "titulo": "b", "status": estados.EMITIDO},
        {"id": "2", "colegio": "LMN", "titulo": "a", "status": estados.RASCUNHO},
        {"id": "3", "colegio": "LMN", "titulo": "c", "status": estados.CANCELADO},
        {"id": "4", "colegio": "NEV", "titulo": "d", "status": estados.EMITIDO}]
    assert [p["id"] for p in repo.listar_pedidos_do_colegio("LMN")] == ["2", "1"]
