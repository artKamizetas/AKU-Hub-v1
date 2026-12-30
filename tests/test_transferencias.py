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
import ui_editor
from transferencias import lancador
from transferencias import regras as r
from transferencias.repositorio import TAB, TAB_ITEM, TAB_PEND, RepositorioTransferencias

CD = {"nome": "CD", "deposito_id": REP_DEP_CD}
NATAL = {"nome": "Natal", "deposito_id": REP_DEP_NATAL}


class TransfFake(RepositorioTransferencias):
    """Gateway em memória; reaproveita select/update/delete do fake dos pedidos."""

    _selecionar_in, _atualizar, _deletar = RepoFake._selecionar_in, RepoFake._atualizar, RepoFake._deletar
    _selecionar = RepoFake._selecionar

    def __init__(self):
        super().__init__(client=None)
        self.tabelas, self.chamadas, self.leituras = {TAB: [], TAB_ITEM: [], TAB_PEND: []}, [], []
        self.falhar_itens = False

    def _inserir(self, tabela, linhas):
        if tabela == TAB_ITEM and self.falhar_itens:
            raise RuntimeError("queda")
        out = []
        for l in linhas if isinstance(linhas, list) else [linhas]:
            n = len(self.tabelas[tabela]) + 1
            l = {"id": f"{tabela}-{n}", **l}
            if tabela == TAB:
                l = {"numero": n, "status": r.RASCUNHO, "finalizada_em": None,
                     "tipo": r.REPOSICAO, "recebimento": r.RECEBER, **l}
            elif tabela == TAB_PEND:
                l = {"status": "ABERTA", "ajuste_id": None, **l}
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
        agora = pd.Timestamp.now(tz="UTC")
        saindo, chegando, a_sair = r.movimentos([transf(), transf(id="t2")], itens, agora)
        assert saindo == a_sair == {("1", "CD"): 7} and chegando == {("1", "N"): 7}
        saindo, _, a_sair = r.movimentos([transf(r.LANCANDO), transf(id="t2")], itens, agora)
        assert saindo == {("1", "CD"): 7} and a_sair == {("1", "CD"): 4}        # o carro da 1ª já saiu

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
    assert posts[0]["observacoes"].endswith("(Eu)")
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
    assert esperas == pytest.approx([n * bling_estoque.INTERVALO_S for n in (1, 2, 3)])


# =================================================================
# RECEBIMENTO, DIVERGÊNCIAS E AJUSTES
# =================================================================
def _finalizada(n=3):
    repo, tid = _separada(n)
    _lancar(repo, tid, [_ok(i) for i in range(2 * n)])
    return repo, _t(repo, tid)


def _linhas(repo, t, **por_sku):
    """Tudo como enviado, menos os SKUs em `por_sku` = (recebida, defeito)."""
    return [{"id": i["id"], "recebida": por_sku.get(i["sku"][:2], (3, 0))[0],
             "defeito": por_sku.get(i["sku"][:2], (3, 0))[1]} for i in repo.listar_itens([t["id"]])]


def test_receber_igual_nao_gera_divergencia():
    repo, t = _finalizada()
    assert r.espera_recebimento(t)
    div = r.divergencias(repo.listar_itens([t["id"]]), _linhas(repo, t))
    assert div == [] and repo.receber(t, div, "loja")
    assert not r.espera_recebimento(_t(repo, t["id"]))
    assert repo.receber(t, div, "outra") is False                # já confirmada


def test_divergencias_por_motivo_e_produto_fora_da_lista():
    repo, t = _finalizada()
    extra = {**item("77"), "quantidade": 2}
    div = r.divergencias(repo.listar_itens([t["id"]]),
                         _linhas(repo, t, S1=(1, 0), S2=(4, 0), S3=(3, 1)), [extra])
    assert [(d["sku"], d["motivo"], d["quantidade"]) for d in div] == [
        ("S1-P", r.FALTOU, 2), ("S2-P", r.SOBROU, 1), ("S3-P", r.DEFEITO, 1), ("S77-P", r.SOBROU, 2)]
    with pytest.raises(ValueError, match="defeito"):
        r.divergencias(repo.listar_itens([t["id"]]), _linhas(repo, t, S1=(0, 1)))


def test_falha_ao_gravar_divergencia_desfaz_o_recebimento():
    repo, t = _finalizada()
    original = repo._inserir
    repo._inserir = lambda tab, l: (_ for _ in ()).throw(RuntimeError("queda"))
    with pytest.raises(RuntimeError):
        repo.receber(t, [{"motivo": r.FALTOU}], "loja")
    repo._inserir = original
    assert r.espera_recebimento(_t(repo, t["id"]))


def _com_pendencias():
    repo, t = _finalizada()
    repo.receber(t, r.divergencias(repo.listar_itens([t["id"]]),
                                   _linhas(repo, t, S1=(1, 0), S2=(4, 0), S3=(3, 1))), "loja")
    return repo, t, {p["motivo"]: p for p in repo.listar_pendencias()}


@pytest.mark.parametrize("motivo, resolucao, esperado", [
    (r.FALTOU, r.FICOU, [("S", int(NUM_NATAL), 2), ("E", int(NUM_CD), 2)]),
    (r.FALTOU, r.BAIXAR, [("S", int(NUM_NATAL), 2)]),
    (r.SOBROU, r.CONFIRMAR, [("S", int(NUM_CD), 1), ("E", int(NUM_NATAL), 1)]),
    (r.DEFEITO, r.SEPARAR_DEFEITO, [("S", int(NUM_NATAL), 1), ("E", 14887519769, 1)]),
])
def test_cada_decisao_vira_o_lancamento_certo(motivo, resolucao, esperado):
    repo, t, pend = _com_pendencias()
    ajuste = repo.resolver(t, [pend[motivo]], resolucao, "gestor")
    a = _t(repo, ajuste["id"])
    assert a["status"] == r.SEPARADA and a["vinculo_id"] == t["id"] and a["tipo"] in r.DE_DIVERGENCIA
    res, posts = _lancar(repo, ajuste["id"], [_ok(1), _ok(2)][:len(esperado)])
    assert res["finalizada"]
    assert [(p["operacao"], p["deposito"]["id"], p["quantidade"]) for p in posts] == esperado
    assert not r.espera_recebimento(_t(repo, ajuste["id"]))      # ajuste não volta para a loja conferir
    assert len(repo.listar_pendencias()) == 2


def test_contagem_errada_encerra_sem_tocar_no_bling():
    repo, t, pend = _com_pendencias()
    antes = len(repo.listar())
    assert repo.resolver(t, [pend[r.FALTOU]], r.CONTAGEM, "gestor") == {}
    assert len(repo.listar()) == antes and len(repo.listar_pendencias()) == 2


def test_duas_pessoas_nao_geram_dois_ajustes():
    repo, t, pend = _com_pendencias()
    assert repo.resolver(t, [pend[r.FALTOU]], r.FICOU, "ana")
    assert repo.resolver(t, [pend[r.FALTOU]], r.BAIXAR, "bia") == {}


def test_falha_ao_criar_o_ajuste_reabre_a_divergencia():
    repo, t, pend = _com_pendencias()
    antes = len(repo.listar()); repo.falhar_itens = True
    with pytest.raises(RuntimeError):
        repo.resolver(t, [pend[r.FALTOU]], r.FICOU, "gestor")
    assert len(repo.listar_pendencias()) == 3 and len(repo.listar()) == antes


def test_perda_e_so_do_gestor():
    assert r.BAIXAR in r.resolucoes_permitidas(r.FALTOU, "supervisor")
    assert r.BAIXAR not in r.resolucoes_permitidas(r.FALTOU, "estoque")
    assert all(r.ajuste({"origem": "a", "origem_deposito_id": 1, "destino": "b", "destino_deposito_id": 2}, x)
               or x == r.CONTAGEM for v in r.RESOLUCOES.values() for x in v)


def test_avulsa_nasce_vazia_e_origem_diferente_do_destino():
    repo = TransfFake()
    assert repo.criar(CD, NATAL, [], "eu", r.AVULSA)["tipo"] == r.AVULSA
    with pytest.raises(ValueError, match="mesmo"):
        repo.criar(CD, CD, [], "eu", r.AVULSA)
    with pytest.raises(ValueError):
        repo.criar(CD, NATAL, [], "eu")


# =================================================================
# TELA: próximo passo, trilha, edição que grava sozinha, folha de conferência
# =================================================================
def _cab(status, **k):
    return {"status": status, "origem": "CD", "destino": "Natal", "recebimento": r.RECEBER,
            "tipo": r.REPOSICAO, **k}


def test_proximo_passo_diz_quem_age():
    assert r.proximo_passo(_cab(r.EM_SEPARACAO)) == "CD separa e confere"
    assert r.proximo_passo(_cab(r.FINALIZADA)) == "Natal confirma que recebeu"
    assert r.proximo_passo(_cab(r.FINALIZADA, recebimento=r.RECEBIDA)) == ""


def test_trilha():
    assert [e for _, e in r.etapas(_cab(r.EM_SEPARACAO))] == ["feita", "atual", "depois", "depois"]
    assert [e for _, e in r.etapas(_cab(r.LANCANDO))] == ["feita", "feita", "atual", "depois"]
    assert [e for _, e in r.etapas(_cab(r.FINALIZADA))] == ["feita", "feita", "feita", "atual"]
    assert {e for _, e in r.etapas(_cab(r.FINALIZADA, recebimento=r.RECEBIDA))} == {"feita"}
    ajuste = _cab(r.SEPARADA, tipo=r.AJUSTE, recebimento=r.NAO_SE_APLICA)
    assert r.etapas(ajuste) == [("Lançar no Bling", "atual")] and r.etapas(_cab(r.CANCELADA)) == []


def test_quem_faz_o_que():
    envio, volta = _cab(r.RASCUNHO), _cab(r.RASCUNHO, tipo=r.RECOLHIMENTO, origem="Natal", destino="CD")
    chegando = _cab(r.FINALIZADA)
    assert r.pode_aprovar(envio, "supervisor") and not r.pode_aprovar(envio, "estoque")
    assert r.pode_aprovar(volta, "loja")
    # A loja vê o recolhimento dela e o que está a caminho; nunca o lote ainda no CD nem o da outra loja
    assert [r.visivel(t, "loja", "Natal") for t in (envio, volta, chegando)] == [False, True, True]
    assert not any(r.visivel(t, "loja", "Mossoró") for t in (envio, volta, chegando))
    assert r.visivel(envio, "estoque", "") and r.visivel(envio, "estoque", "CD")
    assert r.pode_receber(chegando, "Natal") and r.pode_receber(chegando) and not r.pode_receber(chegando, "CD")
    assert r.pode_despachar(volta, "Natal") and not r.pode_despachar(volta, "CD")


def test_voltar_ao_rascunho_apaga_a_contagem():
    repo = TransfFake()
    t = repo.criar(CD, NATAL, [item("1", 5), item("2", 3)], "u@x")
    repo.transicionar(t["id"], r.RASCUNHO, r.EM_SEPARACAO, "u@x")
    repo.salvar_quantidades("quantidade_separada", {repo.listar_itens([t["id"]])[0]["id"]: 2})
    assert repo.voltar_rascunho(t["id"], "u@x")
    assert _t(repo, t["id"])["status"] == r.RASCUNHO
    assert [r.quantidade_efetiva(i) for i in repo.listar_itens([t["id"]])] == [5, 3]


def test_atrasada_passa_de_um_dia_sem_contar_domingo():
    t = {"atualizado_em": "2026-12-26T18:00:00Z"}                          # sábado
    assert not r.atrasada(t, "2026-12-28T12:00:00Z") and r.atrasada(t, "2026-12-28T19:00:00Z")


def test_parada_ha():
    t = {"atualizado_em": "2026-12-22T12:00:00Z"}
    assert [r.parada_ha(t, x) for x in ("2026-12-22T12:12:00Z", "2026-12-22T15:30:00Z", "2026-12-25T13:00:00Z")] == [
        "12 min", "3 h", "3 dias"]


def test_mudancas_so_o_que_difere_do_salvo():
    atuais = {"a": {"q": 5}, "b": {"q": 3}}
    assert ui_editor.mudancas(["a", "b"], {0: {"q": 5}, "1": {"q": None}}, atuais) == {"b": {"q": 0}}
    assert ui_editor.mudancas(["a"], None, atuais) == {}


def test_rascunho_do_recebimento_persiste_e_some_ao_confirmar():
    repo, t = _finalizada()
    repo.salvar_rascunho_recebimento(t["id"], {"linhas": {"x": {"recebida": 1}}, "extras": []})
    assert _t(repo, t["id"])["recebimento_rascunho"]["linhas"]["x"] == {"recebida": 1}
    repo.receber(t, [], "loja")
    assert _t(repo, t["id"])["recebimento_rascunho"] is None
    with pytest.raises(RuntimeError, match="já foi confirmado"):
        repo.salvar_rascunho_recebimento(t["id"], {})


def test_folha_de_conferencia_so_com_o_que_foi_enviado():
    doc = relatorio_separacao.montar_conferencia_html(
        r.para_impressao(_cab(r.FINALIZADA), [item("1", 5), item("2", 4, 0)]), "T-0012", "CD", "Natal")
    assert "Conferência T-0012 — CD → Natal" in doc and "S1" in doc and "S2" not in doc
    assert "est:" not in doc and "Chegou e não está na lista" in doc


def test_edicao_que_falhou_trava_o_avanco_e_vai_na_proxima_tentativa(monkeypatch):
    sessao = {ui_editor._ESTADO: {"chave_widget": "w", "ids": ["a"], "erro": None},
              "w": {"edited_rows": {0: {"q": 9}}}}
    monkeypatch.setattr(ui_editor.st, "session_state", sessao)
    atuais, gravado = {"a": {"q": 5}}, []

    def falha(_):
        raise RuntimeError("sem conexão")
    ui_editor._gravar_edicao("w", atuais, falha)
    assert not ui_editor.tudo_salvo() and atuais["a"]["q"] == 5
    ui_editor._gravar_edicao("w", atuais, gravado.append)
    assert ui_editor.tudo_salvo() and gravado == [{"a": {"q": 9}}] and atuais["a"]["q"] == 9


def test_observacao_do_bling_leva_so_o_primeiro_nome():
    t = {"numero": 12, "origem": "CD", "destino": "Natal"}
    assert r.observacao(t, "Diogo Cacho") == "Transferência T-0012: CD → Natal (Diogo)"
    assert r.observacao(t, "maria.silva@x.com").endswith("(Maria)")      # sem nome no cadastro
    assert r.observacao(t, "") == "Transferência T-0012: CD → Natal"


def test_modo_do_lote_fica_na_transferencia():
    repo = TransfFake()
    cd, loja = {"nome": "CD", "deposito_id": "1"}, {"nome": "Natal", "deposito_id": "2"}
    assert repo.criar(cd, loja, [], "u", r.AVULSA, modo="Encher gavetas")["modo"] == "Encher gavetas"
    assert "modo" not in repo.criar(cd, loja, [], "u", r.AVULSA)


def test_como_foi_calculada():
    assert r.descrever_calculo(15, 2) == "Cobertura de 15 dias + 2 de entrega"
    assert r.descrever_calculo(1) == "Cobertura de 1 dia"
    assert r.descrever_calculo(7, 2, encher=True) == "Encher a loja (mínimo de 7 dias + 2 de entrega)"
    assert r.calculo({"modo": "Cobertura de 15 dias", "tipo": r.REPOSICAO}) == "Cobertura de 15 dias"
    assert r.calculo({"modo": None, "tipo": r.REPOSICAO}) == r.calculo({}) == "Não registrado"
    assert r.calculo({"tipo": r.AVULSA}) == "Manual" and r.calculo({"tipo": r.PERDA}) == "Divergência"
