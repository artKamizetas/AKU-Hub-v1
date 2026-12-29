"""
Testes da Reposição de Loja v2: regras puras (etl/reposicao.py) e o
orquestrador (etl/logistica.py::processar_logistica).

As fixtures `dados_reposicao`/`config_reposicao` (conftest) preenchem todas as
altas com a mesma venda e desligam o crescimento, então a demanda de Janeiro é
previsível qualquer que seja a temporada que o motor ancorar.
"""

import math

import pandas as pd
import pytest

from etl import demanda, logistica, reposicao as r
from tests.conftest import (
    REP_CAM_P, REP_CAM_M, REP_CAL_P, REP_OUT_P, REP_NATAL, REP_MOSSORO,
    REP_DEP_NATAL, REP_DEP_MOSSORO, REP_DEP_CD,
)


def _linha(df, loja, sku):
    return df[(df["Loja"] == loja) & (df["SKU"] == sku)].iloc[0]


def _com_estoque(dados, saldos):
    """Copia `dados` trocando/adicionando saldos {(id_produto, id_deposito): qtd}."""
    est = dados["estoque"].copy()
    for (idp, dep), qtd in saldos.items():
        mask = (est["ID_produto"] == idp) & (est["ID_deposito"] == dep)
        if mask.any():
            est.loc[mask, "saldoFisico"] = qtd
        else:
            est = pd.concat([est, pd.DataFrame(
                {"ID_produto": [idp], "ID_deposito": [dep], "saldoFisico": [qtd]})], ignore_index=True)
    return {**dados, "estoque": est}


@pytest.fixture
def pico(hoje):
    """10 de janeiro: dentro da alta, janela inteira dentro do mês."""
    return pd.Timestamp(year=hoje.year, month=1, day=10)


# ---------------------------------------------------------------------------
# Parâmetros
# ---------------------------------------------------------------------------
class TestParametros:
    def test_defaults_sem_bloco(self):
        p = r.parametros({})
        assert p["exposicao_minima"] == 2
        assert p["lojas"] == {} and p["sortimento"] == {} and p["capacidade_gaveta"] == {}

    def test_legado_vm_vale_enquanto_reposicao_nao_define(self):
        p = r.parametros({"vm": {"nivel_servico_default": 99, "aplicar_crescimento": False,
                                 "dias_cobertura": 40}})
        assert p["nivel_servico_default"] == 99
        assert p["aplicar_crescimento"] is False
        assert p["cobertura_dias_baixa"] == 15          # dias_cobertura antigo NÃO migra

    def test_reposicao_vence_o_legado(self):
        p = r.parametros({"vm": {"nivel_servico_default": 99},
                          "reposicao": {"nivel_servico_default": 90}})
        assert p["nivel_servico_default"] == 90

    def test_janela_soma_cobertura_e_prazo(self, config_reposicao):
        p = r.parametros(config_reposicao)
        assert r.janela_protecao_dias(p, r.FASE_ALTA, "Natal") == 4
        assert r.janela_protecao_dias(p, r.FASE_ALTA, "Mossoró") == 5
        assert r.janela_protecao_dias(p, r.FASE_BAIXA, "Natal") == 16
        assert r.janela_protecao_dias(p, r.FASE_BAIXA, "Loja nova") == 15

    def test_fase_segue_a_janela_do_simulador(self, config_reposicao):
        assert r.fase_atual(config_reposicao, "2026-01-10") == r.FASE_ALTA
        assert r.fase_atual(config_reposicao, "2026-12-01") == r.FASE_ALTA
        assert r.fase_atual(config_reposicao, "2026-10-09") == r.FASE_BAIXA

    def test_capacidade_por_super_categoria(self):
        p = r.parametros({"reposicao": {"capacidade_gaveta": {"_padrao": 50, "Calça": 30}}})
        assert r.capacidade_da_gaveta(p, "Calça") == 30
        assert r.capacidade_da_gaveta(p, "Camiseta") == 50
        assert r.capacidade_da_gaveta(r.parametros({}), "Qualquer") == 50

    def test_gavetas_none_e_sem_cadastro(self):
        p = r.parametros({"reposicao": {"lojas": {"Natal": {"gavetas": 20}, "Mossoró": {}}}})
        assert r.gavetas_da_loja(p, "Natal") == 20
        assert r.gavetas_da_loja(p, "Mossoró") is None


# ---------------------------------------------------------------------------
# Demanda por loja
# ---------------------------------------------------------------------------
class TestDemandaPorLoja:
    def test_institucional_fica_fora(self, dados_reposicao, config_reposicao):
        part, pa = r.participacao_por_loja(dados_reposicao, config_reposicao)
        # CAM-P: rede 124/mês = Natal 62 + Mossoró 31 + institucional 31
        assert part[(REP_CAM_P, REP_NATAL)] == pytest.approx(0.5)
        assert part[(REP_CAM_P, REP_MOSSORO)] == pytest.approx(0.25)
        soma_lojas = part[(REP_CAM_P, REP_NATAL)] + part[(REP_CAM_P, REP_MOSSORO)]
        assert soma_lojas == pytest.approx(0.75)        # o institucional não é de loja nenhuma
        assert pa[REP_CAM_P] == pytest.approx(2.0, abs=0.05)

    def test_loja_sem_venda_nao_tem_participacao(self, dados_reposicao, config_reposicao):
        part, _ = r.participacao_por_loja(dados_reposicao, config_reposicao)
        assert (REP_OUT_P, REP_MOSSORO) not in part
        assert part[(REP_OUT_P, REP_NATAL)] == pytest.approx(1.0)

    def test_janela_cruza_o_mes(self):
        from etl import demanda
        fracoes = demanda.fracionar_janela_por_mes(pd.Timestamp("2026-12-30"), pd.Timestamp("2027-01-03"))
        # 2 dias de dezembro (31) + 2 de janeiro (31)
        assert r.demanda_da_janela({12: 31.0, 1: 310.0}, fracoes) == pytest.approx(2 + 20)

    def test_seguranca_cresce_com_raiz_e_com_pa(self):
        base = r.seguranca_loja(4.0, 1.0, 95)
        assert base == pytest.approx(1.65 * 2.0)
        assert r.seguranca_loja(16.0, 1.0, 95) == pytest.approx(2 * base)
        assert r.seguranca_loja(4.0, 4.0, 95) == pytest.approx(2 * base)
        assert r.seguranca_loja(0.0, 3.0, 99) == 0.0

    def test_alvo_ideal_nunca_abaixo_da_exposicao(self):
        assert r.alvo_ideal(0.0, 0.0, 2) == 2
        assert r.alvo_ideal(8.0, 6.6, 2) == 15
        assert r.alvo_ideal(3.0, 0.0, 2) == 3           # inteiro exato não sobe


# ---------------------------------------------------------------------------
# Sortimento
# ---------------------------------------------------------------------------
class TestSortimento:
    def test_cadastro_vence_e_falta_cai_nas_vendas(self):
        p = r.parametros({"reposicao": {"sortimento": {"Natal": ["A", " B "]}}})
        sort, origem = r.sortimento_efetivo(p, ["Natal", "Mossoró"], {"Natal": {"Z"}, "Mossoró": {"C"}})
        assert sort == {"Natal": {"A", "B"}, "Mossoró": {"C"}}
        assert origem == {"Natal": r.ORIGEM_CADASTRO, "Mossoró": r.ORIGEM_VENDAS}

    def test_lista_vazia_cadastrada_e_respeitada(self):
        p = r.parametros({"reposicao": {"sortimento": {"Natal": ["A"], "Mossoró": []}}})
        sort, origem = r.sortimento_efetivo(p, ["Natal", "Mossoró"], {"Mossoró": {"C"}})
        assert sort["Mossoró"] == set() and origem["Mossoró"] == r.ORIGEM_CADASTRO

    def test_derivado_exige_volume_minimo(self, dados_reposicao, config_reposicao, pico):
        # OUT vende 31/mês só em Natal; em Mossoró nunca
        vendidos = r.colegios_vendidos_por_loja(dados_reposicao, config_reposicao, pico)
        assert vendidos == {"Natal": {"COL", "OUT"}, "Mossoró": {"COL"}}
        alto = r.colegios_vendidos_por_loja(dados_reposicao, config_reposicao, pico, min_pecas=10_000)
        assert alto == {"Natal": set(), "Mossoró": set()}


# ---------------------------------------------------------------------------
# Gavetas
# ---------------------------------------------------------------------------
class TestGavetas:
    def test_vai_para_quem_mais_vende_na_alta(self):
        assert r.sugerir_mapa({"A": 80, "B": 400, "C": 10}, {}, 2) == {"A", "B"}

    def test_uma_vaga_por_modelo_mesmo_para_o_campeao(self):
        # A vende 100x mais e ainda assim ocupa uma gaveta só: sobram para todos
        assert r.sugerir_mapa({"A": 1000, "B": 10}, {}, 5) == {"A", "B"}

    def test_zero_gavetas_ninguem_recebe(self):
        assert r.sugerir_mapa({"A": 120}, {}, 0) == set()
        assert r.sugerir_mapa({"A": 120}, {}, None) == set()

    def test_nunca_passa_do_cadastrado(self):
        venda = {f"M{i}": 30 + i for i in range(60)}
        vaga = {f"M{i}": 0.5 if i % 3 else 1 for i in range(60)}
        assert sum(vaga[m] for m in r.sugerir_mapa(venda, vaga, 20)) == 20

    def test_sem_venda_na_alta_ou_so_arara_fica_fora(self):
        assert r.sugerir_mapa({"NOVO": 0, "MOL": 500, "A": 1}, {"MOL": 0}, 5) == {"A"}

    def test_teto_coberto_devolve_o_ideal(self):
        assert r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 12) == {"P": 10, "M": 6}

    def test_teto_parcial_reduz_proporcional_e_fecha_a_soma(self):
        # fundo: P 8, M 4 (total 12); cabem 6 → P 4, M 2
        alvos = r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 6)
        assert alvos == {"P": 6, "M": 4}
        # cabem 5 → cotas 3,33 e 1,67: a sobra vai para o maior resto (M)
        alvos = r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 5)
        assert alvos == {"P": 5, "M": 4}
        assert sum(alvos.values()) == 2 + 2 + 5

    def test_sem_gaveta_fica_na_exposicao(self):
        assert r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 0) == {"P": 2, "M": 2}

    # --- arara expande de 2 até 3 "se necessário" (dez/2026) ---
    def test_arara_expande_ate_o_maximo_sem_gaveta(self):
        assert r.aplicar_teto_espaco({"P": 10, "M": 3, "G": 2}, 2, 0, 3) == {"P": 3, "M": 3, "G": 2}

    def test_arara_so_expande_depois_da_gaveta(self):
        # fundo P 8, M 4; a gaveta cobre 6 (P 4, M 2) e a arara dá +1 a cada um
        assert r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 6, 3) == {"P": 7, "M": 5}
        # gaveta cobrindo tudo: a arara não entra (alvo = ideal)
        assert r.aplicar_teto_espaco({"P": 10, "M": 6}, 2, 12, 3) == {"P": 10, "M": 6}

    def test_arara_nunca_passa_do_ideal(self):
        # fundo M 1: a gaveta não cobre nada, a arara dá só a peça que falta
        assert r.aplicar_teto_espaco({"P": 10, "M": 3}, 2, 0, 5) == {"P": 5, "M": 3}


# ---------------------------------------------------------------------------
# Vagas: gaveta inteira × meia gaveta e o mapa confirmado (dez/2026)
# ---------------------------------------------------------------------------
class TestVagas:
    @pytest.fixture
    def params(self):
        return r.parametros({"reposicao": {
            "capacidade_gaveta": {"_padrao": 50, "Calça": 35, "Calção": 90, "Short-Saia": 45},
            "meia_gaveta": ["Calção", " Short-Saia "],
            "mapa_gavetas": {"Natal": ["CAL", " CCA ", ""], "Vazia": []},
            "so_arara": {"Moletom": 4, "Nada": None},
        }})

    def test_meia_gaveta_guarda_a_metade(self, params):
        assert r.vaga_da_super_categoria(params, "Calça") == 1.0
        assert r.vaga_da_super_categoria(params, "Calção") == 0.5
        assert r.capacidade_da_vaga(params, "Calça") == 35
        assert r.capacidade_da_vaga(params, "Calção") == 45
        assert r.capacidade_da_vaga(params, "Short-Saia") == 22     # 45 / 2, para baixo

    def test_maxima_nunca_abaixo_da_minima(self):
        p = r.parametros({"reposicao": {"exposicao_minima": 4, "exposicao_maxima": 3}})
        assert p["exposicao_maxima"] == 4
        assert r.parametros({})["exposicao_maxima"] == 3

    def test_mapa_vazio_e_diferente_de_nunca_confirmado(self, params):
        assert r.mapa_confirmado(params, "Natal") == {"CAL", "CCA"}
        assert r.mapa_confirmado(params, "Vazia") == set()
        assert r.mapa_confirmado(params, "Mossoró") is None

    def test_so_arara_nao_usa_gaveta_e_tem_limite_proprio(self, params):
        assert r.vaga_da_super_categoria(params, "Moletom") == 0
        assert r.capacidade_da_vaga(params, "Moletom") == 0
        assert r.arara_maxima(params, "Moletom") == 4
        assert r.arara_maxima(params, "Calça") == 3
        assert params["so_arara"] == {"Moletom": 4}

    def test_sobra_de_meia_gaveta_vai_para_quem_cabe(self):
        # sobra meia: B (inteira) não cabe, C (meia) entra mesmo vendendo menos
        vaga = {"A": 0.5, "B": 1, "C": 0.5}
        assert r.sugerir_mapa({"A": 50, "B": 40, "C": 10}, vaga, 1) == {"A", "C"}


# ---------------------------------------------------------------------------
# Rateio do CD e excesso
# ---------------------------------------------------------------------------
class TestRateio:
    def test_cd_cobre_todo_mundo(self):
        assert r.ratear_cd({"N": 5, "M": 3}, {"N": 0, "M": 0}, {"N": 1, "M": 1}, 8) == {"N": 5, "M": 3}

    def test_nunca_promete_o_mesmo_estoque_duas_vezes(self):
        # o bug do motor antigo: CD com 5 e as duas lojas recebiam 5
        aloc = r.ratear_cd({"N": 5, "M": 5}, {"N": 0, "M": 0}, {"N": 1, "M": 1}, 5)
        assert sum(aloc.values()) == 5

    def test_recebe_quem_zera_primeiro(self):
        # N tem 4 dias de cobertura (8 ÷ 2), M tem 0: as 3 peças vão para M
        aloc = r.ratear_cd({"N": 6, "M": 6}, {"N": 8, "M": 0}, {"N": 2.0, "M": 1.0}, 3)
        assert aloc == {"N": 0, "M": 3}

    def test_equaliza_a_cobertura(self):
        # M sobe até alcançar os 2 dias de N; depois alternam
        aloc = r.ratear_cd({"N": 10, "M": 10}, {"N": 4, "M": 0}, {"N": 2.0, "M": 1.0}, 5)
        assert aloc["M"] >= 2 and sum(aloc.values()) == 5
        cobertura = {"N": (4 + aloc["N"]) / 2.0, "M": aloc["M"] / 1.0}
        assert abs(cobertura["N"] - cobertura["M"]) <= 1.0

    def test_loja_sem_venda_prevista_fica_por_ultimo(self):
        aloc = r.ratear_cd({"N": 2, "M": 2}, {"N": 0, "M": 0}, {"N": 0.0, "M": 0.5}, 2)
        assert aloc == {"N": 0, "M": 2}

    def test_saldo_negativo_do_cd_nao_aloca(self):
        assert r.ratear_cd({"N": 2}, {"N": 0}, {"N": 1}, -3) == {"N": 0}

    def test_excesso_respeita_o_horizonte(self):
        # 20 na loja, alvo 4, mas vende 15 no horizonte → só 5 são excesso
        assert r.excesso_loja(20, 4, 15.0, True) == 5
        assert r.excesso_loja(20, 4, 30.0, True) == 0
        assert r.excesso_loja(3, 4, 0.0, True) == 0

    def test_excesso_guarda_uma_alta_inteira(self):
        assert r.excesso_loja(20, 4, 3.0, True, 12.2) == 7           # em abril o horizonte não vê a alta
        assert r.excesso_loja(20, 4, 15.0, True, 12.2) == 5
        assert r.excesso_loja(20, 0, 0.0, True) == 19                # sem venda: fica 1 do tamanho
        assert r.excesso_loja(20, 4, 3.0, False, 12.2) == 20         # colégio que saiu da loja: tudo volta

    def test_fora_do_sortimento_tudo_e_excesso(self):
        assert r.excesso_loja(7, 0, 50.0, False) == 7
        assert r.excesso_loja(-2, 0, 0.0, False) == 0


# ---------------------------------------------------------------------------
# Orquestrador
# ---------------------------------------------------------------------------
class TestProcessarLogistica:
    def test_colunas_e_fase(self, dados_reposicao, config_reposicao, pico):
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        assert list(df.columns) == logistica.COLUNAS
        assert set(df["Fase"]) == {r.FASE_ALTA}

    def test_alvo_do_pico_na_loja(self, dados_reposicao, config_reposicao, pico):
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal = _linha(df, "Natal", "CAM-P")
        # Janeiro em Natal = 62 peças → 2/dia × janela de 4 dias (3 + prazo 1)
        assert natal["JanelaDias"] == 4
        assert natal["DemandaJanela"] == pytest.approx(8.0)
        seguranca = 1.65 * math.sqrt(8.0 * natal["PA"])
        assert natal["Seguranca"] == pytest.approx(seguranca, abs=0.01)
        assert natal["AlvoIdeal"] == math.ceil(8.0 + seguranca)
        assert natal["Alvo"] == natal["AlvoIdeal"]      # sem gavetas cadastradas = sem teto
        assert natal["Separar"] == natal["Alvo"] and natal["Falta"] == 0
        assert natal["Acao"] == logistica.ACAO_REPOR

    def test_cada_loja_tem_a_sua_demanda(self, dados_reposicao, config_reposicao, pico):
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal, mossoro = _linha(df, "Natal", "CAM-P"), _linha(df, "Mossoró", "CAM-P")
        # Mossoró vende metade de Natal, mas a janela dela tem 1 dia a mais de prazo
        assert mossoro["JanelaDias"] == 5
        assert mossoro["DemandaJanela"] == pytest.approx(5.0)
        assert mossoro["Alvo"] < natal["Alvo"]

    def test_fora_do_sortimento_nao_entra(self, dados_reposicao, config_reposicao, pico):
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        assert len(df[(df["Loja"] == "Mossoró") & (df["SKU"] == "OUT-P")]) == 0
        assert _linha(df, "Natal", "OUT-P")["Alvo"] >= 2

    def test_estoque_fora_do_sortimento_vira_recolher(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {(REP_OUT_P, REP_DEP_MOSSORO): 9})
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        linha = _linha(df, "Mossoró", "OUT-P")
        assert linha["Alvo"] == 0 and linha["Separar"] == 0
        assert linha["Excesso"] == 9 and linha["Acao"] == logistica.ACAO_RECOLHER

    def test_cd_curto_rateia_e_marca_a_falta(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {(REP_CAL_P, REP_DEP_CD): 3})
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        linhas = df[df["SKU"] == "CAL-P"]
        assert linhas["Separar"].sum() == 3
        assert (linhas["Separar"] + linhas["Falta"] == linhas["Necessidade"]).all()
        assert set(linhas["Acao"]) <= {logistica.ACAO_PARCIAL, logistica.ACAO_SEM_CD}

    def test_separar_nunca_passa_do_cd(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {
            (REP_CAM_P, REP_DEP_CD): 4, (REP_CAL_P, REP_DEP_CD): 0, (REP_OUT_P, REP_DEP_CD): 1})
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        por_sku = df.groupby("SKU").agg(separar=("Separar", "sum"), cd=("EstoqueCentral", "first"))
        assert (por_sku["separar"] <= por_sku["cd"]).all()

    def test_cd_zerado_e_sem_estoque_no_cd(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {(REP_OUT_P, REP_DEP_CD): 0})
        linha = _linha(logistica.processar_logistica(dados, config_reposicao, data_hoje=pico),
                       "Natal", "OUT-P")
        assert linha["Separar"] == 0 and linha["Falta"] == linha["Necessidade"] > 0
        assert linha["Acao"] == logistica.ACAO_SEM_CD

    def test_saldo_negativo_pede_correcao_sem_sugestao(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {(REP_CAM_P, REP_DEP_NATAL): -3})
        linha = _linha(logistica.processar_logistica(dados, config_reposicao, data_hoje=pico),
                       "Natal", "CAM-P")
        assert linha["Acao"] == logistica.ACAO_CORRIGIR
        assert linha["Separar"] == 0 and linha["Falta"] == 0

    def test_loja_abastecida_fica_ok(self, dados_reposicao, config_reposicao, pico):
        base = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        alvo = int(_linha(base, "Natal", "CAM-P")["Alvo"])
        dados = _com_estoque(dados_reposicao, {(REP_CAM_P, REP_DEP_NATAL): alvo})
        linha = _linha(logistica.processar_logistica(dados, config_reposicao, data_hoje=pico),
                       "Natal", "CAM-P")
        assert linha["Separar"] == 0 and linha["Excesso"] == 0
        assert linha["Acao"] == logistica.ACAO_OK

    def test_gavetas_limitam_o_alvo(self, dados_reposicao, config_reposicao, pico):
        livre = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        config_reposicao["reposicao"]["lojas"]["Natal"]["gavetas"] = 0
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal = df[df["Loja"] == "Natal"]
        # sem gaveta: só a arara, que expande até 3 por tamanho quando precisa
        assert (natal["Alvo"] == natal["AlvoIdeal"].clip(upper=3)).all()
        assert natal["LimitadoPorEspaco"].all()
        ideal_livre = livre[livre["Loja"] == "Natal"].set_index("SKU")["AlvoIdeal"]
        assert natal.set_index("SKU")["AlvoIdeal"].to_dict() == ideal_livre.to_dict()
        # Mossoró não tem gavetas cadastradas: segue sem teto
        assert not df[df["Loja"] == "Mossoró"]["LimitadoPorEspaco"].any()

    def test_gaveta_unica_vai_para_o_modelo_campeao(self, dados_reposicao, config_reposicao, pico):
        config_reposicao["reposicao"]["lojas"]["Natal"]["gavetas"] = 1
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal = df[df["Loja"] == "Natal"].set_index("SKU")
        # CAM (P+M, 124/mês em Natal) tem mais fundo que CAL e OUT
        assert natal.loc["CAM-P", "Gavetas"] == 1 and natal.loc["CAM-M", "Gavetas"] == 1
        assert natal.loc["CAL-P", "Gavetas"] == 0
        assert natal.loc["CAL-P", "Alvo"] == min(natal.loc["CAL-P", "AlvoIdeal"], 3)

    def test_meia_gaveta_no_orquestrador(self, dados_reposicao, config_reposicao, pico):
        rep = config_reposicao["reposicao"]
        rep["lojas"]["Natal"]["gavetas"] = 1
        rep["meia_gaveta"] = ["Camiseta"]                 # CAM e OUT são Camiseta; CAL é Calça
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal = df[df["Loja"] == "Natal"].set_index("SKU")
        # a gaveta vira duas meias: CAM (campeão) e OUT; a Calça pede uma inteira e não cabe
        assert natal.loc["CAM-P", "Gavetas"] == 0.5 and natal.loc["OUT-P", "Gavetas"] == 0.5
        assert natal.loc["CAL-P", "Gavetas"] == 0

    def test_mapa_confirmado_manda(self, dados_reposicao, config_reposicao, pico):
        rep = config_reposicao["reposicao"]
        rep["lojas"]["Natal"]["gavetas"] = 1
        rep["mapa_gavetas"] = {"Natal": ["OUT"]}
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        natal = df[df["Loja"] == "Natal"].set_index("SKU")
        # o campeão CAM não toma a gaveta: quem manda é o mapa
        assert natal.loc["OUT-P", "Gavetas"] == 1 and natal.loc["CAM-P", "Gavetas"] == 0
        assert natal.loc["CAM-P", "Alvo"] == 3

    def test_mapa_nao_depende_do_estoque_nem_do_mes(self, dados_reposicao, config_reposicao, hoje):
        config_reposicao["reposicao"]["lojas"]["Natal"]["gavetas"] = 1
        zerado = {**dados_reposicao, "estoque": dados_reposicao["estoque"].assign(saldoFisico=0)}
        donos = set()
        for mes in (1, 2, 6, 12):
            dia = pd.Timestamp(year=hoje.year, month=mes, day=10)
            for dados in (dados_reposicao, zerado):
                df = logistica.processar_logistica(dados, config_reposicao, data_hoje=dia)
                x = df[(df["Loja"] == "Natal") & (df["Gavetas"] > 0)]
                donos.add(tuple(sorted(x["Modelo"].unique())))
        assert donos == {("CAM",)}

    def test_so_arara_limita_por_tamanho(self, dados_reposicao, config_reposicao, pico):
        rep = config_reposicao["reposicao"]
        rep["lojas"]["Natal"]["gavetas"] = 10
        rep["so_arara"] = {"Camiseta": 4}
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        cam = _linha(df, "Natal", "CAM-P")
        assert cam["AlvoIdeal"] > 4 and cam["Alvo"] == 4 and cam["Gavetas"] == 0
        # loja sem teto não é limitada
        assert not df[df["Loja"] == "Mossoró"]["LimitadoPorEspaco"].any()

    def test_baixa_usa_cobertura_maior_e_demanda_menor(self, dados_reposicao, config_reposicao, hoje):
        baixa = pd.Timestamp(year=hoje.year, month=6, day=10)
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=baixa)
        natal = _linha(df, "Natal", "CAM-P")
        assert natal["Fase"] == r.FASE_BAIXA and natal["JanelaDias"] == 16
        assert natal["Alvo"] >= 2

    def test_em_transito_ausente_deixa_colunas_vazias(self, dados_reposicao, config_reposicao, pico):
        df = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=pico)
        assert df["EmTransito"].isna().all() and df["ChegadaPrevista"].isna().all()

    def test_em_transito_soma_e_pega_a_primeira_chegada(self, dados_reposicao, config_reposicao, pico):
        transito = pd.DataFrame({
            "ID_produto": [REP_CAM_P, REP_CAM_P],
            "Quantidade": [40, 10],
            "DataPrevista": ["2026-02-20", "2026-02-05"],
        })
        df = logistica.processar_logistica(dados_reposicao, config_reposicao,
                                           em_transito=transito, data_hoje=pico)
        linha = _linha(df, "Natal", "CAM-P")
        assert linha["EmTransito"] == 50
        assert linha["ChegadaPrevista"] == pd.Timestamp("2026-02-05")
        assert pd.isna(_linha(df, "Natal", "CAL-P")["EmTransito"])

    def test_produto_sem_demanda_na_rede_nao_ganha_exposicao(self, dados_reposicao, config_reposicao, pico):
        # produto ativo do colégio, mas que nunca vendeu (cadastro morto)
        dados = dict(dados_reposicao)
        dados["produtos"] = pd.concat([dados["produtos"], pd.DataFrame({
            "ID": ["299"], "codigo": ["MORTO-P"], "Descricao": ["Morto Tamanho:P"],
            "preco_custo": [1.0]})], ignore_index=True)
        dados["detalhes"] = pd.concat([dados["detalhes"], pd.DataFrame({
            "ID_produto": ["299"], "Marca_sku": ["COL"], "Grupo": ["EME"], "categoria": ["Camiseta"],
            "Super_categoria": ["Camiseta"], "Tamanho": ["P"]})], ignore_index=True)
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        assert "MORTO-P" not in set(df["SKU"])

    def test_produto_sem_colegio_fica_onde_a_loja_vende(self, dados_reposicao, config_reposicao, pico):
        # OUT-P sem colégio (revenda): não cabe no cadastro por colégio. Natal o
        # vende → tem alvo; Mossoró não → o estoque de lá é excesso, com o motivo certo.
        dados = _com_estoque(dados_reposicao, {(REP_OUT_P, REP_DEP_MOSSORO): 4})
        det = dados["detalhes"].copy()
        det.loc[det["ID_produto"] == REP_OUT_P, "Marca_sku"] = ""
        dados = {**dados, "detalhes": det}
        config_reposicao["reposicao"]["sortimento"] = {"Natal": ["COL"], "Mossoró": ["COL"]}
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        assert _linha(df, "Natal", "OUT-P")["Alvo"] >= 2
        mossoro = _linha(df, "Mossoró", "OUT-P")
        assert mossoro["Alvo"] == 0 and mossoro["Excesso"] == 4
        assert mossoro["MotivoExcesso"] == "Sem colégio e sem venda na loja"

    def test_motivo_do_excesso(self, dados_reposicao, config_reposicao, pico):
        dados = _com_estoque(dados_reposicao, {
            (REP_OUT_P, REP_DEP_MOSSORO): 9, (REP_CAM_P, REP_DEP_NATAL): 900})
        df = logistica.processar_logistica(dados, config_reposicao, data_hoje=pico)
        assert _linha(df, "Mossoró", "OUT-P")["MotivoExcesso"] == "Colégio fora do sortimento da loja"
        assert _linha(df, "Natal", "CAM-P")["MotivoExcesso"] == ("Acima do que a loja vende numa alta "
                                                               "inteira e em 120 dias")
        assert _linha(df, "Natal", "CAL-P")["MotivoExcesso"] == ""


    def test_abril_nao_recolhe_o_que_a_proxima_alta_vende(self, dados_reposicao, config_reposicao, pico):
        # CAM-P em Natal vende 62 × 3 = 186 numa alta; em abril, quase nada nos 120 dias seguintes
        abril = pico.replace(month=4, day=10)
        def excesso(qtd):
            return _linha(logistica.processar_logistica(
                _com_estoque(dados_reposicao, {(REP_CAM_P, REP_DEP_NATAL): qtd}), config_reposicao,
                data_hoje=abril), "Natal", "CAM-P")["Excesso"]
        assert excesso(186) == 0 and 0 < excesso(400) < 400 - 186

    def test_nao_recolhe_o_que_esta_chegando(self, dados_reposicao, config_reposicao, pico):
        def excesso(mov):
            return _linha(logistica.processar_logistica(
                _com_estoque(dados_reposicao, {(REP_CAM_P, REP_DEP_NATAL): 900}), config_reposicao,
                data_hoje=pico, movimentos=mov), "Natal", "CAM-P")["Excesso"]
        assert excesso(({}, {(REP_CAM_P, REP_DEP_NATAL): 50}, {})) == excesso(None) > 0

    def test_alta_sem_venda_nao_apaga_a_anterior(self, dados_reposicao, config_reposicao):
        # Última alta zerada (faltou peça): vale a de antes
        ultima = {(ts.year, ts.month) for ts in demanda._ultima_temporada_alta(config_reposicao).values()}
        it = dados_reposicao["itens"]
        fora = it["Data"].map(lambda x: (x.year, x.month) in ultima) & (it["ID_produto"] == REP_CAM_P)
        dados = {**dados_reposicao, "itens": it[~fora]}
        k = (REP_CAM_P, REP_NATAL)
        assert r.venda_das_altas(dados, config_reposicao, 1).get(k, 0) == 0
        assert r.venda_das_altas(dados, config_reposicao)[k] == 186


class TestMapaDeGavetas:
    def _mapa(self, dados, config, pico):
        df = logistica.processar_logistica(dados, config, data_hoje=pico)
        return logistica.mapa_de_gavetas(df, "Natal", r.parametros(config)).set_index("Modelo")

    def test_ordem_ocupacao_e_sugestao(self, dados_reposicao, config_reposicao, pico):
        rep = config_reposicao["reposicao"]
        rep["lojas"]["Natal"]["gavetas"] = 1
        rep["meia_gaveta"] = ["Camiseta"]
        dados = _com_estoque(dados_reposicao, {(REP_CAM_P, REP_DEP_NATAL): 100})
        m = self._mapa(dados, config_reposicao, pico)
        assert m.index[0] == "CAM"                         # quem mais vende na alta primeiro
        assert m.loc["CAM", "Vaga"] == "Meia" and m.loc["CAM", "Capacidade"] == 25
        assert m.loc["CAM", "NaGaveta"] == 25 and m.loc["CAM", "Ocupacao"] == 100
        assert m.loc["CAM", "TemGaveta"] and m.loc["OUT", "TemGaveta"]
        assert not m.loc["CAL", "TemGaveta"]

    def test_gaveta_vazia_segue_reservada_aguardando_cd(self, dados_reposicao, config_reposicao, pico):
        config_reposicao["reposicao"]["lojas"]["Natal"]["gavetas"] = 1
        dados = {**dados_reposicao, "estoque": dados_reposicao["estoque"].assign(saldoFisico=0)}
        m = self._mapa(dados, config_reposicao, pico)
        assert m.loc["CAM", "TemGaveta"] and m.loc["CAM", "NaGaveta"] == 0
        assert m.loc["CAM", "Situacao"] == logistica.SIT_SEM_CD

    def test_modelo_do_mapa_que_sumiu_continua_listado(self, dados_reposicao, config_reposicao, pico):
        rep = config_reposicao["reposicao"]
        rep["lojas"]["Natal"]["gavetas"] = 2
        rep["mapa_gavetas"] = {"Natal": ["CAL", "ANTIGO"]}
        m = self._mapa(dados_reposicao, config_reposicao, pico)
        assert m.loc["ANTIGO", "TemGaveta"] and m.loc["CAL", "TemGaveta"]
        assert not m.loc["CAM", "TemGaveta"] and m.loc["CAM", "Sugerido"]

    def test_loja_sem_linhas(self, config_reposicao):
        vazio = pd.DataFrame(columns=logistica.COLUNAS)
        assert len(logistica.mapa_de_gavetas(vazio, "Natal", r.parametros(config_reposicao))) == 0


class TestAtados:
    """O CD guarda atados de 5 e a sobra num atado menor (24 = 4×5 + 1×4)."""

    def _um(self, q, folga, cd):
        return r.separar_em_atados({"N": q}, {"N": folga}, cd, 5)["N"]

    @pytest.mark.parametrize("q, folga, cd, qtd, texto, desfaz", [
        (2, 9, 25, 5, "1 atado", False),              # sobe para o atado
        (5, 9, 25, 5, "1 atado", False),              # já fechado
        (3, 9, 24, 4, "atado de 4", False),           # leva o menor inteiro
        (7, 9, 24, 9, "1 atado + atado de 4", False),
        (2, 1, 25, 2, "2 soltas", True),              # não cabe: exato, abre um atado
        (2, 1, 24, 2, "2 soltas", False),             # solta sai do atado já incompleto
        (7, 0, 25, 7, "1 atado + 2 soltas", True),
        (3, 9, 3, 3, "atado de 3", False),            # tudo o que o CD tem
        (1, 9, 21, 1, "1 solta", False),              # "atado de 1" não existe
        (0, 9, 25, 0, "", False),
    ])
    def test_uma_loja(self, q, folga, cd, qtd, texto, desfaz):
        s = self._um(q, folga, cd)
        assert (s["qtd"], s["desfaz"]) == (qtd, desfaz)
        assert r.descrever_atados(s["atados"], s["menor"], s["soltas"]) == texto

    def test_atado_menor_so_vai_para_uma_loja(self):
        s = r.separar_em_atados({"N": 4, "M": 4}, {"N": 9, "M": 9}, 9, 5)
        assert sorted(x["qtd"] for x in s.values()) == [4, 5]

    def test_invariantes(self):
        for cd in range(0, 28):
            for n in range(0, 9):
                for m in range(0, 9):
                    if n + m > cd:
                        continue
                    s = r.separar_em_atados({"N": n, "M": m}, {"N": 3, "M": 99}, cd, 5)
                    assert s["N"]["qtd"] + s["M"]["qtd"] <= cd
                    assert n <= s["N"]["qtd"] <= n + 3 and m <= s["M"]["qtd"] < m + 5
                    assert sum(x["atados"] for x in s.values()) <= cd // 5
                    for x in s.values():
                        assert x["atados"] * 5 + x["menor"] + x["soltas"] == x["qtd"]

    def test_desligado(self):
        assert r.separar_em_atados({"N": 2}, {"N": 9}, 25, 1)["N"]["qtd"] == 2

    def _fila(self, dados, config, pico, gavetas):
        config["reposicao"]["pecas_por_atado"] = 5
        if gavetas is not None:
            config["reposicao"]["lojas"]["Natal"]["gavetas"] = gavetas
        return logistica.processar_logistica(dados, config, data_hoje=pico)

    def test_fila_fecha_atado_e_nao_cria_excesso(self, dados_reposicao, config_reposicao, pico):
        df = self._fila(dados_reposicao, config_reposicao, pico, None)
        s = df[df["Separar"] > 0]
        vende = s["DemandaJanela"] > 0
        assert vende.any() and (s.loc[vende, "Separar"] % 5 == 0).all()
        assert not s.loc[vende, "DesfazAtado"].any()
        assert (s.loc[~vende, "Separar"] == 2).all()      # sem venda na loja: só a exposição, solta
        assert (df["Falta"] >= 0).all()
        # a loja que recebeu o arredondamento não pode aparecer em Recolher
        recebeu = [(i, d, q) for i, d, q in zip(
            s["SKU"].map({"CAM-P": REP_CAM_P, "CAM-M": REP_CAM_M, "CAL-P": REP_CAL_P, "OUT-P": REP_OUT_P}),
            s["Loja"].map({"Natal": REP_DEP_NATAL, "Mossoró": REP_DEP_MOSSORO}), s["Separar"])]
        depois = logistica.processar_logistica(
            _com_estoque(dados_reposicao, {(i, d): q for i, d, q in recebeu}), config_reposicao, data_hoje=pico)
        assert depois["Excesso"].sum() == 0 and depois["Separar"].sum() == 0

    def test_sem_gaveta_respeita_a_arara(self, dados_reposicao, config_reposicao, pico):
        df = self._fila(dados_reposicao, config_reposicao, pico, 0)
        n = df[(df["Loja"] == "Natal") & (df["Separar"] > 0)]
        assert len(n) and (n["Separar"] <= 3).all() and n["DesfazAtado"].all()

    def test_gaveta_nao_estoura(self, dados_reposicao, config_reposicao, pico):
        config_reposicao["reposicao"]["capacidade_gaveta"] = {"_padrao": 11}
        df = self._fila(dados_reposicao, config_reposicao, pico, 3)
        n = df[df["Loja"] == "Natal"]
        fundo = (n["EstoqueLoja"] + n["Separar"] - 3).clip(lower=0).groupby(n["Modelo"]).sum()
        assert (fundo <= 11).all()


# =================================================================
# ENCHER GAVETAS — o segundo objetivo do lote
# =================================================================
def _sku(tera=0, alvo=0, extra=99, venda=50):
    return {"tera": tera, "alvo": alvo, "extra": extra, "venda": venda}


def test_encher_lota_o_espaco_na_proporcao_da_venda():
    novos = r.alvos_para_encher({"P": _sku(venda=30), "M": _sku(venda=60)}, 30)
    assert sum(novos.values()) == 30 and novos == {"P": 10, "M": 20}


def test_encher_tamanho_sem_cd_cede_o_lugar():
    assert r.alvos_para_encher({"P": _sku(alvo=5, extra=0), "M": _sku()}, 20) == {"P": 5, "M": 20}


def test_encher_nao_passa_da_venda_nem_desce_o_alvo():
    assert r.alvos_para_encher({"P": _sku(venda=4), "M": _sku(venda=0)}, 50) == {"P": 4, "M": 0}
    assert r.alvos_para_encher({"P": _sku(tera=40, alvo=8)}, 20) == {"P": 8}      # já cheia


def _com_gaveta(config):
    config["reposicao"] = {**config["reposicao"], "capacidade_gaveta": {"_padrao": 40},
                           "lojas": {"Natal": {"prazo_entrega_dias": 1, "gavetas": 1}, "Mossoró": {"prazo_entrega_dias": 2}},
                           "mapa_gavetas": {"Natal": ["CAM"]}}
    return config


def test_orquestrador_enche_so_quem_tem_gaveta_e_protege_a_outra_loja(dados_reposicao, config_reposicao, hoje):
    c = _com_gaveta(config_reposicao)
    dia = pd.Timestamp(year=hoje.year, month=1, day=5)
    antes = logistica.processar_logistica(dados_reposicao, c, data_hoje=dia).set_index(["Loja", "SKU"])
    cheio = logistica.processar_logistica(dados_reposicao, c, data_hoje=dia, encher=True).set_index(["Loja", "SKU"])
    cam = [("Natal", "CAM-P"), ("Natal", "CAM-M")]
    assert cheio.loc[cam, "Separar"].sum() == 44 > antes.loc[cam, "Separar"].sum()        # 40 + 2 por tamanho
    outros = [k for k in antes.index if k not in cam]
    assert (cheio.loc[outros, "Separar"] == antes.loc[outros, "Separar"]).all()


def test_encher_com_cd_curto_nao_tira_da_cobertura_da_outra_loja(dados_reposicao, config_reposicao, hoje):
    c = _com_gaveta(config_reposicao)
    dia = pd.Timestamp(year=hoje.year, month=1, day=5)
    normal = logistica.processar_logistica(dados_reposicao, c, data_hoje=dia).set_index(["Loja", "SKU"])
    precisam = int(normal.xs("CAM-P", level="SKU")["Necessidade"].sum())
    est = dados_reposicao["estoque"]
    dados_reposicao["estoque"] = est.assign(saldoFisico=[
        precisam + 3 if p == REP_CAM_P and str(dep) == REP_DEP_CD else s
        for p, dep, s in zip(est["ID_produto"], est["ID_deposito"], est["saldoFisico"])])
    cheio = logistica.processar_logistica(dados_reposicao, c, data_hoje=dia, encher=True).set_index(["Loja", "SKU"])
    assert cheio.loc[("Mossoró", "CAM-P"), "Separar"] == normal.loc[("Mossoró", "CAM-P"), "Separar"]
    assert cheio.xs("CAM-P", level="SKU")["Separar"].sum() == precisam + 3


def test_cobertura_do_lote_troca_so_nesta_conta(dados_reposicao, config_reposicao, hoje):
    dia = pd.Timestamp(year=hoje.year, month=1, day=5)
    dez = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=dia, cobertura_dias=10)
    assert set(dez["JanelaDias"]) == {11, 12} and config_reposicao["reposicao"]["cobertura_dias_alta"] == 3


# =================================================================
# CAPACIDADE DA LOJA EM PEÇAS — a loja sem gavetas
# =================================================================
def _item(tera=0, sai=0, extra=99, cd=100, venda=50):
    return {"tera": tera, "sai": sai, "extra": extra, "cd": cd, "venda": venda}


def test_encher_loja_iguala_os_dias_e_respeita_o_espaco():
    assert r.encher_loja({"P": _item(venda=30), "M": _item(venda=60)}, 30) == {"P": 10, "M": 20}
    assert r.encher_loja({"P": _item(tera=10), "M": _item()}, 4) == {"P": 0, "M": 4}
    assert r.encher_loja({"P": _item()}, -5) == {"P": 0}


def test_encher_loja_nao_passa_do_cd_nem_da_venda():
    assert r.encher_loja({"P": _item(extra=3), "M": _item(venda=7.2), "G": _item(venda=0)}, 90) == {
        "P": 3, "M": 8, "G": 0}


def test_encher_loja_fecha_atado():
    # 3 já saem pela cobertura: +2 fecha o atado, e daí de 5 em 5
    mais = r.encher_loja({"P": _item(tera=3, sai=3)}, 14, 5)
    assert mais == {"P": 12}
    assert r.encher_loja({"P": _item(tera=3, sai=3, cd=24, extra=21)}, 1, 5) == {"P": 1}     # 3 + 1 = o atado de 4


def _com_capacidade(config, pecas):
    config["reposicao"] = {**config["reposicao"], "lojas": {
        "Natal": {"prazo_entrega_dias": 1}, "Mossoró": {"prazo_entrega_dias": 2, "capacidade_pecas": pecas}}}
    return config


def _fila_cap(dados, config, hoje, pecas, **k):
    df = logistica.processar_logistica(
        dados, _com_capacidade(config, pecas), data_hoje=pd.Timestamp(year=hoje.year, month=1, day=5), **k)
    return df, logistica.lotacao(df, r.parametros(config), "Mossoró")


def test_capacidade_so_vale_sem_gavetas():
    p = r.parametros({"reposicao": {"lojas": {"A": {"capacidade_pecas": 9}, "B": {"capacidade_pecas": 9, "gavetas": 0}}}})
    assert (r.capacidade_da_loja(p, "A"), r.capacidade_da_loja(p, "B"), r.capacidade_da_loja(p, "C")) == (9, None, None)


def test_cobertura_nao_passa_da_capacidade_e_avisa(dados_reposicao, config_reposicao, hoje):
    livre, _ = _fila_cap(dados_reposicao, config_reposicao, hoje, 10_000)
    pede = int(livre.loc[livre["Loja"] == "Mossoró", "Separar"].sum())
    curto, lot = _fila_cap(dados_reposicao, config_reposicao, hoje, pede - 4)
    assert lot["depois"] == pede - 4 and lot["nao_coube"] == 4
    m = curto[curto["Loja"] == "Mossoró"]
    assert m["Falta"].sum() == 0 and m["LimitadoPorEspaco"].any()      # falta de espaço não é falta no CD
    natal = [d[d["Loja"] == "Natal"].set_index("SKU")["Separar"].to_dict() for d in (livre, curto)]
    assert natal[0] == natal[1]


def test_loja_no_limite_nao_quebra_atado(dados_reposicao, config_reposicao, hoje):
    config_reposicao["reposicao"]["pecas_por_atado"] = 5
    df, lot = _fila_cap(dados_reposicao, config_reposicao, hoje, 7)
    m = df[(df["Loja"] == "Mossoró") & (df["Separar"] > 0)]
    assert len(m) and (m["Separar"] % 5 == 0).all() and not m["DesfazAtado"].any()
    assert lot["depois"] > 7                       # passa do limite para fechar o atado
    cheia, _ = _fila_cap(_com_estoque(dados_reposicao, {(REP_CAL_P, REP_DEP_MOSSORO): 7}), config_reposicao, hoje, 7)
    assert cheia.loc[cheia["Loja"] == "Mossoró", "Separar"].sum() == 0


def test_fechar_atado_e_escolha_da_loja(dados_reposicao, config_reposicao, hoje):
    config = _com_capacidade(config_reposicao, 7)
    config["reposicao"]["pecas_por_atado"] = 5
    config["reposicao"]["lojas"]["Mossoró"]["fechar_atado"] = False
    dia = pd.Timestamp(year=hoje.year, month=1, day=5)
    df = logistica.processar_logistica(dados_reposicao, config, data_hoje=dia)
    assert logistica.lotacao(df, r.parametros(config), "Mossoró")["depois"] == 7


def test_tudo_do_cd_para_no_que_voltaria():
    assert r.tudo_do_cd(5, 20, 100, 5) == 20
    assert r.tudo_do_cd(5, 40, 18, 5) == 10            # caberiam 13: não abre atado
    assert r.tudo_do_cd(5, 43, 18, 5) == 13            # 2 atados + o menor, de 3
    assert r.tudo_do_cd(30, 40, 18, 5) == 0 == r.tudo_do_cd(0, -3, 18, 5)


def test_mandar_tudo_vai_inteiro_passa_do_limite_e_nao_volta(dados_reposicao, config_reposicao, hoje):
    config_reposicao["reposicao"]["mandar_tudo"] = {"Mossoró": ["COL"]}
    dados = _com_estoque(dados_reposicao, {(REP_CAL_P, REP_DEP_CD): 60})
    df, lot = _fila_cap(dados, config_reposicao, hoje, 10)
    m = _linha(df, "Mossoró", "CAL-P")
    natal = _linha(df, "Natal", "CAL-P")
    assert natal["Separar"] == natal["Necessidade"] > 0            # a outra loja não fica sem
    assert m["Separar"] == 60 - natal["Separar"] and lot["depois"] > 10
    chegou = _com_estoque(dados, {(REP_CAL_P, REP_DEP_MOSSORO): m["Separar"], (REP_CAL_P, REP_DEP_CD): 0})
    assert _linha(_fila_cap(chegou, config_reposicao, hoje, 10)[0], "Mossoró", "CAL-P")["Excesso"] == 0
    # Sem a marca, segue a cobertura
    config_reposicao["reposicao"]["mandar_tudo"] = {}
    assert _linha(_fila_cap(dados, config_reposicao, hoje, 500)[0], "Mossoró", "CAL-P")["Separar"] < 20


def test_reserva_do_recolhimento_e_configuravel():
    assert r.excesso_loja(20, 0, 0.0, True, reserva_tamanho=3) == 17
    assert r.excesso_loja(20, 0, 0.0, True, reserva_tamanho=0) == 20


@pytest.mark.parametrize("atado", [1, 5])
def test_encher_a_loja_para_na_capacidade(dados_reposicao, config_reposicao, hoje, atado):
    config_reposicao["reposicao"]["pecas_por_atado"] = atado
    normal, antes = _fila_cap(dados_reposicao, config_reposicao, hoje, 40)
    cheio, lot = _fila_cap(dados_reposicao, config_reposicao, hoje, 40, encher=("Mossoró",))
    assert antes["depois"] < lot["depois"] <= 40 and lot["depois"] > 40 - atado
    assert (cheio.groupby("SKU")["Separar"].sum() <= cheio.groupby("SKU")["EstoqueCentral"].first()).all()
    n = [d[d["Loja"] == "Natal"].set_index("SKU")["Separar"].to_dict() for d in (normal, cheio)]
    assert n[0] == n[1]
    outra, lot_outra = _fila_cap(dados_reposicao, config_reposicao, hoje, 40, encher=("Natal",))
    assert lot_outra["depois"] == antes["depois"]


def test_recolhimento_so_libera_espaco_quando_o_carro_sai(dados_reposicao, config_reposicao, hoje):
    dados_reposicao = _com_estoque(dados_reposicao, {(REP_OUT_P, REP_DEP_MOSSORO): 30})      # colégio que Mossoró não atende
    chave = {(REP_OUT_P, REP_DEP_MOSSORO): 30}
    fila = lambda mov: _fila_cap(dados_reposicao, config_reposicao, hoje, 40, encher=("Mossoró",), movimentos=mov)[1]
    parado, saiu = fila((chave, {}, chave)), fila((chave, {}, {}))
    assert fila(None)["recolher"] == 30
    assert parado["recolher"] == saiu["recolher"] == 0                # não é sugerido duas vezes
    assert (parado["hoje"], parado["a_sair"], parado["depois"]) == (30, 30, 40)
    assert (saiu["hoje"], saiu["a_sair"], saiu["depois"]) == (0, 0, 40)


# =================================================================
# CALENDÁRIO DE ENVIOS
# =================================================================
def _calendario(**loja):
    return r.parametros({"reposicao": {"cobertura_dias_alta": 3, "cobertura_dias_baixa": 15,
                                       "lojas": {"L": {"prazo_entrega_dias": 2, **loja}}}})


def test_cobertura_vai_ate_o_envio_seguinte_e_nunca_abaixo_da_fase():
    p = _calendario(envio_alta=["Ter", "Sex"])
    dias = {d: r.cobertura_do_lote(p, "alta", "L", d) for d in ("2026-12-29", "2027-01-01", "2026-12-30")}
    assert dias == {"2026-12-29": 3,       # terça → sexta
                    "2027-01-01": 4,       # sexta → terça
                    "2026-12-30": 6}       # quarta: o lote sai sexta e cobre até terça
    assert r.cobertura_do_lote(_calendario(envio_alta=list(r.DIAS_SEMANA[:6])), "alta", "L", "2026-12-29") == 3
    assert r.cobertura_do_lote(p, "baixa", "L", "2026-12-29") == 15              # sem calendário na baixa
    assert r.cobertura_do_lote(_calendario(envio_alta=["Seg"]), "alta", "L", "2026-12-28") == 7
    ano_novo = lambda d: (d.month, d.day) != (1, 1)
    assert r.cobertura_do_lote(p, "alta", "L", "2026-12-29", ano_novo) == 7      # sexta é feriado: cobre até terça
    assert (r.lote_minimo(p, "L"), r.lote_minimo(_calendario(lote_minimo=100), "L")) == (0, 100)


def test_cobertura_por_loja_muda_so_a_janela_dela(dados_reposicao, config_reposicao, hoje):
    dia = pd.Timestamp(year=hoje.year, month=1, day=5)
    a = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=dia, cobertura_dias={"Natal": 4})
    b = logistica.processar_logistica(dados_reposicao, config_reposicao, data_hoje=dia, cobertura_dias={"Natal": 9})
    janela = lambda d: d.groupby("Loja")["JanelaDias"].first().to_dict()
    assert janela(b)["Natal"] - janela(a)["Natal"] == 5 and janela(a)["Mossoró"] == janela(b)["Mossoró"]


# =================================================================
# FARDAMENTO × TÊNIS × MIUDEZA
# =================================================================
def test_tipo_do_produto():
    assert r.tipo_do_produto("SES", "", "Tenis do SESI") == r.FARDAMENTO
    assert r.tipo_do_produto("", "Camiseta", "x") == r.FARDAMENTO
    assert r.tipo_do_produto("", "", "TÊNIS Kidy 23") == r.tipo_do_produto("", "", "Tenis Pampili") == r.TENIS
    assert r.tipo_do_produto("", "", "Meia Lupo") == r.MIUDEZA


def _com_revenda(dados, nome):
    """OUT-P vira revenda: sem colégio nem super categoria, como o espelho manda (NaN)."""
    det, prod = dados["detalhes"].copy(), dados["produtos"].copy()
    det.loc[det["ID_produto"] == REP_OUT_P, ["Marca_sku", "Super_categoria"]] = float("nan")
    prod.loc[prod["ID"] == REP_OUT_P, "Descricao"] = nome
    return _com_estoque({**dados, "detalhes": det, "produtos": prod}, {(REP_OUT_P, REP_DEP_MOSSORO): 30})


@pytest.mark.parametrize("nome,tipo", [("Meia Lupo", r.MIUDEZA), ("Tênis Kidy", r.TENIS)])
def test_revenda_nao_ocupa_o_espaco_da_farda_nem_e_recolhida(dados_reposicao, config_reposicao, hoje, nome, tipo):
    vazia, _ = _fila_cap(dados_reposicao, config_reposicao, hoje, 40, encher=("Mossoró",))
    df, lot = _fila_cap(_com_revenda(dados_reposicao, nome), config_reposicao, hoje, 40, encher=("Mossoró",))
    linha = _linha(df, "Mossoró", vazia.loc[vazia["ID_produto"] == REP_OUT_P, "SKU"].iloc[0])
    assert (linha["Tipo"], linha["Colegio"], linha["Excesso"]) == (tipo, "", 0)
    assert lot["hoje"] == 0 and lot["depois"] == 40
    assert "nan" not in set(df["Colegio"])


def test_tenis_tem_limite_proprio(dados_reposicao, config_reposicao, hoje):
    p = r.parametros({"reposicao": {"lojas": {"Mossoró": {"capacidade_tenis": 100}}}})
    assert (r.capacidade_de_tenis(p, "Mossoró"), r.capacidade_de_tenis(p, "Natal")) == (100, None)
    df, _ = _fila_cap(_com_revenda(dados_reposicao, "Tênis Kidy"), config_reposicao, hoje, 40)
    lot = logistica.lotacao(df, p, "Mossoró", r.TENIS)
    assert (lot["hoje"], lot["capacidade"], lot["recolher"]) == (30, 100, 0)
