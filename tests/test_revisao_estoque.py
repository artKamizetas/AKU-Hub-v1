"""Revisão de estoque: o que entra na lista, a contagem contra o saldo vivo e a correção."""

import httpx
import pandas as pd
import pytest

from etl import relatorio_separacao
from pedidos.repositorio import MigracaoPendente
from tests.test_integracoes_payloads import HttpFake, RespostaFake
from tests.test_pedidos_repositorio import FakeAPIError
from tests.test_transferencias import IntFake, TransfFake, item
from transferencias import regras as r, revisao as rv
from transferencias.lancador import LancamentoParado
from transferencias.repositorio import TAB_CONT


def t_(status=r.FINALIZADA, **k):
    return {"id": "t", "numero": 5, "status": status, "tipo": r.REPOSICAO, "recebimento": r.RECEBIDA,
            "origem": "CD", "origem_deposito_id": "10", "destino": "Natal", "destino_deposito_id": "20",
            "separada_em": "2026-12-28T15:00:00+00:00", "atualizado_em": "2026-12-28T16:00:00+00:00", **k}


def cont(**k):
    return {"deposito_id": "10", "id_produto_bling": "1", "status": rv.FEITA,
            "criado_em": "2026-12-28T18:00:00+00:00", **k}


class RevFake(TransfFake):
    def __init__(self):
        super().__init__()
        self.tabelas[TAB_CONT] = []

    def _inserir(self, tabela, linhas):
        if tabela != TAB_CONT:
            return super()._inserir(tabela, linhas)
        for l in linhas:
            self.tabelas[tabela].append({"id": f"c{len(self.tabelas[tabela]) + 1}", "criado_em": "2026-12-29T10:00:00+00:00",
                                         "diferenca": l["contado"] + l["separadas"] - l["saldo_bling"], **l})
        return linhas


class Bling(HttpFake):
    def __init__(self, saldos=None, posts=()):
        self.saldos, self.posts, self.enviados = saldos or {}, list(posts), []

    def get(self, url, **k):
        return RespostaFake(200, {"data": [{"produto": {"id": i}, "depositos": [{"id": "10", "saldoFisico": s}]}
                                           for i, s in self.saldos.items()]})

    def post(self, url, json=None, **k):
        self.enviados.append(json)
        resp = self.posts.pop(0) if self.posts else RespostaFake(201, {"data": {"id": 99}})
        if isinstance(resp, Exception):
            raise resp
        return resp


class TestLista:
    def test_so_o_que_saiu_a_menos_e_de_transferencia_separada(self):
        itens = [item("1", 7, 0), item("2", 5, 5), item("3", 5, 6), item("4", 5)]
        linhas = rv.a_contar([t_()], itens, [], [])
        assert [(l["sku"], l["faltou"], l["local"]) for l in linhas] == [("S1-P", 7, "CD")]
        assert linhas[0]["motivo"] == "T-0005: pediu 7, achou 0"
        for s in (r.EM_SEPARACAO, r.CANCELADA, r.RASCUNHO):
            assert rv.a_contar([t_(s)], itens, [], []) == []

    def test_mesmo_produto_em_duas_transferencias_e_uma_linha(self):
        linhas = rv.a_contar([t_(), t_(id="t2", numero=9)],
                             [item("1", 7, 5), item("1", 3, 0, transferencia_id="t2")], [], [])
        assert len(linhas) == 1 and linhas[0]["faltou"] == 5 and "T-0009" in linhas[0]["motivo"]

    def test_contagem_tira_da_lista_so_se_for_depois_do_fato(self):
        args = [t_()], [item("1", 7, 0)], []
        assert rv.a_contar(*args, [cont()]) == []
        assert rv.a_contar(*args, [cont(status=rv.CONTADA, criado_em="2026-12-01T00:00:00+00:00")]) == []
        assert len(rv.a_contar(*args, [cont(criado_em="2026-12-27T00:00:00+00:00")])) == 1
        assert len(rv.a_contar(*args, [cont(deposito_id="20")])) == 1
        assert len(rv.a_contar(*args, [cont(status=rv.DESCARTADA)])) == 1

    def test_divergencia_do_recebimento_espera_o_ajuste(self):
        p = {**item("1"), "motivo": r.FALTOU, "quantidade": 2, "status": "RESOLVIDA",
             "resolvida_em": "2026-12-28T17:00:00+00:00", "ajuste_id": "a"}
        aj = t_(r.SEPARADA, id="a", tipo=r.AJUSTE)
        assert rv.a_contar([t_(), aj], [], [p], []) == []
        assert len(rv.a_contar([t_(), {**aj, "status": r.FINALIZADA}], [], [p], [])) == 1
        assert rv.a_contar([t_()], [], [{**p, "status": "ABERTA"}], []) == []

    def test_negativo_corrigido_nao_volta_antes_do_espelho(self):
        est = pd.DataFrame({"ID_deposito": ["10", "10", "20"], "ID_produto": ["1", "2", "1"], "saldoFisico": [-3, 4, -1]})
        cat = pd.DataFrame([{"id_produto_bling": i, "sku": i, "produto": "", "familia": "", "tamanho_grade": "P",
                             "colegio": ""} for i in "12"])
        lido = pd.Timestamp("2026-12-28T18:30:00", tz="UTC")
        assert [n["motivo"] for n in rv.negativos(est, cat, "10", "CD", [], lido)] == ["Bling negativo: -3"]
        assert rv.negativos(est, cat, "10", "CD", [cont()], lido) == []
        assert len(rv.negativos(est, cat, "10", "CD", [cont()], lido + pd.Timedelta(hours=3))) == 1


def test_em_movimento():
    def mov(t, dep="10", pend=()):
        return rv.em_movimento(dep, [t], [item("1", 5, 3)], pend)
    assert mov(t_(r.SEPARADA)) == ({}, {"1": 3})
    assert mov(t_(r.RASCUNHO)) == ({}, {})
    assert mov(t_(recebimento=r.RECEBER)) == ({}, {})                       # já saiu do CD no Bling
    for t, dep in ((t_(r.EM_SEPARACAO), "10"), (t_(r.LANCANDO), "20"), (t_(recebimento=r.RECEBER), "20"),
                   (t_(r.SEPARADA, tipo=r.AJUSTE), "10")):
        assert "1" in mov(t, dep)[0]
    assert "1" in mov(t_(), pend=[{"status": "ABERTA", "id_produto_bling": "1"}])[0]


def _linhas(n=3):
    return rv.a_contar([t_()], [item(str(i), 5, 0) for i in range(1, n + 1)], [], [])


def _registrar(repo, contados, saldos, n=3):
    return rv.registrar(repo, IntFake(), _linhas(n), {f"10|{k}": v for k, v in contados.items()}, "eu",
                        Bling(saldos), dormir=lambda s: None)


def test_registrar_bateu_encerra_diferenca_espera_e_em_branco_fica():
    repo = RevFake()
    assert _registrar(repo, {"1": 4, "2": 0}, {"1": 4, "2": 5}) == {"gravadas": 2, "bateram": 1, "recusadas": []}
    assert [(c["status"], c["diferenca"]) for c in repo.tabelas[TAB_CONT]] == [(rv.FEITA, 0), (rv.CONTADA, -5)]


def test_registrar_soma_as_separadas_e_recusa_sem_saldo():
    repo = RevFake()
    repo.criar({"nome": "CD", "deposito_id": "10"}, {"nome": "Natal", "deposito_id": "20"}, [item("1", 3)], "eu")
    repo.tabelas["transferencia"][0]["status"] = r.SEPARADA
    res = _registrar(repo, {"1": 4, "2": 1}, {"1": 7})
    assert res["bateram"] == 1 and res["recusadas"][0][0] == "S2-P"
    with pytest.raises(ValueError):
        _registrar(repo, {"1": -1}, {"1": 7})


def _contadas(repo, dif=(2, -5, -1)):
    _registrar(repo, {str(i + 1): 5 + d for i, d in enumerate(dif)}, {str(i + 1): 5 for i in range(len(dif))}, len(dif))
    return [dict(c) for c in repo.tabelas[TAB_CONT]]


def _corrigir(repo, contagens, posts=()):
    http = Bling(posts=posts)
    try:
        return rv.corrigir(repo, IntFake(), contagens, "ana@x", "Ana Lima", http, dormir=lambda s: None), http
    except LancamentoParado:
        return None, http


def test_corrigir_lanca_so_a_diferenca_e_nunca_balanco():
    repo = RevFake(); cs = _contadas(repo)
    res, http = _corrigir(repo, cs)
    assert res == {"feitas": 3, "recusadas": 0, "duvidas": 0}
    assert [(e["operacao"], e["quantidade"]) for e in http.enviados] == [("E", 2), ("S", 5), ("S", 1)]
    assert http.enviados[0]["observacoes"] == "Revisão de estoque CD: contado 7, Bling 5 (Ana)"
    assert {c["status"] for c in repo.tabelas[TAB_CONT]} == {rv.FEITA}
    assert _corrigir(repo, cs)[1].enviados == []                            # tela velha não lança de novo


def test_corrigir_recusa_volta_e_sem_resposta_nunca_reenvia():
    repo = RevFake(); cs = _contadas(repo)
    res, _ = _corrigir(repo, cs, [RespostaFake(400, {}), httpx.ReadTimeout("x")])
    assert res == {"feitas": 1, "recusadas": 1, "duvidas": 1}
    assert [c["status"] for c in repo.tabelas[TAB_CONT]] == [rv.CONTADA, rv.ENVIANDO, rv.FEITA]
    _, http = _corrigir(repo, cs)
    assert len(http.enviados) == 1                                          # só a recusada


def test_corrigir_bling_fora_para_e_nada_fica_em_duvida():
    repo = RevFake(); cs = _contadas(repo)
    res, http = _corrigir(repo, cs, [httpx.ConnectError("x")])
    assert res is None and len(http.enviados) == 1
    assert {c["status"] for c in repo.tabelas[TAB_CONT]} == {rv.CONTADA}


def test_sem_ddl_a_lista_segue_e_a_contagem_avisa(monkeypatch):
    repo = RevFake()
    def cai(*a, **k):
        raise FakeAPIError("PGRST205")
    monkeypatch.setattr(repo, "_selecionar_in", cai)
    monkeypatch.setattr(repo, "_inserir", cai)
    assert repo.listar_contagens() is None
    with pytest.raises(MigracaoPendente):
        repo.gravar_contagens([{"status": rv.CONTADA}])


def test_folha_e_cega():
    doc = relatorio_separacao.montar_contagem_html(_linhas(2), "CD")
    assert "S1-P" in doc and "Contado" in doc and "Bling" not in doc
