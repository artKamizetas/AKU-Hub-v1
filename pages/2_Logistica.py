"""
Página: Logística — Reposição de Loja

Pergunta da tela: o que o CD separa HOJE para cada loja?
Estoque-alvo por loja × SKU (etl/reposicao.py) comparado com o estoque; daqui
sai o relatório de separação impresso. Metodologia em
docs/requisitos/reposicao-loja-v2.md.
"""

import copy

import streamlit as st
from auth import e_admin, exigir_login, identidade_atual
exigir_login()
import pandas as pd

from etl import config_edicao, logistica, relatorio_separacao, reposicao
from etl.config_store import extrair_parametros, obter_repositorio_parametros
from etl.loader import carregar_config, fingerprint_config, versao_dados
from pedidos.repositorio import MigracaoPendente
from transferencias import regras as regras_transf
from transferencias.repositorio import lido_em_utc, obter_repositorio_transferencias
from ui_carga import carregar_com_feedback, rodape_frescor
from ui_seletor import seletor_com_contagem
from ui_tabelas import (
    EDITOR, FILA, MEMORIA, exibir, num, padrao_tabela,
    col_sku, col_produto, col_colegio, col_tamanho, col_texto, col_pecas, col_numero,
    col_pct, col_data,
)


dados, config = carregar_com_feedback()

if not dados["validacao"]["ok"]:
    st.error("Dados inválidos. Verifique a página principal.", icon=":material/error:")
    st.stop()


@st.cache_data(show_spinner=False, max_entries=6)
def _processar(_dados, _config, _movimentos, fp_config, dia, v_dados, fp_movimentos, encher, dias):
    # `fp_config` e `dia` SEM underscore de propósito: são o que ENTRA na cache
    # key (os `_` ficam fora). O config faz o resultado não ficar preso ao que
    # valia antes de um "Salvar"; o dia, porque o alvo olha o calendário para
    # frente — a fila de ontem não serve hoje; `v_dados`, porque o estoque
    # relido no meio do dia tem de chegar à fila (sem ela, só no dia seguinte).
    # `fp_movimentos`: gerar ou cancelar transferência muda o que está reservado.
    return logistica.processar_logistica(_dados, _config, data_hoje=dia, movimentos=_movimentos,
                                         encher=encher, cobertura_dias=dias)


def _ler_movimentos() -> tuple:
    """Reservas das transferências (nunca em cache: outra pessoa pode ter gerado uma)."""
    return obter_repositorio_transferencias().movimentos(lido_em_utc(dados.get("carregado_em")))


def _fp(movimentos) -> str:
    return repr([sorted(m.items()) for m in movimentos])


transf_ok, movimentos = True, ({}, {})
try:
    movimentos = _ler_movimentos()
except MigracaoPendente:
    transf_ok = False
except Exception as e:
    transf_ok = False
    st.warning("Não foi possível ler as transferências em curso: a fila abaixo **pode repetir** o "
               f"que já está sendo separado. ({e})", icon=":material/warning:")

hoje = pd.Timestamp.now().normalize()
params = reposicao.parametros(config)
nomes_lojas = [l["nome"] for l in config["depositos"]["lojas"]]
fase = reposicao.fase_atual(config, hoje)

st.title(":material/local_shipping: Logística — Reposição de Loja")

# =================================================================
# OBJETIVO DO LOTE — muda a conta inteira, por isso vem antes de tudo
# =================================================================
COBRIR, ENCHER = "Repor por cobertura", "Encher gavetas"
dias_config = int(params["cobertura_dias_alta" if fase == reposicao.FASE_ALTA else "cobertura_dias_baixa"])
com_gavetas = [n for n in nomes_lojas if reposicao.gavetas_da_loja(params, n) is not None]
with st.container(horizontal=True, vertical_alignment="bottom"):
    objetivo = st.segmented_control(
        "Objetivo do lote", [COBRIR, ENCHER], default=COBRIR, key="log_objetivo",
        disabled=not com_gavetas) or COBRIR
    dias = int(st.number_input(
        "Dias de cobertura", min_value=1, max_value=60, value=dias_config, step=1, width=160, key="log_dias",
        help=f"Vale só para este lote. O padrão da fase é {dias_config} e fica em Configurações → "
             "Reposição de Loja. O prazo de entrega da loja é somado a ele."))
encher = objetivo == ENCHER
params["cobertura_dias_alta"] = params["cobertura_dias_baixa"] = dias
modo_lote = (f"Encher gavetas + cobertura de {dias} dias" if encher else f"Cobertura de {dias} dias")
if encher:
    st.caption(
        f"Lota a gaveta de cada modelo de **{', '.join(com_gavetas)}** com o que o CD tem, sem passar do que a loja "
        "vende em uma alta e sem tirar o que as outras lojas precisam. O que não tem gaveta segue pela cobertura.")
else:
    st.caption("Manda o que a loja vende nesses dias, mais uma segurança. Não procura lotar as gavetas.")

# Sem spinner: leva ~0,5 s e o flash gera mais ruído do que confiança.
df = _processar(dados, config, movimentos, fingerprint_config(config),
                hoje.strftime("%Y-%m-%d"), versao_dados(dados), _fp(movimentos), encher, dias)
st.caption(
    f"**{'Alta temporada' if fase == reposicao.FASE_ALTA else 'Baixa temporada'}** · "
    + " · ".join(
        f"{n}: guarda {reposicao.janela_protecao_dias(params, fase, n)} dias de venda"
        for n in nomes_lojas)
    + f" · arara com {int(params['exposicao_minima'])} a {int(params['exposicao_maxima'])} "
    "peças por tamanho · "
    f"{hoje.strftime('%d/%m/%Y')}"
)

if len(df) == 0:
    st.info(
        "Nenhum produto a acompanhar: confira o sortimento das lojas em "
        "Configurações → Reposição de Loja.", icon=":material/info:")
    rodape_frescor(dados, config)
    st.stop()

sem_cadastro = sorted(
    df.loc[df["SortimentoOrigem"] == reposicao.ORIGEM_VENDAS, "Loja"].unique())
if sem_cadastro:
    st.warning(
        f"**{', '.join(sem_cadastro)}** sem sortimento cadastrado: os colégios foram deduzidos "
        "das vendas dos últimos 12 meses. Cadastre em Configurações → Reposição de Loja.",
        icon=":material/warning:",
    )

# =================================================================
# RECORTE: loja + filtros
# =================================================================
loja = st.segmented_control(
    "Loja", ["Todas"] + nomes_lojas, default="Todas", key="log_loja") or "Todas"

col_f1, col_f2, col_f3 = st.columns([1, 1, 2])
with col_f1:
    colegios = sorted(c for c in df["Colegio"].dropna().astype(str).unique() if c and c != "nan")
    filtro_colegio = st.selectbox("Colégio", ["Todos"] + colegios)
with col_f2:
    cats = sorted(c for c in df["Categoria"].dropna().astype(str).unique() if c and c != "nan")
    filtro_cat = st.selectbox("Categoria", ["Todas"] + cats)
with col_f3:
    filtro_texto = st.text_input(
        ":material/search: Buscar SKU ou produto", placeholder="Digite para filtrar...")

df_f = df
if loja != "Todas":
    df_f = df_f[df_f["Loja"] == loja]
if filtro_colegio != "Todos":
    df_f = df_f[df_f["Colegio"] == filtro_colegio]
if filtro_cat != "Todas":
    df_f = df_f[df_f["Categoria"] == filtro_cat]
if filtro_texto.strip():
    termo = filtro_texto.strip().lower()
    df_f = df_f[
        df_f["SKU"].str.lower().str.contains(termo, na=False, regex=False)
        | df_f["Produto"].str.lower().str.contains(termo, na=False, regex=False)
    ]

# =================================================================
# VEREDITO
# =================================================================
separar = df_f[df_f["Separar"] > 0]
em_falta = df_f[df_f["Falta"] > 0]
recolher = df_f[df_f["Acao"] == logistica.ACAO_RECOLHER]
corrigir = df_f[df_f["Acao"] == logistica.ACAO_CORRIGIR]
limitados = df_f[df_f["LimitadoPorEspaco"]]

c1, c2, c3, c4 = st.columns(4)
c1.metric("Separar agora", f"{num(separar['Separar'].sum())} pçs", f"{num(len(separar))} SKUs",
          delta_color="off", delta_arrow="off", border=True)
c2.metric("Falta no CD", f"{num(em_falta['Falta'].sum())} pçs", f"{num(len(em_falta))} SKUs",
          delta_color="off", delta_arrow="off", border=True,
          help="O que a loja precisa e o CD não tem para mandar — assunto da produção.")
c3.metric("Recolher da loja", f"{num(recolher['Excesso'].sum())} pçs", f"{num(len(recolher))} SKUs",
          delta_color="off", delta_arrow="off", border=True,
          help="Estoque que a loja não vende no horizonte configurado, ou de colégio "
               "que ela não atende.")
c4.metric("Limitados por espaço", f"{num(len(limitados))} SKUs",
          f"{num(len(corrigir))} com saldo negativo", delta_color="off", delta_arrow="off", border=True,
          help="Alvo abaixo do ideal porque o modelo ficou sem vaga de gaveta (ou a vaga "
               "encheu): dependem de reposição frequente.")

# Saldo negativo esconde reposição: o SKU sai da conta até alguém corrigir.
bloqueados = corrigir[corrigir["AlvoIdeal"] > 0]
if len(bloqueados):
    st.warning(
        f"**{num(len(bloqueados))} SKUs que a loja deveria ter estão sem sugestão** por saldo "
        "negativo na loja ou no CD. Corrija no Bling — a lista está em **Corrigir estoque**.",
        icon=":material/warning:")

def _gerar_transferencias(fila: pd.DataFrame, recolher: bool = False) -> None:
    """
    Uma transferência em rascunho por loja, com o que está na fila (e nos filtros).
    `recolher`: o caminho de volta, loja → CD, com o excesso.
    """
    try:
        # A fila pode ter alguns minutos: se alguém reservou nesse meio-tempo, não gera.
        if _fp(_ler_movimentos()) != _fp(movimentos):
            st.session_state["log_transf_msg"] = (
                "warning", "Outra transferência foi gerada ou alterada enquanto esta tela estava "
                           "aberta. A fila já foi recalculada: confira e gere de novo.")
            st.rerun()
        repo, criadas = obter_repositorio_transferencias(), []
        for loja_cfg in config["depositos"]["lojas"]:
            da_loja = fila[fila["Loja"] == loja_cfg["nome"]]
            cd = {"nome": "CD", "deposito_id": config["depositos"]["central"]["deposito_id"]}
            if recolher:
                itens, trecho = regras_transf.itens_da_fila(da_loja, "Excesso", "EstoqueLoja"), (loja_cfg, cd)
            else:
                itens, trecho = regras_transf.itens_da_fila(da_loja), (cd, loja_cfg)
            if itens:
                criadas.append(repo.criar(
                    *trecho, itens, identidade_atual()[1],
                    regras_transf.RECOLHIMENTO if recolher else regras_transf.REPOSICAO,
                    modo="" if recolher else (
                        modo_lote if loja_cfg["nome"] in com_gavetas else f"Cobertura de {dias} dias")))
    except Exception as e:
        st.error(f"Falha ao gerar a transferência: {e}. Confira em Transferências se alguma loja "
                 "já foi criada.", icon=":material/error:")
        return
    st.session_state["tr_aberta"] = criadas[0]["id"]
    st.session_state["tr_msg"] = ("success", "Criada: " + ", ".join(
        f"{regras_transf.codigo(t['numero'])} ({t['origem']} → {t['destino']})" for t in criadas) + ".")
    st.switch_page("pages/6_Transferencias.py")


if "log_transf_msg" in st.session_state:
    _nivel, _texto = st.session_state.pop("log_transf_msg")
    getattr(st, _nivel)(_texto)

if transf_ok:
    try:
        n_div = len(obter_repositorio_transferencias().listar_pendencias())
    except Exception:
        n_div = 0                        # aviso de apoio: não derruba a fila
    if n_div:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f":orange[:material/warning:] **{num(n_div)} divergência{'s' if n_div > 1 else ''} de "
                        "recebimento** esperando decisão.")
            st.page_link("pages/6_Transferencias.py", label="Resolver em Transferências",
                         icon=":material/swap_horiz:")

# =================================================================
# FILA DE TRABALHO — uma visão por vez
# =================================================================
VISOES = {
    "Separar": separar,
    "Falta no CD": em_falta,
    "Recolher": recolher,
    "Corrigir estoque": corrigir,
    "Tudo": df_f,
}
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="bottom"):
        visao = seletor_com_contagem("Fila", {v: len(f) for v, f in VISOES.items()}, "log_visao")

    fila = VISOES[visao]
    tem_transito = bool(df_f["EmTransito"].notna().any())

    if visao == "Separar":
        with st.container(horizontal=True, vertical_alignment="center"):
            pouco = max(int(params["pecas_por_atado"] or 0), 5)       # até um atado = "tem pouco"
            documento = relatorio_separacao.montar_html(separar, data=pd.Timestamp.now(), pouco=pouco)
            if transf_ok and st.button(
                    "Gerar transferência", icon=":material/swap_horiz:", type="primary",
                    disabled=len(separar) == 0,
                    help="Cria um rascunho por loja com o que está nesta fila. As peças ficam "
                         "reservadas e saem da próxima sugestão."):
                _gerar_transferencias(separar)
            if st.button("Imprimir relatório de separação", icon=":material/print:",
                         disabled=len(separar) == 0):
                st.session_state["log_imprimir"] = True
            st.download_button(
                "Baixar", data=documento, icon=":material/download:",
                file_name=f"separacao_{hoje.strftime('%Y-%m-%d')}.html", mime="text/html",
                disabled=len(separar) == 0,
                help="O mesmo relatório em arquivo — abra no navegador e imprima.")
            fechadas = int((~separar["DesfazAtado"].astype(bool)).sum())
            st.caption("O relatório segue a loja e os filtros acima, agrupado por colégio e modelo."
                       + (f" **{num(fechadas)} de {num(len(separar))}** SKUs saem sem abrir atado fechado."
                          if int(params["pecas_por_atado"] or 0) > 1 and len(separar) else ""))
        if st.session_state.pop("log_imprimir", False):
            # Iframe invisível: o documento chama a impressão do navegador ao carregar.
            st.iframe(relatorio_separacao.montar_html(
                separar, data=pd.Timestamp.now(), imprimir_ao_abrir=True, pouco=pouco), height=1)

    if visao == "Recolher" and transf_ok and len(recolher):
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("Gerar recolhimento", icon=":material/swap_horiz:", type="primary",
                         help="Cria um rascunho por loja, da loja para o CD, com o que está nesta fila."):
                _gerar_transferencias(recolher, recolher=True)
            st.caption(f"Leva **{num(recolher['Excesso'].sum())} peças** desta lista de volta ao CD. Use os filtros "
                       "acima para recolher por partes, um colégio de cada vez.")

    if len(fila) == 0:
        vazio = {
            "Separar": "Nada a separar agora: as lojas estão no alvo ou o CD não tem saldo.",
            "Falta no CD": "O CD cobre tudo o que as lojas precisam.",
            "Recolher": "Nenhum excesso nas lojas.",
            "Corrigir estoque": "Nenhum saldo negativo.",
            "Tudo": "Nenhum SKU no recorte.",
        }[visao]
        st.info(vazio, icon=":material/check_circle:")
    else:
        # Ordem de leitura: identidade → DECISÃO → evidência.
        identidade = ["SKU", "Produto", "Tamanho", "Colegio", "Loja"]
        decisao = {
            "Separar": ["Separar", "Atados", "Falta"],
            "Falta no CD": ["Falta", "Separar"],
            "Recolher": ["Excesso", "MotivoExcesso"],
            "Corrigir estoque": [],
            "Tudo": ["Acao", "Separar", "Falta", "Excesso"],
        }[visao]
        evidencia = ["EstoqueLoja", "Alvo", "EstoqueCentral"]
        if (df_f["EmTransferencia"] > 0).any():
            evidencia.insert(1, "EmTransferencia")
        if tem_transito and visao in ("Falta no CD", "Tudo"):
            evidencia += ["EmTransito", "ChegadaPrevista"]
        evidencia += ["GiroLoja"]
        # "Tudo" mantém a ordem da fila (ação mais urgente primeiro)
        ordem = {"Separar": ("Separar", False), "Falta no CD": ("Falta", False),
                 "Recolher": ("Excesso", False), "Corrigir estoque": ("EstoqueLoja", True)}
        if visao in ordem:
            fila = fila.sort_values(ordem[visao][0], ascending=ordem[visao][1], kind="stable")

        exibir(fila[identidade + decisao + evidencia], FILA, {
            "SKU": col_sku(),
            "Produto": col_produto(largura="large"),
            "Tamanho": col_tamanho(),
            "Colegio": col_colegio(),
            "Loja": col_texto("Loja", largura="small"),
            "Acao": col_texto("Ação"),
            "Separar": col_pecas("Separar (pçs)", largura=None,
                                 ajuda="O que o CD manda agora, já rateado entre as lojas."),
            "Atados": col_texto("Atados", ajuda="Como a quantidade sai da prateleira do CD. Arredonda "
                                                "para fechar o atado quando cabe na loja e ela vende."),
            "Falta": col_pecas("Falta (pçs)", largura=None,
                               ajuda="O que a loja precisa e o CD não tem."),
            "Excesso": col_pecas("Recolher (pçs)", largura=None),
            "MotivoExcesso": col_texto("Motivo"),
            "EstoqueLoja": col_pecas("Est. loja"),
            "Alvo": col_pecas("Alvo", ajuda="Quanto a loja deveria ter deste tamanho."),
            "EmTransferencia": col_pecas("A caminho", ajuda="Já em transferência para a loja."),
            "EstoqueCentral": col_pecas("Est. CD", ajuda="Já descontado o que está reservado em "
                                                         "transferências."),
            "EmTransito": col_pecas("Em trânsito", ajuda="Já comprado, ainda não chegou ao CD."),
            "ChegadaPrevista": col_data("Chegada"),
            "GiroLoja": col_numero("Giro (pçs/dia)", casas=2, largura="small",
                                   ajuda="Venda recente da loja. Só indicador: não entra no alvo."),
        })
        if visao == "Corrigir estoque":
            st.caption(
                "Saldo negativo na loja ou no CD é erro de lançamento no Bling. Enquanto não "
                "for corrigido, o SKU fica sem sugestão.")

# =================================================================
# APOIO — espaço e memória de cálculo
# =================================================================
def _salvar_mapa(nome_loja: str, modelos: list) -> None:
    """Grava os modelos com gaveta da loja (app.parametros, via config_store)."""
    carregar_config.clear()                       # relê o vigente: não sobrescrever outra edição
    cfg = copy.deepcopy(carregar_config())
    rep = cfg.setdefault("reposicao", {})
    rep["mapa_gavetas"] = {**(rep.get("mapa_gavetas") or {}), nome_loja: modelos}
    try:
        obter_repositorio_parametros().salvar(extrair_parametros(cfg), usuario=identidade_atual()[1])
    except Exception as e:
        st.error(f"Falha ao salvar o mapa no Supabase: {e}", icon=":material/error:")
        return
    carregar_config.clear()
    st.session_state["log_mapa_ok"] = nome_loja
    st.session_state["log_mapa_rev"] = st.session_state.get("log_mapa_rev", 0) + 1
    st.session_state.pop(f"log_mapa_sugestao_{nome_loja}", None)
    st.rerun()


def _painel_gavetas(nome_loja: str) -> None:
    mapa = logistica.mapa_de_gavetas(
        df, nome_loja, params, logistica.modelos_encerrando(dados, config))
    confirmado = reposicao.mapa_confirmado(params, nome_loja)
    cadastradas = reposicao.gavetas_da_loja(params, nome_loja)
    com = mapa[mapa["TemGaveta"]]
    usadas, capacidade = float(com["Vagas"].sum()), int(com["Capacidade"].sum())
    guardadas = int(com["NaGaveta"].sum())
    st.markdown(
        f"**{nome_loja}** · {num(usadas, 0 if usadas == int(usadas) else 1)} de {num(cadastradas)} "
        f"gavetas com dono · {num(len(com))} modelos · {num(guardadas)} de {num(capacidade)} peças "
        f"guardadas hoje ({num(guardadas / capacidade * 100 if capacidade else 0)}%) · "
        f"{num((com['Situacao'] == logistica.SIT_SEM_CD).sum())} modelos aguardando o CD")
    if confirmado is None:
        st.info("Mapa sugerido pelo sistema, ainda não confirmado. Revise e salve para ele valer "
                "o ano todo.", icon=":material/info:")

    admin = e_admin()
    if admin and st.session_state.get(f"log_mapa_sugestao_{nome_loja}"):
        mapa["TemGaveta"] = mapa["Sugerido"]       # base trocada: a `key` abaixo muda junto
    colunas = ["Modelo", "Produto", "Colegio", "TemGaveta", "Vaga", "DemandaAlta",
               "NaGaveta", "Capacidade", "Situacao", "Separar", "Falta"]
    config_colunas = {
        "Modelo": col_sku("Modelo"),
        "Produto": col_produto(),
        "Colegio": col_colegio(),
        "TemGaveta": st.column_config.CheckboxColumn(
            "Gaveta", width="small", help="Marcado = a gaveta é deste modelo, mesmo vazia."),
        "Vaga": col_texto("Vaga", largura="small"),
        "DemandaAlta": col_pecas("Venda na alta", ajuda="Peças previstas para a alta inteira nesta "
                                                         "loja. É o que decide quem ganha gaveta."),
        "NaGaveta": col_pecas("Além da arara hoje", largura=None,
                              ajuda="Peças da loja além da arara, até o que cabe na gaveta."),
        "Capacidade": col_pecas("Cabem"),
        "Situacao": col_texto("Situação"),
        "Separar": col_pecas("Separar"),
        "Falta": col_pecas("Falta no CD"),
    }
    if admin:
        visivel = mapa[colunas].round({"DemandaAlta": 0})
        editado = st.data_editor(
            visivel, column_config=config_colunas,
            disabled=[c for c in colunas if c != "TemGaveta"],
            **padrao_tabela(EDITOR, len(mapa)),
            key=f"log_mapa_ed_{nome_loja}_{st.session_state.get('log_mapa_rev', 0)}",
        )
        linhas = mapa.assign(TemGaveta=editado["TemGaveta"].astype(bool)).to_dict("records")
        modelos, usadas_ed = config_edicao.aplicar_edicao_mapa(linhas)
        cabe = usadas_ed <= cadastradas
        mudou = confirmado is None or set(modelos) != confirmado
        texto = (f"{num(usadas_ed, 0 if usadas_ed == int(usadas_ed) else 1)} de "
                 f"{num(cadastradas)} gavetas marcadas")
        if not cabe:
            st.error(f"{texto}: desmarque algum modelo para salvar.", icon=":material/error:")
        else:
            st.caption(texto + (" · alterações não salvas" if mudou else ""))
    else:
        exibir(com[colunas], MEMORIA, config_colunas)

    with st.container(horizontal=True, vertical_alignment="center"):
        if admin and st.button("Salvar mapa", icon=":material/save:", type="primary",
                               key=f"log_mapa_salvar_{nome_loja}", disabled=not (cabe and mudou)):
            _salvar_mapa(nome_loja, modelos)
        if admin and confirmado is not None and st.button(
                "Refazer pela venda da alta", icon=":material/autorenew:",
                key=f"log_mapa_refazer_{nome_loja}",
                help="Remarca as gavetas pelos modelos que mais vendem na alta. Só vale depois de salvar."):
            st.session_state[f"log_mapa_sugestao_{nome_loja}"] = True
            st.session_state["log_mapa_rev"] = st.session_state.get("log_mapa_rev", 0) + 1
            st.rerun()
        if st.button("Imprimir mapa", icon=":material/print:", key=f"log_mapa_imprimir_{nome_loja}",
                     disabled=len(com) == 0,
                     help="Lista por colégio para a loja arrumar e etiquetar. Imprime o mapa salvo."):
            st.iframe(relatorio_separacao.montar_mapa_html(
                com, nome_loja, imprimir_ao_abrir=True), height=1)


if st.session_state.pop("log_mapa_ok", None):
    st.toast("Mapa de gavetas salvo.", icon=":material/check_circle:")

with st.expander("Gavetas — mapa da loja", icon=":material/shelves:", key="log_exp_gavetas"):
    st.caption(
        "Cada modelo tem uma vaga, e as vagas são de quem mais vende na alta — não dependem do CD "
        "nem do mês. A gaveta continua reservada mesmo vazia. Produto novo não tem venda na última "
        "alta: marque à mão. Os filtros de colégio e categoria não valem aqui.")
    for n in (nomes_lojas if loja == "Todas" else [loja]):
        if reposicao.gavetas_da_loja(params, n) is None:
            st.caption(f"**{n}**: sem gavetas cadastradas — o alvo não tem limite de espaço.")
        else:
            _painel_gavetas(n)

with st.expander("Memória de cálculo — como o alvo foi formado", icon=":material/calculate:"):
    st.caption(
        "**Alvo ideal** = demanda da loja na janela + segurança, nunca abaixo da exposição. "
        "**Demanda da janela** = venda da última alta × crescimento × participação da loja, "
        "nos dias da janela a partir de hoje. **Segurança** = Fator de Serviço × "
        "√(demanda × PA). **Alvo** = o ideal que coube na arara e na vaga de gaveta do modelo."
        + (" Em **Encher gavetas**, o alvo ainda sobe até lotar a vaga, com o que sobra no CD." if encher else "")
    )
    memoria = df_f[df_f["EmSortimento"]].copy()
    memoria["Participacao"] = memoria["Participacao"] * 100
    exibir(memoria.sort_values("AlvoIdeal", ascending=False)[[
        "SKU", "Produto", "Loja", "Alvo", "AlvoIdeal", "DemandaJanela", "JanelaDias",
        "Seguranca", "PA", "NivelServico", "Participacao", "TaxaCresc", "Gavetas",
    ]], MEMORIA, {
        "SKU": col_sku(),
        "Produto": col_produto(),
        "Loja": col_texto("Loja", largura="small"),
        "Alvo": col_pecas("Alvo"),
        "AlvoIdeal": col_pecas("Alvo ideal"),
        "DemandaJanela": col_numero("Demanda da janela", casas=2, largura="small"),
        "JanelaDias": col_pecas("Janela (dias)"),
        "Seguranca": col_numero("Segurança", casas=2, largura="small"),
        "PA": col_numero("PA (pçs/atend.)", casas=1, largura="small"),
        "NivelServico": col_pct("Nível de serviço"),
        "Participacao": col_pct("Participação da loja", casas=1,
                                ajuda="Fatia da loja na venda do SKU na última alta. "
                                      "A venda institucional não entra em loja nenhuma."),
        "TaxaCresc": col_numero("Crescimento (×)", casas=2, largura="small"),
        "Gavetas": col_numero("Gavetas do modelo", casas=1, largura="small"),
    })

st.divider()
rodape_frescor(dados, config)
