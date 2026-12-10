"""Cotas de vendedor: níveis, definição congelada, entrada no meio do mês,
saída sem absorção, herança sem cota e auditoria da meta da loja."""
import pytest

from etl import metas

COMP = "2026-11"   # 30 dias
SEM = "— sem atribuição —"


def _config(vendedores, metas_ouro=60000.0, niveis=None, comp=COMP):
    cfg = {"daily": {
        "metas_mensais": {comp: {"Natal": {"faturamento": {
            "prata": metas_ouro * 0.85, "ouro": metas_ouro, "diamante": metas_ouro * 1.2}}}},
        "vendedores_loja": {comp: vendedores},
    }}
    if niveis is not None:
        cfg["daily"]["niveis_vendedor"] = niveis
    return cfg


NIVEIS = {"Nível 1": 1.0, "Nível 2": 1.3}
EQUIPE = {
    "A": {"loja": "Natal", "nivel": "Nível 1", "peso": 1.0, "ativo": True},
    "B": {"loja": "Natal", "nivel": "Nível 1", "peso": 1.0, "ativo": True},
    "C": {"loja": "Natal", "nivel": "Nível 2", "peso": 1.0, "ativo": True},
    "D": {"loja": "Natal", "nivel": "Nível 2", "peso": 1.0, "ativo": True},
}


def _ouro(cfg, vid, comp=COMP):
    return metas.metas_do_vendedor(cfg, vid, "Natal", comp)["faturamento"]["ouro"]


def _linhas(atrib):
    return [{"vendedor_id": v, **i} for v, i in atrib.items()]


# --- níveis -----------------------------------------------------------------

def test_peso_do_nivel_reparte_a_meta():
    cfg = _config(EQUIPE, niveis=NIVEIS)
    assert _ouro(cfg, "A") == pytest.approx(60000 / 4.6)
    assert _ouro(cfg, "C") == pytest.approx(60000 * 1.3 / 4.6)
    assert sum(_ouro(cfg, v) for v in "ABCD") == pytest.approx(60000)


def test_dado_antigo_sem_nivel_da_o_mesmo_resultado_de_antes():
    antigos = {v: {"loja": "Natal", "peso": 1, "ativo": True} for v in "AB"}
    cfg = _config(antigos)
    assert _ouro(cfg, "A") == pytest.approx(30000)


def test_jornada_multiplica_o_peso_do_nivel():
    eq = dict(EQUIPE, D={**EQUIPE["D"], "peso": 0.5})
    cfg = _config(eq, niveis=NIVEIS)
    assert _ouro(cfg, "D") == pytest.approx(60000 * 0.65 / 3.95)


def test_niveis_padrao_quando_nao_ha_cadastro():
    assert metas.niveis_vendedor({"daily": {}}) == metas.NIVEIS_VENDEDOR_PADRAO


# --- definir cotas ----------------------------------------------------------

def _definido(equipe=EQUIPE):
    cfg = _config(equipe, niveis=NIVEIS)
    cfg["daily"]["vendedores_loja"] = metas.definir_cotas(cfg, COMP, "Natal", "2026-11-01T09:00")
    return cfg


def test_definir_cotas_fecha_100_e_guarda_o_rs_para_auditoria():
    cfg = _definido()
    bloco = cfg["daily"]["vendedores_loja"][COMP]
    assert sum(i["cota"] for i in bloco.values()) == pytest.approx(1.0, abs=1e-5)
    assert bloco["C"]["meta_definida"]["ouro"] == pytest.approx(60000 * 1.3 / 4.6, rel=1e-5)
    assert bloco["C"]["meta_loja_definida"]["ouro"] == 60000
    assert bloco["C"]["origem_cota"] == metas.ORIGEM_DEFINICAO


def test_definir_sem_meta_da_loja_recusa():
    cfg = _config(EQUIPE, niveis=NIVEIS)
    cfg["daily"]["metas_mensais"] = {}
    with pytest.raises(metas.MetaDaLojaAusente):
        metas.definir_cotas(cfg, COMP, "Natal", "x")


def test_mudar_nivel_depois_de_definido_nao_muda_a_cota():
    cfg = _definido()
    antes = _ouro(cfg, "A")
    cfg["daily"]["niveis_vendedor"] = {"Nível 1": 2.0, "Nível 2": 1.3}
    assert _ouro(cfg, "A") == pytest.approx(antes)


# --- entrada no meio do mês -------------------------------------------------

def test_entrada_no_meio_do_mes_nao_mexe_em_quem_ja_estava():
    cfg = _definido()
    antes = {v: _ouro(cfg, v) for v in "ABCD"}
    atrib = cfg["daily"]["vendedores_loja"][COMP]
    linhas = _linhas(atrib) + [{"vendedor_id": "E", "loja": "Natal", "nivel": "Nível 1",
                                "peso": 1.0, "ativo": True, "inicio": 16}]
    cfg["daily"]["vendedores_loja"] = metas.aplicar_edicao_vendedores(
        cfg["daily"]["vendedores_loja"], COMP, linhas, SEM, config=cfg, agora="2026-11-16T10:00")

    for v in "ABCD":
        assert _ouro(cfg, v) == pytest.approx(antes[v], rel=1e-5)
    # 1,0 ÷ 4,6 × 15/30 da meta
    assert _ouro(cfg, "E") == pytest.approx(60000 / 4.6 * 15 / 30, rel=1e-4)
    novo = cfg["daily"]["vendedores_loja"][COMP]["E"]
    assert novo["origem_cota"] == metas.ORIGEM_ENTRADA
    assert sum(_ouro(cfg, v) for v in "ABCDE") > 60000      # soma passa de 100%


def test_entrada_sem_passar_pela_edicao_tambem_ganha_cota_de_entrada():
    cfg = _definido()
    cfg["daily"]["vendedores_loja"][COMP]["E"] = {"loja": "Natal", "nivel": "Nível 1",
                                                 "peso": 1.0, "ativo": True, "inicio": 16}
    assert _ouro(cfg, "E") == pytest.approx(60000 / 4.6 / 2, rel=1e-4)
    assert _ouro(cfg, "A") == pytest.approx(60000 / 4.6, rel=1e-4)


def test_salvar_sem_editar_preserva_as_cotas():
    cfg = _definido()
    vl = cfg["daily"]["vendedores_loja"]
    linhas = [{**l, "cota_pct": l["cota"] * 100} for l in _linhas(vl[COMP])]
    novo = metas.aplicar_edicao_vendedores(vl, COMP, linhas, SEM, config=cfg, agora="depois")
    for v in "ABCD":
        assert novo[COMP][v]["cota"] == vl[COMP][v]["cota"]
        assert novo[COMP][v]["definida_em"] == "2026-11-01T09:00"


def test_cota_digitada_vira_manual_com_rs_refeito():
    cfg = _definido()
    vl = cfg["daily"]["vendedores_loja"]
    linhas = [{**l, "cota_pct": (30.0 if l["vendedor_id"] == "A" else l["cota"] * 100)}
              for l in _linhas(vl[COMP])]
    novo = metas.aplicar_edicao_vendedores(vl, COMP, linhas, SEM, config=cfg, agora="agora")
    assert novo[COMP]["A"]["cota"] == pytest.approx(0.30)
    assert novo[COMP]["A"]["origem_cota"] == metas.ORIGEM_MANUAL
    assert novo[COMP]["A"]["meta_definida"]["ouro"] == pytest.approx(18000)
    assert novo[COMP]["B"]["cota"] == vl[COMP]["B"]["cota"]


def test_cota_digitada_em_loja_nao_definida_e_ignorada():
    cfg = _config(EQUIPE, niveis=NIVEIS)
    linhas = [{**l, "cota_pct": 50.0} for l in _linhas(EQUIPE)]
    novo = metas.aplicar_edicao_vendedores({}, COMP, linhas, SEM, config=cfg, agora="x")
    assert all("cota" not in i for i in novo[COMP].values())


# --- saída: a equipe não absorve -------------------------------------------

def test_saida_no_meio_do_mes_mantem_a_cota_e_a_equipe_nao_absorve():
    cfg = _definido()
    antes = {v: _ouro(cfg, v) for v in "ABCD"}
    vl = cfg["daily"]["vendedores_loja"]
    linhas = [{**l, "cota_pct": l["cota"] * 100, **({"fim": 10} if l["vendedor_id"] == "D" else {})}
              for l in _linhas(vl[COMP])]
    cfg["daily"]["vendedores_loja"] = metas.aplicar_edicao_vendedores(vl, COMP, linhas, SEM, config=cfg, agora="x")
    for v in "ABCD":
        assert _ouro(cfg, v) == pytest.approx(antes[v], rel=1e-5)
    assert metas.metas_do_vendedor(cfg, "D", "Natal", COMP)["fim"] == 10


# --- rateio ao vivo pondera pelos dias -------------------------------------

def test_antes_de_definir_o_rateio_pondera_os_dias_e_fecha_100():
    eq = dict(EQUIPE, E={"loja": "Natal", "nivel": "Nível 1", "peso": 1.0, "ativo": True, "inicio": 16})
    cfg = _config(eq, niveis=NIVEIS)
    assert sum(_ouro(cfg, v) for v in "ABCDE") == pytest.approx(60000)
    assert _ouro(cfg, "E") == pytest.approx(_ouro(cfg, "A") / 2)


# --- herança ----------------------------------------------------------------

def test_cota_e_janela_nao_herdam_e_quem_saiu_nao_volta():
    cfg = _definido()
    cfg["daily"]["vendedores_loja"][COMP]["D"]["fim"] = 10
    herdado = metas.atribuicao_vendedores(cfg, "2026-12")
    assert set(herdado) == {"A", "B", "C"}
    assert all(k not in i for i in herdado.values() for k in metas.CAMPOS_DO_MES)
    assert herdado["C"]["nivel"] == "Nível 2"


def test_mes_herdado_nao_conta_como_definido():
    cfg = _definido()
    cfg["daily"]["metas_mensais"]["2026-12"] = cfg["daily"]["metas_mensais"][COMP]
    m = metas.metas_do_vendedor(cfg, "A", "Natal", "2026-12")
    assert m["definida"] is False


# --- auditoria --------------------------------------------------------------

def test_meta_da_loja_corrigida_propaga_pelo_percentual_e_fica_auditada():
    cfg = _definido()
    cota_a = cfg["daily"]["vendedores_loja"][COMP]["A"]["cota"]
    cfg["daily"]["metas_mensais"][COMP]["Natal"]["faturamento"]["ouro"] = 66000.0
    assert _ouro(cfg, "A") == pytest.approx(66000 * cota_a)
    assert metas.auditoria_cotas(cfg, COMP, "Natal") == {"definida": 60000.0, "atual": 66000.0}


def test_sem_mudanca_na_meta_nao_ha_auditoria():
    assert metas.auditoria_cotas(_definido(), COMP, "Natal") is None
