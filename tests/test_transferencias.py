"""Transferências: regras puras, porta (fake do gateway) e reserva na fila da Logística."""

import httpx
import pandas as pd
import pytest

from etl import logistica, relatorio_separacao
from pedidos.integracoes import bling_estoque
from pedidos.repositorio import ItemJaExiste, MigracaoPendente, TransicaoInvalida
from tests.conftest import REP_CAM_P, REP_DEP_CD, REP_DEP_MOSSORO, REP_DEP_NATAL
from tests.test_integracoes_payloads import HttpFake, RespostaFake
from tests.test_pedidos_repositorio import FakeAPIError, RepoFake
from transferencias import lancador
from transferencias import regras as r
from transferencias.repositorio import TAB, TAB_ITEM, RepositorioTransferencias

CD = {"nome": "CD", "deposito_id": REP_DEP_CD}
NATAL = {"nome": "Natal", "deposito_id": REP_DEP_NATAL}


class TransfFake(RepositorioTransferencias):
    """Gateway em memória; reaproveita select/update/delete do fake dos pedidos."""

    _selecionar_in, _atualizar, _deletar = RepoFake._selecionar_in, RepoFake._atualizar, RepoFake._deletar

    def __init__(self):
        super().__init__(client=None)
        self.tabelas, self.chamadas, self.leituras = {TAB: [], TAB_ITEM: []}, [], []
        self.falhar_itens = False

    def _inserir(self, tabela, linhas):
        if tabela == TAB_ITEM and self.falhar_itens:
            raise RuntimeError("queda")
        out = []
        for l in linhas if isinstance(linhas, list) else [linhas]:
            n = len(self.tabelas[tabela]) + 1
            l = {"id": f"{tabela}-{n}", **l}
            if tabela == TAB:
                l = {"numero": n, "status": r.RASCUNHO, "finalizada_em": None, **l}
            else:
                l = {"saida_estado": r.PENDENTE, "entrada_estado": r.PENDENTE, **l}
            if tabela == TAB_ITEM and any(i["transferencia_id"] == l["transferencia_id"]
                     and i["id_produto_bling"] == l["id_produto_bling"] for i in self.tabelas[TAB_ITEM]):
                raise FakeAPIError("23505")
            self.tabelas[tabela].append(l)
            out.append(dict(l))
        return out

    def _atualizar_in(self, tabela, ids, valores):
        self.chamadas.append(("atualizar_in", len(ids)))
        alvo = [l for l in self.tabelas[tabela] if l["id"] in ids]
        for l in alvo:
            l.update(valores)
        return alvo

    def _recentes(self, limite):
        return sorted((dict(t) for t in self.tabelas[TAB]), key=lambda t: -t["numero"])[:limite]


def item(idp="1", pedida=5, separada=None, **k):
    return {"id": f"i{idp}", "transferencia_id": "t", "id_produto_bling": idp, "sku": f"S{idp}-P",
            "produto": "Prod", "modelo": f"S{idp}", "tamanho": "P", "colegio": "NEV",
            "origem_item": "SUGESTAO", "quantidade_sugerida": pedida, "quantidade_pedida": pedida,
            "quantidade_separada": separada, "estoque_origem": 9,
            "saida_estado": r.PENDENTE, "entrada_estado": r.PENDENTE, **k}


def transf(status=r.EM_SEPARACAO, **k):
    return {"id": "t", "numero": 1, "status": status, "origem_deposito_id": "CD",
            "destino_deposito_id": "N", "finalizada_em": None, **k}


class TestRegras:
    def test_finalizada_e_cancelada_sao_finais(self):
        for de in (r.FINALIZADA, r.CANCELADA):
            assert not any(r.pode_transicionar(de, p) for p in r.ROTULOS)
        assert not r.pode_transicionar(r.EM_SEPARACAO, r.FINALIZADA)      # tem de conferir antes

    def test_alteracoes_so_o_que_mudou_e_pelo_id(self):
        itens = [item("1", 5), item("2", 3), item("3", 2)]
        editados = [{"id": "i3", "quantidade_pedida": None}, {"id": "i1", "quantidade_pedida": 5},
                    {"id": "i2", "quantidade_pedida": 4}]
        assert r.alteracoes(itens, editados, "quantidade_pedida") == {"i3": 0, "i2": 4}
        with pytest.raises(ValueError):
            r.alteracoes(itens, [{"id": "i1", "quantidade_pedida": -1}], "quantidade_pedida")

    def test_conferencia_sem_editar_grava_a_pedida(self):
        assert r.alteracoes([item("1", 5)], [{"id": "i1", "quantidade_separada": 5}],
                            "quantidade_separada") == {"i1": 5}

    def test_separada_zero_nao_vira_pedida(self):
        assert r.quantidade_efetiva(item(separada=0)) == 0
        assert r.quantidade_efetiva(item(separada=None)) == 5
        assert r.quantidade_efetiva(item(separada=float("nan"))) == 5
        assert [i["id"] for i in r.diferencas([item("1", 5, 0), item("2", 5, 5)])] == ["i1"]

    def test_reserva_dura_ate_o_espelho_atualizar(self):
        fim = pd.Timestamp("2026-12-22 12:00", tz="UTC")
        assert r.reserva_vale(transf(), fim)
        assert not r.reserva_vale(transf(r.CANCELADA), fim)
        t = transf(r.FINALIZADA, finalizada_em=fim.isoformat())
        assert r.reserva_vale(t, fim - pd.Timedelta(hours=1))
        assert r.reserva_vale(t, fim + pd.Timedelta(hours=1))
        assert not r.reserva_vale(t, fim + pd.Timedelta(hours=2))

    def test_movimentos_somam_e_usam_a_separada(self):
        itens = [item("1", 5, 3), item("2", 2, 0), item("1", 4, transferencia_id="t2")]
        saindo, chegando = r.movimentos([transf(), transf(id="t2")], itens, pd.Timestamp.now(tz="UTC"))
        assert saindo == {("1", "CD"): 7} and chegando == {("1", "N"): 7}

    def test_impressao_leva_o_numero(self):
        doc = relatorio_separacao.montar_html(
            r.para_impressao(transf(destino="Natal"), [item("1", 5), item("2", 0)]), codigo=r.codigo(12))
        assert "Separação T-0012 — Natal" in doc and "S1" in doc and "S2" not in doc


class TestRepositorio:
    def test_criar_e_ler(self):
        repo = TransfFake()
        cab = repo.criar(CD, NATAL, [item("1"), item("2")], "eu")
        assert [t["id"] for t in repo.listar()] == [cab["id"]]
        assert len(repo.listar_itens([cab["id"]])) == 2 and repo.listar_itens([]) == []

    def test_falha_nos_itens_nao_deixa_cabecalho_orfao(self):
        repo = TransfFake(); repo.falhar_itens = True
        with pytest.raises(RuntimeError):
            repo.criar(CD, NATAL, [item()], "eu")
        assert repo.tabelas[TAB] == []

    def test_aberta_antiga_nao_some_da_lista(self):
        repo = TransfFake()
        velha = repo.criar(CD, NATAL, [item()], "eu")
        for _ in range(4):
            repo.criar(CD, NATAL, [item()], "eu")
        assert velha["id"] in {t["id"] for t in repo.listar(limite=2)}

    def test_transicao_cas_e_auditoria(self):
        repo = TransfFake(); cab = repo.criar(CD, NATAL, [item()], "eu")
        assert repo.transicionar(cab["id"], r.RASCUNHO, r.EM_SEPARACAO, "ana")
        assert not repo.transicionar(cab["id"], r.RASCUNHO, r.CANCELADA, "bia")     # corrida perdida
        with pytest.raises(TransicaoInvalida):
            repo.transicionar(cab["id"], r.EM_SEPARACAO, r.FINALIZADA, "ana")
        assert repo.transicionar(cab["id"], r.EM_SEPARACAO, r.SEPARADA, "ana")
        assert repo.tabelas[TAB][0]["separada_por"] == "ana"

    def test_quantidades_agrupadas_por_valor(self):
        repo = TransfFake(); cab = repo.criar(CD, NATAL, [item(str(n)) for n in range(130)], "eu")
        ids = [i["id"] for i in repo.listar_itens([cab["id"]])]
        repo.salvar_quantidades("quantidade_separada", {i: (0 if n < 3 else 5) for n, i in enumerate(ids)})
        assert repo.chamadas == [("atualizar_in", 3), ("atualizar_in", 100), ("atualizar_in", 27)]
        with pytest.raises(RuntimeError):
            repo.salvar_quantidades("quantidade_separada", {"nao-existe": 1})

    def test_item_repetido_e_manual(self):
        repo = TransfFake(); cab = repo.criar(CD, NATAL, [item("1")], "eu")
        with pytest.raises(ItemJaExiste):
            repo.adicionar_item(cab["id"], item("1"))
        repo.adicionar_item(cab["id"], item("2"))
        novo = repo.tabelas[TAB_ITEM][-1]
        assert novo["origem_item"] == "MANUAL" and novo["quantidade_sugerida"] == 0

    def test_sem_a_migracao(self):
        repo = TransfFake()
        def cai(_): raise FakeAPIError("PGRST205")
        repo._recentes = cai
        with pytest.raises(MigracaoPendente):
            repo.listar()


class TestReservaNaFila:
    @pytest.fixture
    def pico(self, hoje):
        return pd.Timestamp(year=hoje.year, month=1, day=10)

    def _fila(self, dados, config, pico, mov=None):
        return logistica.processar_logistica(dados, config, data_hoje=pico, movimentos=mov)

    def _cam(self, df, loja):
        return df[(df["Loja"] == loja) & (df["SKU"] == "CAM-P")].iloc[0]

    def test_gerar_a_transferencia_zera_a_sugestao(self, dados_reposicao, config_reposicao, pico):
        antes = self._fila(dados_reposicao, config_reposicao, pico)
        saindo, chegando = {}, {}
        for loja, dep in (("Natal", REP_DEP_NATAL), ("Mossoró", REP_DEP_MOSSORO)):
            for i in r.itens_da_fila(antes[antes["Loja"] == loja]):
                k = i["id_produto_bling"]
                saindo[k, REP_DEP_CD] = saindo.get((k, REP_DEP_CD), 0) + i["quantidade_pedida"]
                chegando[k, dep] = i["quantidade_pedida"]
        assert saindo
        depois = self._fila(dados_reposicao, config_reposicao, pico, (saindo, chegando))
        assert depois["Separar"].sum() == 0 and depois["Excesso"].sum() == 0

    def test_reservado_sai_do_saldo_que_a_outra_loja_ve(self, dados_reposicao, config_reposicao, pico):
        mov = ({(REP_CAM_P, REP_DEP_CD): 98}, {(REP_CAM_P, REP_DEP_NATAL): 98})
        df = self._fila(dados_reposicao, config_reposicao, pico, mov)
        assert self._cam(df, "Natal")["EmTransferencia"] == 98
        moss = self._cam(df, "Mossoró")
        assert moss["EstoqueCentral"] == 2 and moss["Separar"] == 2 and moss["Falta"] > 0

    def test_reserva_maior_que_o_saldo_nao_vira_erro_de_estoque(self, dados_reposicao, config_reposicao, pico):
        df = self._fila(dados_reposicao, config_reposicao, pico, ({(REP_CAM_P, REP_DEP_CD): 500}, {}))
        linha = self._cam(df, "Natal")
        assert linha["EstoqueCentral"] == 0 and linha["Acao"] == logistica.ACAO_SEM_CD

    def test_sem_movimento_nada_muda(self, dados_reposicao, config_reposicao, pico):
        a = self._fila(dados_reposicao, config_reposicao, pico)
        pd.testing.assert_frame_equal(a, self._fila(dados_reposicao, config_reposicao, pico, ({}, {})))


# =================================================================
# LANÇAMENTO NO BLING (repo e HTTP falsos: zero rede)
# =================================================================
NUM_CD, NUM_NATAL = "900", "901"      # o Bling exige id numérico


class IntFake:
    def __init__(self):
        self.eventos = []

    def ler(self, _):
        return {"refresh_token": "r", "access_token": "tok", "token_expira_em": "2099-01-01T00:00:00+00:00"}

    def registrar_evento(self, *a, **k):
        self.eventos.append((a, k))


def _ok(n):
    return RespostaFake(201, {"data": {"id": n}})


class HttpRoteiro(HttpFake):
    """Como o HttpFake, mas uma resposta pode ser uma exceção."""

    def post(self, *a, **k):
        resp = super().post(*a, **k)
        if isinstance(resp, Exception):
            raise resp
        return resp


def _separada(n=2):
    repo = TransfFake()
    cab = repo.criar({"nome": "CD", "deposito_id": NUM_CD}, {"nome": "Natal", "deposito_id": NUM_NATAL}, [item(str(i), 3) for i in range(1, n + 1)], "eu")
    repo.transicionar(cab["id"], r.RASCUNHO, r.EM_SEPARACAO, "eu")
    repo.transicionar(cab["id"], r.EM_SEPARACAO, r.SEPARADA, "eu")
    return repo, cab["id"]


def _t(repo, tid):
    return next(t for t in repo.listar() if t["id"] == tid)


def _lancar(repo, tid, respostas, **k):
    k.setdefault("simultaneos", 1)            # ordem determinística
    http = HttpRoteiro(respostas)
    try:
        res = lancador.lancar(repo, IntFake(), _t(repo, tid), "eu", http=http, dormir=lambda s: None, **k)
    except lancador.LancamentoParado as exc:
        res = exc
    return res, [c[2] for c in http.chamadas]


def test_lancamento_feliz_saida_antes_da_entrada_e_finaliza():
    repo, tid = _separada()
    repo.tabelas[TAB_ITEM].append(item("9", 0, id="zerado", transferencia_id=tid))
    res, posts = _lancar(repo, tid, [_ok(10), _ok(11), _ok(12), _ok(13)])
    assert res == {"finalizada": True, "faltam": 0}
    assert [(p["produto"]["id"], p["operacao"], p["deposito"]["id"], p["quantidade"]) for p in posts] == [
        (1, "S", int(NUM_CD), 3), (1, "E", int(NUM_NATAL), 3),
        (2, "S", int(NUM_CD), 3), (2, "E", int(NUM_NATAL), 3)]
    assert "T-0001" in posts[0]["observacoes"] and "custo" not in posts[1]
    i = repo.listar_itens([tid])[0]
    assert (i["saida_id"], i["entrada_id"]) == ("10", "11")
    assert _t(repo, tid)["status"] == r.FINALIZADA


def test_recusa_nao_para_os_outros_e_concluir_envia_so_o_que_falta():
    repo, tid = _separada()
    recusa = RespostaFake(400, {"error": {"description": "produto inválido"}})
    res, _ = _lancar(repo, tid, [_ok(1), recusa, _ok(2), _ok(3)])
    assert res == {"finalizada": False, "faltam": 1} and _t(repo, tid)["status"] == r.LANCANDO
    assert "produto inválido" in repo.listar_itens([tid])[0]["lancamento_erro"]
    res, posts = _lancar(repo, tid, [_ok(4)])
    assert res["finalizada"] and [p["operacao"] for p in posts] == ["E"]


@pytest.mark.parametrize("sem_resposta", [httpx.ReadTimeout("x"), RespostaFake(502, text="gateway")])
def test_sem_resposta_nunca_e_reenviado_sozinho(sem_resposta):
    repo, tid = _separada(1)
    res, _ = _lancar(repo, tid, [sem_resposta])
    assert not res["finalizada"]
    i = repo.listar_itens([tid])[0]
    assert r.perna_incerta(i) == "saida" and not r.nada_enviado([i])
    res, posts = _lancar(repo, tid, [])
    assert posts == [] and res["faltam"] == 1
    # a pessoa olhou o Bling: a saída está lá → segue só com a entrada
    repo.concluir_perna(i["id"], "saida", "conferido")
    res, posts = _lancar(repo, tid, [_ok(5)])
    assert res["finalizada"] and [p["operacao"] for p in posts] == ["E"]


@pytest.mark.parametrize("fora", [httpx.ConnectError("x"), RespostaFake(403, {"error": {"description": "sem escopo"}})])
def test_bling_indisponivel_para_no_primeiro_e_nada_fica_em_duvida(fora):
    repo, tid = _separada(3)
    res, posts = _lancar(repo, tid, [fora])
    assert isinstance(res, lancador.LancamentoParado) and len(posts) == 1
    assert r.nada_enviado(repo.listar_itens([tid]))
    assert repo.transicionar(tid, r.LANCANDO, r.SEPARADA, "eu")


def test_tres_sem_resposta_seguidas_param():
    repo, tid = _separada(5)
    res, posts = _lancar(repo, tid, [httpx.ReadTimeout("x")] * 5)
    assert isinstance(res, lancador.LancamentoParado) and len(posts) == 3


def test_429_repete_porque_o_bling_nao_processou():
    repo, tid = _separada(1)
    res, posts = _lancar(repo, tid, [RespostaFake(429), _ok(1), _ok(2)])
    assert res["finalizada"] and len(posts) == 3


def test_duas_telas_nao_enviam_o_mesmo():
    repo, tid = _separada(1)
    repo.transicionar(tid, r.SEPARADA, r.LANCANDO, "outra")
    iid = repo.listar_itens([tid])[0]["id"]

    def outra_tela(*_):
        assert repo.reclamar_perna(iid, "saida")      # pegou entre a leitura e o envio

    res, posts = _lancar(repo, tid, [], progresso=outra_tela)
    assert posts == [] and res["faltam"] == 1


def test_interrupcao_entre_skus_continua_de_onde_parou():
    repo, tid = _separada(2)

    class Parou(BaseException):
        pass

    def tela(n, *_):
        if n == 1:
            raise Parou

    with pytest.raises(Parou):
        _lancar(repo, tid, [_ok(1), _ok(2)], progresso=tela)
    assert _t(repo, tid)["status"] == r.LANCANDO
    res, posts = _lancar(repo, tid, [_ok(3), _ok(4)])
    assert res["finalizada"] and {p["produto"]["id"] for p in posts} == {2}


def test_faltas_de_saldo_ao_vivo():
    repo, tid = _separada(3)
    http = HttpFake([RespostaFake(200, {"data": [
        {"produto": {"id": 1}, "depositos": [{"id": int(NUM_CD), "saldoFisico": 3}]},
        {"produto": {"id": 2}, "depositos": [{"id": int(NUM_CD), "saldoFisico": 1}]}]})])
    faltas = lancador.conferir_saldo(repo, IntFake(), _t(repo, tid), http=http)
    assert [(f["sku"], f["saldo"], f["sai"]) for f in faltas] == [("S2-P", 1, 3), ("S3-P", 0, 3)]
    assert len(http.chamadas) == 1


def test_lancando_continua_reservando_e_balanco_e_proibido():
    assert r.reserva_vale({"status": r.LANCANDO}, "2026-12-22T00:00:00Z")
    with pytest.raises(ValueError):
        bling_estoque.montar_lancamento(1, 2, "B", 3, "")


def test_envio_recente_pode_ser_outra_tela():
    i = item(saida_estado=r.ENVIANDO, saida_em="2026-12-22T12:00:00Z")
    assert r.envio_em_curso(i, "2026-12-22T12:01:00Z")
    assert not r.envio_em_curso(i, "2026-12-22T12:03:00Z")
    assert not r.envio_em_curso({**i, "lancamento_erro": "sem resposta"}, "2026-12-22T12:01:00Z")


def test_simultaneos_cada_sku_sai_e_entra_uma_vez_so():
    repo, tid = _separada(40)
    res, posts = _lancar(repo, tid, [_ok(n) for n in range(80)], simultaneos=3)
    assert res == {"finalizada": True, "faltam": 0} and len(posts) == 80
    for op in "SE":
        assert sorted(p["produto"]["id"] for p in posts if p["operacao"] == op) == list(range(1, 41))


def test_interrupcao_simultanea_termina_e_grava_o_que_estava_em_voo():
    repo, tid = _separada(10)

    class Parou(BaseException):
        pass

    def tela(n, *_):
        if n == 5:
            raise Parou

    with pytest.raises(Parou):
        _lancar(repo, tid, [_ok(n) for n in range(20)], progresso=tela, simultaneos=3)
    assert not any(r.perna_incerta(i) for i in repo.listar_itens([tid]))
    feitos = sum(r.perna_estado(i, "saida") == r.FEITA for i in repo.listar_itens([tid]))
    pernas = sum(r.perna_estado(i, p) == r.PENDENTE for i in repo.listar_itens([tid]) for p in r.PERNAS)
    assert 0 < feitos <= 5
    res, posts = _lancar(repo, tid, [_ok(n) for n in range(100, 120)], simultaneos=3)
    assert res["finalizada"] and len(posts) == pernas


def test_freio_respeita_o_limite_da_conta():
    esperas = []
    freio = lancador._Freio(esperas.append, lambda: 100.0)
    for _ in range(4):
        freio.esperar()
    assert esperas == pytest.approx([0.35, 0.70, 1.05])
