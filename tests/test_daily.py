"""
Testes do ETL Comercial (etl/daily.py) com metas escalonadas.

Usa competência FIXA ("2026-03", as fixtures dados_daily/config_daily do
conftest) — o default do módulo é o mês corrente, que não serviria para
teste determinístico. Cobre: filtro de situação de venda, desconto do
pedido + do item, metas por loja, linha TOTAL agregada, rateio da meta do
vendedor e o caminho do mês fechado.
"""

import pandas as pd
import pytest

from datetime import date, timedelta

from etl.daily import hora_da_venda, indicadores_pa, processar_daily, sinais_de_janela


COMP = "2026-03"


def _linha(df, loja):
    return df[df["Loja"] == loja].iloc[0]


# ---------------------------------------------------------------------
# Detalhado
# ---------------------------------------------------------------------

def test_detalhado_calcula_valor_liquido_de_desconto(dados_daily, config_daily):
    det, _, _ = processar_daily(dados_daily, config_daily, competencia=COMP)

    p1 = det[det["ID_pedido"] == "P1"].iloc[0]
    assert p1["Valor Bruto"] == 1000.0   # 2 x 500
    assert p1["Valor"] == 1000.0

    p2 = det[det["ID_pedido"] == "P2"].iloc[0]
    assert p2["Valor Bruto"] == 1200.0   # 3 x 400
    assert p2["Desconto"] == 200.0
    assert p2["Valor"] == 1000.0         # bruto - desconto


def test_detalhado_traz_todos_os_pedidos_inclusive_nao_atendidos(dados_daily, config_daily):
    det, _, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    assert len(det) == 4                 # P4 (em aberto) está no detalhado
    assert set(det["ID_pedido"]) == {"P1", "P2", "P3", "P4"}


# ---------------------------------------------------------------------
# Metas por loja
# ---------------------------------------------------------------------

def test_metas_loja_ignora_pedido_fora_das_situacoes_de_venda(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    natal = _linha(loja, "Natal")
    # P4 (situação 6, 5 peças x 100) NÃO entra: só P1 (1000) + P2 (1000)
    assert natal["Vendido"] == 2000.0
    assert natal["Pecas"] == 5           # 2 + 3, sem as 5 do P4
    assert natal["Pedidos"] == 2


def test_metas_loja_classifica_nivel_e_falta(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    natal = _linha(loja, "Natal")
    # Vendido 2000, metas 1000/2000/3000 -> bateu exatamente o Ouro
    assert natal["Meta Prata"] == 1000.0
    assert natal["Meta Ouro"] == 2000.0
    assert natal["Nivel"] == "Ouro"
    assert natal["Proximo Nivel"] == "Diamante"
    assert natal["Falta Proximo"] == 1000.0
    assert natal["Origem Meta"] == "configurada"


def test_metas_loja_calcula_pa(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    natal = _linha(loja, "Natal")
    assert natal["PA"] == 2.5            # 5 peças / 2 pedidos
    assert natal["PA Nivel"] == "Diamante"   # metas PA 1.5/2.0/2.5


def test_metas_loja_sem_meta_cadastrada_cai_no_ausente(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    mossoro = _linha(loja, "Mossoró")
    # Mossoró não tem metas_mensais nem entrada no legado daily.metas
    assert mossoro["Origem Meta"] == "ausente"
    # Numérico sem meta -> NaN (célula vazia); texto sem nível -> "" (nunca NaN)
    assert pd.isna(mossoro["Meta Ouro"])
    assert mossoro["Nivel"] == ""
    assert mossoro["Vendido"] == 300.0   # o realizado continua sendo apurado


def test_metas_loja_fallback_legado_em_mes_sem_cadastro(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia="2026-04")
    natal = _linha(loja, "Natal")
    assert natal["Origem Meta"] == "estimada"
    assert natal["Meta Ouro"] == 10000.0     # daily.metas legado
    assert natal["Vendido"] == 0.0           # não há venda em abril


# ---------------------------------------------------------------------
# Linha TOTAL
# ---------------------------------------------------------------------

def test_linha_total_soma_faturamento_e_pondera_pa(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    total = _linha(loja, "TOTAL")
    assert total["Vendido"] == 2300.0    # Natal 2000 + Mossoró 300
    assert total["Pecas"] == 6           # 5 + 1
    assert total["Pedidos"] == 3
    # PA agregado = 6/3 = 2.0, NÃO a média de 2.5 (Natal) e 1.0 (Mossoró) = 1.75
    assert total["PA"] == 2.0


def test_linha_total_agrega_meta_apenas_das_lojas_com_meta(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    total = _linha(loja, "TOTAL")
    # Só Natal tem meta; Mossoró (sem meta) não contribui
    assert total["Meta Ouro"] == 2000.0


# ---------------------------------------------------------------------
# Metas por vendedor (rateio)
# ---------------------------------------------------------------------

def test_meta_vendedor_e_rateada_da_loja(dados_daily, config_daily):
    _, _, vend = processar_daily(dados_daily, config_daily, competencia=COMP)
    v1 = vend[vend["VendedorID"] == "V1"].iloc[0]
    v2 = vend[vend["VendedorID"] == "V2"].iloc[0]

    # V1 e V2 têm peso 1.0 cada -> metade da meta da loja Natal (2000 ouro)
    assert v1["Meta Ouro"] == 1000.0
    assert v2["Meta Ouro"] == 1000.0
    # PA não se rateia: repete a meta da loja
    assert v1["PA Meta Ouro"] == 2.0

    # V1 vendeu 1000 (P1) -> bateu exatamente sua meta Ouro rateada
    assert v1["Vendido"] == 1000.0
    assert v1["Nivel"] == "Ouro"


def test_soma_das_metas_dos_vendedores_fecha_a_meta_da_loja(dados_daily, config_daily):
    _, loja, vend = processar_daily(dados_daily, config_daily, competencia=COMP)
    natal_meta = _linha(loja, "Natal")["Meta Ouro"]
    soma_vend = vend[vend["Loja"] == "Natal"]["Meta Ouro"].sum()
    assert abs(soma_vend - natal_meta) < 1e-9


def test_vendedor_sem_atribuicao_aparece_sem_meta(dados_daily, config_daily):
    _, _, vend = processar_daily(dados_daily, config_daily, competencia=COMP)
    v3 = vend[vend["VendedorID"] == "V3"].iloc[0]
    assert v3["Loja"] == "Sem atribuição"
    assert pd.isna(v3["Meta Ouro"])
    assert v3["Vendido"] == 300.0        # o realizado continua visível


def test_vendedor_atribuido_sem_venda_ainda_aparece(dados_daily, config_daily):
    """Quem tem meta mas não vendeu precisa aparecer com 0 — senão some do
    ranking justamente quem mais precisa de atenção."""
    _, _, vend = processar_daily(dados_daily, config_daily, competencia="2026-04")
    v1 = vend[vend["VendedorID"] == "V1"].iloc[0]
    assert v1["Vendido"] == 0.0
    assert v1["Loja"] == "Natal"


# ---------------------------------------------------------------------
# Competência
# ---------------------------------------------------------------------

def test_mes_fechado_usa_mes_inteiro_no_run_rate(dados_daily, config_daily):
    """Março/2026 é passado: run rate == realizado (o mês não tem mais o que
    projetar), diferente do mês corrente onde extrapola pelos dias decorridos."""
    _, loja, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    natal = _linha(loja, "Natal")
    assert natal["Run Rate"] == natal["Vendido"]


def test_competencia_default_usa_mes_corrente(dados_daily, config_daily):
    _, loja, _ = processar_daily(dados_daily, config_daily)
    natal = _linha(loja, "Natal")
    hoje = pd.Timestamp.now()
    # As vendas da fixture são de mar/2026; só coincide se hoje for mar/2026
    esperado = 2000.0 if (hoje.year, hoje.month) == (2026, 3) else 0.0
    assert natal["Vendido"] == esperado


def test_projecao_de_quem_entrou_no_meio_do_mes_usa_os_dias_trabalhados(dados_daily, config_daily):
    """Mês fechado (março, 31 dias): V2 entrou no dia 17 → trabalhou 15 dias.
    O run rate de mês fechado é o realizado; o que muda é a meta (metade dos
    dias → peso menor no rateio ao vivo) e a cota exposta."""
    config_daily["daily"]["vendedores_loja"][COMP]["V2"]["inicio"] = 17
    _, _, vend = processar_daily(dados_daily, config_daily, competencia=COMP)
    v1 = vend[vend["VendedorID"] == "V1"].iloc[0]
    v2 = vend[vend["VendedorID"] == "V2"].iloc[0]
    assert v1["Cota"] == pytest.approx(31 / 46)
    assert v2["Cota"] == pytest.approx(15 / 46)
    assert v1["Meta Ouro"] + v2["Meta Ouro"] == pytest.approx(2000.0)
    assert v2["Run Rate"] == pytest.approx(v2["Vendido"])
    assert bool(v2["Cota Definida"]) is False


# ---------------------------------------------------------------------
# Hora da venda (Criado Em)
# ---------------------------------------------------------------------

def test_hora_da_venda_vale_no_mesmo_dia_e_fora_de_lote():
    data = pd.Series(pd.to_datetime(["2026-03-10", "2026-03-10", "2026-03-10", "2026-03-11"]))
    criado = pd.Series(pd.to_datetime([
        "2026-03-10 10:15:03",   # venda normal
        "2026-03-10 10:15:40",   # 2 no mesmo minuto: loja cheia, ainda é venda
        "2026-03-11 15:00:00",   # criado em OUTRO dia: recarga
        None,                    # sem created_at
    ]))
    h = hora_da_venda(data, criado)
    assert h.iloc[0] == pd.Timestamp("2026-03-10 10:15:03")
    assert h.iloc[1] == pd.Timestamp("2026-03-10 10:15:40")
    assert pd.isna(h.iloc[2])
    assert pd.isna(h.iloc[3])


def test_hora_da_venda_descarta_lote_de_recarga_no_mesmo_dia():
    """Recarga feita no mesmo dia da venda: cai no dia certo, mas a hora é a
    da recarga — denuncia-se pelo lote no mesmo minuto."""
    data = pd.Series(pd.to_datetime(["2026-01-05"] * 5 + ["2026-01-05"]))
    criado = pd.Series(pd.to_datetime(["2026-01-05 17:02:10"] * 5 + ["2026-01-05 09:30:00"]))
    h = hora_da_venda(data, criado)
    assert h.iloc[:5].isna().all()
    assert h.iloc[5] == pd.Timestamp("2026-01-05 09:30:00")


def test_detalhado_traz_hora_venda(dados_daily, config_daily):
    dados = dict(dados_daily)
    ped = dados["pedidos"].copy()
    ped["Criado Em"] = pd.Timestamp("2026-03-10 14:05:00")
    ped.loc[ped["ID"] == "P1", "Criado Em"] = pd.Timestamp("2026-03-10 09:00:00")
    dados["pedidos"] = ped
    det, _, _ = processar_daily(dados, config_daily, competencia=COMP)
    # P2..P4 compartilham o minuto 14:05 (3 pedidos < lote) — seguem valendo
    assert det.loc[det["ID_pedido"] == "P1", "Hora Venda"].iloc[0].hour == 9
    assert det.loc[det["ID_pedido"] == "P2", "Hora Venda"].iloc[0].hour == 14


def test_detalhado_sem_criado_em_tem_hora_vazia(dados_daily, config_daily):
    det, _, _ = processar_daily(dados_daily, config_daily, competencia=COMP)
    assert det["Hora Venda"].isna().all()


# ---------------------------------------------------------------------
# PA na prática (conjunto cima + baixo, pedidos de 1 peça)
# ---------------------------------------------------------------------

def test_indicadores_pa_conta_conjunto_e_uma_peca():
    v = pd.DataFrame({
        "ID_pedido": ["A", "B", "C", "D"],
        "Vendedor": ["Ana", "Ana", "Bia", "Bia"],
        "Qtd Peças": [1, 3, 2, 1],
        "Tem Cima": [True, True, True, False],
        "Tem Baixo": [False, True, False, True],
    })
    tot = indicadores_pa(v).loc["Total"]
    assert tot["Pedidos"] == 4
    assert tot["PA"] == pytest.approx(7 / 4)
    assert tot["% 1 peça"] == pytest.approx(50.0)
    assert tot["% conjunto"] == pytest.approx(25.0)
    assert tot["% só cima"] == pytest.approx(50.0)
    assert tot["% só baixo"] == pytest.approx(25.0)

    por = indicadores_pa(v, por="Vendedor")
    assert por.loc["Ana", "% conjunto"] == pytest.approx(50.0)
    assert por.loc["Bia", "% 1 peça"] == pytest.approx(50.0)


def test_indicadores_pa_vazio_nao_quebra():
    assert len(indicadores_pa(pd.DataFrame(columns=["ID_pedido", "Qtd Peças", "Tem Cima", "Tem Baixo"]))) == 0


def test_detalhado_marca_cima_e_baixo_pela_super_categoria(dados_daily, config_daily):
    dados = dict(dados_daily)
    det_prod = dados["detalhes"].copy()
    ids = list(det_prod["ID_produto"])
    det_prod["Super_categoria"] = ["Camiseta", "Calça"][: len(ids)]
    dados["detalhes"] = det_prod
    itens = dados["itens"].copy()
    # P1 ganha também uma peça do segundo produto → conjunto
    itens = pd.concat([itens, itens[itens["ID_pedido"] == "P1"].assign(ID_produto=ids[1])],
                      ignore_index=True)
    dados["itens"] = itens
    det, _, _ = processar_daily(dados, config_daily, competencia=COMP)
    p1 = det[det["ID_pedido"] == "P1"].iloc[0]
    assert bool(p1["Tem Cima"]) and bool(p1["Tem Baixo"])


def test_media_dia_e_o_vendido_pelos_dias_de_loja_decorridos(dados_daily, config_daily):
    _, ml, mv = processar_daily(dados_daily, config_daily, competencia=COMP)
    for df in (ml, mv):
        com = df[df["Vendido"] > 0]
        assert (com["Media Dia"] > 0).all()
        # run rate = média × dias de loja do mês → média ≤ run rate
        assert (com["Media Dia"] <= com["Run Rate"] + 1e-6).all()


# ---------------------------------------------------------------------
# Sinais de janela (início tardio / parado) — card do vendedor
# ---------------------------------------------------------------------

# Dias de loja de 01 a 12/12/2026 (sem os domingos 06 e 13), hoje = 14/12.
_DIAS = [date(2026, 12, d) for d in range(1, 15) if date(2026, 12, d).weekday() != 6]
_HOJE = date(2026, 12, 14)


def test_sinais_quem_comecou_tarde_sem_inicio_no_cadastro():
    s = sinais_de_janela(_DIAS, [date(2026, 12, d) for d in (9, 10, 11, 12)], _HOJE)
    assert s["inicio_tardio"] == date(2026, 12, 9)
    assert not s["parado"]


def test_sinais_inicio_cadastrado_nao_avisa():
    s = sinais_de_janela(_DIAS, [date(2026, 12, 9)], _HOJE, tem_inicio=True)
    assert s["inicio_tardio"] is None


def test_sinais_quem_parou_conta_so_dias_de_loja_fechados():
    # Última venda 09/12: 10, 11, 12 sem venda (o domingo 13 e hoje não contam).
    s = sinais_de_janela(_DIAS, [date(2026, 12, d) for d in range(1, 10)], _HOJE)
    assert s["parado"] and s["parado_desde"] == date(2026, 12, 9) and s["dias_parado"] == 3
    assert sinais_de_janela(_DIAS, [date(2026, 12, d) for d in range(1, 10)], _HOJE,
                            tem_fim=True)["parado"] is False


def test_sinais_folga_curta_e_hoje_sem_venda_nao_sao_parada():
    # Vendeu até 11/12: só 12/12 fechado sem venda; hoje ainda corre.
    s = sinais_de_janela(_DIAS, [date(2026, 12, d) for d in range(1, 12)], _HOJE)
    assert not s["parado"] and s["inicio_tardio"] is None


def test_sinais_nenhuma_venda_no_mes_e_parado_sem_data():
    s = sinais_de_janela(_DIAS, [], _HOJE)
    assert s["parado"] and s["parado_desde"] is None and s["dias_parado"] == len(_DIAS) - 1


def test_vendedor_traz_a_janela_de_dias(dados_daily, config_daily):
    _, _, mv = processar_daily(dados_daily, config_daily, competencia=COMP)
    assert {"Inicio Dia", "Fim Dia"} <= set(mv.columns)
    atrib = mv[mv["Loja"] != "Sem atribuição"]
    assert (atrib["Inicio Dia"] >= 1).all() and (atrib["Fim Dia"] >= atrib["Inicio Dia"]).all()
