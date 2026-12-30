"""Correção do estoque de venda na loja errada: regra pura, trava por pedido e lançamento."""

import pandas as pd
import pytest

from pedidos.repositorio import ItemJaExiste, MigracaoPendente
from tests.test_pedidos_repositorio import FakeAPIError
from tests.test_transferencias import TransfFake, _lancar, _ok
from transferencias import ajuste_venda as av
from transferencias import regras as r
from transferencias import revisao
from transferencias.repositorio import TAB, TAB_VENDA

NATAL = {"nome": "Natal", "deposito_id": "111"}
MOSSORO = {"nome": "Mossoró", "deposito_id": "222"}

PEDIDOS = pd.DataFrame({"ID": ["P1", "P2", "P3", "P4"], "Loja ID": ["M", "M", "M", "N"]})
ITENS = pd.DataFrame([("P1", "10", 2), ("P2", "10", 1), ("P1", "20", 1), ("P2", "99", 1),
                      ("P3", "20", 5), ("P4", "10", 7)], columns=["ID_pedido", "ID_produto", "Quantidade"])
CATALOGO = pd.DataFrame([("10", "NEV1-P", "Polo", "NEV1", "P", "NEV"), ("20", "FAC1-M", "Calça", "FAC1", "M", "FAC")],
                        columns=["id_produto_bling", "sku", "produto", "familia", "tamanho_grade", "colegio"])


class VendaFake(TransfFake):
    def __init__(self, com_ddl=True):
        super().__init__()
        self.com_ddl, self.tabelas[TAB_VENDA] = com_ddl, []

    def _selecionar_in(self, tabela, *a, **k):
        if tabela == TAB_VENDA and not self.com_ddl:
            raise FakeAPIError("PGRST205")
        return super()._selecionar_in(tabela, *a, **k)

    def _inserir(self, tabela, linhas):
        if tabela != TAB_VENDA:
            return super()._inserir(tabela, linhas)
        if not self.com_ddl:
            raise FakeAPIError("PGRST205")
        if {l["id_pedido_bling"] for l in linhas} & {l["id_pedido_bling"] for l in self.tabelas[TAB_VENDA]}:
            raise FakeAPIError("23505")
        self.tabelas[TAB_VENDA] += [dict(l) for l in linhas]
        return linhas


def _itens(ids=("P1", "P2")):
    return av.montar_itens(ids, ITENS, PEDIDOS, CATALOGO, "M")


def test_itens_somam_por_produto_e_inativo_vai_pelo_id():
    por = {i["id_produto_bling"]: i for i in _itens()}
    assert {k: i["quantidade_pedida"] for k, i in por.items()} == {"10": 3, "20": 1, "99": 1}
    assert por["99"]["sku"] == "ID 99"
    # P3 é outra venda de Mossoró; a venda do 10 em Natal (P4) não conta
    assert {k: i["vende_la"] for k, i in por.items()} == {"10": False, "20": True, "99": False}


def test_conferencia_mostra_o_depois_e_desmarca_o_que_parece_corrigido():
    saldos = {"10": {"222": 0, "111": 8}, "20": {"222": 4, "111": 0}, "99": {"222": -1}}
    t = av.conferencia(_itens(), saldos, "111", "222").set_index("sku")
    assert t.index[0] == "NEV1-P"                                         # o duvidoso vem primeiro
    assert not t.at["NEV1-P", "corrigir"] and t.at["NEV1-P", "aviso"]     # nunca vende lá e não está negativo
    assert t.at["FAC1-M", "corrigir"] and t.at["ID 99", "corrigir"]
    assert (t.at["ID 99", "la_depois"], t.at["ID 99", "ca_depois"]) == (0, -1)
    assert (t.at["FAC1-M", "la_depois"], t.at["FAC1-M", "ca_depois"]) == (5, -1)


def test_produto_contado_depois_da_venda_vem_desmarcado():
    cont = {"id_produto_bling": "20", "deposito_id": "222", "status": revisao.FEITA, "criado_em": "2026-12-20T15:00:00+00:00"}
    desde = lambda c, d="2026-12-14": revisao.contados_desde([c], d, ("111", "222"))
    assert list(desde(cont)) == ["20"]
    for fora in ({**cont, "criado_em": "2026-12-14T01:00:00+00:00"},          # ainda dia 13 na loja
                 {**cont, "status": revisao.DESCARTADA}, {**cont, "deposito_id": "333"}):
        assert desde(fora) == {}
    assert revisao.contados_desde(None, "2026-12-14", ("111",)) == {}         # sem a tabela
    t = av.conferencia(_itens(), {"20": {"222": -4, "111": 0}, "10": {"222": -1}}, "111", "222", desde(cont)).set_index("sku")
    assert not t.at["FAC1-M", "corrigir"] and "20/12" in t.at["FAC1-M", "aviso"]
    assert t.at["NEV1-P", "corrigir"]


def test_lanca_saida_na_loja_certa_e_entrada_na_registrada():
    repo = VendaFake()
    t = repo.criar_ajuste_venda(NATAL, MOSSORO, _itens(["P1"])[:1], ["P1"], "eu")
    assert t["status"] == r.SEPARADA and r.de_venda(t)
    assert av.situacao(repo.ajustes_de_venda(["P1"])["P1"]) == av.INCOMPLETO
    res, corpos = _lancar(repo, t["id"], [_ok(1), _ok(2)])
    assert res["finalizada"]
    assert [(c["operacao"], c["deposito"]["id"]) for c in corpos] == [("S", 111), ("E", 222)]
    assert "Venda na loja errada" in corpos[0]["observacoes"]
    fim = repo.ajustes_de_venda(["P1", "P2"])
    assert av.situacao(fim["P1"]) == av.CORRIGIDO and av.situacao(fim.get("P2")) == av.A_CORRIGIR
    assert not r.espera_recebimento(fim["P1"])                            # ninguém recebe nada na loja


def test_mesmo_pedido_nunca_e_corrigido_duas_vezes():
    repo = VendaFake()
    repo.criar_ajuste_venda(NATAL, MOSSORO, _itens(["P1"]), ["P1"], "eu")
    with pytest.raises(ItemJaExiste):
        repo.criar_ajuste_venda(NATAL, MOSSORO, _itens(), ["P1", "P2"], "outra tela")
    assert len(repo.tabelas[TAB]) == 1 and len(repo.tabelas[TAB_VENDA]) == 1


def test_sem_a_migracao_nada_e_criado():
    repo = VendaFake(com_ddl=False)
    with pytest.raises(MigracaoPendente):
        repo.ajustes_de_venda(["P1"])
    with pytest.raises(MigracaoPendente):
        repo.criar_ajuste_venda(NATAL, MOSSORO, _itens(), ["P1"], "eu")
    assert repo.tabelas[TAB] == []


def test_ajuste_de_divergencia_nao_e_de_venda():
    assert not r.de_venda({"tipo": r.AJUSTE, "vinculo_id": "x"}) and not r.de_venda({"tipo": r.REPOSICAO})


# ---------------------------------------------------------------------
# Aba "Vendas a conferir": em que passo cada caso está
# ---------------------------------------------------------------------
def _vendas(**k):
    base = {"Data": pd.Timestamp.now().normalize(), "VendedorID": "V1", "Vendedor": "Ana Lima", "Loja Bling": "Mossoró",
            "LojaConfig": "Natal", "Loja Trocada": True, "Loja Conferida": True, "Valor": 100.0}
    return pd.DataFrame([{**base, "ID_pedido": i} for i in ("P1", "P2", "P3")]).assign(**k)


def test_caso_anda_de_corrigir_para_concluir_e_some(monkeypatch):
    import ui_vendas_conferir as vc
    monkeypatch.setattr(vc.lt, "suspeitas", lambda *a: pd.DataFrame())
    aj = {"id": "a1", "numero": 1, "status": r.LANCANDO}
    c = vc.levantar(_vendas(), {}, {})
    assert [(x["Etapa"], x["Pedidos"], x["Valor"]) for x in c] == [(vc.CORRIGIR, 3, 300.0)]
    c = vc.levantar(_vendas(), {}, {"P1": aj, "P2": aj})
    assert [(x["Etapa"], x["IDs"]) for x in c] == [(vc.CONCLUIR, ["P1", "P2"]), (vc.CORRIGIR, ["P3"])]
    fim = {**aj, "status": r.FINALIZADA}
    assert vc.levantar(_vendas(), {}, {p: fim for p in ("P1", "P2", "P3")}) == []
    assert vc.levantar(_vendas(), {}, None) == []            # não leu o banco: não afirma nada sobre estoque


def test_decidir_so_parte_dos_pedidos_deixa_o_resto(dados_daily, config_daily):
    from etl import loja_trocada as lt
    from tests.test_loja_trocada import _suspeitas
    import copy
    d = dict(dados_daily); d["pedidos"] = d["pedidos"].copy()
    d["pedidos"].loc[d["pedidos"]["ID"].isin(["P1", "P2"]), "Loja ID"] = d["pedidos"]["Loja ID"][2]
    g = _suspeitas(d, config_daily).iloc[0].to_dict()
    cfg = copy.deepcopy(config_daily)
    cfg["daily"]["loja_trocada"] = lt.registrar(
        None, [{**g, "IDs": g["IDs"][:1], "IDs Vendedor": g["IDs Vendedor"][:1]}], lt.LOJA_ERRADA, "a@b", "2026-03-11")
    assert _suspeitas(d, cfg).iloc[0]["IDs"] == ["P2"]
