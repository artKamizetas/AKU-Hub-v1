"""
Página: Dashboard Comercial (Daily) — Metas Escalonadas

Dois regimes temporais, deliberadamente separados (antes se misturavam sem
aviso, e a leitura saía errada):
  · COMPETÊNCIA (mês/ano) rege o bloco de metas — permite reabrir meses fechados
  · PERÍODO rege a análise do período (histórico diário, rankings). O padrão é
    "Mês da competência" — trocar o mês das metas leva a análise junto.
  · A fila de pedidos (em aberto / andamento / pronto) é a foto de AGORA:
    não segue nenhum dos dois.

Ritmo, projeção e média diária contam DIAS DE LOJA (sem domingo nem feriado;
calendário em etl/metas.py). Dividir pelos dias de calendário prometia um
R$/dia até 40% menor que o necessário (dez/2026).

Metas Prata/Ouro/Diamante por loja em Faturamento e PA; meta do vendedor é
rateada da loja. Regra em etl/metas.py, dados em etl/daily.py.
Spec: docs/requisitos/metas-escalonadas.md
"""

import streamlit as st
from auth import exigir_login
exigir_login()
import plotly.graph_objects as go
from streamlit.errors import StreamlitPageNotFoundError
from plotly.subplots import make_subplots
import pandas as pd
from datetime import timedelta, date

from etl.daily import indicadores_pa, processar_daily
from etl import logistica
from etl import metas
from etl.loader import fingerprint_config, versao_dados
from auth import identidade_atual, paginas_do_role
from ui_carga import (
    MINUTOS_RELEITURA_ALTA, MINUTOS_RELEITURA_BAIXA,
    botao_atualizar, carregar_com_feedback, rodape_frescor,
)
from ui_tabelas import (
    PLACAR, exibir, brl as _brl, num as _num,
    FILA, col_texto, col_colegio, col_numero, col_pecas, col_moeda, col_progresso,
    col_pct, col_variacao, col_data, col_produto, col_tamanho,
)


# =================================================================
# CONSTANTES VISUAIS
# =================================================================
# As três faixas são uma escala ORDINAL (prata < ouro < diamante), não
# identidades — por isso rampa neutra sequencial (padrão do bullet chart),
# não três matizes categóricas. A identidade do nível vem do emoji 🥈🥇💎
# (codificação secundária), nunca da cor sozinha.
FAIXA_PRATA = "rgba(148, 163, 184, 0.18)"
FAIXA_OURO = "rgba(148, 163, 184, 0.34)"
FAIXA_DIAMANTE = "rgba(148, 163, 184, 0.52)"
COR_REALIZADO = "#1976D2"      # primária do tema (.streamlit/config.toml)
COR_MARCADOR = "#D4A017"
CINZA_REF = "rgba(148, 163, 184, 0.75)"
# Cor por LOJA é identidade: fixa pela ordem do cadastro, nunca pela seleção —
# desmarcar Natal não pode repintar Mossoró de azul. Par azul/laranja validado
# para daltonismo (ΔE 25,8); o laranja tem contraste baixo com o fundo, por
# isso o gráfico sempre leva legenda e o valor no hover.
PALETA_LOJAS = ["#1976D2", "#F47230", "#00B894", "#F2A600"]
COR_ANO_ANTERIOR = "#475569"
# Rampa sequencial de UM matiz (claro = pouco, escuro = muito) para o mapa
# colégio × vendedor.
ESCALA_CALOR = [[0, "#F5F9FE"], [0.35, "#9DC8F7"], [0.7, "#338CED"], [1, "#0F4A96"]]
# Semáforo da projeção do vendedor: a cor É a informação, mas sempre vem com
# o nível escrito ao lado (nunca só a bolinha).
SEMAFORO_PROJECAO = {"Diamante": "🟢", "Ouro": "🟢", "Prata": "🟡"}

EMOJI_NIVEL = {"Prata": "🥈", "Ouro": "🥇", "Diamante": "💎"}
MESES_NOME = {
    1: "Janeiro", 2: "Fevereiro", 3: "Março", 4: "Abril", 5: "Maio", 6: "Junho",
    7: "Julho", 8: "Agosto", 9: "Setembro", 10: "Outubro", 11: "Novembro", 12: "Dezembro",
}


def _pt(fig):
    """Separadores pt-BR nos números do Plotly (10.000 / 2,35). Os formatos
    `,.0f` dos hovertemplates seguem iguais — o Plotly troca os símbolos."""
    fig.update_layout(separators=",.")
    return fig


def _badge_nivel(nivel) -> str:
    """'🥇 Ouro' ou '— Sem nível'. Nunca depende só de cor."""
    if not nivel or (isinstance(nivel, float) and pd.isna(nivel)):
        return "— Sem nível"
    return f"{EMOJI_NIVEL.get(nivel, '')} {nivel}".strip()


def _brl_md(v, casas: int = 0) -> str:
    """R$ para texto MARKDOWN: com dois "R$" na mesma linha o Streamlit lê o
    trecho entre os cifrões como fórmula (LaTeX) e embaralha a linha."""
    # Espaço inquebrável: "R$" não fica no fim de uma linha e o número na outra.
    return _brl(v, casas).replace("R$ ", "R\\$\u00a0")


def _metas_da_linha(row, prefixo: str):
    """Reconstrói {prata,ouro,diamante} das colunas do DataFrame; None se a
    loja não tem meta na competência (NaN nas colunas numéricas)."""
    vals = {}
    for n in ("prata", "ouro", "diamante"):
        v = row.get(f"{prefixo} {n.capitalize()}")
        vals[n] = None if (v is None or pd.isna(v)) else float(v)
    return vals if vals.get("ouro") is not None else None


dados, config = carregar_com_feedback()

if not dados["validacao"]["ok"]:
    st.error("Dados inválidos. Verifique a página principal.")
    st.stop()

COR_LOJA = {l["nome"]: PALETA_LOJAS[i % len(PALETA_LOJAS)]
            for i, l in enumerate(config["depositos"]["lojas"])}

# Título + frescor + atualização forçada na MESMA linha: no Daily o dado do dia
# é a informação principal, e na alta (~25 pedidos/h) quem está na loja quer
# ver a venda de agora sem rolar até o rodapé. O botão relê para todo mundo.
with st.container(horizontal=True, vertical_alignment="center"):
    st.title(":material/trending_up: Daily — Acompanhamento Comercial")
    if dados.get("carregado_em") is not None:
        st.caption(f"Dados das {dados['carregado_em']:%H:%M}", width="content")
    botao_atualizar("daily_atualizar", "Atualizar agora", width="content",
                    help=f"Relê as vendas do Bling agora (~15 s). Sem clicar, a releitura "
                         f"é automática: a cada {MINUTOS_RELEITURA_ALTA} min na alta e "
                         f"{MINUTOS_RELEITURA_BAIXA} min na baixa.")

# =================================================================
# FILTROS
# =================================================================
hoje = date.today()

with st.container(border=True):
    col_c, col_l, col_col = st.columns([1.2, 1.4, 1])

    with col_c:
        # Competência: 24 meses para trás + o mês corrente (permite revisar
        # meses fechados, que a versão anterior travava em now()).
        opcoes_comp = []
        cursor = pd.Timestamp(hoje.year, hoje.month, 1)
        for i in range(24):
            d = cursor - pd.DateOffset(months=i)
            opcoes_comp.append(metas.chave_competencia(d.year, d.month))
        competencia = st.selectbox(
            ":material/target: Competência (metas)", opcoes_comp, index=0,
            format_func=lambda c: f"{MESES_NOME[int(c[5:7])]}/{c[:4]}",
            help="Mês de referência das metas. Meses fechados podem ser revisados.",
        )

    # Lojas ativas no Bling — compara por ID (mais confiável que nome)
    lojas_ativas_ids = set(
        str(row["ID"]).strip()
        for _, row in dados["lojas"].iterrows()
        if str(row.get("Situacao", "0")).strip() in ("1", "Ativo", "ativo", "ATIVO")
    )
    lojas_config_ativas = [
        l for l in config["depositos"]["lojas"] if str(l["loja_id"]) in lojas_ativas_ids
    ]
    if not lojas_config_ativas:
        lojas_config_ativas = list(config["depositos"]["lojas"])
    nomes_lojas = [l["nome"] for l in lojas_config_ativas]

    with col_l:
        lojas_selecionadas = st.pills(
            ":material/store: Lojas", nomes_lojas, selection_mode="multi",
            default=nomes_lojas, key="daily_lojas",
        )

    with col_col:
        # Colégios vêm do cadastro (já normalizado pelo de-para), não das
        # vendas — assim a lista não muda a cada troca de filtro.
        from etl.demanda import aplicar_alias_colegio
        _marcas = (
            aplicar_alias_colegio(dados["detalhes"], config)["Marca_sku"]
            .fillna("").astype(str).str.strip()
        )
        colegios_disp = sorted(
            c for c in _marcas.unique() if c and c.lower() != "nan" and c != "Sem Colégio"
        )
        colegio_selecionado = st.selectbox(
            ":material/school: Colégio", ["Todos"] + colegios_disp, index=0, key="daily_colegio",
            help="Filtra a análise do período. Metas, ritmo, vendedores e o bloco Colégios "
                 "são sempre da loja inteira — o colégio escolhido aparece destacado.",
        )

    # Período da análise: no topo, junto dos outros filtros, e por padrão
    # amarrado à competência (antes ficava no meio da página em "Este Mês" e
    # não acompanhava a troca de competência).
    _ano_c, _mes_c = int(competencia[:4]), int(competencia[5:7])
    _ini_comp = date(_ano_c, _mes_c, 1)
    _fim_comp = min(date(_ano_c, _mes_c, pd.Timestamp(_ano_c, _mes_c, 1).days_in_month), hoje)
    PERIODOS = {
        "Mês da competência": (_ini_comp, _fim_comp),
        "Esta semana": (hoje - timedelta(days=hoje.weekday()), hoje),
        "Últimos 30 dias": (hoje - timedelta(days=30), hoje),
        "Últimos 90 dias": (hoje - timedelta(days=90), hoje),
        "Personalizado": None,
    }
    col_p1, col_p2, col_p3 = st.columns([1.2, 1.4, 1])
    with col_p1:
        periodo_nome = st.selectbox(
            ":material/date_range: Período (análise)", list(PERIODOS.keys()), index=0,
            key="daily_periodo",
            help="Rege o histórico diário e os rankings. Metas seguem a competência.",
        )
    if periodo_nome == "Personalizado":
        with col_p2:
            data_inicio, data_fim = _ini_comp, _fim_comp
            _intervalo = st.date_input("De / até", value=(_ini_comp, _fim_comp),
                                       format="DD/MM/YYYY", key="daily_intervalo")
            if isinstance(_intervalo, (tuple, list)) and len(_intervalo) == 2:
                data_inicio, data_fim = _intervalo
    else:
        data_inicio, data_fim = PERIODOS[periodo_nome]
        with col_p2:
            st.caption(f"**De** {data_inicio:%d/%m/%Y} **até** {data_fim:%d/%m/%Y}")

if not lojas_selecionadas:
    st.warning("Selecione pelo menos 1 loja para ver os dados.")
    st.stop()

# =================================================================
# PROCESSAMENTO
# =================================================================
ano_c, mes_c = int(competencia[:4]), int(competencia[5:7])
rotulo_comp = f"{MESES_NOME[mes_c]}/{ano_c}"


@st.cache_data(show_spinner=False, max_entries=6)
def _processar_daily(_dados, _config, competencia, fp_config, v_dados):
    """Cacheado por competência: sem isso, trocar o mês — ou QUALQUER rerun de
    widget da página — recalculava 5 s do zero, em silêncio. `fp_config` sem
    underscore é o que carrega a versão do config para dentro da cache key;
    `v_dados`, a versão da leitura do Supabase (sem ela as vendas do dia
    ficavam congeladas na primeira carga do processo)."""
    return processar_daily(_dados, _config, competencia=competencia)


with st.spinner(f"Recalculando metas de {rotulo_comp}…", show_time=True):
    df_detalhado, df_metas_loja, df_metas_vendedor = _processar_daily(
        dados, config, competencia, fingerprint_config(config), versao_dados(dados))

situacoes_venda = config["daily"]["situacoes_venda"]

df_loja_base = df_detalhado[df_detalhado["LojaConfig"].isin(lojas_selecionadas)].copy()
df_loja = df_loja_base
if colegio_selecionado != "Todos":
    df_loja = df_loja[df_loja["Colegio"] == colegio_selecionado]

# Metas: só as lojas selecionadas (a linha TOTAL do ETL cobre TODAS as lojas,
# então o agregado da seleção é recomposto aqui pelo mesmo motor puro).
metas_sel = df_metas_loja[df_metas_loja["Loja"].isin(lojas_selecionadas)].copy()
if len(metas_sel) == 0:
    st.warning("Sem dados de meta para as lojas selecionadas.")
    st.stop()

agg_fat = metas.agregar_faturamento([
    {"vendido": r["Vendido"], "metas": _metas_da_linha(r, "Meta")}
    for _, r in metas_sel.iterrows()
])
agg_pa = metas.agregar_pa([
    {"pecas": r["Pecas"], "pedidos": r["Pedidos"], "metas": _metas_da_linha(r, "PA Meta")}
    for _, r in metas_sel.iterrows()
])

dias_no_mes = pd.Timestamp(ano_c, mes_c, 1).days_in_month
eh_mes_corrente = (ano_c, mes_c) == (hoje.year, hoje.month)
dia_atual = hoje.day if eh_mes_corrente else dias_no_mes

# Dias de LOJA (sem domingo/feriado) das lojas selecionadas: feriado municipal
# de uma loja vale meio dia quando as duas estão na tela.
calendarios_sel = [metas.calendario_da_loja(config, l) for l in lojas_selecionadas]
pesos_mes = metas.pesos_do_mes(ano_c, mes_c, calendarios_sel)
dias_dec, dias_tot = metas.dias_de_loja_no_mes(ano_c, mes_c, dia_atual, calendarios_sel)

resumo_fat = metas.resumo_faturamento(agg_fat["vendido"], agg_fat["metas"], dias_dec, dias_tot)
resumo_pa = metas.resumo_pa(agg_pa["pecas"], agg_pa["pedidos"], agg_pa["metas"])

label_lojas = " + ".join(lojas_selecionadas) if len(lojas_selecionadas) <= 2 else f"{len(lojas_selecionadas)} lojas"

# =================================================================
# REUNIÃO DO DIA — a pauta dos 5 minutos de abertura (só no mês corrente)
# Ontem contra a meta do dia, quem se destacou, quem está a um dia bom de
# subir de nível e quanto cada um precisa hoje. Sempre a loja inteira (não
# segue colégio nem período).
# =================================================================
_DIAS_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
if eh_mes_corrente:
    # "Ontem" = último dia de LOJA antes de hoje (na segunda, é o sábado).
    ontem = next((d for d in (hoje - timedelta(days=k) for k in range(1, 15))
                  if metas.peso_do_dia(d, calendarios_sel) > 0), hoje - timedelta(days=1))
    _sit = df_loja_base["id_situacao"].isin(situacoes_venda)
    _v_ontem = df_loja_base[_sit & (df_loja_base["Data"].dt.date == ontem)]
    _fat_ontem = float(_v_ontem["Valor"].sum())
    _ped_ontem = _v_ontem["ID_pedido"].nunique()
    _meta_ontem = (agg_fat["metas"]["ouro"] * metas.peso_do_dia(ontem, calendarios_sel) / dias_tot
                   if agg_fat["metas"] and dias_tot and (ontem.year, ontem.month) == (ano_c, mes_c)
                   else None)

    _vend_hoje = df_metas_vendedor[df_metas_vendedor["Loja"].isin(lojas_selecionadas)].copy()
    # Venda de ontem do vendedor em qualquer loja ("venda é venda").
    _v_ontem_rede = df_detalhado[df_detalhado["id_situacao"].isin(situacoes_venda)
                                 & (df_detalhado["Data"].dt.date == ontem)]
    _vend_hoje["Ontem"] = _vend_hoje["VendedorID"].map(
        _v_ontem_rede.groupby("VendedorID")["Valor"].sum()).fillna(0.0)
    _vend_hoje["Media Dia"] = _vend_hoje["Vendido"] / dias_dec if dias_dec else 0.0

    with st.container(border=True):
        st.markdown(f"**:material/groups: Reunião do dia — {_DIAS_SEMANA[hoje.weekday()]}, "
                    f"{hoje:%d/%m}**")
        r1, r2, r3 = st.columns([1, 1.2, 1.4], gap="medium")
        with r1:
            st.metric(
                f"Ontem ({_DIAS_SEMANA[ontem.weekday()]}, {ontem:%d/%m})", _brl(_fat_ontem),
                delta=(f"{(_fat_ontem / _meta_ontem - 1) * 100:+.0f}% vs meta 🥇 do dia "
                       f"({_brl(_meta_ontem)})" if _meta_ontem else None),
                help="Meta 🥇 do dia = meta Ouro do mês ÷ dias de loja do mês.",
            )
            st.caption(f"**{_ped_ontem}** pedidos · PA "
                       f"**{_num(_v_ontem['Qtd Peças'].sum() / _ped_ontem, 2) if _ped_ontem else '—'}**")
        with r2:
            st.markdown("**Destaques de ontem**")
            _top = _vend_hoje[_vend_hoje["Ontem"] > 0].nlargest(3, "Ontem")
            if len(_top) == 0:
                st.caption("Nenhuma venda registrada ontem.")
            for i, (_, r) in enumerate(_top.iterrows()):
                st.markdown(f"{('🥇', '🥈', '🥉')[i]} {r['Vendedor']} — {_brl_md(r['Ontem'])}")
        with r3:
            st.markdown("**A um dia bom de subir de nível**")
            _perto = _vend_hoje[(_vend_hoje["Proximo Nivel"] != "") & (_vend_hoje["Falta Proximo"] > 0)
                                & (_vend_hoje["Falta Proximo"] <= _vend_hoje["Media Dia"])]
            _perto = _perto.assign(_r=_perto["Falta Proximo"] / _perto["Media Dia"]).sort_values("_r")
            if len(_perto) == 0:
                st.caption("Ninguém a menos de um dia de venda do próximo nível.")
            for _, r in _perto.head(5).iterrows():
                st.markdown(f"{r['Vendedor']} — falta {_brl_md(r['Falta Proximo'])} para "
                            f"{_badge_nivel(r['Proximo Nivel'])}")
            if len(_perto):
                st.caption("Falta menor que a média diária do vendedor no mês.")

        with st.expander("Quanto cada um precisa hoje", icon=":material/checklist:"):
            _tab = _vend_hoje[_vend_hoje["Proximo Nivel"] != ""].assign(
                Para=lambda d: d["Proximo Nivel"].map(_badge_nivel))
            _tab = _tab.sort_values("Ritmo Necessario", ascending=False, na_position="last")
            exibir(
                _tab[["Vendedor", "Ritmo Necessario", "Para", "Falta Proximo", "Ontem", "Media Dia"]],
                PLACAR,
                {
                    "Ritmo Necessario": col_moeda(
                        "Precisa hoje", ajuda="Falta para o próximo nível ÷ dias de loja que "
                                              "restam na janela dele no mês."),
                    "Para": col_texto("Para"),
                    "Falta Proximo": col_moeda("Falta no mês"),
                    "Ontem": col_moeda("Vendeu ontem"),
                    "Media Dia": col_moeda("Média por dia"),
                },
            )

# =================================================================
# BLOCO 1 — METAS (competência)
# =================================================================
st.subheader(f":material/target: Metas — {rotulo_comp}")

origens = set(metas_sel["Origem Meta"])
if "ausente" in origens:
    faltantes = metas_sel[metas_sel["Origem Meta"] == "ausente"]["Loja"].tolist()
    st.warning(
        f"Sem meta cadastrada em {rotulo_comp} para: **{', '.join(faltantes)}**. "
        "Cadastre em *Configurações → Comercial* — o realizado abaixo continua correto.",
        icon=":material/warning:",
    )
elif "estimada" in origens:
    st.info(
        "Usando meta **estimada** do formato antigo (valor único como Ouro). "
        "Cadastre as metas do mês em *Configurações → Comercial* para o número real.",
        icon=":material/info:",
    )

if not eh_mes_corrente:
    st.caption(f":material/calendar_month: Mês fechado — a projeção é igual ao realizado (não há mais dias a percorrer).")

k1, k2, k3, k4 = st.columns(4)
with k1:
    st.metric(":material/payments: Vendido no mês", _brl(resumo_fat["vendido"]),
              delta=f"{_num(agg_pa['pedidos'])} pedidos · {_num(agg_pa['pecas'])} peças",
              delta_color="off")
with k2:
    st.metric(":material/military_tech: Nível conquistado", _badge_nivel(resumo_fat["nivel"]),
              delta=f"PA {_num(resumo_pa['pa'], 2)} · {_badge_nivel(resumo_pa['nivel'])}",
              delta_color="off")
with k3:
    if resumo_fat["proximo_nivel"]:
        ritmo = resumo_fat["ritmo_necessario"]
        st.metric(f":material/target: Falta p/ {resumo_fat['proximo_nivel']}", _brl(resumo_fat["falta"]),
                  delta=(f"{_brl(ritmo)}/dia nos {_num(resumo_fat['dias_restantes'], 0)} dias de loja restantes"
                         if ritmo else "sem dias restantes"),
                  delta_color="off")
    else:
        st.metric(":material/target: Falta", "—",
                  delta="Diamante batido" if resumo_fat["nivel"] else "sem meta",
                  delta_color="off")
with k4:
    st.metric(":material/query_stats: Projeção do mês", _brl(resumo_fat["run_rate"]),
              delta=f"fecharia em {_badge_nivel(resumo_fat['nivel_projetado'])}",
              delta_color="off",
              help=f"Média por dia de loja ({_num(dias_dec, 0)} decorridos, contando hoje) × "
                   f"{_num(dias_tot, 0)} dias de loja do mês. Domingo e feriado não contam.")


def _bullet(fig, rotulo, valor, metas_d, indice, total, formato="brl"):
    """Uma linha de bullet chart: faixas ordinais no fundo, barra do realizado,
    marcador no próximo nível a conquistar."""
    if not metas_d or metas_d.get("ouro") is None:
        return
    p = metas_d.get("prata") or 0
    o = metas_d.get("ouro") or 0
    d = metas_d.get("diamante") or o
    eixo_max = max(d * 1.12, valor * 1.06, o * 1.2)
    cls = metas.classificar_nivel(valor, metas_d)
    marcador = cls["proximo_valor"] or d

    altura = 1 / total
    y0 = 1 - (indice + 1) * altura + altura * 0.18
    y1 = 1 - indice * altura - altura * 0.18

    fig.add_trace(go.Indicator(
        mode="number+gauge",
        value=valor,
        number=({"prefix": "R$ ", "valueformat": ",.0f"} if formato == "brl"
                else {"valueformat": ".2f"}),
        title={"text": f"<b>{rotulo}</b>", "font": {"size": 13}},
        gauge={
            "shape": "bullet",
            "axis": {"range": [0, eixo_max], "tickfont": {"size": 10}},
            "bgcolor": "rgba(0,0,0,0)",
            "borderwidth": 0,
            "steps": [
                {"range": [0, p], "color": FAIXA_PRATA},
                {"range": [p, o], "color": FAIXA_OURO},
                {"range": [o, d], "color": FAIXA_DIAMANTE},
            ],
            "bar": {"color": COR_REALIZADO, "thickness": 0.42},
            "threshold": {"line": {"color": COR_MARCADOR, "width": 3},
                          "thickness": 0.82, "value": marcador},
        },
        domain={"x": [0.28, 0.96], "y": [max(y0, 0), min(y1, 1)]},
    ))


mostrar_total = len(lojas_selecionadas) > 1

col_b1, col_b2 = st.columns(2)

with col_b1:
    st.markdown("**Faturamento**")
    n_fat = len(metas_sel) + (1 if mostrar_total else 0)
    fig_fat = go.Figure()
    for i, (_, r) in enumerate(metas_sel.iterrows()):
        _bullet(fig_fat, r["Loja"], r["Vendido"], _metas_da_linha(r, "Meta"), i, n_fat)
    if mostrar_total:
        _bullet(fig_fat, "TOTAL", resumo_fat["vendido"], agg_fat["metas"], n_fat - 1, n_fat)
    if len(fig_fat.data) == 0:
        st.info("Sem meta de faturamento cadastrada para o período.")
    else:
        _pt(fig_fat).update_layout(height=90 * n_fat + 30, margin=dict(t=25, b=20, l=10, r=20))
        st.plotly_chart(fig_fat, width="stretch")
        st.caption("Faixas = 🥈 Prata · 🥇 Ouro · 💎 Diamante (mais escuro = mais alto). "
                   "Barra azul = realizado · traço dourado = próximo nível.")

with col_b2:
    st.markdown("**PA — Peças por Atendimento**")
    n_pa = len(metas_sel) + (1 if mostrar_total else 0)
    fig_pa = go.Figure()
    for i, (_, r) in enumerate(metas_sel.iterrows()):
        _bullet(fig_pa, r["Loja"], r["PA"], _metas_da_linha(r, "PA Meta"), i, n_pa, formato="num")
    if mostrar_total:
        _bullet(fig_pa, "TOTAL", resumo_pa["pa"], agg_pa["metas"], n_pa - 1, n_pa, formato="num")
    if len(fig_pa.data) == 0:
        st.info("Sem meta de PA cadastrada para o período.")
    else:
        _pt(fig_pa).update_layout(height=90 * n_pa + 30, margin=dict(t=25, b=20, l=10, r=20))
        st.plotly_chart(fig_pa, width="stretch")
        st.caption("PA agregado é Σpeças ÷ Σpedidos (média ponderada), não a média dos PAs das lojas.")

# -----------------------------------------------------------------
# Ritmo do mês — acumulado realizado vs metas acumuladas
# -----------------------------------------------------------------
st.markdown("**:material/show_chart: Ritmo do mês**")

vendas_comp = df_loja_base[
    (df_loja_base["Data"].dt.year == ano_c)
    & (df_loja_base["Data"].dt.month == mes_c)
    & (df_loja_base["id_situacao"].isin(situacoes_venda))
]

if agg_fat["metas"] and len(vendas_comp) > 0:
    diario_comp = (
        vendas_comp.groupby(vendas_comp["Data"].dt.day)["Valor"].sum()
        .reindex(range(1, dias_no_mes + 1), fill_value=0.0)
    )
    acumulado = diario_comp.cumsum()
    # Realizado só até hoje no mês corrente (senão a curva "cai" para o platô)
    dias_plot = list(range(1, dia_atual + 1))
    acumulado_plot = acumulado.loc[dias_plot]

    fig_ritmo = go.Figure()
    # Meta acumulada por DIA DE LOJA: fica plana no domingo/feriado (antes era
    # uma reta, que cobrava venda de dia fechado).
    _acum_pesos, _soma = [], 0.0
    for _p in pesos_mes:
        _soma += _p
        _acum_pesos.append(_soma)
    _tot_pesos = _soma or 1.0
    for nome, chave, cor_dash in (
        ("💎 Diamante", "diamante", "rgba(148,163,184,0.95)"),
        ("🥇 Ouro", "ouro", "rgba(148,163,184,0.75)"),
        ("🥈 Prata", "prata", "rgba(148,163,184,0.55)"),
    ):
        alvo = agg_fat["metas"].get(chave)
        if not alvo:
            continue
        fig_ritmo.add_trace(go.Scatter(
            x=list(range(1, dias_no_mes + 1)),
            y=[alvo * _acum_pesos[dia - 1] / _tot_pesos for dia in range(1, dias_no_mes + 1)],
            name=nome, mode="lines",
            line=dict(color=cor_dash, width=2, dash="dash"),
            hovertemplate=f"{nome} até o dia %{{x}}<br>R$ %{{y:,.0f}}<extra></extra>",
        ))
    fig_ritmo.add_trace(go.Scatter(
        x=dias_plot, y=acumulado_plot.values,
        name="Realizado", mode="lines",
        line=dict(color=COR_REALIZADO, width=3),
        fill="tozeroy", fillcolor="rgba(25, 118, 210, 0.12)",
        hovertemplate="Dia %{x}<br>Acumulado: R$ %{y:,.0f}<extra></extra>",
    ))
    _pt(fig_ritmo).update_layout(
        height=320, hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        xaxis=dict(title="Dia do mês", dtick=2),
        yaxis=dict(title="Acumulado (R$)"),
        margin=dict(t=40, b=40),
    )
    st.plotly_chart(fig_ritmo, width="stretch")
    st.caption(
        "As linhas tracejadas são o ritmo necessário para cada nível, distribuído pelos "
        "dias de loja (ficam planas no domingo e no feriado). Acima da linha = no ritmo daquele nível."
    )
elif not agg_fat["metas"]:
    st.info("Cadastre as metas do mês para ver a curva de ritmo.")
else:
    st.info(f"Sem vendas registradas em {rotulo_comp}.")

# -----------------------------------------------------------------
# Detalhe por loja
# -----------------------------------------------------------------
with st.expander(f"Detalhe por loja — {rotulo_comp}", expanded=False,
                 icon=":material/list_alt:"):
    det_loja = metas_sel.copy()
    det_loja["Nível"] = det_loja["Nivel"].map(lambda v: _badge_nivel(v))
    det_loja["PA Nível"] = det_loja["PA Nivel"].map(lambda v: _badge_nivel(v))
    cols = ["Loja", "Vendido", "Meta Prata", "Meta Ouro", "Meta Diamante", "Nível",
            "Falta Proximo", "Run Rate", "PA", "PA Meta Ouro", "PA Nível", "Pecas", "Pedidos"]
    exibir(det_loja[cols], PLACAR, {
        "Vendido": col_moeda("Vendido"),
        "Meta Prata": col_moeda("🥈 Prata"),
        "Meta Ouro": col_moeda("🥇 Ouro"),
        "Meta Diamante": col_moeda("💎 Diamante"),
        "Falta Proximo": col_moeda("Falta p/ próximo"),
        "Run Rate": col_moeda("Projeção"),
        "PA": col_numero("PA", casas=2, largura="small"),
        "PA Meta Ouro": col_numero("PA 🥇", casas=2, largura="small"),
        "Pecas": col_pecas("Peças"),
        "Pedidos": col_pecas("Pedidos"),
    })

# -----------------------------------------------------------------
# Histórico de atingimento — os 12 meses até a competência
# Barato: uma passada de groupby no df_detalhado (que já tem TODOS os
# pedidos), nunca um processar_daily por mês.
# -----------------------------------------------------------------
with st.expander("Histórico de atingimento (12 meses)", expanded=False,
                 icon=":material/calendar_month:"):
    # Loja INTEIRA, de propósito: a meta é da loja. Com o filtro de colégio,
    # o realizado de um colégio contra a meta da loja punha todo mês abaixo do Prata.
    _vendas_hist = df_loja_base[df_loja_base["id_situacao"].isin(situacoes_venda)]
    if colegio_selecionado != "Todos":
        st.caption(":material/info: Mostra a loja inteira — a meta não é por colégio.")
    _realizado_hist = {}
    if len(_vendas_hist) > 0:
        _h = _vendas_hist.copy()
        _h["_comp"] = _h["Data"].dt.strftime("%Y-%m")
        for (_c, _l), _g in _h.groupby(["_comp", "LojaConfig"]):
            _realizado_hist[(_c, _l)] = {
                "vendido": float(_g["Valor"].sum()),
                "pecas": float(_g["Qtd Peças"].sum()),
                "pedidos": float(_g["Pedido"].nunique()),
            }

    _comps = metas.competencias_anteriores(competencia, 12)
    _hist = metas.historico_atingimento(config, lojas_selecionadas, _realizado_hist, _comps)

    _n_config = sum(1 for x in _hist if x["origem"] == "configurada")
    if _n_config == 0:
        st.info(
            "Nenhum mês desta janela tem meta **cadastrada** — as linhas viriam do "
            "valor legado (meta única, sem competência), que é a mesma em todos os "
            "meses e não serve de histórico. Cadastre em *Configurações → "
            "Comercial* e este painel se preenche sozinho."
        )
    else:
        if _n_config < len(_hist):
            st.caption(
                f":material/info: {_n_config} de {len(_hist)} meses têm meta cadastrada; nos demais "
                "a linha vem do valor legado estimado — compare com ressalva."
            )
        _fig_h = go.Figure()
        _rot = [f"{MESES_NOME[int(c[5:7])][:3]}/{c[2:4]}" for c in _comps]

        # Barra em cor única + emoji do nível como rótulo: a identidade do
        # nível é a codificação secundária (emoji), nunca a cor sozinha —
        # mesma regra do bullet chart acima.
        _fig_h.add_trace(go.Bar(
            x=_rot,
            y=[x["vendido"] for x in _hist],
            name="Realizado",
            marker_color=COR_REALIZADO,
            text=[EMOJI_NIVEL.get(x["nivel"], "") for x in _hist],
            textposition="outside",
            customdata=[[_badge_nivel(x["nivel"]) if x["tem_meta"] else "sem meta cadastrada",
                         x["pa"], x["pedidos"]] for x in _hist],
            hovertemplate=("<b>%{x}</b><br>Faturamento: R$ %{y:,.0f}<br>"
                           "Nível: %{customdata[0]}<br>PA: %{customdata[1]:.2f}"
                           "<extra></extra>"),
        ))
        # Metas na rampa neutra sequencial (mais escuro = nível mais alto)
        for _n, _cor in (("prata", FAIXA_PRATA), ("ouro", FAIXA_OURO),
                         ("diamante", FAIXA_DIAMANTE)):
            _fig_h.add_trace(go.Scatter(
                x=_rot,
                y=[(x["metas"] or {}).get(_n) for x in _hist],
                name=_n.capitalize(), mode="lines",
                line=dict(color=CINZA_REF, width=1.5,
                          dash={"prata": "dot", "ouro": "dash", "diamante": "solid"}[_n]),
                opacity={"prata": 0.45, "ouro": 0.7, "diamante": 1.0}[_n],
                connectgaps=False,
                hovertemplate=f"{_n.capitalize()}: R$ %{{y:,.0f}}<extra></extra>",
            ))
        _pt(_fig_h).update_layout(
            height=300, margin=dict(t=30, b=30, l=10, r=10),
            hovermode="x unified", yaxis_title="Faturamento (R$)",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5),
        )
        st.plotly_chart(_fig_h, width="stretch")

        _n_batidos = sum(1 for x in _hist if x["nivel"])
        _n_com_meta = sum(1 for x in _hist if x["tem_meta"])
        st.caption(
            f"**{_n_batidos}** de **{_n_com_meta}** mês(es) com meta cadastrada atingiram "
            "ao menos o Prata. Barra sem emoji = abaixo do Prata ou sem meta; "
            "falha na linha = mês sem meta cadastrada (lacuna, não zero)."
        )

# =================================================================
# BLOCO 2 — VENDEDORES (competência)
# =================================================================
st.subheader(f":material/person: Vendedores — {rotulo_comp}")

vend_sel = df_metas_vendedor[df_metas_vendedor["Loja"].isin(lojas_selecionadas)].copy()
# Sem atribuição: o realizado vem das vendas NAS lojas selecionadas (o
# df_metas_vendedor soma todas as lojas e o aviso ignorava o filtro de loja).
_ids_sem = set(df_metas_vendedor.loc[df_metas_vendedor["Loja"] == "Sem atribuição", "VendedorID"])
sem_atribuicao = (
    vendas_comp[vendas_comp["VendedorID"].isin(_ids_sem)]
    .groupby("Vendedor")["Valor"].sum()
)
sem_atribuicao = sem_atribuicao[sem_atribuicao > 0]

# Vendas da competência na REDE inteira: o realizado do vendedor é o dele em
# qualquer loja ("venda é venda"), o mesmo que o df_metas_vendedor soma.
vendas_comp_rede = df_detalhado[
    (df_detalhado["Data"].dt.year == ano_c)
    & (df_detalhado["Data"].dt.month == mes_c)
    & (df_detalhado["id_situacao"].isin(situacoes_venda))
]
_ref_loja = metas_sel.set_index("Loja")[["PA", "Ticket Medio"]].to_dict("index")
# PA na prática: % de pedidos de 1 peça e % que levou conjunto (cima + baixo).
# Na loja (as lojas da tela) e por vendedor (na rede, "venda é venda").
_pa_loja = indicadores_pa(vendas_comp)
_pa_vend = indicadores_pa(vendas_comp_rede, por="VendedorID")


def _card_vendedor(r):
    """Um vendedor de relance: quanto vendeu (com as vendas de cada dia de loja
    no mini gráfico), onde está na meta, se o ritmo fecha o mês, o que falta por
    dia, e como PA/ticket se comparam com a loja dele."""
    loja_v = r["Loja"]
    cal_v = [metas.calendario_da_loja(config, loja_v)]
    dias_v = [date(ano_c, mes_c, d) for d in range(1, dia_atual + 1)
              if metas.peso_do_dia(date(ano_c, mes_c, d), cal_v) > 0]
    vend_v = vendas_comp_rede[vendas_comp_rede["VendedorID"] == r["VendedorID"]]
    por_dia = vend_v.groupby(vend_v["Data"].dt.date)["Valor"].sum()
    serie = [float(por_dia.get(d, 0.0)) for d in dias_v]

    with st.container(border=True):
        _sub = " · ".join(x for x in (loja_v, r["Nivel Vendedor"]) if x)
        _nivel = f" · {_badge_nivel(r['Nivel'])}" if r["Nivel"] else ""
        st.markdown(f"**{r['Vendedor']}**{_nivel}  \n:gray[{_sub}]")
        st.metric("Vendido no mês", _brl(r["Vendido"]),
                  chart_data=serie if any(serie) else None, chart_type="bar",
                  help="Barras: venda de cada dia de loja do mês até hoje.")

        meta_ouro = r["Meta Ouro"]
        if pd.isna(meta_ouro) or not meta_ouro:
            st.caption("Sem meta nesta competência.")
        else:
            pct = r["Vendido"] / meta_ouro
            st.progress(min(pct, 1.0),
                        text=f"{pct * 100:.0f}% da meta 🥇 Ouro ({_brl(meta_ouro)})")
            if not eh_mes_corrente:
                st.markdown(f"Fechou o mês em **{_badge_nivel(r['Nivel'])}**")
            else:
                proj = r["Nivel Projetado"]
                _sinal = SEMAFORO_PROJECAO.get(proj, "🔴")
                st.markdown(
                    f"{_sinal} No ritmo atual fecharia em **{_badge_nivel(proj)}** "
                    f"({_brl_md(r['Run Rate'])})" if proj else
                    f"🔴 No ritmo atual não chega à 🥈 Prata ({_brl_md(r['Run Rate'])})")
                if r["Proximo Nivel"]:
                    _por_dia = ("" if pd.isna(r["Ritmo Necessario"]) else
                                f" · **{_brl_md(r['Ritmo Necessario'])}** por dia de loja")
                    st.markdown(f"Falta **{_brl_md(r['Falta Proximo'])}** para "
                                f"{_badge_nivel(r['Proximo Nivel'])}{_por_dia}")
                else:
                    st.markdown("💎 Diamante batido")

        ref = _ref_loja.get(loja_v, {})
        st.caption(
            f"PA **{_num(r['PA'], 2)}** (loja {_num(ref.get('PA'), 2)}) · "
            f"ticket **{_brl_md(r['Ticket Medio'])}** (loja {_brl_md(ref.get('Ticket Medio'))}) · "
            f"**{_num(r['Pedidos'])}** pedidos"
        )
        if r["VendedorID"] in _pa_vend.index and len(_pa_loja):
            _pv, _pl = _pa_vend.loc[r["VendedorID"]], _pa_loja.iloc[0]
            st.caption(
                f"1 peça **{_pv['% 1 peça']:.0f}%** dos pedidos (loja {_pl['% 1 peça']:.0f}%) · "
                f"conjunto **{_pv['% conjunto']:.0f}%** (loja {_pl['% conjunto']:.0f}%)")
        tot_v = vend_v["Valor"].sum()
        if tot_v > 0:
            top_c = vend_v.groupby("Colegio")["Valor"].sum().sort_values(ascending=False).head(3)
            st.caption(":material/school: " + " · ".join(
                f"{c} {v / tot_v * 100:.0f}%" for c, v in top_c.items()))


def _mapa_colegio_vendedor(vend_sel):
    """Onde está a venda de cada vendedor: linha = vendedor, coluna = colégio,
    célula = % da venda DELE naquele colégio (cada linha soma 100%). O hover
    compara com a equipe: índice 1,8 = vende proporcionalmente quase o dobro
    desse colégio que o conjunto dos vendedores da tela."""
    base = vendas_comp_rede[vendas_comp_rede["VendedorID"].isin(set(vend_sel["VendedorID"]))]
    if len(base) == 0:
        st.info("Sem vendas dos vendedores da tela nesta competência.")
        return
    top = base.groupby("Colegio")["Valor"].sum().sort_values(ascending=False)
    top_cols = list(top.index[:10])
    base = base.assign(ColegioMapa=base["Colegio"].where(base["Colegio"].isin(top_cols), "Outros"))
    colunas = top_cols + (["Outros"] if (base["ColegioMapa"] == "Outros").any() else [])
    valor = base.pivot_table(index="Vendedor", columns="ColegioMapa", values="Valor",
                             aggfunc="sum", fill_value=0).reindex(columns=colunas, fill_value=0)
    pedidos = base.pivot_table(index="Vendedor", columns="ColegioMapa", values="ID_pedido",
                               aggfunc="nunique", fill_value=0).reindex(
        index=valor.index, columns=colunas, fill_value=0)
    ordem = [v for v in vend_sel["Vendedor"] if v in valor.index]   # mesma ordem dos cards
    valor, pedidos = valor.loc[ordem], pedidos.loc[ordem]

    share = valor.div(valor.sum(axis=1).replace(0, pd.NA), axis=0).fillna(0) * 100
    share_equipe = valor.sum(axis=0) / valor.values.sum() * 100
    indice = share.div(share_equipe.replace(0, pd.NA), axis=1).fillna(0)

    custom = [[[_brl(valor.iat[i, j]), int(pedidos.iat[i, j]), _num(indice.iat[i, j], 1)]
               for j in range(len(colunas))] for i in range(len(ordem))]
    fig = go.Figure(go.Heatmap(
        z=share.values, x=colunas, y=ordem, colorscale=ESCALA_CALOR, zmin=0,
        text=[[(f"{v:.0f}%" if v >= 0.5 else "") for v in linha] for linha in share.values],
        texttemplate="%{text}", customdata=custom, xgap=2, ygap=2,
        colorbar=dict(title="% da venda<br>do vendedor", ticksuffix="%"),
        hovertemplate=("<b>%{y}</b> · %{x}<br>%{z:.0f}% da venda dele (%{customdata[0]}, "
                       "%{customdata[1]} pedidos)<br>Índice vs equipe: %{customdata[2]}×"
                       "<extra></extra>"),
    ))
    _pt(fig).update_layout(
        height=max(240, 44 * len(ordem) + 90),
        xaxis=dict(title="", side="top"), yaxis=dict(title="", autorange="reversed"),
        margin=dict(t=60, b=10, l=10, r=10),
    )
    st.plotly_chart(fig, width="stretch")
    st.caption(
        "Cada linha soma 100%: onde está a venda de cada vendedor no mês. Passe o mouse para "
        "o **índice vs equipe** — acima de 1 o vendedor vende proporcionalmente mais daquele "
        "colégio que a equipe; é onde ele é forte. Pedido com mais de um colégio conta no "
        "colégio da maior parte das peças (mesma regra do bloco Colégios)."
    )


if len(vend_sel) == 0:
    st.info(
        "Nenhum vendedor atribuído às lojas selecionadas nesta competência. "
        "Configure em *Configurações → Comercial → Vendedores por loja*."
    )
else:
    vend_sel["% da Meta"] = vend_sel.apply(
        lambda r: (r["Vendido"] / r["Meta Ouro"] * 100) if pd.notna(r["Meta Ouro"]) and r["Meta Ouro"] else None,
        axis=1,
    )
    vend_sel["Nível"] = vend_sel["Nivel"].map(lambda v: _badge_nivel(v))
    vend_sel["PA Nível"] = vend_sel["PA Nivel"].map(lambda v: _badge_nivel(v))
    vend_sel["Projetado"] = vend_sel["Nivel Projetado"].map(lambda v: _badge_nivel(v))
    vend_sel["Pct 1 Peca"] = vend_sel["VendedorID"].map(_pa_vend["% 1 peça"])
    vend_sel["Pct Conjunto"] = vend_sel["VendedorID"].map(_pa_vend["% conjunto"])
    # Ordem pelo % da meta, não pelo vendido: as cotas são diferentes, e o
    # vendido favorecia quem tem a cota maior.
    vend_sel = vend_sel.sort_values(["% da Meta", "Vendido"], ascending=False, na_position="last")

    # Cards = cada vendedor por inteiro (a conversa individual); Tabela =
    # todos lado a lado (a comparação). Mesma ordem nos dois.
    visao_vend = st.segmented_control(
        "Visão dos vendedores", ["Cards", "Tabela"], default="Cards",
        format_func={"Cards": ":material/view_module: Cards",
                     "Tabela": ":material/table: Tabela"}.get,
        key="daily_vend_visao", label_visibility="collapsed",
    ) or "Cards"

    if visao_vend == "Cards":
        _por_linha = 3
        for i in range(0, len(vend_sel), _por_linha):
            for col, (_, r) in zip(st.columns(_por_linha),
                                   vend_sel.iloc[i:i + _por_linha].iterrows()):
                with col:
                    _card_vendedor(r)
    else:
        # Ordem de leitura: quem é → como está na meta → o que precisa fazer → os números que explicam.
        exibir(
            vend_sel[["Vendedor", "Loja", "Nível", "% da Meta", "Falta Proximo", "Ritmo Necessario",
                      "Run Rate", "Projetado", "Vendido", "Meta Ouro", "PA", "PA Meta Ouro", "PA Nível",
                      "Pct 1 Peca", "Pct Conjunto", "Pecas", "Pedidos", "Ticket Medio"]],
            PLACAR,
            {
                "% da Meta": col_progresso("% da meta Ouro", maximo=120),
                "Falta Proximo": col_moeda("Falta p/ próximo"),
                "Ritmo Necessario": col_moeda(
                    "Por dia", ajuda="Quanto precisa vender por dia de loja, até o fim da janela "
                                     "dele no mês, para chegar ao próximo nível."),
                "Run Rate": col_moeda(
                    "Projeção", ajuda="Média por dia de loja trabalhado × dias de loja da janela dele."),
                "Projetado": col_texto("Fecharia em"),
                "Vendido": col_moeda("Vendido"),
                "Meta Ouro": col_moeda(
                    "Meta 🥇 Ouro", ajuda="Cota do vendedor × meta da loja (cota pelo peso do nível)."),
                "PA": col_numero("PA", casas=2, largura="small"),
                "PA Meta Ouro": col_numero("PA 🥇", casas=2, largura="small"),
                "Pct 1 Peca": col_pct("1 peça", ajuda="% dos pedidos com uma peça só."),
                "Pct Conjunto": col_pct(
                    "Conjunto", ajuda="% dos pedidos que levaram peça de cima (camiseta, polo, "
                                      "regata, moletom) E de baixo (calça, calção, short, "
                                      "short-saia, legging)."),
                "Pecas": col_pecas("Peças"),
                "Pedidos": col_pecas("Pedidos"),
                "Ticket Medio": col_moeda("Ticket médio", casas=2),
            },
        )
    _n_def = int(vend_sel["Cota Definida"].fillna(False).astype(bool).sum())
    _regra = ("cotas **definidas** para o mês (quem entra depois ganha a sua sem mudar a dos outros)"
              if _n_def == len(vend_sel) else
              "cota = peso do nível × jornada × dias ÷ soma da equipe (ainda não definida — muda se a equipe mudar)"
              if _n_def == 0 else "parte das lojas com cotas definidas, parte em rateio ao vivo")
    st.caption(
        f"**{len(vend_sel)}** vendedor(es) · meta individual = cota × meta da loja — {_regra}. "
        "PA não se rateia: a meta de PA do vendedor é a mesma da loja."
    )
    if len(_pa_loja):
        _pl = _pa_loja.iloc[0]
        st.caption(
            f":material/lightbulb: **PA na prática** (loja, no mês): **{_pl['% conjunto']:.0f}%** dos "
            f"pedidos levam o conjunto (cima + baixo), **{_pl['% só cima'] + _pl['% só baixo']:.0f}%** "
            f"só uma das metades e **{_pl['% 1 peça']:.0f}%** saem com uma peça só. Oferecer a outra "
            "metade do uniforme é a alavanca de PA que se treina — compare cada vendedor nos cards."
        )
    with st.expander("Em que colégio cada vendedor vende", expanded=False,
                     icon=":material/grid_on:"):
        _mapa_colegio_vendedor(vend_sel)

if len(sem_atribuicao) > 0:
    st.caption(
        f":orange[:material/warning:] **{len(sem_atribuicao)}** vendedor(es) venderam em {rotulo_comp} sem atribuição de loja "
        f"({_brl(sem_atribuicao.sum())}: {', '.join(sem_atribuicao.index)}) — não entram em nenhuma meta. "
        "Atribua em *Configurações → Comercial → Vendedores por loja*."
    )

# =================================================================
# BLOCO 3 — COLÉGIOS (competência)
# =================================================================
st.subheader(f":material/school: Colégios — {rotulo_comp}")

if len(vendas_comp) > 0:
    por_colegio = (
        vendas_comp.groupby("Colegio")
        .agg(Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"), Pedidos=("ID_pedido", "nunique"))
        .reset_index()
    )
    # Ano anterior: os MESMOS dias da semana, 52 semanas antes (364 dias),
    # até o mesmo ponto do mês — comparar mês parcial com mês cheio enganaria.
    # Colégio que vendeu lá e nada agora entra com 0 (escola perdida?).
    _ini_c, _fim_c = date(ano_c, mes_c, 1), date(ano_c, mes_c, dia_atual)
    _ini_a, _fim_a = _ini_c - timedelta(days=364), _fim_c - timedelta(days=364)
    _ant_c = df_loja_base[
        df_loja_base["id_situacao"].isin(situacoes_venda)
        & (df_loja_base["Data"].dt.date >= _ini_a) & (df_loja_base["Data"].dt.date <= _fim_a)
    ].groupby("Colegio")["Valor"].sum()
    por_colegio = por_colegio.set_index("Colegio").reindex(
        por_colegio["Colegio"].tolist() + [c for c in _ant_c.index if c not in set(por_colegio["Colegio"])],
        fill_value=0).rename_axis("Colegio").reset_index()
    por_colegio["Ano Anterior"] = por_colegio["Colegio"].map(_ant_c).fillna(0.0)
    por_colegio["Var"] = [(v / a - 1) * 100 if a > 0 else None
                          for v, a in zip(por_colegio["Valor"], por_colegio["Ano Anterior"])]
    total_col = por_colegio["Valor"].sum()
    por_colegio["Participacao"] = (por_colegio["Valor"] / total_col * 100) if total_col else 0
    por_colegio["PA"] = por_colegio["Pecas"] / por_colegio["Pedidos"].replace(0, pd.NA)
    por_colegio = por_colegio.sort_values("Valor", ascending=False)

    col_g, col_t = st.columns([1, 1])
    with col_g:
        top = por_colegio[por_colegio["Valor"] > 0].head(10)
        if colegio_selecionado != "Todos" and colegio_selecionado not in set(top["Colegio"]):
            top = pd.concat([top, por_colegio[por_colegio["Colegio"] == colegio_selecionado]])
        top = top.sort_values("Valor")
        _destacar = colegio_selecionado != "Todos"
        fig_col = go.Figure(go.Bar(
            x=top["Valor"], y=top["Colegio"], orientation="h",
            marker_color=[COR_REALIZADO if (not _destacar or c == colegio_selecionado)
                          else "rgba(25, 118, 210, 0.30)" for c in top["Colegio"]],
            hovertemplate="<b>%{y}</b><br>R$ %{x:,.0f}<extra></extra>",
        ))
        _pt(fig_col).update_layout(
            height=max(260, 32 * len(top)),
            xaxis=dict(title="Faturamento (R$)"),
            yaxis=dict(title=""),
            margin=dict(t=20, b=40, l=10, r=20),
        )
        st.plotly_chart(fig_col, width="stretch")
    with col_t:
        exibir(
            por_colegio[["Colegio", "Valor", "Var", "Ano Anterior", "Participacao", "Pecas", "PA"]],
            PLACAR,
            {
                "Colegio": col_colegio(),
                "Valor": col_moeda("Faturamento"),
                "Var": col_variacao("vs ano ant.", ajuda="Contra os mesmos dias da semana, "
                                                         "52 semanas antes."),
                "Ano Anterior": col_moeda("Ano anterior"),
                "Participacao": col_progresso("Participação"),
                "Pecas": col_pecas("Peças"),
                "PA": col_numero("PA", casas=2, largura="small"),
            },
            max_linhas=10,   # casa com o gráfico dos 10 maiores ao lado
        )
    st.caption(
        f"Ano anterior = {_ini_a:%d/%m} a {_fim_a:%d/%m/%Y} (mesmos dias da semana, até o mesmo "
        "ponto do mês). Colégio não tem meta própria — é o detalhamento do resultado da loja."
    )
else:
    st.info(f"Sem vendas registradas em {rotulo_comp} para as lojas selecionadas.")

# =================================================================
# BLOCO 4 — ANÁLISE LIVRE (período)
# =================================================================
st.divider()
st.subheader(f":material/bar_chart: Análise do período — {data_inicio:%d/%m} a {data_fim:%d/%m/%Y}")
st.caption("Este bloco segue o **período** escolhido nos filtros do topo (e o filtro de colégio).")

dt_inicio = pd.Timestamp(data_inicio)
dt_fim = pd.Timestamp(data_fim) + pd.Timedelta(hours=23, minutes=59, seconds=59)

df_periodo = df_loja[(df_loja["Data"] >= dt_inicio) & (df_loja["Data"] <= dt_fim)]
df_vendas_periodo = df_periodo[df_periodo["id_situacao"].isin(situacoes_venda)]

# --- Fila de pedidos: foto de AGORA (não segue o período) ---
# Pedido em aberto desde o mês passado sumia quando o período era "Este mês".
# A idade é a informação: pedido parado há mais de 30 dias é cliente esquecido.
status_ids = config["daily"]["status_ids"]
_limite_velho = pd.Timestamp(hoje) - pd.Timedelta(days=30)


def _fila(chave, rotulo, icone):
    _f = df_loja[df_loja["id_situacao"] == status_ids[chave]]
    _velhos = int((_f["Data"] < _limite_velho).sum())
    st.metric(f"{icone} {rotulo}", len(_f),
              delta=(f"{_velhos} há mais de 30 dias" if _velhos else "nenhum parado"),
              delta_color="red" if _velhos else "off", delta_arrow="off",
              help="Fila de agora, de qualquer data — não segue o período.")


s1, s2, s3, s4 = st.columns(4)
with s1:
    _fila("em_aberto", "Em aberto", ":material/assignment:")
with s2:
    _fila("em_andamento", "Em andamento", ":material/hourglass_top:")
with s3:
    _fila("pronto_retirada", "Pronto p/ retirada", ":material/inventory_2:")
with s4:
    st.metric(":material/check_circle: Atendidos no período", len(df_vendas_periodo))

# Quem está na fila, com o nome do cliente para ligar: "Pronto p/ retirada"
# parado é dinheiro na prateleira e cliente esquecido.
# Pronto p/ retirada primeiro: é o que se resolve com um telefonema.
_ROTULO_FILA = {"pronto_retirada": "Pronto p/ retirada", "em_andamento": "Em andamento",
                "em_aberto": "Em aberto"}
_fila_df = pd.concat([
    df_loja[df_loja["id_situacao"] == status_ids[k]].assign(Fila=r, _ordem=i)
    for i, (k, r) in enumerate(_ROTULO_FILA.items())
])
if len(_fila_df):
    _fila_df = _fila_df.assign(Dias=(pd.Timestamp(hoje) - _fila_df["Data"]).dt.days)
    _fila_df = _fila_df.sort_values(["_ordem", "Dias"], ascending=[True, False])
    _n_retirar = int(((_fila_df["Fila"] == "Pronto p/ retirada") & (_fila_df["Dias"] > 7)).sum())
    with st.expander(
            f"Pedidos na fila ({len(_fila_df)})"
            + (f" — {_n_retirar} prontos há mais de 7 dias" if _n_retirar else ""),
            icon=":material/call:"):
        exibir(
            _fila_df[["Fila", "Dias", "Cliente", "Pedido", "Vendedor", "LojaConfig", "Data", "Valor"]],
            FILA,
            {
                "Fila": col_texto("Situação"),
                "Dias": col_pecas("Dias parado", ajuda="Dias desde a data do pedido."),
                "Cliente": col_texto("Cliente", largura="medium"),
                "Pedido": col_texto("Pedido"),
                "Vendedor": col_texto("Vendedor"),
                "LojaConfig": col_texto("Loja"),
                "Data": col_data("Data"),
                "Valor": col_moeda("Valor"),
            },
        )
        st.caption("Mais antigos primeiro, dentro de cada situação. Pedido muito antigo em "
                   "aberto pode ser só um cadastro esquecido no Bling — vale fechar lá.")


# --- Falta de produto que custa venda (foto de AGORA) ---
# A mesma fila da Reposição de Loja (Estoque-Alvo): produto ZERADO na loja que
# tem venda prevista. Ou o CD tem (repor hoje) ou falta na rede (fábrica).
@st.cache_data(show_spinner=False, max_entries=2)
def _fila_reposicao(_dados, _config, fp_config, dia, v_dados):
    return logistica.processar_logistica(_dados, _config, data_hoje=dia)


with st.expander("Produtos em falta na loja agora", icon=":material/production_quantity_limits:"):
    _rep = _fila_reposicao(dados, config, fingerprint_config(config),
                           pd.Timestamp(hoje).strftime("%Y-%m-%d"), versao_dados(dados))
    _rup = _rep[_rep["Loja"].isin(lojas_selecionadas) & (_rep["EstoqueLoja"] <= 0)
                & (_rep["DemandaJanela"] > 0)]
    if colegio_selecionado != "Todos":
        _rup = _rup[_rup["Colegio"] == colegio_selecionado]
    # Saldo negativo é erro de cadastro, não falta: conta à parte (a Logística trata).
    _n_corrigir = int((_rup["Acao"] == logistica.ACAO_CORRIGIR).sum())
    _rup = _rup[_rup["Acao"] != logistica.ACAO_CORRIGIR]
    if len(_rup) == 0:
        st.success("Nenhum produto com venda prevista está zerado na loja.",
                   icon=":material/check_circle:")
    else:
        _rup = _rup.sort_values("DemandaJanela", ascending=False)
        _no_cd = int((_rup["EstoqueCentral"] > 0).sum())
        st.markdown(
            f"**{len(_rup)}** produtos com venda prevista estão **zerados** na loja: "
            f"**{_no_cd}** têm estoque no CD (dá para repor) e **{len(_rup) - _no_cd}** "
            "faltam na rede toda."
            + (f" Outros **{_n_corrigir}** estão com saldo negativo (corrigir o estoque)."
               if _n_corrigir else "")
        )
        exibir(
            _rup[["Loja", "Colegio", "Produto", "Tamanho", "DemandaJanela", "EstoqueCentral", "Acao"]],
            FILA,
            {
                "Colegio": col_colegio(),
                "Produto": col_produto(),
                "Tamanho": col_tamanho(),
                "DemandaJanela": col_pecas(
                    "Venda prevista", casas=1,
                    ajuda="Peças que a loja deve vender na janela de proteção (Reposição de Loja)."),
                "EstoqueCentral": col_pecas("No CD"),
                "Acao": col_texto("Ação"),
            },
        )
        _paginas = paginas_do_role((identidade_atual() or (None, None, None))[2])
        if _paginas is None or "Logística" in _paginas:
            try:
                st.page_link("pages/2_Logistica.py", label="Abrir a Reposição de Loja",
                             icon=":material/local_shipping:")
            except StreamlitPageNotFoundError:
                pass    # página fora do menu desta sessão: sem link, sem quebrar a tela

# --- Histórico diário ---
st.markdown(f"**Histórico de vendas — {data_inicio.strftime('%d/%m')} a {data_fim.strftime('%d/%m/%Y')}**")

if len(df_vendas_periodo) > 0:
    # Faturamento e peças em DOIS painéis com o mesmo eixo de dias — não eixo
    # duplo (escalas diferentes no mesmo gráfico distorcem a comparação). O
    # mesmo dia fica alinhado de cima para baixo: muito R$ com poucas peças =
    # ticket alto; o contrário = muita peça barata. Cada loja tem a sua cor.
    #
    # Só DIAS DE LOJA no eixo e na média: o domingo entrava como zero e puxava
    # a média para baixo. Dia de loja sem venda entra como zero (é real); dia
    # marcado fechado que teve venda (abriu excepcionalmente) entra também.
    _dia = df_vendas_periodo["Data"].dt.date
    eixo = sorted({
        d.date() for d in pd.date_range(data_inicio, data_fim, freq="D")
        if metas.peso_do_dia(d.date(), calendarios_sel) > 0
    } | set(_dia))
    # Eixo por CATEGORIA (dd/mm): num eixo de datas o domingo tirado da série
    # ainda deixaria o buraco. Rótulo em pt-BR — o eixo de data do Plotly saía "Dec 1".
    rotulos = [f"{d:%d/%m}" for d in eixo]
    _dias_sem = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

    por_loja = df_vendas_periodo.groupby([_dia, "LojaConfig"]).agg(
        Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"))
    total = (df_vendas_periodo.groupby(_dia)
             .agg(Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"),
                  Pedidos=("ID_pedido", "nunique"))
             .reindex(eixo, fill_value=0))
    _ped = total["Pedidos"].replace(0, pd.NA)
    resumo_dia = [
        [_dias_sem[d.weekday()], int(total.at[d, "Pedidos"]),
         _brl(total.at[d, "Valor"] / _ped[d]) if pd.notna(_ped[d]) else "—",
         _num(total.at[d, "Pecas"] / _ped[d], 2) if pd.notna(_ped[d]) else "—",
         _brl(total.at[d, "Valor"] / total.at[d, "Pecas"], 2) if total.at[d, "Pecas"] else "—"]
        for d in eixo
    ]

    # Ano anterior no MESMO DIA DA SEMANA (364 dias antes), mesmas lojas e
    # colégio: compara segunda com segunda, não 10/12 (quarta) com 10/12 (terça).
    _hist = df_loja[df_loja["id_situacao"].isin(situacoes_venda)]
    _ant = _hist.groupby(_hist["Data"].dt.date).agg(Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"))
    _datas_ant = [d - timedelta(days=364) for d in eixo]
    ant_valor = [float(_ant["Valor"].get(d, 0.0)) for d in _datas_ant]
    ant_pecas = [float(_ant["Pecas"].get(d, 0.0)) for d in _datas_ant]
    tem_ant = any(ant_valor)

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.09,
                        subplot_titles=("Faturamento (R$)", "Peças vendidas"))
    for loja in [l for l in COR_LOJA if l in lojas_selecionadas]:
        _l = (por_loja.xs(loja, level="LojaConfig") if loja in por_loja.index.get_level_values(1)
              else pd.DataFrame(columns=["Valor", "Pecas"]))
        for linha, col_y, fmt in ((1, "Valor", "R$ %{y:,.0f}"), (2, "Pecas", "%{y:,.0f} peças")):
            fig.add_trace(go.Bar(
                x=rotulos, y=[float(_l[col_y].get(d, 0.0)) for d in eixo],
                name=loja, legendgroup=loja, showlegend=(linha == 1),
                marker=dict(color=COR_LOJA[loja], line=dict(width=0)),
                hovertemplate=f"{loja}: {fmt}<extra></extra>",
            ), row=linha, col=1)

    # Totais do dia no hover (marcador invisível): pedidos, ticket, PA e preço
    # médio por peça — o que explica a diferença entre os dois painéis.
    fig.add_trace(go.Scatter(
        x=rotulos, y=total["Valor"], mode="markers", marker=dict(opacity=0),
        showlegend=False, customdata=resumo_dia,
        hovertemplate=("<b>%{customdata[0]}</b> · total R$ %{y:,.0f}<br>%{customdata[1]} pedidos · "
                       "ticket %{customdata[2]} · PA %{customdata[3]} · %{customdata[4]}/peça"
                       "<extra></extra>"),
    ), row=1, col=1)

    if tem_ant:
        _rot_ant = f"Mesmo dia da semana em {min(_datas_ant).year}" if min(_datas_ant).year == max(_datas_ant).year \
            else "Mesmo dia da semana, ano anterior"
        _cd_ant = [f"{d:%d/%m/%Y}" for d in _datas_ant]
        for linha, ys, fmt in ((1, ant_valor, "R$ %{y:,.0f}"), (2, ant_pecas, "%{y:,.0f} peças")):
            fig.add_trace(go.Scatter(
                x=rotulos, y=ys, mode="markers", name=_rot_ant, legendgroup="ant",
                showlegend=(linha == 1), customdata=_cd_ant,
                marker=dict(symbol="diamond", size=9, color=COR_ANO_ANTERIOR,
                            line=dict(color="white", width=2)),
                hovertemplate=f"Ano anterior (%{{customdata}}): {fmt}<extra></extra>",
            ), row=linha, col=1)

    # Meta do dia: a meta 🥇 Ouro da competência dividida pelos dias de loja
    # (feriado municipal com as duas lojas na tela = meio dia). Só com a loja
    # inteira — recortada por colégio, a venda não é comparável à meta.
    if agg_fat["metas"] and colegio_selecionado == "Todos" and dias_tot:
        _ouro = agg_fat["metas"]["ouro"]
        meta_dia = [(_ouro * metas.peso_do_dia(d, calendarios_sel) / dias_tot)
                    if (d.year, d.month) == (ano_c, mes_c) else None for d in eixo]
        if any(m for m in meta_dia):
            fig.add_trace(go.Scatter(
                x=rotulos, y=meta_dia, mode="lines", name="Meta 🥇 Ouro do dia",
                line=dict(color=COR_MARCADOR, width=2, dash="dash", shape="hvh"),
                hovertemplate="Meta 🥇 do dia: R$ %{y:,.0f}<extra></extra>",
            ), row=1, col=1)

    for linha, col_y, txt in ((1, "Valor", _brl), (2, "Pecas", lambda v: f"{_num(v)} peças")):
        _media = total[col_y].mean()
        fig.add_hline(y=_media, line=dict(color=CINZA_REF, width=1.5, dash="dot"),
                      annotation_text=f"média por dia de loja {txt(_media)}",
                      annotation_position="top left", annotation_font_size=11,
                      row=linha, col=1)

    _pt(fig).update_layout(
        height=560, barmode="stack", bargap=0.2, hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.06, xanchor="left", x=0,
                    traceorder="normal"),
        margin=dict(t=70, b=30, l=10, r=10),
    )
    fig.update_xaxes(type="category")
    fig.update_yaxes(rangemode="tozero")
    st.plotly_chart(fig, width="stretch")
else:
    st.info("Sem vendas no período selecionado.")

# --- Vendas por horário ---
# A hora vem de `Hora Venda` (etl/daily.hora_da_venda: o `created_at` do
# webhook, só quando é a hora da venda e não a de uma recarga do espelho).
st.markdown("**Vendas por horário**")
_DIAS_SEM = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
_vend_hora = df_vendas_periodo[df_vendas_periodo["Hora Venda"].notna()]
_vend_hora = _vend_hora.assign(Hora=_vend_hora["Hora Venda"].dt.hour,
                               Dia=_vend_hora["Data"].dt.date)

if len(df_vendas_periodo) == 0:
    st.info("Sem vendas no período selecionado.")
elif len(_vend_hora) == 0:
    st.info("Nenhuma venda do período tem hora registrada (a hora existe desde mar/2026).")
else:
    _cobertura = len(_vend_hora) / len(df_vendas_periodo)
    # Faixa de horas: o horário da loja (8h–17h) + qualquer hora com venda.
    _horas = list(range(min(8, _vend_hora["Hora"].min()), max(17, _vend_hora["Hora"].max()) + 1))
    _rot_h = [f"{h}h" for h in _horas]
    col_h1, col_h2 = st.columns(2, gap="medium")

    # ---- Um dia, contra o dia típico ----
    with col_h1:
        _dias_com_hora = sorted(_vend_hora["Dia"].unique(), reverse=True)
        # A key leva o período: trocar o período troca a lista de dias, e a
        # escolha antiga não pode sobreviver apontando para fora dela.
        dia_h = st.selectbox(
            "Dia", _dias_com_hora, index=0,
            format_func=lambda d: f"{_DIAS_SEM[d.weekday()]}, {d:%d/%m/%Y}",
            key=f"daily_dia_hora_{data_inicio}_{data_fim}",
            help="Dias do período com venda. A referência cinza é a média das últimas "
                 "8 vezes em que a loja abriu nesse mesmo dia da semana.",
        )
        _do_dia = _vend_hora[_vend_hora["Dia"] == dia_h]

        # PERFIL do dia típico: que fração do dia sai em cada hora, nas 8 últimas
        # vezes do MESMO dia da semana antes do dia escolhido (mesmas lojas e
        # colégio, qualquer que seja o período). Fração, não R$: em dezembro os
        # 8 sábados anteriores são da baixa, e o valor absoluto dizia "+150%"
        # todo dia do pico. O formato do dia muda pouco com a estação.
        _base_h = df_loja[df_loja["id_situacao"].isin(situacoes_venda) & df_loja["Hora Venda"].notna()]
        _base_h = _base_h.assign(Hora=_base_h["Hora Venda"].dt.hour, Dia=_base_h["Data"].dt.date)
        # Só dias do MESMO horário de funcionamento: o sábado virou dia inteiro
        # em 15/12/2026 e o perfil de meio período projetaria a tarde em zero.
        _desde = metas.inicio_do_horario(config, dia_h)
        _anteriores = sorted({d for d in _base_h["Dia"].unique()
                              if d.weekday() == dia_h.weekday() and d < dia_h
                              and (_desde is None or d >= _desde)}, reverse=True)[:8]
        if len(_anteriores) < 2:      # 1 dia não é perfil — é um dia
            _anteriores = []
        _nome_dia = _DIAS_SEM[dia_h.weekday()]
        _tipico_txt = (f"um {_nome_dia} típico" if dia_h.weekday() >= 5
                       else f"uma {_nome_dia} típica")
        _ref = _base_h[_base_h["Dia"].isin(_anteriores)].groupby("Hora")["Valor"].sum()
        perfil = (_ref / _ref.sum()) if _ref.sum() > 0 else pd.Series(dtype=float)

        # Total que o perfil reparte: o do dia, se já fechou; hoje, a PROJEÇÃO
        # (vendido ÷ fração que um dia típico já fez até agora). Antes de ~10%
        # do dia a projeção é ruído — não se mostra.
        _feito = float(_do_dia["Valor"].sum())
        _total_ref, _frac_agora, _agora_ts = _feito, None, None
        if dia_h == hoje and len(perfil):
            # Hora de Natal/Mossoró, não a do servidor (o Cloud roda em UTC).
            _agora_ts = pd.Timestamp.now(tz="America/Fortaleza")
            _frac_agora = (float(perfil[perfil.index < _agora_ts.hour].sum())
                           + float(perfil.get(_agora_ts.hour, 0.0)) * _agora_ts.minute / 60)
            _total_ref = _feito / _frac_agora if _frac_agora >= 0.10 else None

        fig_dia = go.Figure()
        for loja in [l for l in COR_LOJA if l in lojas_selecionadas]:
            _l = _do_dia[_do_dia["LojaConfig"] == loja].groupby("Hora").agg(
                Valor=("Valor", "sum"), Pedidos=("ID_pedido", "nunique"))
            if len(_l) == 0:
                continue
            fig_dia.add_trace(go.Bar(
                x=_rot_h, y=[float(_l["Valor"].get(h, 0.0)) for h in _horas], name=loja,
                marker=dict(color=COR_LOJA[loja], line=dict(width=0)),
                customdata=[int(_l["Pedidos"].get(h, 0)) for h in _horas],
                hovertemplate=f"{loja}: R$ %{{y:,.0f}} · %{{customdata}} pedidos<extra></extra>",
            ))
        if len(perfil) and _total_ref:
            fig_dia.add_trace(go.Scatter(
                x=_rot_h, y=[float(perfil.get(h, 0.0)) * _total_ref for h in _horas],
                mode="lines+markers", name=_tipico_txt.split(" ", 1)[1].capitalize(),
                line=dict(color=COR_ANO_ANTERIOR, width=2), marker=dict(size=7),
                customdata=[float(perfil.get(h, 0.0)) * 100 for h in _horas],
                hovertemplate="Típico: R$ %{y:,.0f} (%{customdata:.0f}% do dia)<extra></extra>",
            ))
        _pt(fig_dia).update_layout(
            height=340, barmode="stack", bargap=0.2, hovermode="x unified",
            yaxis=dict(title="Faturamento (R$)", rangemode="tozero"),
            xaxis=dict(title="", type="category"),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                        traceorder="normal"),
            margin=dict(t=40, b=30, l=10, r=10),
        )
        st.plotly_chart(fig_dia, width="stretch")

        if len(perfil):
            _ref_txt = (f"Linha cinza: como {_tipico_txt} reparte as vendas ao longo do dia "
                        f"(média das últimas {len(_anteriores)}), na escala do total deste dia.")
            if dia_h == hoje:
                # Hoje: a pergunta de quem está na loja à tarde — "como fecha o dia?"
                _meta_txt = ""
                if (agg_fat["metas"] and colegio_selecionado == "Todos" and dias_tot
                        and (hoje.year, hoje.month) == (ano_c, mes_c)):
                    _meta_dia = agg_fat["metas"]["ouro"] * metas.peso_do_dia(hoje, calendarios_sel) / dias_tot
                    _meta_txt = f" · meta 🥇 do dia {_brl_md(_meta_dia)}"
                if _total_ref:
                    st.caption(
                        f"Hoje até as {_agora_ts:%H:%M}: **{_brl_md(_feito)}**. Em {_tipico_txt}, "
                        f"até essa hora sai **{_frac_agora * 100:.0f}%** do dia → deve fechar perto "
                        f"de **{_brl_md(_total_ref)}**{_meta_txt}. A linha cinza reparte essa "
                        f"projeção como {_tipico_txt} (últimas {len(_anteriores)}).")
                else:
                    st.caption(f"Hoje até agora: **{_brl_md(_feito)}** — cedo demais para projetar "
                               f"o dia{_meta_txt}.")
            else:
                st.caption(_ref_txt)
        elif _desde is not None:
            st.caption(f"O horário de {_nome_dia} mudou em {_desde:%d/%m/%Y}: o perfil típico "
                       f"(e a projeção do dia) volta quando houver 2 {_nome_dia}s no horário novo.")

    # ---- Visão geral: quando a loja vende ----
    with col_h2:
        visao_h = st.segmented_control(
            "Visão por horário", ["Dia da semana × hora", "Vendedor × hora"],
            default="Dia da semana × hora", key="daily_visao_hora",
        ) or "Dia da semana × hora"
        if visao_h == "Dia da semana × hora":
            # Média por DIA com venda daquele dia da semana (não a soma): o
            # período pode ter 3 sábados e 2 segundas, e a soma favoreceria o sábado.
            _vend_hora = _vend_hora.assign(DiaSem=_vend_hora["Data"].dt.weekday)
            _n_dias = _vend_hora.groupby("DiaSem")["Dia"].nunique()
            _linhas = [d for d in range(7) if d in _n_dias.index]
            _grp = _vend_hora.groupby(["DiaSem", "Hora"]).agg(
                Valor=("Valor", "sum"), Pedidos=("ID_pedido", "nunique"))
            z, cd = [], []
            for d in _linhas:
                _zl, _cl = [], []
                for h in _horas:
                    v = float(_grp["Valor"].get((d, h), 0.0)) if (d, h) in _grp.index else 0.0
                    n = int(_grp["Pedidos"].get((d, h), 0)) if (d, h) in _grp.index else 0
                    _zl.append(v / _n_dias[d])
                    _cl.append([_num(n / _n_dias[d], 1), _brl(v / n) if n else "—", int(_n_dias[d])])
                z.append(_zl)
                cd.append(_cl)
            fig_h = go.Figure(go.Heatmap(
                z=z, x=_rot_h, y=[_DIAS_SEM[d] for d in _linhas], customdata=cd,
                colorscale=ESCALA_CALOR, zmin=0, xgap=2, ygap=2,
                colorbar=dict(title="R$ médio<br>por dia"),
                hovertemplate=("<b>%{y}, %{x}</b><br>R$ %{z:,.0f} em média por dia<br>"
                               "%{customdata[0]} pedidos/dia · ticket %{customdata[1]}<br>"
                               "média de %{customdata[2]} dias<extra></extra>"),
            ))
            _pt(fig_h).update_layout(
                height=340, yaxis=dict(title="", autorange="reversed"),
                xaxis=dict(title="", type="category"), margin=dict(t=10, b=30, l=10, r=10),
            )
            st.plotly_chart(fig_h, width="stretch")
            st.caption("Média por dia de venda de cada dia da semana no período. Para o perfil "
                       "típico da loja, escolha **Últimos 90 dias** no Período.")
        else:
            # Vendedor × hora: quem carrega cada horário — escala e almoço.
            _grp = _vend_hora.groupby(["Vendedor", "Hora"]).agg(
                Valor=("Valor", "sum"), Pedidos=("ID_pedido", "nunique"))
            _ordem_v = (_vend_hora.groupby("Vendedor")["Valor"].sum()
                        .sort_values(ascending=False).index.tolist())
            z = [[float(_grp["Valor"].get((v, h), 0.0)) if (v, h) in _grp.index else 0.0
                  for h in _horas] for v in _ordem_v]
            cd = [[int(_grp["Pedidos"].get((v, h), 0)) if (v, h) in _grp.index else 0
                   for h in _horas] for v in _ordem_v]
            fig_h = go.Figure(go.Heatmap(
                z=z, x=_rot_h, y=_ordem_v, customdata=cd,
                colorscale=ESCALA_CALOR, zmin=0, xgap=2, ygap=2,
                colorbar=dict(title="R$ no<br>período"),
                hovertemplate=("<b>%{y}</b>, %{x}<br>R$ %{z:,.0f} · %{customdata} pedidos"
                               "<extra></extra>"),
            ))
            _pt(fig_h).update_layout(
                height=max(340, 30 * len(_ordem_v) + 60), yaxis=dict(title="", autorange="reversed"),
                xaxis=dict(title="", type="category"), margin=dict(t=10, b=30, l=10, r=10),
            )
            st.plotly_chart(fig_h, width="stretch")
            st.caption("Total do período por vendedor e hora: mostra quem carrega cada horário "
                       "(útil para escala e almoço).")

    if _cobertura < 0.995:
        st.caption(
            f":material/info: Hora conhecida em **{_num(len(_vend_hora))}** de "
            f"**{_num(len(df_vendas_periodo))}** vendas do período ({_cobertura * 100:.0f}%). "
            "A hora vem do registro do pedido no espelho e existe desde mar/2026; pedidos de "
            "recargas do espelho (jan/2026, parte de jul–ago/2026) ficam sem hora."
        )

# --- Rankings livres (detalhe secundário) ---
with st.expander("Rankings no período (vendedor e colégio)", expanded=False,
                 icon=":material/leaderboard:"):
    if len(df_vendas_periodo) == 0:
        st.info("Sem vendas no período selecionado.")
    else:
        def _ranking(df, coluna, rotulo):
            perf = (
                df.groupby(coluna)
                .agg(Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"), Pedidos=("Pedido", "nunique"))
                .reset_index()
            )
            perf["Ticket"] = perf["Valor"] / perf["Pedidos"]
            perf["PA"] = perf["Pecas"] / perf["Pedidos"]
            perf = perf.sort_values("Valor", ascending=False).reset_index(drop=True)
            exibir(perf, PLACAR, {
                coluna: col_texto(rotulo),
                "Valor": col_moeda("Faturamento"),
                "Pecas": col_pecas("Peças"),
                "Pedidos": col_pecas("Pedidos"),
                "Ticket": col_moeda("Ticket médio", casas=2),
                "PA": col_numero("PA", casas=2, largura="small"),
            })
            st.caption(
                f"**{len(perf)}** {rotulo.lower()}(s) · **{perf['Pedidos'].sum()}** pedidos · "
                f"**{_brl(perf['Valor'].sum())}** no período"
            )

        st.markdown("**Por vendedor**")
        _ranking(df_vendas_periodo, "Vendedor", "Vendedor")
        st.markdown("**Por colégio**")
        _ranking(df_vendas_periodo, "Colegio", "Colégio")

st.divider()
rodape_frescor(dados, config)
