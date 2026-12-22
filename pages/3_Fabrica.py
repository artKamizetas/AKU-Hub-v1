"""
Página: Simulador de Produção
Unifica PCP (sugestão por SKU) e Planejamento (rodadas, sazonalidade, projeção).

Duas altitudes da mesma metodologia order-up-to:
  • Visão Geral (estratégico): planeja o ano — cenário de rodadas, projeção de estoque.
  • Sugestão por SKU (tático): monta o pedido de UMA rodada.
O topo guarda só o que é transversal às duas; cada aba tem seu contexto.
"""

import streamlit as st
from auth import identidade_atual, e_admin

_nome, usuario, role = identidade_atual()
import plotly.express as px
import plotly.graph_objects as go
import pandas as pd

from etl.fabrica import processar_fabrica
from etl.planejamento import calcular_sazonalidade, simular_rodadas
from etl.demanda import colegios_encerrando, listar_rodadas_selecionaveis
from pedidos import builder as pedidos_builder
from pedidos.repositorio import obter_repositorio, RodadaJaCongelada

from etl.loader import carregar_config, fingerprint_config, versao_dados
from ui_carga import carregar_com_feedback, rodape_frescor
from ui_tabelas import (
    FILA, MEMORIA, EDITOR, exibir, padrao_tabela, num, brl,
    col_sku, col_produto, col_colegio, col_tamanho, col_texto,
    col_pecas, col_moeda, col_pct,
)


dados, config = carregar_com_feedback()

if not dados["validacao"]["ok"]:
    st.error("Dados inválidos. Verifique a página principal.")
    st.stop()

# =================================================================
# PROCESSAMENTO FÁBRICA (cacheado)
# =================================================================

@st.cache_data(show_spinner=False, max_entries=12)
def _processar(_dados, _config, fp_config, v_dados, mes_disparo=None, ano_disparo=None,
               ativo_crescimento=None):
    # `fp_config` SEM underscore: é o que ENTRA na cache key (os `_` ficam
    # fora). Sem ele, o resultado ficaria preso ao config antigo depois de um
    # "Salvar plano" ou de uma edição em Configurações. `v_dados` idem para a
    # releitura do Supabase (estoque/vendas novos).
    return processar_fabrica(
        _dados, _config, mes_disparo=mes_disparo, ano_disparo=ano_disparo,
        ativo_crescimento=ativo_crescimento,
    )

# Mapa SKU → Tamanho (vem de detalhes, não está no processar_fabrica)
detalhes = dados["detalhes"]
_tam = detalhes[["ID_produto", "Tamanho"]].copy()
_tam = _tam.rename(columns={"ID_produto": "_id_prod"})
_prod_map = dados["produtos"][["ID", "codigo"]].copy()
_prod_map["ID"] = _prod_map["ID"].astype(str).str.strip()
_tam["_id_prod"] = _tam["_id_prod"].astype(str).str.strip()
_tam = _tam.merge(_prod_map, left_on="_id_prod", right_on="ID", how="left")
_tam = _tam.dropna(subset=["codigo"]).drop_duplicates(subset=["codigo"])
_tam_map = _tam.set_index("codigo")["Tamanho"].to_dict()

MESES_NOME = {
    1: "Janeiro", 2: "Fevereiro", 3: "Março", 4: "Abril",
    5: "Maio", 6: "Junho", 7: "Julho", 8: "Agosto",
    9: "Setembro", 10: "Outubro", 11: "Novembro", 12: "Dezembro",
}

# Paleta — série ≠ semântico. Azul/verde (colorblind-safe) para as séries;
# vermelho reservado a alerta (ruptura). Não depende só de verde/vermelho.
COR_DEMANDA = "#4C78A8"    # azul — saída (demanda)
COR_PRODUCAO = "#59A14F"   # verde — entrada (produção)
COR_ESTOQUE = "#3E7CB1"    # azul — linha de estoque projetado
COR_ALERTA = "#D64550"     # vermelho — SÓ ruptura/negativo
COR_ALTA = "#4C78A8"       # azul — meses acima da média
COR_BAIXA = "#AEB6BD"      # cinza — meses abaixo da média

cfg_plan = config.get("planejamento", {})
cfg_fab = config.get("fabrica", {})
cfg_dem = config.get("demanda", {})

# =================================================================
# TÍTULO
# =================================================================
st.title(":material/factory: Simulador de Produção")
st.caption(
    "**Visão Geral** planeja o ano (cenário de rodadas + projeção de estoque). "
    "**Sugestão por SKU** monta o pedido de uma rodada específica."
)

_encerrando = sorted(colegios_encerrando(config))
if _encerrando:
    st.caption(f":material/block: **{', '.join(_encerrando)}** em encerramento: fora da demanda e da "
               "sugestão de produção (Configurações → Colégios e Crescimento).")

# Sazonalidade (calculada uma vez — usada na projeção e no gráfico de contexto)
sazonalidade = calcular_sazonalidade(dados, config)

# =================================================================
# CONTEXTO GLOBAL (transversal às duas abas)
# =================================================================
gc1, gc2, gc3 = st.columns([1.4, 1, 1])

with gc1:
    ativo_cresc = st.toggle(
        "Aplicar crescimento planejado (colégio×grupo)",
        value=cfg_dem.get("aplicar_crescimento_fabrica", True),
        help="Liga/desliga o fator de crescimento definido em Configurações → Colégios e Crescimento. "
             "Vale para as DUAS abas — serve para comparar o pedido com e sem crescimento.",
    )
with gc2:
    lt = cfg_plan.get("lead_time_semanas", 4)
    st.metric("Lead Time", f"{lt} semanas", help="Tempo entre disparar e receber a rodada")
with gc3:
    st.metric(
        "Nível de serviço",
        f"{cfg_dem.get('nivel_servico_alta', 99)}% / {cfg_dem.get('nivel_servico_baixa', 92)}%",
        help="Alta / baixa temporada — define o estoque de segurança",
    )

janela_alta = cfg_dem.get("janela_alta", [12, 1, 2])
st.caption(
    ":material/straighten: Dimensionamento **order-up-to**: cada rodada repõe até o nível-alvo "
    "(demanda até a próxima chegada + estoque de segurança). O tamanho **emerge da "
    "projeção de estoque** — sem % manual.  ·  Alta: "
    + ", ".join(MESES_NOME[m][:3] for m in janela_alta)
)

st.divider()

# =================================================================
# QUADRO 1: VISÃO GERAL (estratégico) — tudo delimitado num container
# =================================================================
with st.container(border=True):
    st.subheader(":material/bar_chart: Visão Geral — planejamento anual")
    # --- Contexto: sazonalidade (formato do ano) ---
    with st.expander("Sazonalidade mensal (formato histórico do ano)", icon=":material/show_chart:"):
        fig_saz = go.Figure()
        cores_saz = [COR_ALTA if p >= 1.0 else COR_BAIXA for p in sazonalidade["PesoNormalizado"]]
        fig_saz.add_trace(go.Bar(
            x=sazonalidade["NomeMes"],
            y=sazonalidade["PesoNormalizado"],
            marker_color=cores_saz,
            text=[f"{p:.2f}x" for p in sazonalidade["PesoNormalizado"]],
            textposition="outside",
            hovertemplate="<b>%{x}</b><br>Peso: %{y:.2f}x<br>Vendas: %{customdata:.0f}<extra></extra>",
            customdata=sazonalidade["Vendas"],
        ))
        fig_saz.add_hline(y=1.0, line_dash="dash", line_color="gray",
                          annotation_text="Média (1.0x)", annotation_position="top right")
        fig_saz.update_layout(height=300, yaxis_title="Peso", showlegend=False, margin=dict(t=30))
        st.plotly_chart(fig_saz, width="stretch")
        st.caption(
            f"🔵 Azul = acima da média (alta) · ⚪ Cinza = abaixo (baixa)  ·  "
            f"Período: {cfg_plan.get('periodo_historico_inicio', '?')} a {cfg_plan.get('periodo_historico_fim', '?')}"
        )

    # === Plano de rodadas — cockpit único (datas + coberturas juntos) ===
    # Datas E coberturas formam "o plano": editam-se JUNTOS aqui, onde o efeito
    # (produção migrando entre rodadas) é visível ao vivo. Preview de sessão
    # vence o salvo até "Salvar plano". Ver docs/requisitos/cobertura-alvo-rodada.md.
    _is_admin = e_admin()

    # Placeholders p/ ordenar a tela: KPIs (topo) → Calendário → Rodadas (inline).
    # O calendário é preenchido PRIMEIRO no código (define as datas da simulação),
    # mas aparece abaixo dos KPIs porque seu container foi criado depois.
    _ph_kpi = st.container()
    _ph_cal = st.container()

    # --- Calendário de disparos — multiselect de mês/ano (pills que crescem) ---
    # As datas de disparo são sempre 1º-de-mês (o motor consome em resolução de
    # mês e o cobertura_override é keyed pela data ISO), então o conjunto de opções
    # é finito: cada mês do horizonte vira uma pill selecionável. O widget guarda o
    # próprio estado (key); salvar/descartar apaga a key → resemeia do valor salvo.
    _datas_salvas = sorted({
        pd.Timestamp(str(d)).replace(day=1).strftime("%Y-%m-%d")
        for d in (cfg_plan.get("rodadas_datas") or [])
    })
    _CAL_KEY = "cal_datas_multiselect"

    # Horizonte de opções: do ano mais antigo (salvo ou atual) até atual + 2
    _ano_hoje = pd.Timestamp.now().year
    _anos_ref = [pd.Timestamp(i).year for i in _datas_salvas]
    _label_iso, _iso_label, _opcoes = {}, {}, []
    for _ano in range(min([_ano_hoje] + _anos_ref), max([_ano_hoje + 2] + _anos_ref) + 1):
        for _mes in range(1, 13):
            _iso = f"{_ano}-{_mes:02d}-01"
            _lab = f"{MESES_NOME[_mes][:3]}/{_ano}"
            _opcoes.append(_lab)
            _label_iso[_lab] = _iso
            _iso_label[_iso] = _lab

    with _ph_cal:
        st.markdown("**:material/calendar_month: Calendário de disparos**")
        st.caption(
            "Cada mês selecionado dispara uma **rodada** na tabela abaixo. Selecione "
            "os disparos deste ano E do próximo — a **última data só fecha o intervalo "
            "da penúltima** (inclua a 1ª rodada do ano seguinte). Mínimo **2**."
        )
        if _is_admin:
            _sel = st.multiselect(
                "Datas de disparo", options=_opcoes,
                default=[_iso_label[i] for i in _datas_salvas if i in _iso_label],
                key=_CAL_KEY, label_visibility="collapsed",
                placeholder="Escolha os meses de disparo…",
                help="Cada pill é uma rodada. Adicione/remova meses e a simulação "
                     "recalcula ao vivo.")
            _datas_ativas = sorted({_label_iso[l] for l in _sel})
        else:
            _datas_ativas = list(_datas_salvas)
            if _datas_ativas:
                st.caption(":material/calendar_month: " + " · ".join(_iso_label[i] for i in _datas_ativas))
            st.caption(":material/lock: Somente admin edita o calendário e as coberturas alvo.")

    datas_rodadas = _datas_ativas
    tem_rodadas = len(datas_rodadas) >= 2

    # Config efetivo p/ a simulação: datas editadas (ainda não salvas) entram aqui
    config_sim = config
    if _datas_ativas != _datas_salvas:
        config_sim = dict(config)
        config_sim["planejamento"] = {**cfg_plan, "rodadas_datas": _datas_ativas}

    # --- Cobertura alvo — preview de sessão vence o salvo (default fora do else) ---
    _cob_salvo = {str(k): float(v)
                  for k, v in (cfg_plan.get("cobertura_override") or {}).items()}
    _cob_preview = st.session_state.get("cobertura_alvo_preview")
    _cob_ativo = _cob_preview if _cob_preview is not None else _cob_salvo
    _cob_editado = _cob_ativo   # substituído pelo editor quando há rodadas

    # Flags de "plano não salvo" (preview de sessão ≠ salvo) — SEMPRE definidos
    # (fora do if/else) porque a aba "Sugestão por SKU" abaixo também os lê para
    # avisar que ela reflete o plano SALVO, não o preview em edição.
    _tem_preview_cob = (_cob_preview is not None and _cob_preview != _cob_salvo)
    _tem_preview_datas = (_datas_ativas != _datas_salvas)
    _tem_preview = _tem_preview_cob or _tem_preview_datas

    if not tem_rodadas:
        st.warning("Adicione **2+ datas** no calendário acima para simular as rodadas.")
    else:
        with st.spinner(f"Simulando {len(datas_rodadas)} rodadas…", show_time=True):
            sim = simular_rodadas(dados, config_sim, sazonalidade,
                                  cobertura_override=_cob_ativo,
                                  ativo_crescimento=ativo_cresc)

            # Simulação NATURAL (sem overrides) só quando há antecipação ativa —
            # referência p/ o planejador ver a gordura migrando entre rodadas
            sim_nat = (simular_rodadas(dados, config_sim, sazonalidade,
                                       cobertura_override={},
                                       ativo_crescimento=ativo_cresc)
                       if _cob_ativo else sim)

        # --- KPIs macro (renderizados no topo, em _ph_kpi): dois grupos ---
        # Agregados por ANO DE CHEGADA das rodadas — cada rodada contribui pro
        # seu ano. Os intervalos order-up-to são consecutivos e não se sobrepõem,
        # então somar demanda_periodo não duplica (cobre a linha do tempo inteira).
        with _ph_kpi:
            rodadas = sim["rodadas"]
            ano_atual = pd.Timestamp.now().year
            anos_plano = sorted({r["ano_chegada"] for r in rodadas})

            def _kpis(rods):
                dem = sum(r["demanda_periodo"] for r in rods)
                prod = sum(r["producao"] for r in rods)
                inv = sum(r["investimento"] for r in rods)
                custo = (inv / prod) if prod else 0.0
                cob = (prod / dem * 100) if dem else 0.0
                return dem, prod, inv, custo, cob

            def _bloco_kpis(rods):
                dem, prod, inv, custo, cob = _kpis(rods)
                k1, k2, k3, k4 = st.columns(4)
                k1.metric("Demanda", f"{num(dem)} pçs")
                k2.metric("Produção", f"{num(prod)} pçs",
                          delta=f"cobre {cob:.0f}% da demanda", delta_color="off")
                k3.metric("Investimento", brl(inv, 2))
                k4.metric("Custo Médio", f"{brl(custo, 2)}/pç")

            rodadas_ano = [r for r in rodadas if r["ano_chegada"] == ano_atual]

            st.markdown(f"**:material/calendar_month: Deste ano ({ano_atual})** — rodadas que chegam em {ano_atual}")
            if rodadas_ano:
                _bloco_kpis(rodadas_ano)
            else:
                st.caption(f"Nenhuma rodada chega em {ano_atual}.")

            span = f"{anos_plano[0]}" if len(anos_plano) <= 1 else f"{anos_plano[0]}–{anos_plano[-1]}"
            st.markdown(f"**:material/bar_chart: Total planejado ({span})** — somatório de todas as {len(rodadas)} rodadas")
            _bloco_kpis(rodadas)

            st.caption(f"Estoque líquido atual da rede (ponto de partida da projeção): "
                       f"{num(sim['totais'].get('estoque_inicial', 0))} pçs")

        # --- Resumo das rodadas (comparação de relance) ANTES do detalhe ---
        st.subheader(":material/factory: Rodadas de Produção")
        rodadas_df = pd.DataFrame(sim["rodadas"])

        # Cobertura NATURAL de cada rodada (demanda do intervalo ÷ demanda
        # anual) = piso do editor: abaixo disso o motor clampa (no-op)
        _dem_anual_rede = max(float(sim["totais"].get("demanda_anual", 0)), 1.0)
        _nat_por_iso = {
            r["data_disparo_iso"]: r["demanda_periodo"] / _dem_anual_rede
            for r in sim_nat["rodadas"]
        }

        resumo = pd.DataFrame([{
            "Rodada": r["rodada"],
            "_iso": r["data_disparo_iso"],
            "Disparo → Chegada": f"{r['nome_disparo']} → {r['nome_chegada']}/{r['ano_chegada']}",
            # arredondado aqui: o Streamlit TRUNCA na precisão da coluna
            "Demanda": round(r["demanda_periodo"]),
            "Produção": round(r["producao"]),
            "% anual": r["pct_anual"],
            "Cobertura natural": float(round(_nat_por_iso.get(r["data_disparo_iso"], 0) * 100)),
            # NaN (não None) quando NÃO há antecipação → célula VAZIA no editor.
            # None numa coluna mista viraria dtype object e o Streamlit mostraria "None".
            "Cobertura alvo": (float(round(r["cobertura_pct"] * 100))
                               if r["cobertura_pct"] > 0 else float("nan")),
            "Cobre até": pd.Timestamp(r["fim_cobertura"]).strftime("%d/%m/%y")
                         + (" ⬆" if r["cobertura_pct"] > 0 else ""),
            "Investimento": r["investimento"],
        } for _, r in rodadas_df.iterrows()])

        # Não-admin: coluna de alvo também travada (só leitura)
        _cols_ro = ["Rodada", "Disparo → Chegada", "Demanda", "Produção",
                    "% anual", "Cobertura natural", "Cobre até", "Investimento"]
        if not _is_admin:
            _cols_ro = _cols_ro + ["Cobertura alvo"]

        resumo_edit = st.data_editor(
            resumo, **padrao_tabela(EDITOR, len(resumo)), key="editor_cobertura_alvo",
            disabled=_cols_ro,
            column_config={
                "Rodada": st.column_config.NumberColumn(
                    "R", width="small",
                    help="Número da rodada de produção, em ordem no calendário. "
                         "Cada rodada é um disparo de fabricação."),
                "_iso": None,   # coluna técnica (chave do override) — oculta
                "Disparo → Chegada": st.column_config.TextColumn(
                    "Disparo → Chegada",
                    help="Quando a produção é disparada e quando as peças chegam "
                         "prontas para vender. O intervalo entre os dois é o lead "
                         "time de fabricação."),
                "Demanda": col_pecas(
                    "Demanda (pçs)", largura=None,
                    ajuda="Quantas peças o mercado deve pedir no período que esta "
                         "rodada precisa cobrir (da chegada dela até a próxima rodada "
                         "chegar). É a necessidade — não o que será fabricado."),
                "Produção": col_pecas(
                    "Produção (pçs)", largura=None,
                    ajuda="Quantas peças fabricar nesta rodada. Pode ser menor que a "
                         "demanda porque o estoque que você já tem (e o que rodadas "
                         "anteriores anteciparam) abate parte da necessidade."),
                "% anual": st.column_config.NumberColumn(
                    "% da demanda anual", format="%.0f%%",
                    help="Quanto esta rodada fabrica, comparado à demanda do ano "
                         "inteiro da rede. Mede o tamanho do lote produzido — não o "
                         "tempo que ele cobre."),
                "Cobertura natural": st.column_config.NumberColumn(
                    "Cobertura natural (%)", format="%.0f%%",
                    help="Quanto da demanda do ano esta rodada cobre sozinha, no seu "
                         "intervalo natural (da chegada dela até a próxima chegar). É "
                         "o piso: definir uma cobertura alvo abaixo deste valor não "
                         "tem efeito."),
                "Cobertura alvo": st.column_config.NumberColumn(
                    "Cobertura alvo (%) ✏️", min_value=0, max_value=100, step=1,
                    format="%.0f%%",
                    help="Antecipação deliberada: até que fatia da demanda do ano você "
                         "quer que esta rodada cubra. Deixe VAZIO para o automático "
                         "(segue o natural). Preencha só para cobrir MAIS que o natural "
                         "— a rodada estende a proteção e a SEGUINTE encolhe sozinha, "
                         "então o total do ano não muda. É um destino, não uma soma: "
                         "pôr 20% significa 'cobrir até 20%', não 'natural + 20%'. "
                         "Abaixo do natural não tem efeito."),
                "Cobre até": st.column_config.TextColumn(
                    "Cobre até 🔒",
                    help="Data em que a proteção desta rodada termina. Normalmente é "
                         "quando a próxima rodada chega; o ícone ⬆ indica que a "
                         "cobertura alvo esticou essa data para frente."),
                "Investimento": col_moeda(
                    "Investimento", casas=2,
                    ajuda="Custo de fabricar as peças desta rodada (produção × custo "
                         "unitário de cada SKU). É quanto de capital a rodada imobiliza."),
            },
        )

        # Editor → override: só entra o que fica ACIMA do natural (+1pt de folga).
        # Célula vazia = None/NaN → 0 (sem antecipação).
        _cob_editado = {}
        for _, row in resumo_edit.iterrows():
            val = row["Cobertura alvo"]
            pct = (float(val) / 100.0) if pd.notna(val) else 0.0
            nat = _nat_por_iso.get(row["_iso"], 0)
            if pct > nat + 0.01:
                _cob_editado[row["_iso"]] = round(pct, 4)

        if _cob_editado != _cob_ativo:
            st.session_state["cobertura_alvo_preview"] = _cob_editado
            st.rerun()

        if _cob_ativo:
            st.info(
                f"**Antecipação ativa em {len(_cob_ativo)} rodada(s)** — a produção "
                f"total do horizonte se conserva: o que a rodada engordada produz a mais, "
                f"a(s) seguinte(s) produz(em) a menos."
                + (" _(preview — ainda não salvo)_" if _tem_preview_cob else ""),
                icon=":material/balance:",
            )

        # --- Salvar / descartar o PLANO (datas + coberturas) — admin ---
        # Um botão só: persiste rodadas_datas + cobertura_override juntos.
        if _tem_preview:
            _mud = []
            if _tem_preview_datas:
                _mud.append("calendário de disparos")
            if _tem_preview_cob:
                _mud.append("coberturas alvo")
            st.warning(f"Alterações não salvas no plano: {' e '.join(_mud)}.",
                       icon=":material/edit_note:")
            col_s1, col_s2, _ = st.columns([1.4, 1.2, 3])
            with col_s1:
                if _is_admin and st.button("Salvar plano", icon=":material/save:", type="primary"):
                    from etl.config_store import extrair_parametros, obter_repositorio_parametros
                    try:
                        _cfg_novo = dict(config)
                        _cfg_novo["planejamento"] = dict(config.get("planejamento") or {})
                        _cfg_novo["planejamento"]["rodadas_datas"] = _datas_ativas or None
                        if _cob_editado:
                            _cfg_novo["planejamento"]["cobertura_override"] = _cob_editado
                        else:
                            _cfg_novo["planejamento"].pop("cobertura_override", None)
                        obter_repositorio_parametros().salvar(
                            extrair_parametros(_cfg_novo),
                            usuario=usuario)
                        st.session_state.pop("cobertura_alvo_preview", None)
                        st.session_state.pop(_CAL_KEY, None)   # resemeia calendário do salvo
                        # Só o cache de CONFIG — não o de dados (TTL 1 h). O clear()
                        # global levava junto a leitura do Supabase, e cada "Salvar"
                        # custava uma carga fria (~10 s) na tela seguinte.
                        carregar_config.clear()
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Falha ao salvar plano: {exc}", icon=":material/error:")
                elif not _is_admin:
                    st.caption("Somente admin pode salvar o plano.")
            with col_s2:
                if st.button("Descartar alterações", icon=":material/undo:"):
                    st.session_state.pop("cobertura_alvo_preview", None)
                    st.session_state.pop(_CAL_KEY, None)
                    st.rerun()

        st.caption("Abra cada rodada para ver **como se chega no número** (alvo − estoque útil).")
        for _, r in rodadas_df.iterrows():
            with st.expander(f"Rodada {r['rodada']} — {r['nome_disparo']} → chega {r['nome_chegada']}/{r['ano_chegada']}"):
                cols = st.columns(4)
                cols[0].metric("Demanda no período", num(r['demanda_periodo']))
                cols[1].metric("Produção", num(r['producao']), f"{r['pct_anual']:.0f}% da demanda anual",
                               delta_color="off")
                cols[2].metric("Custo médio pond.", brl(r['custo_medio_ponderado'], 2))
                cols[3].metric("Investimento", brl(r['investimento'], 2))

                st.markdown(
                    f"**Como se chega na produção:**  \n"
                    f"Alvo (demanda {num(r['demanda_periodo'])} + segurança {num(r['seguranca'])}) = **{num(r['sem_estoque'])}** "
                    f"→ (−) estoque existente útil **{num(r['abate_estoque'])}** "
                    f"→ **produção {num(r['producao'])} peças**"
                )
                st.caption(
                    "O estoque é abatido SKU a SKU (item×tamanho) — estoque no tamanho errado não abate. "
                    "Por isso o abatimento é menor que o estoque total da rede."
                )

                detalhe_col = r["detalhe_por_colegio"]
                if len(detalhe_col) > 0:
                    st.caption("Produção por colégio nesta rodada:")
                    exibir(detalhe_col, MEMORIA, {
                        "Colegio": col_colegio(),
                        "Producao": col_pecas("Produção (pçs)"),
                    })

        # --- Demanda vs Produção ---
        # Janela real de 12 meses a partir de hoje, datada (Mês/Ano) — as duas
        # séries vêm do MESMO df_est, então nada mistura anos. Rodadas com chegada
        # além dos 12 meses ficam na tabela de rodadas acima.
        st.subheader(":material/inventory_2: Demanda vs Produção — próximos 12 meses")
        df_dem = sim["demanda_mensal"]
        df_est = sim["estoque_projetado"]

        rodadas_fora = [
            r for r in sim["rodadas"]
            if pd.Timestamp(year=r["ano_chegada"], month=r["mes_chegada"], day=1)
            > df_est["Data"].max()
        ]

        fig_dem = go.Figure()
        fig_dem.add_trace(go.Bar(
            x=df_est["Rotulo"], y=df_est["Demanda"], name="Demanda",
            marker_color=COR_DEMANDA,
            text=df_est["Demanda"].apply(num), textposition="outside",
        ))
        fig_dem.add_trace(go.Bar(
            x=df_est["Rotulo"], y=df_est["Entrada"], name="Entrada (produção)",
            marker_color=COR_PRODUCAO,
            text=df_est["Entrada"].apply(lambda x: num(x) if x > 0 else ""), textposition="outside",
        ))
        fig_dem.update_layout(
            barmode="group", height=380, yaxis_title="Peças",
            legend=dict(orientation="h", yanchor="bottom", y=1.02), margin=dict(t=50),
        )
        st.plotly_chart(fig_dem, width="stretch")
        if rodadas_fora:
            nomes_fora = ", ".join(f"R{r['rodada']} ({r['nome_chegada'][:3]}/{r['ano_chegada']})"
                                   for r in rodadas_fora)
            st.caption(f":material/skip_next: Janela de 12 meses a partir de hoje. Rodada(s) além do horizonte "
                       f"— **{nomes_fora}** — não aparecem aqui; veja a tabela **Rodadas de Produção** acima.")

        # --- Curva de estoque projetado ---
        st.subheader(":material/trending_down: Projeção de Estoque — próximos 12 meses")
        fig_est = go.Figure()
        cores_est = [COR_ALERTA if e < 0 else COR_PRODUCAO for e in df_est["EstoqueFinal"]]
        fig_est.add_trace(go.Scatter(
            x=df_est["Rotulo"], y=df_est["EstoqueFinal"],
            mode="lines+markers+text", name="Estoque Final",
            line=dict(color=COR_ESTOQUE, width=3),
            marker=dict(size=10, color=cores_est, line=dict(color=COR_ESTOQUE, width=2)),
            text=[num(e) for e in df_est["EstoqueFinal"]], textposition="top center",
        ))
        fig_est.add_hline(y=0, line_dash="dash", line_color=COR_ALERTA,
                          annotation_text="⚠️ Ruptura", annotation_position="bottom right")

        # Com antecipação ativa: curva SEM override tracejada por trás —
        # o platô sobe na rodada engordada e reconverge na chegada da seguinte
        if _cob_ativo:
            df_est_nat = sim_nat["estoque_projetado"]
            fig_est.add_trace(go.Scatter(
                x=df_est_nat["Rotulo"], y=df_est_nat["EstoqueFinal"],
                mode="lines", name="Sem antecipação",
                line=dict(color="gray", width=2, dash="dash"),
            ))
        rotulos_meses = list(df_est["Rotulo"])
        for r in sim["rodadas"]:
            rotulo_disp = f"{r['nome_disparo'][:3]}/{str(r['ano_disparo'])[2:]}"
            if rotulo_disp in rotulos_meses:
                idx = rotulos_meses.index(rotulo_disp)
                fig_est.add_shape(type="line", x0=idx, x1=idx, y0=0, y1=1,
                                  xref="x", yref="paper",
                                  line=dict(color="orange", width=2, dash="dot"))
                fig_est.add_annotation(x=idx, y=1.05, xref="x", yref="paper",
                                       text=f"Disparo R{r['rodada']}", showarrow=False,
                                       font=dict(size=10, color="orange"))
        fig_est.update_layout(height=400, yaxis_title="Peças em estoque",
                              showlegend=bool(_cob_ativo), margin=dict(t=50),
                              legend=dict(orientation="h", yanchor="bottom", y=1.1))
        st.plotly_chart(fig_est, width="stretch")

        meses_ruptura = df_est[df_est["EstoqueFinal"] < 0]
        if len(meses_ruptura) > 0:
            nomes = ", ".join(meses_ruptura["Rotulo"].tolist())
            st.error(f"**Ruptura projetada** em: {nomes}. "
                     f"Considere antecipar/adicionar uma rodada ou elevar o nível de serviço.",
                     icon=":material/warning:")
        else:
            st.success("Sem ruptura projetada com esta configuração.", icon=":material/check_circle:")

        with st.expander("Tabela Detalhada — Mês a Mês", icon=":material/table_chart:"):
            df_detalhe = df_est.merge(df_dem[["Mes", "Peso"]], on="Mes")
            df_detalhe = df_detalhe[["Rotulo", "Peso", "Entrada", "Demanda", "EstoqueFinal"]]
            df_detalhe = df_detalhe.rename(columns={
                "Rotulo": "Mês", "Peso": "Sazonalidade",
                "Entrada": "Entrada (pçs)", "Demanda": "Saída (pçs)",
                "EstoqueFinal": "Estoque Final",
            })

            def _cor_estoque(val):
                if isinstance(val, (int, float)):
                    if val < 0:
                        return "background-color: #FFCDD2; color: #B71C1C"
                    elif val == 0:
                        return "background-color: #FFF9C4"
                return ""

            # Com Styler o número é formatado AQUI (pt-BR fixo), não no column_config.
            _pecas = ["Entrada (pçs)", "Saída (pçs)", "Estoque Final"]
            styled = (df_detalhe.style
                      .map(_cor_estoque, subset=["Estoque Final"])
                      .format({c: num for c in _pecas})
                      .format({"Sazonalidade": lambda v: num(v, 3)}))
            exibir(styled, MEMORIA, {
                "Mês": col_texto("Mês", largura="small"),
                "Sazonalidade": st.column_config.NumberColumn(
                    "Sazonalidade", help="Peso do mês na demanda do ano (soma = 1)."),
            })

# =================================================================
# QUADRO 2: SUGESTÃO POR SKU (tático)
# =================================================================
# Colunas: enxuta (decisão) por padrão; memória de cálculo (auditoria) sob toggle.
# Ordem de leitura: identidade → DECISÃO (sugestão, investimento) → evidência
# (a conta que leva à sugestão: demanda, alvo, projetado, estoque de hoje).
COLS_LEAN = [
    "SKU", "Produto", "Tamanho", "Colegio",
    "SugestaoProducao", "InvestimentoFabril",
    "DemandaProjetada", "EstoqueMeta", "EstoqueProjetado",
    "EstoqueRede", "Backlog",
]
COLS_FULL = [
    "SKU", "Produto", "Tamanho", "Colegio", "Grupo", "Categoria",
    "SugestaoProducao", "InvestimentoFabril",
    "VendasHist", "DemandaProjetada", "DemandaPeriodoAlta", "DemandaPeriodoBaixa",
    "EstoqueSeguranca", "EstoqueMeta", "EstoqueProjetado",
    "EstoqueRede", "Backlog", "NivelServico", "CustoUnit",
]
# O CSV mantém a ordem ANTIGA de propósito: planilha que o consome por posição
# não pode quebrar porque a tela foi reordenada.
COLS_EXPORT = [
    "SKU", "Produto", "Tamanho", "Colegio", "Grupo", "Categoria",
    "VendasHist", "EstoqueRede", "Backlog",
    "DemandaProjetada", "DemandaPeriodoAlta", "DemandaPeriodoBaixa",
    "EstoqueSeguranca", "EstoqueMeta", "EstoqueProjetado",
    "SugestaoProducao", "NivelServico", "CustoUnit", "InvestimentoFabril",
]

with st.container(border=True):
    st.subheader(":material/list_alt: Sugestão por SKU — pedido de uma rodada")

    # Esta aba lê o plano SALVO (processar_fabrica → config). Se houver
    # antecipação/calendário em PREVIEW não salvo na Visão Geral, avisa — senão o
    # planejador estranha a sugestão "não reagir". É a superfície de congelamento,
    # então reflete o plano salvo de propósito. Ver docs/requisitos/cobertura-alvo-rodada.md.
    if _tem_preview:
        _mud_sku = ((["cobertura alvo"] if _tem_preview_cob else [])
                    + (["calendário de disparos"] if _tem_preview_datas else []))
        st.warning(
            f"Há **alterações não salvas** na Visão Geral ({' e '.join(_mud_sku)}). "
            "Esta aba usa o **plano salvo** — a sugestão abaixo (e o congelamento) só "
            "refletem a antecipação depois de **Salvar plano** na Visão Geral.",
            icon=":material/warning:",
        )

    # Seletor de rodada — qual pedido de abastecimento você está montando
    rodadas_opts = listar_rodadas_selecionaveis(config)
    if rodadas_opts:
        idx = st.selectbox(
            "Pedido de qual rodada?",
            options=list(range(len(rodadas_opts))),
            format_func=lambda i: rodadas_opts[i]["label"],
            help="Cada rodada cobre da sua chegada até a rodada seguinte chegar. "
                 "A primeira opção é a rodada mais próxima de ser disparada.",
        )
        sel = rodadas_opts[idx]
        with st.spinner("Calculando sugestão da rodada…", show_time=True):
            df = _processar(dados, config, fingerprint_config(config), versao_dados(dados),
                            sel["mes_disparo"], sel["ano_disparo"], ativo_cresc)
    else:
        with st.spinner("Calculando sugestão da rodada…", show_time=True):
            df = _processar(dados, config, fingerprint_config(config), versao_dados(dados),
                            None, None, ativo_cresc)

    df["Tamanho"] = df["SKU"].map(_tam_map).fillna("")

    janela_label = df["JanelaLabel"].iloc[0] if len(df) > 0 else ""
    _cobre = janela_label.split("cobre ")[-1] if "cobre " in janela_label else "—"

    # --- Cartão de contexto único da rodada (consolida as 3 mensagens antigas) ---
    with st.container(border=True):
        cc1, cc2 = st.columns([5, 1])
        with cc1:
            st.markdown(f"**:material/inventory_2: {janela_label}**")
            st.caption(
                f"A sugestão é o **pedido desta rodada** (descontando estoque atual e backlog). "
                f"A coluna *Demanda do Período* soma o intervalo inteiro (pico **e** baixa: {_cobre}) — "
                f"por isso pode superar *Vendas Alta*, que são só os 3 meses de pico."
            )
        with cc2:
            with st.popover("Metodologia", icon=":material/info:", width="stretch"):
                cfg_c = config["fabrica"]
                janela_alta_m = cfg_dem.get("janela_alta", [12, 1, 2])
                st.markdown(
                    "- **Demanda ancorada na alta**: vendas reais da última temporada de alta "
                    f"({', '.join(MESES_NOME[m] for m in janela_alta_m)}) × crescimento; a baixa só adiciona a demanda de baixa.\n"
                    "- **Política order-up-to**: repõe até o **Estoque-Alvo** (demanda do período + segurança), "
                    "descontando o estoque projetado na chegada.\n"
                    f"- **Segurança** pelo nível de serviço: alta **{cfg_dem.get('nivel_servico_alta', 99)}%**, "
                    f"baixa **{cfg_dem.get('nivel_servico_baixa', 92)}%** · Variação {cfg_dem.get('variacao_demanda', 0.25)}.\n"
                    f"- **Crescimento aplicado:** {'sim' if ativo_cresc else 'não (comparação)'} · "
                    f"correção manual global: {cfg_c.get('correcao_manual', 0)}"
                )

    # --- KPIs ---
    skus_produzir = df[df["SugestaoProducao"] > 0]
    total_pares = skus_produzir["SugestaoProducao"].sum()
    total_investimento = skus_produzir["InvestimentoFabril"].sum()
    backlog_total = df["Backlog"].sum()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("SKUs para Produzir", len(skus_produzir))
    c2.metric("Total de Peças", num(total_pares))
    c3.metric("Investimento Fabril", brl(total_investimento, 2))
    c4.metric("Backlog (Em Carteira)", f"{num(backlog_total)} pçs",
              help="Já embutido no Est. Projetado — consome estoque antes de repor")

    # --- Filtros em uma linha ---
    f1, f2, f3, f4 = st.columns([2, 1, 1, 1.3])
    with f1:
        filtro_texto = st.text_input(":material/search: Buscar SKU ou Produto", placeholder="Digite para filtrar...")
    with f2:
        colegios = df["Colegio"].dropna().astype(str)
        colegios = colegios[colegios.ne("") & colegios.ne("nan")]
        filtro_colegio = st.multiselect(
            "Colégio", sorted(colegios.unique().tolist()),
            placeholder="Todos", help="Selecione um ou mais colégios (vazio = todos)",
        )
    with f3:
        cats = df["Categoria"].dropna().astype(str)
        cats = cats[cats.ne("") & cats.ne("nan")]
        filtro_cat = st.selectbox("Categoria", ["Todas"] + sorted(cats.unique().tolist()))
    with f4:
        filtro_exibir = st.segmented_control(
            "Exibir", ["Com produção", "Todos"], default="Com produção",
            help="'Com produção' mostra só SKUs com sugestão > 0",
        )

    df_filtrado = df.copy()
    if filtro_exibir != "Todos":
        df_filtrado = df_filtrado[df_filtrado["SugestaoProducao"] > 0]
    if filtro_colegio:
        df_filtrado = df_filtrado[df_filtrado["Colegio"].isin(filtro_colegio)]
    if filtro_cat != "Todas":
        df_filtrado = df_filtrado[df_filtrado["Categoria"] == filtro_cat]
    if filtro_texto.strip():
        termo = filtro_texto.strip().lower()
        df_filtrado = df_filtrado[
            df_filtrado["SKU"].str.lower().str.contains(termo, na=False) |
            df_filtrado["Produto"].str.lower().str.contains(termo, na=False)
        ]

    # --- Tabela: enxuta por padrão, memória de cálculo sob demanda ---
    th1, th2 = st.columns([3, 2])
    with th1:
        st.subheader("Sugestão de Produção")
    with th2:
        ver_memoria = st.toggle(
            ":material/calculate: Mostrar memória de cálculo",
            help="Revela as colunas de auditoria (Vendas Alta, alta/baixa, Segurança, NS, Custo) — "
                 "como cada número foi obtido.",
        )

    colunas_visiveis = COLS_FULL if ver_memoria else COLS_LEAN
    _column_config = {
        "SKU": col_sku(),
        # Na visão enxuta sobra largura para o nome inteiro; com a memória de
        # cálculo (19 colunas) o nome cede espaço aos números.
        "Produto": col_produto(largura="medium" if ver_memoria else "large"),
        "Tamanho": col_tamanho(),
        "Colegio": col_colegio(),
        "SugestaoProducao": col_pecas(
            "Sugestão (pçs)", largura=None,
            ajuda="Pedido = Alvo − Est. Projetado, arredondado para cima a número par"),
        "InvestimentoFabril": col_moeda("Investimento", casas=2),
        "VendasHist": col_pecas(
            "Vendas Alta",
            ajuda="Vendas da última temporada de alta (histórico cru, sem crescimento) — só os meses de pico"),
        "DemandaProjetada": col_pecas(
            "Demanda do período", casas=1, largura=None,
            ajuda=f"Demanda projetada da chegada desta rodada até a próxima chegar ({_cobre}) = 'na alta' + 'na baixa'"),
        "DemandaPeriodoAlta": col_pecas(
            "· na alta", casas=1,
            ajuda="Parcela da Demanda do Período nos meses de pico (vendas reais × crescimento)"),
        "DemandaPeriodoBaixa": col_pecas(
            "· na baixa", casas=1,
            ajuda="Parcela da Demanda do Período nos meses de baixa (demanda de baixa espalhada)"),
        "EstoqueSeguranca": col_pecas(
            "Segurança", casas=1, ajuda="Estoque de segurança pelo nível de serviço"),
        "EstoqueMeta": col_pecas(
            "Alvo", ajuda="Nível-alvo order-up-to (S) = demanda do período + segurança"),
        "EstoqueProjetado": col_pecas(
            "Est. Projetado", casas=1, largura=None,
            ajuda="Estoque projetado na chegada da rodada (já desconta consumo e chegadas anteriores). O de HOJE está em Est. Rede"),
        "EstoqueRede": col_pecas("Est. Rede", ajuda="Saldo físico em todos os depósitos hoje"),
        "Backlog": col_pecas(
            "Backlog", ajuda="Peças vendidas e ainda não entregues — já abatidas no Est. Projetado"),
        "NivelServico": col_pct("NS", ajuda="Nível de serviço aplicado (alta vs baixa)"),
        "CustoUnit": col_moeda("Custo Unit", casas=2, largura="small"),
    }

    exibir(df_filtrado[colunas_visiveis], FILA, _column_config)
    st.caption(
        f"**{len(df_filtrado)}** SKUs | "
        f"**{num(df_filtrado['SugestaoProducao'].sum())}** peças | "
        f"**{brl(df_filtrado['InvestimentoFabril'].sum(), 2)}** investimento"
    )

    # --- Top 10 por investimento (barra única — o comprimento já é o investimento) ---
    if len(skus_produzir) > 0:
        st.subheader("Top 10 SKUs — Maior Investimento Fabril")
        top10 = skus_produzir.nlargest(10, "InvestimentoFabril")
        fig_top = px.bar(
            top10, x="SKU", y="InvestimentoFabril",
            text=top10["InvestimentoFabril"].apply(brl),
            hover_data={"SugestaoProducao": True, "Colegio": True},
        )
        fig_top.update_traces(marker_color=COR_DEMANDA, textposition="outside")
        fig_top.update_layout(height=400, xaxis_tickangle=-45,
                              yaxis_title="Investimento (R$)", margin=dict(t=30))
        st.plotly_chart(fig_top, width="stretch")

    # --- Exportar (CSV sempre com a memória de cálculo completa) ---
    st.subheader("Exportar")
    df_export = df_filtrado[COLS_EXPORT].copy()
    df_export = df_export.rename(columns={
        "Produto": "Descrição", "Tamanho": "Tam", "Colegio": "Colégio",
        "VendasHist": "Vendas Alta", "EstoqueRede": "Estoque Rede",
        "DemandaProjetada": f"Demanda do Período ({_cobre})",
        "DemandaPeriodoAlta": "Demanda na alta", "DemandaPeriodoBaixa": "Demanda na baixa",
        "EstoqueSeguranca": "Estoque Segurança", "EstoqueMeta": "Alvo (S)",
        "EstoqueProjetado": "Estoque Projetado", "SugestaoProducao": "Sugestão (pçs)",
        "NivelServico": "Nível Serviço (%)", "CustoUnit": "Custo Unit (R$)",
        "InvestimentoFabril": "Investimento (R$)",
    })

    df_export["Custo Unit (R$)"] = df_export["Custo Unit (R$)"].apply(brl, casas=2)
    df_export["Investimento (R$)"] = df_export["Investimento (R$)"].apply(brl, casas=2)

    linhas_param = [
        "# Sugestão de Produção (order-up-to)",
        f"# {janela_label}",
        f"# Período histórico: {cfg_plan.get('periodo_historico_inicio')} a {cfg_plan.get('periodo_historico_fim')}",
        f"# Janela de alta: {cfg_dem.get('janela_alta')}",
        f"# Nível de serviço: alta {cfg_dem.get('nivel_servico_alta', 99)}% / baixa {cfg_dem.get('nivel_servico_baixa', 92)}% · Variação {cfg_dem.get('variacao_demanda', 0.25)}",
        f"# Crescimento aplicado: {'sim' if ativo_cresc else 'nao'}",
        "",
    ]
    csv_completo = ("\n".join(linhas_param) + df_export.to_csv(index=False, sep=";", decimal=",")).encode("utf-8")

    st.download_button(
        label="Baixar CSV (para importar no Excel/Sheets)", icon=":material/download:",
        data=csv_completo, file_name="simulador_producao.csv", mime="text/csv",
    )

    # --- Congelar rodada → Pedidos de Compra (admin only) ---
    # Gate explícito de role (mesmo padrão de 5_Configuracoes.py) — defesa em
    # profundidade além do filtro de páginas por role no app.py.
    if e_admin() and rodadas_opts:
        st.divider()
        st.subheader(":material/ac_unit: Congelar rodada → Pedidos de Compra")
        st.caption(
            "Tira um snapshot imutável do cálculo desta rodada e gera pedidos de "
            "compra em **rascunho**, agrupados por Colégio × Super Categoria. "
            "Para refazer, cancele a rodada congelada na página Pedidos de Compra."
        )
        with st.popover("Congelar rodada e gerar pedidos"):
            st.markdown(f"**{janela_label}**")
            st.caption(
                "O cálculo será refeito agora com os dados vivos e congelado "
                "como está — edições posteriores acontecem nos rascunhos."
            )
            if st.button("Confirmar congelamento", icon=":material/check_circle:", type="primary"):
                with st.spinner("Congelando rodada e gerando pedidos..."):
                    # Recalcula FRESCO (não usa o _processar cacheado: o cache
                    # pode ter ancorado now() horas atrás) e sobre o df
                    # COMPLETO — nunca o df_filtrado da tela.
                    df_fresco = processar_fabrica(
                        dados, config,
                        mes_disparo=sel["mes_disparo"], ano_disparo=sel["ano_disparo"],
                        ativo_crescimento=ativo_cresc,
                    )
                    erros = pedidos_builder.validar_pre_congelamento(df_fresco)
                    if erros:
                        st.session_state["pc_congelar_msg"] = ("error", " · ".join(erros))
                    else:
                        try:
                            snapshot = pedidos_builder.montar_snapshot_rodada(
                                df_fresco, config, sel["mes_disparo"], sel["ano_disparo"],
                                ativo_crescimento=bool(ativo_cresc), usuario=usuario,
                            )
                            grupos = pedidos_builder.agrupar_pedidos(
                                df_fresco, dados["produtos"], usuario,
                                sel["mes_disparo"], sel["ano_disparo"],
                            )
                            res = obter_repositorio().congelar_rodada(snapshot, grupos)
                            st.session_state["pc_congelar_msg"] = ("success", (
                                f"Rodada congelada: **{res['n_pedidos']} pedidos** "
                                f"({res['n_itens']} itens) gerados em rascunho."
                            ))
                        except RodadaJaCongelada as exc:
                            st.session_state["pc_congelar_msg"] = ("warning", str(exc))
                        except ValueError as exc:
                            st.session_state["pc_congelar_msg"] = ("error", str(exc))
                        except Exception as exc:
                            st.session_state["pc_congelar_msg"] = (
                                "error", f"Falha ao congelar a rodada: {exc}")

        # Resultado exibido FORA do popover (que fecha no rerun do clique)
        _msg = st.session_state.pop("pc_congelar_msg", None)
        if _msg:
            nivel, texto = _msg
            getattr(st, nivel)(texto)
            if nivel in ("success", "warning"):
                st.page_link("pages/4_Pedidos.py", label="Abrir Pedidos de Compra", icon=":material/receipt_long:")

st.divider()
rodape_frescor(dados, config)
