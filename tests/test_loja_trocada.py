"""
Vendas registradas na loja errada (etl/loja_trocada.py) e o efeito no Daily.
Regra do gestor: aparece na loja certa, mas por padrão NÃO conta para a meta.
"""

import copy
from datetime import date, datetime

import pandas as pd
import pytest

from etl import loja_trocada as lt
from etl import metas
from etl.config_store import RepositorioParametros, deep_merge, extrair_parametros
from etl.daily import fracao_do_dia, perfil_do_dia, processar_daily

COMP = "2026-03"


@pytest.fixture
def dados_trocados(dados_daily):
    """P1 (V1) e P2 (V2), de Natal, saíram registrados em Mossoró: R$ 1.000 cada."""
    d = dict(dados_daily)
    d["pedidos"] = d["pedidos"].copy()
    lojas = d["pedidos"]["Loja ID"]
    d["pedidos"].loc[d["pedidos"]["ID"].isin(["P1", "P2"]), "Loja ID"] = lojas[2]
    return d


def _rodar(dados, config):
    det, loja, vend = processar_daily(dados, config, competencia=COMP)
    return det, loja.set_index("Loja"), vend.set_index("VendedorID")


def _suspeitas(dados, config):
    det = _rodar(dados, config)[0]
    return lt.suspeitas(det[det["id_situacao"] == 9], config, COMP)


def _confirmar(dados, config, decisao=lt.LOJA_ERRADA, conta=None):
    cfg = copy.deepcopy(config)
    bloco = lt.registrar(None, _suspeitas(dados, config).to_dict("records"), decisao, "a@b", "2026-03-11T10:00:00")
    if conta is not None:
        bloco = lt.definir_conta_na_meta(bloco, conta)
    cfg["daily"]["loja_trocada"] = bloco
    return cfg


def test_suspeita_agrupa_e_nao_corrige_sozinha(dados_trocados, config_daily):
    s = _suspeitas(dados_trocados, config_daily)
    assert len(s) == 1
    g = s.iloc[0]
    assert (g["Registrada em"], g["Loja do vendedor"], g["Pedidos"], g["Valor"]) == ("Mossoró", "Natal", 2, 2000.0)
    assert g["Leitura"] == lt.LEITURA_ERRO and g["IDs"] == ["P1", "P2"]
    _, loja, _ = _rodar(dados_trocados, config_daily)
    assert loja.at["Mossoró", "Vendido"] == 2300.0      # sem confirmação, vale o Bling


def test_um_vendedor_so_pede_conferencia(dados_trocados, config_daily):
    ped = dados_trocados["pedidos"]
    dados_trocados["pedidos"] = ped[ped["ID"] != "P2"]
    assert _suspeitas(dados_trocados, config_daily).iloc[0]["Leitura"] == lt.LEITURA_CONFERIR


def test_vendedor_sem_atribuicao_ou_na_propria_loja_nao_e_suspeito(dados_daily, config_daily):
    assert len(_suspeitas(dados_daily, config_daily)) == 0


def test_padrao_nao_conta_para_ninguem_mas_aparece(dados_trocados, config_daily):
    det, loja, vend = _rodar(dados_trocados, _confirmar(dados_trocados, config_daily))
    assert loja.at["Mossoró", "Vendido"] == 300.0
    assert loja.at["Natal", "Vendido"] == 0.0 and loja.at["Natal", "Fora Meta"] == 2000.0
    assert loja.at["TOTAL", "Vendido"] == 300.0 and loja.at["TOTAL", "Fora Meta"] == 2000.0
    assert vend.at["V1", "Vendido"] == 0.0 and vend.at["V1", "Fora Meta"] == 1000.0
    p1 = det.set_index("ID_pedido").loc["P1"]
    assert (p1["LojaConfig"], p1["Loja Bling"], bool(p1["Fora da Meta"])) == ("Natal", "Mossoró", True)


def test_regra_ligada_conta_na_loja_certa_e_no_vendedor(dados_trocados, config_daily):
    _, loja, vend = _rodar(dados_trocados, _confirmar(dados_trocados, config_daily, conta=True))
    assert loja.at["Natal", "Vendido"] == 2000.0 and loja.at["Natal", "Fora Meta"] == 0.0
    assert loja.at["Mossoró", "Vendido"] == 300.0
    assert vend.at["V1", "Vendido"] == 1000.0


def test_esta_certo_so_some_do_aviso(dados_trocados, config_daily):
    cfg = _confirmar(dados_trocados, config_daily, lt.ESTA_CERTO)
    assert len(_suspeitas(dados_trocados, cfg)) == 0
    assert _rodar(dados_trocados, cfg)[1].at["Mossoró", "Vendido"] == 2300.0


@pytest.mark.parametrize("conta", [False, True])
def test_vendedor_errado_conta_para_a_loja_e_para_nenhum_vendedor(dados_trocados, config_daily, conta):
    cfg = _confirmar(dados_trocados, config_daily, lt.VENDEDOR_ERRADO, conta=conta)
    det, loja, vend = _rodar(dados_trocados, cfg)
    assert loja.at["Mossoró", "Vendido"] == 2300.0 and loja.at["Mossoró", "Fora Meta"] == 0.0
    assert vend.at["V1", "Vendido"] == 0.0 and vend.at["V1", "Fora Meta"] == 0.0
    assert lt.ID_SEM_DONO not in vend.index
    p1 = det.set_index("ID_pedido").loc["P1"]
    assert (p1["Vendedor"], p1["Vendedor Bling"]) == (lt.NOME_SEM_DONO, "Ana")
    assert len(_suspeitas(dados_trocados, cfg)) == 0


def test_vendedor_corrigido_no_bling_anula_a_decisao(dados_trocados, config_daily):
    cfg = _confirmar(dados_trocados, config_daily, lt.VENDEDOR_ERRADO)
    ped = dados_trocados["pedidos"]
    ped.loc[ped["ID"] == "P1", "Vendedor"] = "V3"
    assert _rodar(dados_trocados, cfg)[2].at["V3", "Vendido"] == 1300.0


def test_corrigido_no_bling_anula_a_decisao(dados_trocados, dados_daily, config_daily):
    """O pedido já voltou para Natal no Bling: não pode continuar fora da meta."""
    cfg = _confirmar(dados_trocados, config_daily)
    _, loja, _ = _rodar(dados_daily, cfg)
    assert loja.at["Natal", "Vendido"] == 2000.0 and loja.at["Natal", "Fora Meta"] == 0.0


def test_desfazer_e_trocar_a_regra_preservam_o_resto():
    b = lt.registrar({"conta_na_meta": True}, [{"Registrada em": "A", "Loja do vendedor": "B",
                                              "IDs": ["1", "2"], "IDs Vendedor": ["x", "y"]}], lt.LOJA_ERRADA, "u", "t")
    d = lt.desfazer(b, [1])
    assert set(d["pedidos"]) == {"2"} and d["conta_na_meta"] is True
    assert set(b["pedidos"]) == {"1", "2"}                    # não muta o argumento
    assert set(lt.definir_conta_na_meta(b, False)["pedidos"]) == {"1", "2"}


def test_bloco_sobrevive_ao_salvar_das_configuracoes_e_ao_merge():
    cfg = {"daily": {"situacoes_venda": [9], "loja_trocada": {"pedidos": {"2": {}}}}}
    assert extrair_parametros(cfg)["daily"] == {"loja_trocada": {"pedidos": {"2": {}}}}
    base = {"daily": {"loja_trocada": {"pedidos": {"1": {}}}}}
    assert deep_merge(base, cfg)["daily"]["loja_trocada"]["pedidos"] == {"2": {}}


def test_atualizar_chave_troca_so_o_pedido_e_registra_historico():
    class Repo(RepositorioParametros):
        def __init__(self):
            self.dados, self.hist = {"vm": {"x": 1}, "daily": {"metas": {"N": 1}}}, []
        def _selecionar(self, *a, **k):
            return [{"dados": copy.deepcopy(self.dados)}]
        def _atualizar(self, tabela, filtros, valores):
            self.dados = valores["dados"]
        def _inserir(self, tabela, linha):
            self.hist.append(linha)
    r = Repo()
    r.atualizar_chave("daily", "loja_trocada", lambda b: lt.definir_conta_na_meta(b, True), "u")
    assert r.dados == {"vm": {"x": 1}, "daily": {"metas": {"N": 1}, "loja_trocada": {"conta_na_meta": True}}}
    assert len(r.hist) == 1


# --- dia encerrado e perfil do dia ---

@pytest.mark.parametrize("momento, esperado", [
    (datetime(2026, 12, 21, 17, 29), False), (datetime(2026, 12, 21, 17, 30), True),
    (datetime(2026, 12, 20, 23, 0), False), (datetime(2026, 12, 22, 0, 5), True)])
def test_dia_util_encerra_meia_hora_depois_das_17h(momento, esperado):
    assert metas.dia_encerrado({}, date(2026, 12, 21), momento) is esperado


def test_sabado_encerra_as_16h30_e_config_sobrescreve():
    sab = date(2026, 12, 19)
    assert metas.dia_encerrado({}, sab, datetime(2026, 12, 19, 16, 30))
    cfg = {"daily": {"calendario": {"fechamento": {"sabado": 12}}}}
    assert metas.dia_encerrado(cfg, sab, datetime(2026, 12, 19, 12, 30))


def test_perfil_e_fracao_do_dia():
    def v(dia, hora, valor):
        return {"Data": pd.Timestamp(dia), "Hora Venda": pd.Timestamp(f"{dia} {hora}"), "Valor": valor}
    vendas = pd.DataFrame([v("2026-12-07", "09:00", 100), v("2026-12-14", "15:00", 300),
                           v("2026-12-08", "09:00", 999)])           # terça não entra
    perfil, n = perfil_do_dia(vendas, date(2026, 12, 21))
    assert n == 2 and perfil.to_dict() == {9: 0.25, 15: 0.75}
    assert fracao_do_dia(perfil, datetime(2026, 12, 21, 15, 20)) == pytest.approx(0.5)
    assert perfil_do_dia(vendas, date(2026, 12, 15))[1] == 0         # um dia só não é perfil
