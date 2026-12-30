"""Premiação: plano, cálculo, contexto (a partir do Daily), pendências, folha e porta."""

from datetime import date, datetime

import pytest

import auth
from etl.daily import processar_daily
from pedidos.repositorio import MigracaoPendente
from premiacao import contexto, fechamento as fch, folha, motor, planos
from premiacao.planos import SEM_META, SUPERVISOR, TODOS, VENDEDOR
from premiacao.repositorio import (
    TAB_AJUSTE, TAB_ATIV, TAB_EQUIPE, TAB_FECH, MesJaFechado, MesMudou, RepositorioPremiacao,
)
from tests.test_pedidos_repositorio import FakeAPIError, RepoFake

BONUS = {SEM_META: 0, "prata": 40, "ouro": 80, "diamante": 120}      # tudo fictício: o repositório é público


def linhas_tela(pcts: dict) -> list:
    """{cargo: (não meta, prata, ouro, diamante)} → linhas da tabela da tela."""
    return [{"nivel": n, "bonus": BONUS[n], **{c: v[i] for c, v in pcts.items()}}
            for i, n in enumerate(planos.NIVEIS)]


PLANO_VEND = planos.montar(linhas_tela({"Júnior": (1, 2, 2, 2), "Pleno": (1.5, 2.5, 2.5, 2.5)}), VENDEDOR)
PLANO_SUP = planos.montar(linhas_tela({TODOS: (1, 3, 3, 3)}), SUPERVISOR)


def ctx(venda, nivel=SEM_META, cargo="Júnior", dias=24, funcao=VENDEDOR, vid="V1", **k):
    return {"vendedor_id": vid, "nome": vid, "funcao": funcao, "unidade": "Natal", "cargo": cargo, "venda": venda,
            "metas": {"prata": 1, "ouro": 2, "diamante": 3}, "nivel": nivel, "dias": float(dias), "dias_mes": 24.0,
            "pedidos": [], "origem_meta": "cadastrada", "inicio_suspeito": "", "fim_suspeito": "",
            "janela_cadastro": "", **k}


def ativ(funcao=VENDEDOR, regras=PLANO_VEND, unidade="Natal"):
    return {"unidade": unidade, "funcao": funcao, "nome": "Dez", "regras": regras}


class TestContaDoPlano:
    """Valores conferidos à mão."""

    @pytest.mark.parametrize("venda, nivel, cargo, comissao, bonus", [
        (10333.33, SEM_META, "Júnior", 103.33, 0),
        (12345.67, "prata", "Júnior", 246.91, 40),
        (15000.15, "ouro", "Júnior", 300.00, 80),
        (11111.11, SEM_META, "Pleno", 166.67, 0),
        (22222.22, "diamante", "Pleno", 555.56, 120),
    ])
    def test_vendedor(self, venda, nivel, cargo, comissao, bonus):
        l = motor.apurar_pessoa(ctx(venda, nivel, cargo), PLANO_VEND)
        assert (l["comissao"], l["bonus"], l["total"]) == (comissao, bonus, motor.centavos(comissao + bonus))

    def test_supervisor_sem_meta_recebe_o_percentual_menor(self):
        assert motor.apurar_pessoa(ctx(98765.43, funcao=SUPERVISOR, cargo=""), PLANO_SUP)["total"] == 987.65

    def test_supervisor_com_ouro(self):
        assert motor.apurar_pessoa(ctx(23456.70, "ouro", "", funcao=SUPERVISOR), PLANO_SUP)["total"] == 783.70

    def test_bonus_proporcional_aos_dias_comissao_nao(self):
        l = motor.apurar_pessoa(ctx(6000.50, "diamante", dias=8), PLANO_VEND)
        assert (l["comissao"], l["bonus"]) == (120.01, 40.0)
        assert "8 de 24 dias" in l["memoria"][1]["conta"]

    def test_bonus_cheio_quando_o_plano_manda(self):
        cheio = planos.montar(linhas_tela({"Júnior": (1, 2, 2, 2)}), VENDEDOR, proporcional=False)
        assert motor.apurar_pessoa(ctx(6000.50, "diamante", dias=8), cheio)["bonus"] == 120


class TestMotor:
    def test_meio_centavo_sobe(self):
        assert motor.centavos(0.005) == 0.01 and motor.centavos(-0.005) == -0.01
        assert motor.centavos(2.675) == 2.68                   # o round() do Python dá 2.67

    def test_total_e_a_soma_do_que_esta_escrito(self):
        linhas = motor.apurar([ctx(33.33, vid=f"V{i}") for i in range(7)], [ativ()])
        assert motor.total(linhas) == motor.centavos(sum(m["valor"] for l in linhas for m in l["memoria"]))

    def test_sem_plano_nao_paga_e_avisa(self):
        l = motor.apurar([ctx(1000, "ouro")], [ativ(SUPERVISOR, PLANO_SUP)])[0]
        assert l["sem_plano"] and l["total"] == 0

    def test_cargo_fora_do_plano_nao_paga_comissao(self):
        l = motor.apurar([ctx(1000, cargo="Nível 1")], [ativ()])[0]
        assert l["comissao"] == 0 and not l["sem_plano"]

    def test_ajuste_entra_uma_vez_so(self):
        duas = [ctx(100, funcao=SUPERVISOR, cargo=""), ctx(100, funcao=SUPERVISOR, cargo="", unidade="Mossoró")]
        linhas = motor.apurar(duas, [], [{"vendedor_id": "V1", "valor": -50, "motivo": "vale"}])
        assert [l["ajuste"] for l in linhas] == [-50, 0]


    def test_quem_ja_saiu_ganha_linha_so_com_o_ajuste(self):
        linhas = motor.apurar([ctx(100)], [ativ()], [{"vendedor_id": "X", "nome": "Zeca", "valor": 30, "motivo": "dif"}])
        x = fch.marcar_cargos(linhas, [ativ()])[1]
        assert (x["nome"], x["funcao"], x["total"], x["sem_plano"], x["cargo_ok"]) == ("Zeca", planos.AVULSO, 30, False, True)
        assert "Zeca" in folha.montar_html(linhas, "2026-12", "x") and b"Zeca" in folha.montar_csv(linhas)
        assert fch.resumo(linhas)["total"] == motor.centavos(linhas[0]["total"] + 30)


class TestPlanos:
    def test_ida_e_volta_da_tela(self):
        for regras, funcao in ((PLANO_VEND, VENDEDOR), (PLANO_SUP, SUPERVISOR)):
            tela, prop = planos.desmontar(regras, funcao)
            assert planos.montar(tela, funcao, prop) == regras and planos.validar(regras, funcao) == []

    def test_cargo_em_branco_fica_fora_e_meio_preenchido_e_erro(self):
        assert planos.cargos_do_plano(PLANO_VEND) == ("Júnior", "Pleno")
        meio = planos.montar(linhas_tela({"Júnior": (1, None, 2, float("nan"))}), VENDEDOR)
        assert len(planos.validar(meio, VENDEDOR)) == 2

    def test_recusa_percentual_absurdo_vazio_e_funcao_trocada(self):
        assert planos.validar(planos.montar(linhas_tela({"Júnior": (1, 66, 2, 2)}), VENDEDOR), VENDEDOR)
        assert planos.validar(planos.montar([], VENDEDOR), VENDEDOR)
        assert planos.validar(PLANO_VEND, SUPERVISOR)
        assert planos.validar({"funcao": VENDEDOR, "blocos": [{"tipo": "campanha"}]}, VENDEDOR)


class TestSupervisores:
    def linha(self, vid="1", loja="Natal", inicio=None, fim=None):
        return {"vendedor_id": vid, "unidade": loja, "inicio": inicio, "fim": fim}

    def test_troca_no_meio_do_mes(self):
        sups, erros = planos.montar_supervisores([self.linha(fim=9), self.linha("2", inicio=10), self.linha(None)], 31)
        assert erros == [] and sups == [{"vendedor_id": "1", "unidade": "Natal", "fim": 9},
                                        {"vendedor_id": "2", "unidade": "Natal", "inicio": 10}]

    def test_recusa_dois_ao_mesmo_tempo_dias_trocados_e_sem_loja(self):
        for linhas in ([self.linha(), self.linha("2")], [self.linha(fim=10), self.linha("2", inicio=10)],
                       [self.linha(inicio=20, fim=5)], [self.linha(loja=None)]):
            assert planos.montar_supervisores(linhas, 31)[1]


@pytest.fixture
def mes_marco(dados_daily, config_daily):
    """Contextos de março/2026 com o que o Daily entrega."""
    def _montar(equipe=None, config=config_daily, dados=dados_daily):
        det, loja, vend = processar_daily(dados, config, competencia="2026-03")
        nomes = dados["vendedores"].set_index("ID")["nome"].to_dict()
        return contexto.montar(det, loja, vend, nomes, config, "2026-03", equipe or {}, date(2026, 4, 2))
    return _montar


class TestContexto:
    def test_vendedor_usa_a_meta_dele(self, mes_marco):
        cs, sobras = mes_marco({"cargos": {"V1": "Pleno"}})
        ana = next(c for c in cs if c["nome"] == "Ana")
        # metade da meta da loja (500/1000/1500): vendeu 1000 → Ouro
        assert (ana["cargo"], ana["venda"], ana["nivel"], ana["dias"]) == ("Pleno", 1000.0, "ouro", ana["dias_mes"])
        assert ana["pedidos"] == [["P1", 1000.0]]
        assert sobras == [{"motivo": "Fora da equipe do mês", "quem": "Carla", "pedidos": 1, "valor": 300.0}]

    def test_supervisor_recebe_pela_loja_e_sai_dos_vendedores(self, mes_marco):
        cs, _ = mes_marco({"supervisores": [{"vendedor_id": "V2", "unidade": "Natal"}]})
        assert [(c["nome"], c["funcao"]) for c in cs] == [("Ana", VENDEDOR), ("Bruno", SUPERVISOR)]
        assert (cs[1]["venda"], cs[1]["nivel"]) == (2000.0, "ouro")
        # a meta da Ana não muda: o supervisor que vende mantém a cota dele
        assert cs[0]["metas"]["ouro"] == 1000.0

    def test_supervisor_que_entrou_no_meio_recebe_so_o_periodo(self, mes_marco):
        cs, _ = mes_marco({"supervisores": [{"vendedor_id": "V9", "unidade": "Natal", "inicio": 11}]})
        sup = cs[-1]
        assert sup["venda"] == 0 and sup["nivel"] == "ouro" and sup["dias"] < sup["dias_mes"]

    def test_encomendas_fica_fora_da_meta_e_a_vista(self, mes_marco, dados_daily):
        dados_daily["pedidos"].loc[0, "Loja ID"] = "999"
        cs, sobras = mes_marco()
        assert next(c for c in cs if c["nome"] == "Ana")["venda"] == 0
        assert [s for s in sobras if s["motivo"] == "Fora das lojas físicas"][0]["valor"] == 1000.0

    def test_daily_tambem_nao_conta_o_canal_na_meta_do_vendedor(self, dados_daily, config_daily):
        dados_daily["pedidos"].loc[0, "Loja ID"] = "999"
        vend = processar_daily(dados_daily, config_daily, competencia="2026-03")[2].set_index("Vendedor")
        assert vend.loc["Ana", "Vendido"] == 0

    def test_loja_errada_segue_a_chave_da_meta(self, mes_marco, config_daily):
        dec = {"pedidos": {"P1": {"de": "Natal", "para": "Mossoró"}}}
        config_daily["daily"]["loja_trocada"] = {**dec, "conta_na_meta": False}
        cs, sobras = mes_marco()
        ana = next(c for c in cs if c["nome"] == "Ana")
        assert ana["venda"] == 0 and ana["fim_suspeito"] != "sem vendas"         # ela vendeu, só não conta
        assert ("Registrada na loja errada, não conta para a meta", "Ana", 1000.0) in [
            (s["motivo"], s["quem"], s["valor"]) for s in sobras]
        config_daily["daily"]["loja_trocada"] = {**dec, "conta_na_meta": True}
        assert next(c for c in mes_marco()[0] if c["nome"] == "Ana")["venda"] == 1000.0

    def test_vendedor_errado_conta_para_a_loja_e_para_ninguem(self, mes_marco, config_daily):
        config_daily["daily"]["loja_trocada"] = {"pedidos": {
            "P1": {"de": "Natal", "para": "Natal", "vendedor_errado": "V1"}}}
        cs, sobras = mes_marco({"supervisores": [{"vendedor_id": "V9", "unidade": "Natal"}]})
        assert next(c for c in cs if c["nome"] == "Ana")["venda"] == 0 and cs[-1]["venda"] == 2000.0
        assert any(s["motivo"] == "Vendedor não identificado" for s in sobras)

    def test_supervisor_com_janela_menor_no_cadastro_avisa(self, mes_marco, config_daily):
        config_daily["daily"]["vendedores_loja"]["2026-03"]["V2"]["fim"] = 9
        sup = {"vendedor_id": "V2", "unidade": "Natal"}
        assert mes_marco({"supervisores": [sup]})[0][-1]["janela_cadastro"] == "dia 1 ao 9"
        assert mes_marco({"supervisores": [{**sup, "fim": 9}]})[0][-1]["janela_cadastro"] == ""

    def test_vendedor_sem_nome_e_loja_fora_do_cadastro_nao_derrubam(self, mes_marco, config_daily, dados_daily):
        dados_daily["vendedores"].loc[0, "nome"] = None
        config_daily["daily"]["vendedores_loja"]["2026-03"]["V2"]["loja"] = "Loja Extinta"
        cs, sobras = mes_marco({"supervisores": [{"vendedor_id": "V9", "unidade": "Loja Extinta"}]})
        assert [c["nome"] for c in cs] == ["Vendedor V1"]
        assert any("Loja Extinta" in s["motivo"] and s["quem"] == "Bruno" for s in sobras)

    def test_pedido_sem_itens_e_denunciado(self, dados_daily, config_daily):
        dados_daily["itens"] = dados_daily["itens"][dados_daily["itens"]["ID_pedido"] != "P2"]
        det = processar_daily(dados_daily, config_daily, competencia="2026-03")[0]
        assert contexto.valores_estranhos(contexto.vendas_do_mes(det, config_daily, "2026-03")) == ["2"]

    def test_vender_o_valor_exibido_da_meta_bate_a_meta(self):
        from etl import metas
        m = {"prata": 70000 / 3, "ouro": 30000.0, "diamante": 40000.0}          # exibida 23.333,33
        assert metas.classificar_nivel(23333.33, m)["nivel"] == "Prata"
        assert metas.classificar_nivel(23333.32, m)["nivel"] is None

    def test_soma_em_float_na_borda_bate_a_meta(self):
        from etl import metas
        soma = sum([0.1] * 10)                                  # 0,9999999999999999
        assert metas.classificar_nivel(soma, {"prata": 1.0, "ouro": 2, "diamante": 3})["nivel"] == "Prata"
        assert metas.classificar_nivel(0.99, {"prata": 1.0, "ouro": 2, "diamante": 3})["nivel"] is None


def pend(linhas, agora=datetime(2027, 1, 2, 9), lido=datetime(2027, 1, 2, 9), **k):
    args = {"sobras": [], "suspeitas": {}, "em_aberto": {}, "estranhos": [], "lojas": [], **k}
    ps = fch.pendencias("2026-12", linhas, agora=agora, lido_em=lido, **args)
    return [p["texto"] for p in ps if p["tipo"] == fch.BLOQUEIA], [p["texto"] for p in ps if p["tipo"] == fch.AVISA]


class TestPendencias:
    def folha(self, *contextos):
        return fch.marcar_cargos(motor.apurar(list(contextos), [ativ()]), [ativ()])

    def test_tudo_certo(self):
        assert pend(self.folha(ctx(100))) == ([], [])

    def test_mes_em_andamento_e_dado_velho_bloqueiam(self):
        l = self.folha(ctx(100))
        assert "01/01" in pend(l, agora=datetime(2026, 12, 31, 20))[0][0]
        assert "Recarregue" in pend(l, lido=datetime(2027, 1, 1, 0, 30))[0][0]
        assert pend(l, lido=datetime(2027, 1, 1, 1, 30))[0] == []

    def test_plano_cargo_meta_e_ajuste_solto_bloqueiam(self):
        assert "Falta o plano" in pend(self.folha(ctx(1, unidade="Mossoró")))[0][0]
        assert "Sem cargo" in pend(self.folha(ctx(1, cargo="Nível 1")))[0][0]
        assert "Falta a meta" in pend(self.folha(ctx(1, metas=None)))[0][0]
        assert "Falta a meta" in pend(self.folha(ctx(1, origem_meta="estimada")))[0][0]
        assert pend([])[0]

    def test_avisos_nao_bloqueiam(self):
        b, a = pend(self.folha(ctx(1, inicio_suspeito="2026-12-10", fim_suspeito="2026-12-20")),
                    lojas=["Natal"], suspeitas={"pedidos": 2, "valor": 10}, em_aberto={"pedidos": 1, "valor": 5},
                    sobras=[{"motivo": "Fora das lojas físicas", "quem": "Encomendas", "pedidos": 1, "valor": 9}])
        assert b == [] and len(a) == 6
        b, a = pend(self.folha(ctx(1, janela_cadastro="dia 1 ao 9")), estranhos=["123"])
        assert b == [] and len(a) == 2 and "123" in a[1]

    def test_total_negativo_bloqueia_e_so_ajuste_nao(self):
        def com(valor, vid):
            return fch.marcar_cargos(motor.apurar([ctx(1000)], [ativ()], [
                {"vendedor_id": vid, "nome": "Xis", "valor": valor, "motivo": "m"}]), [ativ()])
        assert "maior que o prêmio" in pend(com(-500, "V1"))[0][0]
        assert pend(com(30, "X")) == ([], [])

    def test_assinatura_muda_com_valor_ou_aviso(self):
        a, b = self.folha(ctx(100)), self.folha(ctx(101))
        assert fch.assinatura_da_folha(a, []) == fch.assinatura_da_folha(self.folha(ctx(100)), [])
        assert len({fch.assinatura_da_folha(a, []), fch.assinatura_da_folha(b, []), fch.assinatura_da_folha(a, ["x"])}) == 3

    def test_mes_inicial_e_o_mais_antigo_por_fechar(self):
        jan = datetime(2027, 1, 5)
        assert fch.competencia_inicial(["2026-12", "2027-01"], [], jan) == "2026-12"
        assert fch.competencia_inicial(["2026-12", "2027-01"], ["2026-12"], jan) == "2027-01"
        assert fch.competencias(["2026-12"], jan) == ["2027-01", "2026-12"]
        assert fch.fim_do_mes("2026-12") == datetime(2027, 1, 1) and fch.fim_do_mes("2026-02") == datetime(2026, 3, 1)


class TestFolha:
    def test_recibo_por_pessoa_e_nome_escapado(self):
        linhas = motor.apurar([ctx(12345.67, "prata", nome="<b>Ana"), ctx(100, vid="V2")], [ativ()])
        h = folha.montar_html(linhas, "2026-12", "PRÉVIA")
        assert h.count("class=recibo>") == 2 and "&lt;b&gt;Ana" in h and "286,91" in h and "window.print" not in h

    def test_csv_do_excel_brasileiro(self):
        t = folha.montar_csv(motor.apurar([ctx(12345.67, "prata")], [ativ()])).decode("utf-8-sig")
        assert "286,91" in t and t.splitlines()[0].startswith("Pessoa;Loja;Função")


class PremFake(RepositorioPremiacao):
    _selecionar, _atualizar, _deletar = RepoFake._selecionar, RepoFake._atualizar, RepoFake._deletar

    def __init__(self):
        super().__init__(client=None)
        self.tabelas = {t: [] for t in (TAB_ATIV, TAB_EQUIPE, TAB_AJUSTE, TAB_FECH)}
        self.chamadas, self.leituras = [], []

    def _inserir(self, tabela, linhas):
        out = []
        for l in linhas if isinstance(linhas, list) else [linhas]:
            l = {"id": f"{tabela}-{len(self.tabelas[tabela]) + 1}", "criado_em": "x", **l}
            if tabela == TAB_FECH:
                l = {"status": fch.FECHADO, **l}
                if any(f["competencia"] == l["competencia"] and f["status"] in fch.VIVOS
                       for f in self.tabelas[tabela]):
                    raise FakeAPIError("23505")
            self.tabelas[tabela].append(l)
            out.append(dict(l))
        return out


def visto(repo):
    return fch.versao_do_mes(repo.ler_mes("2026-12"))


class TestRepositorio:
    def test_ativar_cria_nas_lojas_e_mudar_exige_motivo(self):
        repo = PremFake()
        repo.ativar("2026-12", ["Natal", "Mossoró"], VENDEDOR, "Dez", PLANO_VEND, "e@x", visto(repo))
        assert len(repo.tabelas[TAB_ATIV]) == 2
        with pytest.raises(ValueError, match="motivo"):
            repo.ativar("2026-12", ["Natal"], VENDEDOR, "Dez 2", PLANO_VEND, "e@x", visto(repo))
        repo.ativar("2026-12", ["Natal"], VENDEDOR, "Dez 2", PLANO_VEND, "e@x", visto(repo), "corrigi")
        assert sorted(a["nome"] for a in repo.tabelas[TAB_ATIV]) == ["Dez", "Dez 2"]

    def test_plano_invalido_nao_grava(self):
        repo = PremFake()
        with pytest.raises(ValueError):
            repo.ativar("2026-12", ["Natal"], VENDEDOR, "x", {"funcao": VENDEDOR, "blocos": []}, "e@x", visto(repo))
        assert repo.tabelas[TAB_ATIV] == []

    def test_equipe_grava_por_cima(self):
        repo = PremFake()
        for c in ("Júnior", "Pleno"):
            repo.salvar_equipe("2026-12", {"cargos": {"V1": c}, "supervisores": []}, "e@x", visto(repo))
        assert len(repo.tabelas[TAB_EQUIPE]) == 1 and repo.ler_mes("2026-12")["equipe"]["cargos"] == {"V1": "Pleno"}

    def test_ajuste_sem_motivo_ou_valor(self):
        for valor, motivo in ((10, " "), (0, "x"), (0.001, "x")):
            with pytest.raises(ValueError):
                PremFake().criar_ajuste("2026-12", "V1", "Ana", valor, motivo, "e@x")

    def test_fechar_reabrir_fechar_guarda_as_versoes(self):
        repo = PremFake()
        f1 = repo.fechar("2026-12", [], {}, 10.0, "t", "e@x", visto(repo))
        with pytest.raises(MesJaFechado):
            repo.fechar("2026-12", [], {}, 10.0, "t", "outro@x", visto(repo))
        with pytest.raises(ValueError):
            repo.reabrir(f1["id"], "  ", "e@x")
        assert repo.reabrir(f1["id"], "erro", "e@x") and not repo.reabrir(f1["id"], "erro", "e@x")
        f2 = repo.fechar("2026-12", [], {}, 12.0, "t", "e@x", visto(repo))
        assert f2["versao"] == 2 and fch.vivo(repo.ler_mes("2026-12")["fechamentos"])["id"] == f2["id"]
        assert repo.marcar_pago(f2["id"], "e@x") and not repo.reabrir(f2["id"], "tarde", "e@x")

    def test_tela_velha_nao_grava_por_cima(self):
        """Quem clica vale pelo que via: plano, equipe, ajuste ou fechamento novo no meio recusa."""
        def outro_mexe(repo, n):
            [lambda: repo.criar_ajuste("2026-12", "V1", "Ana", -80, "vale", "b@x"),
             lambda: repo.salvar_equipe("2026-12", {"cargos": {}, "supervisores": []}, "b@x", visto(repo)),
             lambda: repo.ativar("2026-12", ["Natal"], VENDEDOR, "B", PLANO_VEND, "b@x", visto(repo)),
             lambda: repo.reabrir(repo.fechar("2026-12", [], {}, 1.0, "t", "b@x", visto(repo))["id"], "m", "b@x")][n]()
        for n in range(4):
            repo = PremFake()
            v = visto(repo)
            outro_mexe(repo, n)
            for grava in (lambda: repo.fechar("2026-12", [], {}, 10.0, "t", "a@x", v),
                          lambda: repo.salvar_equipe("2026-12", {"cargos": {}, "supervisores": []}, "a@x", v),
                          lambda: repo.ativar("2026-12", ["Natal"], VENDEDOR, "A", PLANO_VEND, "a@x", v, "m")):
                with pytest.raises(MesMudou):
                    grava()

    def test_trava_do_banco_vira_mensagem(self):
        repo = PremFake()

        def travado(*a):
            raise RuntimeError("A premiação de 2026-12 já foi fechada")
        repo._deletar = travado
        with pytest.raises(MesJaFechado):
            repo.remover_ajuste("a1")

    def test_sem_o_ddl(self):
        repo = PremFake()

        def ausente(*a, **k):
            raise FakeAPIError("42P01")
        repo._selecionar = ausente
        with pytest.raises(MigracaoPendente):
            repo.meses()


class TestAcesso:
    TODAS = ["Daily", auth.PAGINA_PREMIACAO, "Configurações"]

    def test_premiacao_nao_segue_o_perfil(self):
        assert auth.PAGINA_PREMIACAO not in auth.titulos_visiveis("admin", False, self.TODAS)
        assert auth.titulos_visiveis("admin", True, self.TODAS) == self.TODAS
        assert auth.titulos_visiveis("supervisor", True, self.TODAS) == ["Daily", auth.PAGINA_PREMIACAO]
        assert auth.titulos_visiveis("xpto", False, self.TODAS) == []

    def test_vem_da_allowlist_e_do_break_glass(self):
        linha = {"email": "a@x.com", "role": "admin", "ativo": True}
        assert not auth.resolver_acesso("a@x.com", "A", linha, set(), True).premiacao
        assert auth.resolver_acesso("a@x.com", "A", {**linha, "premiacao": True}, set(), True).premiacao
        assert auth.resolver_acesso("a@x.com", "A", None, {"a@x.com"}, False).premiacao
        assert not auth.resolver_acesso("a@x.com", "A", {**linha, "premiacao": True, "ativo": False},
                                        set(), True).premiacao

    def test_admin_sem_a_marca_nao_se_da_acesso(self):
        antes = [{"email": "a@x.com", "role": "admin", "ativo": True, "nome": "A", "premiacao": False}]
        depois = [{**antes[0], "premiacao": True}]
        assert auth.validar_edicao_usuarios(depois, antes, "a@x.com")
        assert auth.validar_edicao_usuarios(depois, antes, "a@x.com", premiacao=True) == []
        assert auth.validar_edicao_usuarios(antes, antes, "a@x.com") == []
