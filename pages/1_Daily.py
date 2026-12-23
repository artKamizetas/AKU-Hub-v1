"""
Página: Dashboard Comercial (Daily) — Metas Escalonadas

Ordem da tela (leitura do gestor, do veredito ao detalhe), cada seção num
retângulo com o título dentro — Vendedores sem retângulo (os cards já são caixas):
  Meta de hoje → Metas → Reunião do dia → Vendedores → Colégios →
  Para resolver agora → Análise livre

Venda registrada na loja ERRADA (etl/loja_trocada.py): depois de confirmada pelo
admin aparece na loja certa, mas por padrão não conta em nada que se compare com
meta (`vendas_comp`, `vendas_comp_rede`). O que descreve o movimento — colégios e
análise livre — inclui.

Regimes de filtro, deliberadamente separados (antes se misturavam sem aviso):
  · COMPETÊNCIA (topo) rege metas, o gráfico do mês, vendedores e colégios —
    permite reabrir meses fechados.
  · PERÍODO mora no cabeçalho da Análise livre, a única seção que ele rege.
  · COLÉGIO (topo) recorta a fila, a falta de produto e a análise livre.
  · "Para resolver agora" é a foto de AGORA: não segue competência nem período.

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

from etl.config_store import obter_repositorio_parametros
from etl.daily import (
    fracao_do_dia, indicadores_pa, perfil_do_dia, processar_daily, sinais_de_janela,
)
from etl import logistica
from etl import loja_trocada
from etl import metas
from etl.loader import carregar_config, fingerprint_config, versao_dados
from auth import e_admin, identidade_atual, paginas_do_role
from ui_carga import (
    MINUTOS_RELEITURA_ALTA, MINUTOS_RELEITURA_BAIXA,
    botao_atualizar, carregar_com_feedback, hora_local, rodape_frescor,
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

# Hora da LEITURA em Natal/Mossoró: é ela que diz até quando as vendas de hoje
# estão completas (não o relógio, nem a hora do servidor, que é UTC no Cloud).
dado_em = (hora_local(dados["carregado_em"]) if dados.get("carregado_em") is not None
           else pd.Timestamp(metas.agora_na_loja()))

# Título + frescor + atualização forçada na MESMA linha: no Daily o dado do dia
# é a informação principal, e na alta (~25 pedidos/h) quem está na loja quer
# ver a venda de agora sem rolar até o rodapé. O botão relê para todo mundo.
with st.container(horizontal=True, vertical_alignment="center"):
    st.title(":material/trending_up: Daily — Acompanhamento Comercial")
    st.caption(f"Dados das {dado_em:%H:%M}", width="content")
    botao_atualizar("daily_atualizar", "Atualizar agora", width="content",
                    help=f"Relê as vendas do Bling agora (~15 s). Sem clicar, a releitura "
                         f"é automática: a cada {MINUTOS_RELEITURA_ALTA} min na alta e "
                         f"{MINUTOS_RELEITURA_BAIXA} min na baixa.")

# =================================================================
# FILTROS — uma linha: o que se olha (mês das metas, lojas, colégio)
# O Período mora no cabeçalho da Análise livre, a única seção que ele rege.
# Sem rótulo em cima: o próprio valor se explica ("Metas de Dezembro/2026").
# =================================================================
hoje = metas.agora_na_loja().date()
hoje_encerrado = metas.dia_encerrado(config, hoje, dado_em.to_pydatetime())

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

# Colégios vêm do cadastro (já normalizado pelo de-para), não das vendas —
# assim a lista não muda a cada troca de filtro.
from etl.demanda import aplicar_alias_colegio
_marcas = (
    aplicar_alias_colegio(dados["detalhes"], config)["Marca_sku"]
    .fillna("").astype(str).str.strip()
)
colegios_disp = sorted(
    c for c in _marcas.unique() if c and c.lower() != "nan" and c != "Sem Colégio"
)

# Competência: 24 meses para trás + o mês corrente (permite revisar meses fechados).
opcoes_comp = []
_cursor = pd.Timestamp(hoje.year, hoje.month, 1)
for _i in range(24):
    _d = _cursor - pd.DateOffset(months=_i)
    opcoes_comp.append(metas.chave_competencia(_d.year, _d.month))

with st.container(border=True, horizontal=True, vertical_alignment="center", gap="medium"):
    competencia = st.selectbox(
        "Competência (metas)", opcoes_comp, index=0, key="daily_competencia",
        format_func=lambda c: f"Metas de {MESES_NOME[int(c[5:7])]}/{c[:4]}",
        label_visibility="collapsed", width=260,
    )
    lojas_selecionadas = st.pills(
        "Lojas", nomes_lojas, selection_mode="multi", default=nomes_lojas,
        key="daily_lojas", label_visibility="collapsed", width="content",
    )
    colegio_selecionado = st.selectbox(
        "Colégio", ["Todos"] + colegios_disp, index=0, key="daily_colegio",
        format_func=lambda c: "Colégio: todos" if c == "Todos" else f"Colégio: {c}",
        label_visibility="collapsed", width=220,
    )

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

# Vendas da competência nas lojas da tela (loja inteira: sem recorte de colégio).
vendas_comp_todas = df_loja_base[
    (df_loja_base["Data"].dt.year == ano_c)
    & (df_loja_base["Data"].dt.month == mes_c)
    & (df_loja_base["id_situacao"].isin(situacoes_venda))
]
# O que se compara com META exclui a venda corrigida de loja, quando a regra manda.
vendas_comp = vendas_comp_todas[~vendas_comp_todas["Fora da Meta"]]
fora_da_meta = vendas_comp_todas[vendas_comp_todas["Fora da Meta"]]
# Vendas da competência na REDE inteira: o realizado do vendedor é o dele em
# qualquer loja ("venda é venda"), o mesmo que o df_metas_vendedor soma.
vendas_rede_todas = df_detalhado[
    (df_detalhado["Data"].dt.year == ano_c)
    & (df_detalhado["Data"].dt.month == mes_c)
    & (df_detalhado["id_situacao"].isin(situacoes_venda))
]
vendas_comp_rede = vendas_rede_todas[~vendas_rede_todas["Fora da Meta"]]
status_ids = config["daily"]["status_ids"]
_DIAS_SEM = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
_DIAS_SEM_CURTO = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")

def _grafico_acumulado():
    """Acumulado realizado × metas acumuladas por dia de loja."""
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


def _k(v) -> str:
    """Rótulo curto de barra em pt-BR: 14.672 → '14,7k'; 840 → '840'."""
    if v is None or pd.isna(v) or v == 0:
        return ""
    return f"{v / 1000:.1f}k".replace(".", ",") if abs(v) >= 1000 else f"{v:.0f}"


def _grafico_dia_a_dia():
    """
    Faturamento de cada dia de loja do mês, agrupado por SEMANA.

    Um gráfico só, um eixo só (o eixo duplo foi recusado de novo em dez/2026:
    a escala de cada eixo é arbitrária e o cruzamento barra × linha é efeito da
    régua). Faturamento nas barras, com o valor escrito; peças embaixo da data;
    semanas como faixas alternadas com o total e o % da meta da semana; uma
    referência só (meta 🥇 do dia) — a média vai para a frase de resumo. O ano
    anterior é opcional (traço cinza no mesmo dia da semana, 52 semanas antes).
    Loja inteira: o colégio não recorta (metas são da loja).
    """
    if len(vendas_comp) == 0:
        st.info(f"Sem vendas registradas em {rotulo_comp}.")
        return

    _dia = vendas_comp["Data"].dt.date
    # Só dias de LOJA (o domingo zerado puxava a média) + dia fechado que vendeu.
    _fora_dia = fora_da_meta.groupby(fora_da_meta["Data"].dt.date)["Valor"].sum()
    eixo = sorted({
        date(ano_c, mes_c, d) for d in range(1, dia_atual + 1)
        if metas.peso_do_dia(date(ano_c, mes_c, d), calendarios_sel) > 0
    } | set(_dia) | set(_fora_dia.index))
    rotulos = [f"{d:%d/%m}" for d in eixo]
    por_loja = vendas_comp.groupby([_dia, "LojaConfig"])["Valor"].sum()
    total = (vendas_comp.groupby(_dia)
             .agg(Valor=("Valor", "sum"), Pecas=("Qtd Peças", "sum"),
                  Pedidos=("ID_pedido", "nunique"))
             .reindex(eixo, fill_value=0))

    # Meta 🥇 do dia = meta Ouro do mês × peso do dia ÷ dias de loja do mês
    # (feriado municipal com as duas lojas na tela = meio dia).
    meta_dia = ({d: agg_fat["metas"]["ouro"] * metas.peso_do_dia(d, calendarios_sel) / dias_tot
                 for d in eixo} if agg_fat["metas"] and dias_tot else {})

    # HOJE ainda está correndo: barra clara, fora da média, da contagem de dias
    # na meta e do % da semana — às 9h os R$ 500 de hoje pareciam um desastre.
    _parcial = eh_mes_corrente and hoje in eixo and not hoje_encerrado
    fechados = [d for d in eixo if not (_parcial and d == hoje)]
    _hora_dado = f"{dado_em:%H:%M}"

    # ---- resumo em uma frase + opção de ano anterior ----
    _media = total.loc[fechados, "Valor"].mean() if fechados else 0.0
    _com_meta = [d for d in fechados if meta_dia.get(d)]
    _acima = sum(1 for d in _com_meta if total.at[d, "Valor"] >= meta_dia[d])
    with st.container(horizontal=True, vertical_alignment="center"):
        _frase = (f"Média **{_brl_md(_media)}** por dia de loja"
                  + (" fechado" if _parcial else ""))
        if _com_meta:
            _frase += (f" · meta 🥇 **{_brl_md(sum(meta_dia.values()) / len(meta_dia))}**/dia · "
                       f"**{_acima} de {len(_com_meta)}** dias na meta")
        st.markdown(_frase, width="stretch")
        ver_ant = st.toggle("Comparar com o ano anterior", key="daily_mes_ano_ant", width="content",
                            help="Traço cinza: o MESMO dia da semana, 52 semanas antes "
                                 "(segunda com segunda), nas mesmas lojas.")

    fig = go.Figure()

    # ---- semanas: faixas alternadas + cabeçalho com total e % da meta ----
    semanas = {}
    for i, d in enumerate(eixo):
        semanas.setdefault(d.isocalendar()[:2], []).append(i)
    for k, idx in enumerate(semanas.values()):
        i0, i1 = idx[0], idx[-1]
        if k % 2 == 0:
            fig.add_vrect(x0=i0 - 0.5, x1=i1 + 0.5, fillcolor="rgba(148, 163, 184, 0.13)",
                          line_width=0, layer="below")
        _fech = [eixo[i] for i in idx if eixo[i] in fechados]
        _tot = sum(total.at[d, "Valor"] for d in _fech)
        _met = sum(meta_dia.get(d, 0.0) for d in _fech)
        _periodo = (f"{eixo[i0]:%d}–{eixo[i1]:%d/%m}" if i0 != i1 else f"{eixo[i0]:%d/%m}")
        if not _fech:
            _txt = f"<b>{_periodo}</b> · semana começando"
        else:
            _txt = (f"<b>{_periodo}</b> · R$ {_k(_tot)}"
                    + (f" · {_tot / _met * 100:.0f}% da meta" if _met else "")
                    + (" até ontem" if len(_fech) < len(idx) else ""))
        fig.add_annotation(x=(i0 + i1) / 2, y=1.0, xref="x", yref="paper", yanchor="bottom",
                           text=_txt, showarrow=False, font=dict(size=12))

    # ---- barras por loja (cor fixa da loja) ----
    _opac = [0.35 if (_parcial and d == hoje) else 1.0 for d in eixo]
    for loja in [l for l in COR_LOJA if l in lojas_selecionadas]:
        _vals = [float(por_loja.get((d, loja), 0.0)) for d in eixo]
        if not any(_vals):
            continue
        fig.add_trace(go.Bar(
            x=rotulos, y=_vals, name=loja,
            marker=dict(color=COR_LOJA[loja], line=dict(width=0), opacity=_opac),
            hovertemplate=f"{loja}: R$ %{{y:,.0f}}<extra></extra>",
        ))

    # ---- venda registrada na loja errada: à vista, mas fora do valor do dia ----
    _fora_v = [float(_fora_dia.get(d, 0.0)) for d in eixo]
    if any(_fora_v):
        fig.add_trace(go.Bar(
            x=rotulos, y=[v or None for v in _fora_v], name="Fora da meta (loja trocada)",
            marker=dict(color="#CBD5E1", line=dict(width=0),
                        pattern=dict(shape="/", fgcolor="#64748B", size=6)),
            hovertemplate="Fora da meta (loja trocada): R$ %{y:,.0f}<extra></extra>",
        ))

    # ---- valor do dia escrito em cima + resumo do dia no hover ----
    _ped = total["Pedidos"].replace(0, pd.NA)
    resumo = [[
        f"{_DIAS_SEM[d.weekday()]}, {d:%d/%m}"
        + (f" (até {_hora_dado}, em andamento)" if _parcial and d == hoje else ""),
        int(total.at[d, "Pedidos"]), int(total.at[d, "Pecas"]),
        _brl(total.at[d, "Valor"] / _ped[d]) if pd.notna(_ped[d]) else "—",
        _num(total.at[d, "Pecas"] / _ped[d], 2) if pd.notna(_ped[d]) else "—",
        _brl(total.at[d, "Valor"] / total.at[d, "Pecas"], 2) if total.at[d, "Pecas"] else "—",
        _brl(total.at[d, "Valor"]),
    ] for d in eixo]
    fig.add_trace(go.Scatter(
        x=rotulos, y=total["Valor"] + _fora_v, mode="text",
        text=[(f"{_k(total.at[d, 'Valor'])}<br>até {_hora_dado}" if _parcial and d == hoje
               else _k(total.at[d, "Valor"])) for d in eixo],
        textposition="top center", textfont=dict(size=12), showlegend=False, customdata=resumo,
        hovertemplate=("<b>%{customdata[0]}</b> · total %{customdata[6]}<br>"
                       "%{customdata[1]} pedidos · %{customdata[2]} peças<br>"
                       "ticket %{customdata[3]} · PA %{customdata[4]} · %{customdata[5]}/peça"
                       "<extra></extra>"),
    ))

    # ---- meta do dia (a única referência no gráfico) ----
    if meta_dia:
        fig.add_trace(go.Scatter(
            x=rotulos, y=[meta_dia.get(d) for d in eixo], mode="lines", name="Meta 🥇 do dia",
            line=dict(color=COR_MARCADOR, width=2, dash="dash", shape="hvh"),
            hovertemplate="Meta 🥇 do dia: R$ %{y:,.0f}<extra></extra>",
        ))

    # ---- ano anterior (opcional): traço no mesmo dia da semana ----
    _y_ant = []
    if ver_ant:
        _hist = df_loja_base[df_loja_base["id_situacao"].isin(situacoes_venda)]
        _ant = _hist.groupby(_hist["Data"].dt.date)["Valor"].sum()
        _datas_ant = [d - timedelta(days=364) for d in eixo]
        _y_ant = [float(_ant.get(d, 0.0)) or None for d in _datas_ant]
        fig.add_trace(go.Scatter(
            x=rotulos, y=_y_ant, mode="markers", name=f"Mesmo dia da semana em {ano_c - 1}",
            customdata=[f"{d:%d/%m/%Y}" for d in _datas_ant],
            marker=dict(symbol="line-ew", size=34, line=dict(color=COR_ANO_ANTERIOR, width=3)),
            hovertemplate="Ano anterior (%{customdata}): R$ %{y:,.0f}<extra></extra>",
        ))

    # Peças embaixo da data: a comparação faturamento × peças fica coluna a
    # coluna, sem segundo eixo; R$/peça e PA estão no hover.
    _ticks = [f"{_DIAS_SEM_CURTO[d.weekday()]}<br>{d:%d/%m}<br><b>{int(total.at[d, 'Pecas'])} pç</b>"
              for d in eixo]
    _topo = max([float((total["Valor"] + _fora_v).max())] + list(meta_dia.values())
                + [v for v in _y_ant if v]) * 1.18
    _pt(fig).update_layout(
        height=420, barmode="stack", bargap=0.25, hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.09, xanchor="left", x=0,
                    traceorder="normal"),
        yaxis=dict(title="Faturamento (R$)", range=[0, _topo]),
        xaxis=dict(title="", type="category", tickmode="array", tickvals=rotulos, ticktext=_ticks),
        margin=dict(t=80, b=20, l=10, r=10),
    )
    st.plotly_chart(fig, width="stretch")
    st.caption("Faixas = semanas (seg–sáb). Peças vendidas embaixo de cada data; passe o mouse "
               "para pedidos, ticket, PA e R$ por peça."
               + (" Barra clara = hoje, ainda em andamento (fora da média, da contagem de dias "
                  "na meta e do % da semana)." if _parcial else "")
               + " Loja inteira — o filtro de colégio não se aplica aqui.")


def _meta_do_dia(r) -> float | None:
    """Meta 🥇 de hoje da loja: meta Ouro do mês ÷ dias de loja DELA. None se a
    loja não abre hoje ou não tem meta."""
    cal = [metas.calendario_da_loja(config, r["Loja"])]
    _, tot = metas.dias_de_loja_no_mes(ano_c, mes_c, dia_atual, cal)
    if pd.isna(r["Meta Ouro"]) or not tot or not metas.peso_do_dia(hoje, cal):
        return None
    return float(r["Meta Ouro"]) / tot


def _secao_hoje():
    """META DE HOJE — a pergunta de quem está na loja: quanto já saiu, quanto
    falta para o dia e quem ainda não vendeu. Loja inteira, como toda meta."""
    v_hoje = vendas_comp[vendas_comp["Data"].dt.date == hoje]
    por_loja = v_hoje.groupby("LojaConfig")["Valor"].sum()
    feito = float(v_hoje["Valor"].sum())
    n_ped = v_hoje["ID_pedido"].nunique()
    alvos = {r["Loja"]: _meta_do_dia(r) for _, r in metas_sel.iterrows()}
    alvo = sum(a for a in alvos.values() if a)

    with st.container(border=True):
        st.subheader(f":material/today: Meta de hoje — {_DIAS_SEM[hoje.weekday()]}, {hoje:%d/%m}",
                     anchor=False)
        c1, c2, c3 = st.columns([1, 1.5, 1.2], gap="medium")
        with c1:
            _falta = alvo - feito
            st.metric("Fechou o dia em" if hoje_encerrado else f"Vendido até {dado_em:%H:%M}",
                      _brl(feito),
                      delta=(f"{feito / alvo * 100:.0f}% da meta 🥇 ({_brl(alvo)})" if alvo
                             else "sem meta"),
                      delta_color="off", delta_arrow="off",
                      help="Meta 🥇 do dia = meta Ouro do mês ÷ dias de loja do mês.")
            _linhas = [f"**{n_ped}** pedidos · PA "
                       f"**{_num(v_hoje['Qtd Peças'].sum() / n_ped, 2) if n_ped else '—'}**"]
            if hoje_encerrado:
                if alvo:
                    _linhas.append("Meta do dia batida." if _falta <= 0 else
                                   f"Faltaram **{_brl_md(_falta)}** para a meta do dia.")
            else:
                perfil, _ = perfil_do_dia(
                    df_loja_base[df_loja_base["id_situacao"].isin(situacoes_venda)], hoje,
                    metas.inicio_do_horario(config, hoje))
                _frac = fracao_do_dia(perfil, dado_em) if len(perfil) else 0.0
                if _frac >= 0.10:
                    _linhas.append(f"No ritmo de um dia típico, fecha perto de "
                                   f"**{_brl_md(feito / _frac)}**.")
                elif alvo and _falta > 0:
                    _linhas.append(f"Faltam **{_brl_md(_falta)}** para a meta do dia.")
            st.caption("  \n".join(_linhas))
        with c2:
            for _, r in metas_sel.iterrows():
                a, f = alvos[r["Loja"]], float(por_loja.get(r["Loja"], 0.0))
                if a is None:
                    st.markdown(f"**{r['Loja']}** · {_brl_md(f)}")
                    continue
                st.progress(min(max(f / a, 0.0), 1.0),
                            text=f"**{r['Loja']}** · {_brl_md(f)} de {_brl_md(a)} · {f / a * 100:.0f}%")
        with c3:
            _equipe = df_metas_vendedor[df_metas_vendedor["Loja"].isin(lojas_selecionadas)]
            _v = vendas_comp_rede[vendas_comp_rede["Data"].dt.date == hoje].groupby("VendedorID")["Valor"].sum()
            _equipe = _equipe.assign(Hoje=_equipe["VendedorID"].map(_v).fillna(0.0))
            st.markdown("**Quem vendeu hoje**" if hoje_encerrado else "**Quem já vendeu hoje**")
            _com = _equipe[_equipe["Hoje"] > 0].sort_values("Hoje", ascending=False)
            if len(_com):
                st.caption(" · ".join(f"{r['Vendedor'].split()[0]} **{_brl_md(r['Hoje'])}**"
                                      for _, r in _com.iterrows()))
            else:
                st.caption("Nenhuma venda registrada ainda.")
            _sem = _equipe[_equipe["Hoje"] <= 0].sort_values("Vendedor")
            if len(_sem):
                st.caption(":orange[:material/person_off:] Sem venda hoje: "
                           + ", ".join(n.split()[0] for n in _sem["Vendedor"]))


def _situacao_por_loja():
    """O total esconde a loja que vai mal (dez/2026: "fecharia em Prata" com
    Natal abaixo da Prata). Uma coluna por loja: onde fecha e quanto precisa."""
    for col, (_, r) in zip(st.columns(len(metas_sel), gap="medium"), metas_sel.iterrows()):
        with col:
            if pd.isna(r["Meta Ouro"]):
                st.markdown(f"**:material/store: {r['Loja']}** · sem meta  \n{_brl_md(r['Vendido'])} vendidos")
                continue
            _n = r["Nivel Projetado"] if eh_mes_corrente else r["Nivel"]
            _verbo = "fecharia" if eh_mes_corrente else "fechou"
            _onde = (f"{_verbo} em {_badge_nivel(_n)}" if _n
                     else f":red[**{_verbo} abaixo da 🥈 Prata**]")
            _l = [f"**:material/store: {r['Loja']}** · {_onde}",
                  f"**{_brl_md(r['Vendido'])}** vendidos"
                  + (f" · projeção {_brl_md(r['Run Rate'])}" if eh_mes_corrente else "")]
            if not r["Proximo Nivel"]:
                _l.append("💎 Diamante batido")
            elif eh_mes_corrente and pd.notna(r["Ritmo Necessario"]):
                _l.append(f"Falta {_brl_md(r['Falta Proximo'])} para {_badge_nivel(r['Proximo Nivel'])}: "
                          f"**{_brl_md(r['Ritmo Necessario'])}/dia** (média atual {_brl_md(r['Media Dia'])})")
            else:
                _l.append(f"Falta {_brl_md(r['Falta Proximo'])} para {_badge_nivel(r['Proximo Nivel'])}")
            st.markdown("  \n".join(_l))


def _gravar_loja_trocada(fn):
    """Aplica `fn` ao bloco daily.loja_trocada no banco e recarrega a tela."""
    try:
        obter_repositorio_parametros().atualizar_chave(
            "daily", "loja_trocada", fn, usuario=identidade_atual()[1])
    except Exception as e:
        st.error(f"Não foi possível salvar: {e}", icon=":material/error:")
        return
    carregar_config.clear()
    st.rerun()


def _bloco_loja_trocada():
    """Vendas registradas na loja (ou com o vendedor) errada: o aviso, a conferência e a regra.
    Só o admin confere e muda a regra; os demais veem o que ficou fora."""
    conta = loja_trocada.conta_na_meta(config)
    trocadas = vendas_comp_todas[vendas_comp_todas["Loja Trocada"]]
    if len(trocadas):
        st.info(f"**{_brl_md(trocadas['Valor'].sum())}** em {trocadas['ID_pedido'].nunique()} pedidos "
                "foram registrados na loja errada. "
                + ("Estão somados na loja certa e **contam** para a meta." if conta else
                   "Aparecem aqui, mas **não contam** para a meta da loja nem dos vendedores."),
                icon=":material/swap_horiz:")
    sem_dono = vendas_comp_todas[vendas_comp_todas["Vendedor Errado"]]
    if len(sem_dono):
        st.caption(f":material/person_off: **{_brl_md(sem_dono['Valor'].sum())}** em "
                   f"{sem_dono['ID_pedido'].nunique()} pedidos saíram com o vendedor errado: contam "
                   "para a loja, mas para nenhum vendedor.")
    if not e_admin():
        return
    susp = loja_trocada.suspeitas(vendas_rede_todas, config, competencia)
    susp = susp[susp["Registrada em"].isin(lojas_selecionadas)
                | susp["Loja do vendedor"].isin(lojas_selecionadas)].reset_index(drop=True)
    confirmadas = pd.concat([trocadas, sem_dono])
    if not len(susp) and not len(confirmadas):
        return
    provaveis = susp[susp["Leitura"] == loja_trocada.LEITURA_ERRO]
    if len(provaveis):
        g = provaveis.iloc[0]
        st.warning(
            f"**{int(provaveis['Pedidos'].sum())}** pedidos ({_brl_md(provaveis['Valor'].sum())}) parecem "
            f"registrados na loja errada — {g['Data']:%d/%m}: vendedores de {g['Loja do vendedor']} em "
            f"{g['Registrada em']}. Enquanto não forem conferidos, contam como estão no Bling.",
            icon=":material/warning:")

    with st.expander("Vendas com loja ou vendedor errado"
                     + (f" — {len(susp)} para conferir" if len(susp) else ""),
                     icon=":material/swap_horiz:"):
        novo = st.toggle(
            "Contar na meta as vendas de loja errada", value=conta, key=f"lt_conta_{conta}",
            help="Desligado: a venda aparece no painel, mas não conta para a meta da loja nem do "
                 "vendedor. Ligado: conta na loja certa e para quem vendeu. Vale para todos os "
                 "usuários e todos os meses.")
        if novo != conta:
            _gravar_loja_trocada(lambda b: loja_trocada.definir_conta_na_meta(b, novo))

        if len(susp):
            st.markdown("**Para conferir** — selecione as linhas e diga o que foi")
            ev = exibir(
                susp.drop(columns=["IDs", "IDs Vendedor"]), PLACAR,
                {"Data": col_data("Data"), "Vendedores": col_texto("Vendedores", largura="large"),
                 "Pedidos": col_pecas("Pedidos"), "Valor": col_moeda("Valor")},
                on_select="rerun", selection_mode="multi-row",
                key=f"lt_susp_{competencia}_{'_'.join(lojas_selecionadas)}_{len(susp)}")
            grupos = susp.iloc[[i for i in ev.selection.rows if i < len(susp)]].to_dict("records")
            if grupos:
                _ids = {i for g in grupos for i in g["IDs"]}
                exibir(vendas_rede_todas[vendas_rede_todas["ID_pedido"].astype(str).isin(_ids)]
                       .sort_values("Hora Venda")[["Pedido", "Data", "Hora Venda", "Vendedor", "Colegio",
                                                   "Loja Bling", "Valor"]],
                       FILA, {"Pedido": col_texto("Pedido"), "Data": col_data("Data"),
                              "Hora Venda": st.column_config.DatetimeColumn("Hora", format="HH:mm"),
                              "Vendedor": col_texto("Vendedor"), "Colegio": col_colegio(),
                              "Loja Bling": col_texto("No Bling"), "Valor": col_moeda("Valor")})
            with st.container(horizontal=True):
                _decisao = None
                if st.button("Loja errada", icon=":material/swap_horiz:", disabled=not grupos,
                             help="A venda é da loja do vendedor. Conta ou não na meta conforme a "
                                  "chave acima."):
                    _decisao = loja_trocada.LOJA_ERRADA
                if st.button("Vendedor errado", icon=":material/person_off:", disabled=not grupos,
                             help="A loja está certa e o nome não. Continua contando para a loja e "
                                  "sai da meta desse vendedor."):
                    _decisao = loja_trocada.VENDEDOR_ERRADO
                if st.button("Está certo", icon=":material/check:", disabled=not grupos,
                             help="Loja e vendedor corretos: só some desta lista."):
                    _decisao = loja_trocada.ESTA_CERTO
            if _decisao:
                _quando = metas.agora_na_loja().isoformat(timespec="seconds")
                _quem = identidade_atual()[1]
                _gravar_loja_trocada(
                    lambda b: loja_trocada.registrar(b, grupos, _decisao, _quem, _quando))
        if len(confirmadas):
            st.markdown("**Confirmadas** — selecione para desfazer")
            _dec = loja_trocada.decisoes(config)
            _t = confirmadas.sort_values(["Data", "Hora Venda"]).reset_index(drop=True)
            _t["Por"] = [(_dec.get(str(i)) or {}).get("por", "") for i in _t["ID_pedido"]]
            _t["Em"] = pd.to_datetime([(_dec.get(str(i)) or {}).get("em") for i in _t["ID_pedido"]])
            _t["Erro"] = _t["Vendedor Errado"].map({True: "Vendedor", False: "Loja"})
            ev = exibir(_t[["Pedido", "Erro", "Data", "Vendedor Bling", "Loja Bling", "LojaConfig", "Valor", "Por", "Em"]],
                        FILA, {"Pedido": col_texto("Pedido"), "Data": col_data("Data"),
                               "Vendedor Bling": col_texto("Vendedor no Bling"),
                               "Erro": col_texto("O que estava errado"),
                               "Loja Bling": col_texto("Loja no Bling"),
                               "LojaConfig": col_texto("Loja certa"), "Valor": col_moeda("Valor"),
                               "Por": col_texto("Conferido por"), "Em": col_data("Em")},
                        on_select="rerun", selection_mode="multi-row",
                        key=f"lt_conf_{competencia}_{'_'.join(lojas_selecionadas)}_{len(_t)}")
            _desf = _t.iloc[[i for i in ev.selection.rows if i < len(_t)]]["ID_pedido"].tolist()
            if st.button("Desfazer", icon=":material/undo:", disabled=not _desf):
                _gravar_loja_trocada(lambda b: loja_trocada.desfazer(b, _desf))
        st.caption("Muda só o Daily: no Bling o pedido, a nota e o estoque seguem na loja em que "
                   "foram registrados.")


# =================================================================
# ORDEM DA TELA (leitura do gestor, do veredito ao detalhe):
#   Meta de hoje → Metas → Reunião do dia → Vendedores → Colégios → Para resolver agora → Análise livre
# Cada seção é um retângulo com o título dentro.
# =================================================================
if eh_mes_corrente and metas.peso_do_dia(hoje, calendarios_sel) > 0:
    _secao_hoje()

with st.container(border=True):
    # =================================================================
    # BLOCO 1 — METAS (competência)
    # =================================================================
    st.subheader(f":material/target: Metas — {rotulo_comp}", anchor=False)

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

    # Faturamento e PA são metas diferentes: cada uma com o seu nível (antes o
    # card "Nível conquistado" mostrava o do faturamento com o do PA embaixo).
    k1, k2, k3, k4, k5 = st.columns(5)
    with k1:
        st.metric(":material/payments: Vendido no mês", _brl(resumo_fat["vendido"]),
                  delta=f"{_num(agg_pa['pedidos'])} pedidos · {_num(agg_pa['pecas'])} peças",
                  delta_color="off", delta_arrow="off")
    with k2:
        _ouro_m = (agg_fat["metas"] or {}).get("ouro")
        st.metric(":material/military_tech: Nível conquistado", _badge_nivel(resumo_fat["nivel"]),
                  delta=(f"{resumo_fat['vendido'] / _ouro_m * 100:.0f}% da meta 🥇 Ouro"
                         if _ouro_m else "sem meta"),
                  delta_color="off", delta_arrow="off",
                  help="Nível já atingido no faturamento do mês.")
    with k3:
        if resumo_fat["proximo_nivel"]:
            ritmo = resumo_fat["ritmo_necessario"]
            st.metric(f":material/target: Falta p/ {resumo_fat['proximo_nivel']}", _brl(resumo_fat["falta"]),
                      delta=(f"{_brl(ritmo)}/dia · {_num(resumo_fat['dias_restantes'], 0)} dias de loja"
                             if ritmo else "sem dias restantes"),
                      delta_color="off", delta_arrow="off",
                      help="Quanto falta para o próximo nível e quanto isso pede por dia de "
                           "loja que resta no mês (domingo e feriado não contam).")
        else:
            st.metric(":material/target: Falta", "—",
                      delta="Diamante batido" if resumo_fat["nivel"] else "sem meta",
                      delta_color="off", delta_arrow="off")
    with k4:
        st.metric(":material/query_stats: Projeção do mês", _brl(resumo_fat["run_rate"]),
                  delta=f"fecharia em {_badge_nivel(resumo_fat['nivel_projetado'])}",
                  delta_color="off", delta_arrow="off",
                  help=f"Média por dia de loja ({_num(dias_dec, 0)} decorridos, contando hoje) × "
                       f"{_num(dias_tot, 0)} dias de loja do mês. Domingo e feriado não contam.")
    with k5:
        st.metric(":material/shopping_bag: PA do mês", _num(resumo_pa["pa"], 2) if resumo_pa["pa"] else "—",
                  delta=(_badge_nivel(resumo_pa["nivel"]) if agg_pa["metas"] else "sem meta de PA"),
                  delta_color="off", delta_arrow="off",
                  help="Peças por atendimento: Σpeças ÷ Σpedidos do mês, com o nível da meta de PA.")


    if len(lojas_selecionadas) > 1:
        _situacao_por_loja()
    _bloco_loja_trocada()

    def _bullet(fig, rotulo, valor, metas_d, indice, total, formato="brl", projecao=None):
        """Uma linha de bullet chart: faixas ordinais no fundo, barra do realizado,
        marcador no próximo nível a conquistar. Loja sem meta mostra só o
        realizado, com "sem meta" — antes a linha sumia e ficava um buraco."""
        altura = 1 / total
        y0 = 1 - (indice + 1) * altura + altura * 0.18
        y1 = 1 - indice * altura - altura * 0.18
        numero = ({"prefix": "R$ ", "valueformat": ",.0f"} if formato == "brl"
                  else {"valueformat": ".2f"})
        if not metas_d or metas_d.get("ouro") is None:
            if valor is None or pd.isna(valor):
                return
            fig.add_trace(go.Indicator(
                mode="number+gauge", value=valor, number=numero,
                title={"text": f"<b>{rotulo}</b><br><span style='font-size:11px;color:gray'>"
                               "sem meta</span>", "font": {"size": 13}},
                gauge={"shape": "bullet", "axis": {"range": [0, max(valor * 1.25, 1)],
                                                   "tickfont": {"size": 10}},
                       "bgcolor": "rgba(0,0,0,0)", "borderwidth": 0,
                       "bar": {"color": COR_REALIZADO, "thickness": 0.42}},
                domain={"x": [0.28, 0.96], "y": [max(y0, 0), min(y1, 1)]},
            ))
            return
        p = metas_d.get("prata") or 0
        o = metas_d.get("ouro") or 0
        d = metas_d.get("diamante") or o
        eixo_max = max(d * 1.12, valor * 1.06, o * 1.2, (projecao or 0) * 1.04)
        if projecao:
            # O Indicator reserva 25% do domínio (0,28–0,96) para o número.
            _x = 0.28 + 0.68 * 0.75 * projecao / eixo_max
            fig.add_shape(type="line", xref="paper", yref="paper", x0=_x, x1=_x, y0=max(y0, 0),
                          y1=min(y1, 1), line=dict(color=COR_REALIZADO, width=2, dash="dot"))
        cls = metas.classificar_nivel(valor, metas_d)
        marcador = cls["proximo_valor"] or d

        fig.add_trace(go.Indicator(
            mode="number+gauge",
            value=valor,
            number=numero,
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
            _bullet(fig_fat, r["Loja"], r["Vendido"], _metas_da_linha(r, "Meta"), i, n_fat,
                    projecao=r["Run Rate"] if eh_mes_corrente else None)
        if mostrar_total:
            _bullet(fig_fat, "TOTAL", resumo_fat["vendido"], agg_fat["metas"], n_fat - 1, n_fat,
                    projecao=resumo_fat["run_rate"] if eh_mes_corrente else None)
        if not any(_metas_da_linha(r, "Meta") for _, r in metas_sel.iterrows()):
            st.info("Sem meta de faturamento cadastrada para o período.")
        else:
            _pt(fig_fat).update_layout(height=90 * n_fat + 30, margin=dict(t=25, b=20, l=10, r=20))
            st.plotly_chart(fig_fat, width="stretch")
            st.caption("Faixas = 🥈 Prata · 🥇 Ouro · 💎 Diamante (mais escuro = mais alto). "
                       "Barra azul = realizado · traço dourado = próximo nível"
                       + (" · pontilhado = onde o ritmo atual fecha o mês." if eh_mes_corrente else "."))

    with col_b2:
        st.markdown("**PA — Peças por Atendimento**")
        n_pa = len(metas_sel) + (1 if mostrar_total else 0)
        fig_pa = go.Figure()
        for i, (_, r) in enumerate(metas_sel.iterrows()):
            _bullet(fig_pa, r["Loja"], r["PA"], _metas_da_linha(r, "PA Meta"), i, n_pa, formato="num")
        if mostrar_total:
            _bullet(fig_pa, "TOTAL", resumo_pa["pa"], agg_pa["metas"], n_pa - 1, n_pa, formato="num")
        if not any(_metas_da_linha(r, "PA Meta") for _, r in metas_sel.iterrows()):
            st.info("Sem meta de PA cadastrada para o período.")
        else:
            _pt(fig_pa).update_layout(height=90 * n_pa + 30, margin=dict(t=25, b=20, l=10, r=20))
            st.plotly_chart(fig_pa, width="stretch")
            st.caption("PA agregado é Σpeças ÷ Σpedidos (média ponderada), não a média dos PAs das lojas.")

    # -----------------------------------------------------------------
    # Como o mês está andando — Dia a dia (barras por semana) × Acumulado
    # -----------------------------------------------------------------
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**:material/show_chart: Como o mês está andando**", width="content")
        visao_mes = st.segmented_control(
            "Visão do mês", ["Dia a dia", "Acumulado"], default="Dia a dia",
            key="daily_visao_mes", label_visibility="collapsed",
        ) or "Dia a dia"
    if visao_mes == "Dia a dia":
        _grafico_dia_a_dia()
    else:
        _grafico_acumulado()

    # -----------------------------------------------------------------
    # Detalhe por loja
    # -----------------------------------------------------------------
    with st.expander(f"Detalhe por loja — {rotulo_comp}", expanded=False,
                     icon=":material/list_alt:"):
        det_loja = metas_sel.copy()
        det_loja["Nível"] = det_loja["Nivel"].map(lambda v: _badge_nivel(v))
        det_loja["PA Nível"] = [_badge_nivel(n) if pd.notna(m) else "sem meta"
                                for n, m in zip(det_loja["PA Nivel"], det_loja["PA Meta Ouro"])]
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
        _vendas_hist = df_loja_base[df_loja_base["id_situacao"].isin(situacoes_venda)
                                    & ~df_loja_base["Fora da Meta"]]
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
            # Nível e linhas de meta só nos meses com meta CADASTRADA: o valor
            # legado é o mesmo em todo mês e dava 💎 a janeiro sem ninguém ter
            # definido meta para janeiro.
            _ok = [x["origem"] == "configurada" for x in _hist]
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
                # Valor escrito: janeiro é ~6× os outros meses e achata as barras.
                text=[f"{EMOJI_NIVEL.get(x['nivel'], '') if ok else ''} {_k(x['vendido'])}".strip()
                      for x, ok in zip(_hist, _ok)],
                textposition="outside",
                customdata=[[_badge_nivel(x["nivel"]) if ok else "sem meta cadastrada",
                             x["pa"], x["pedidos"]] for x, ok in zip(_hist, _ok)],
                hovertemplate=("<b>%{x}</b><br>Faturamento: R$ %{y:,.0f}<br>"
                               "Nível: %{customdata[0]}<br>PA: %{customdata[1]:.2f}"
                               "<extra></extra>"),
            ))
            # Metas na rampa neutra sequencial (mais escuro = nível mais alto)
            for _n, _cor in (("prata", FAIXA_PRATA), ("ouro", FAIXA_OURO),
                             ("diamante", FAIXA_DIAMANTE)):
                _fig_h.add_trace(go.Scatter(
                    x=_rot,
                    y=[(x["metas"] or {}).get(_n) if ok else None for x, ok in zip(_hist, _ok)],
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

            # O mês em andamento ainda não fechou: não entra na conta.
            _fech = [x for x, ok in zip(_hist, _ok)
                     if ok and not (eh_mes_corrente and x["competencia"] == competencia)]
            st.caption(
                f"**{sum(1 for x in _fech if x['nivel'])}** de **{len(_fech)}** meses fechados com "
                f"meta cadastrada chegaram ao menos à 🥈 Prata. Os {len(_hist) - _n_config} meses sem "
                "meta cadastrada mostram só o vendido, sem linhas nem medalha."
            )

# =================================================================
# REUNIÃO DO DIA — a pauta dos 5 minutos de abertura (só no mês corrente)
# Ontem contra a meta do dia, quem se destacou, quem está a um dia bom de
# subir de nível e quanto cada um precisa hoje. Sempre a loja inteira (não
# segue colégio nem período).
# =================================================================
if eh_mes_corrente:
    # "Ontem" = último dia de LOJA antes de hoje (na segunda, é o sábado).
    ontem = next((d for d in (hoje - timedelta(days=k) for k in range(1, 15))
                  if metas.peso_do_dia(d, calendarios_sel) > 0), hoje - timedelta(days=1))
    _sit = df_loja_base["id_situacao"].isin(situacoes_venda) & ~df_loja_base["Fora da Meta"]
    _v_ontem = df_loja_base[_sit & (df_loja_base["Data"].dt.date == ontem)]
    _fat_ontem = float(_v_ontem["Valor"].sum())
    _ped_ontem = _v_ontem["ID_pedido"].nunique()
    _meta_ontem = (agg_fat["metas"]["ouro"] * metas.peso_do_dia(ontem, calendarios_sel) / dias_tot
                   if agg_fat["metas"] and dias_tot and (ontem.year, ontem.month) == (ano_c, mes_c)
                   else None)

    # Na segunda o "ontem" é o sábado: dizer "Ontem (sábado)" confundia.
    _foi_ontem = ontem == hoje - timedelta(days=1)
    _rot_ontem = "ontem" if _foi_ontem else _DIAS_SEM_CURTO[ontem.weekday()]
    _vend_hoje = df_metas_vendedor[df_metas_vendedor["Loja"].isin(lojas_selecionadas)].copy()
    # Venda de ontem do vendedor em qualquer loja ("venda é venda").
    _v_ontem_rede = df_detalhado[df_detalhado["id_situacao"].isin(situacoes_venda)
                                 & ~df_detalhado["Fora da Meta"]
                                 & (df_detalhado["Data"].dt.date == ontem)]
    _vend_hoje["Ontem"] = _vend_hoje["VendedorID"].map(
        _v_ontem_rede.groupby("VendedorID")["Valor"].sum()).fillna(0.0)

    with st.container(border=True):
        st.subheader(f":material/groups: Reunião do dia — {_DIAS_SEM[hoje.weekday()]}, "
                     f"{hoje:%d/%m}", anchor=False)
        r1, r2, r3 = st.columns([1, 1.2, 1.4], gap="medium")
        with r1:
            st.metric(
                (f"Ontem ({_DIAS_SEM[ontem.weekday()]}, {ontem:%d/%m})" if _foi_ontem else
                 f"Último dia de loja ({_DIAS_SEM[ontem.weekday()]}, {ontem:%d/%m})"),
                _brl(_fat_ontem),
                delta=(f"{(_fat_ontem / _meta_ontem - 1) * 100:+.0f}% vs meta 🥇 do dia "
                       f"({_brl(_meta_ontem)})" if _meta_ontem else None),
                help="Meta 🥇 do dia = meta Ouro do mês ÷ dias de loja do mês.",
            )
            st.caption(f"**{_ped_ontem}** pedidos · PA "
                       f"**{_num(_v_ontem['Qtd Peças'].sum() / _ped_ontem, 2) if _ped_ontem else '—'}**")
        with r2:
            st.markdown("**Destaques de ontem**" if _foi_ontem else
                        f"**Destaques de {_DIAS_SEM[ontem.weekday()]}**")
            _top = _vend_hoje[_vend_hoje["Ontem"] > 0].nlargest(3, "Ontem")
            if len(_top) == 0:
                st.caption("Nenhuma venda registrada ontem.")
            # 1º/2º/3º, não 🥇🥈🥉: na tela as medalhas são os NÍVEIS da meta, e
            # o 1º lugar abaixo da Prata aparecia com 🥇.
            for i, (_, r) in enumerate(_top.iterrows()):
                st.markdown(f"**{i + 1}º** {r['Vendedor']} — {_brl_md(r['Ontem'])}")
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

# =================================================================
# BLOCO 2 — VENDEDORES (competência)
# SEM retângulo de seção: os cards já são caixas, e caixa dentro de caixa
# só somava margem (decisão de dez/2026).
# =================================================================
st.subheader(f":material/person: Vendedores — {rotulo_comp}", anchor=False)

vend_sel = df_metas_vendedor[df_metas_vendedor["Loja"].isin(lojas_selecionadas)].copy()
# Sem atribuição: o realizado vem das vendas NAS lojas selecionadas (o
# df_metas_vendedor soma todas as lojas e o aviso ignorava o filtro de loja).
_ids_sem = set(df_metas_vendedor.loc[df_metas_vendedor["Loja"] == "Sem atribuição", "VendedorID"])
sem_atribuicao = (
    vendas_comp[vendas_comp["VendedorID"].isin(_ids_sem)]
    .groupby("Vendedor")["Valor"].sum()
)
sem_atribuicao = sem_atribuicao[sem_atribuicao > 0]

_ref_loja = metas_sel.set_index("Loja")[["PA", "Ticket Medio"]].to_dict("index")
# PA na prática: % de pedidos de 1 peça e % que levou conjunto (cima + baixo).
# Na loja (as lojas da tela) e por vendedor (na rede, "venda é venda").
_pa_loja = indicadores_pa(vendas_comp)
_pa_vend = indicadores_pa(vendas_comp_rede, por="VendedorID")
_pa_loja_por = {l: r for l, r in indicadores_pa(vendas_comp, por="LojaConfig").iterrows()}


_ROTULO_RITMO = {"Diamante": "ritmo Diamante", "Ouro": "ritmo Ouro", "Prata": "ritmo Prata"}


def _seta(valor, ref, menor_e_melhor=False):
    """▲/▼ contra a loja, com a cor dizendo se é bom (verde) ou ruim (vermelho).
    Diferença de até 2% da referência = '=' (empate técnico)."""
    if valor is None or ref is None or pd.isna(valor) or pd.isna(ref) or not ref:
        return ""
    if abs(valor - ref) <= abs(ref) * 0.02:
        return ":gray[=]"
    acima = valor > ref
    bom = (not acima) if menor_e_melhor else acima
    return f":{'green' if bom else 'red'}[{'▲' if acima else '▼'}]"


def _regua_vendedor(r, projetar=True):
    """Régua do vendedor: barra = vendido; faixas 🥈🥇💎 nos valores da meta
    DELE (mesma rampa neutra do bullet da loja); traço pontilhado = onde o
    ritmo atual fecha o mês. Responde "a que distância está de cada nível".
    `projetar=False` (vendedor parado): sem o traço — ele supõe que segue vendendo."""
    p, o, d = (float(r[f"Meta {n}"]) for n in ("Prata", "Ouro", "Diamante"))
    vendido = float(r["Vendido"])
    proj = (float(r["Run Rate"]) if projetar and eh_mes_corrente and pd.notna(r["Run Rate"])
            else None)
    topo = max(d * 1.1, vendido * 1.05, (proj or 0) * 1.04)
    fig = go.Figure()
    for x0, x1, cor in ((0, p, FAIXA_PRATA), (p, o, FAIXA_OURO), (o, d, FAIXA_DIAMANTE)):
        fig.add_shape(type="rect", x0=x0, x1=x1, y0=0, y1=1, fillcolor=cor, line_width=0, layer="below")
    fig.add_trace(go.Bar(x=[vendido], y=[0.5], orientation="h", width=0.42,
                         marker=dict(color=COR_REALIZADO, line=dict(width=0)), hoverinfo="skip"))
    # Divisões entre os níveis + o emoji do nível em cima de cada uma (os
    # valores ficam no texto "Próximo: … falta R$ X": três rótulos de número
    # colados se sobrepunham na largura do card).
    for v, emoji in ((p, "🥈"), (o, "🥇"), (d, "💎")):
        fig.add_shape(type="line", x0=v, x1=v, y0=0, y1=1, line=dict(color="white", width=2))
        fig.add_annotation(x=v, y=1, yref="y", yanchor="bottom", text=emoji, showarrow=False,
                           font=dict(size=13))
    if proj:
        fig.add_shape(type="line", x0=proj, x1=proj, y0=-0.05, y1=1.05,
                      line=dict(color=COR_REALIZADO, width=2, dash="dot"))
    _pt(fig).update_layout(
        height=58, margin=dict(t=20, b=2, l=4, r=14), showlegend=False, bargap=0,
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",   # deixa ver o tom do card
        xaxis=dict(range=[0, topo], visible=False, fixedrange=True),
        yaxis=dict(visible=False, range=[0, 1], fixedrange=True),
    )
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False, "staticPlot": True})


# Fundo do card = RITMO do vendedor, nas cores dos níveis (fundo, borda). Bem
# claro de propósito: no aperto a maioria fica abaixo da Prata, e um vermelho
# forte viraria alarme na tela toda. O emoji e o texto do ritmo continuam — a cor
# nunca é o único sinal. Parado ou sem meta: card neutro.
# Translúcida: sobre o branco dá o pastel (#E6F4FD, #FFF6D9, #EFF2F6, #FDECEA) e no
# tema escuro só tinge, sem apagar o texto claro. Não troque por detecção de tema:
# st.context.theme diz "dark" em PC escuro mesmo com o Hub desenhado claro.
TOM_RITMO = {
    "diamante": ("rgba(116,194,244,.18)", "#A9D8F5"),
    "ouro": ("rgba(255,205,44,.18)", "#F0D584"),
    "prata": ("rgba(166,183,205,.18)", "#C5CEDA"),
    "abaixo": ("rgba(244,149,138,.18)", "#F3BDB7"),
}


def _css_cards():
    """CSS porque o st.container não tem cor de fundo; pega só os containers com
    a key `cardv_<tom>_…`. A 2ª regra tira a caixa branca do gráfico do st.metric."""
    st.html("<style>" + "".join(
        f'[class*="st-key-cardv_{tom}_"] {{ background-color: {fundo}; border-color: {borda}; }}'
        for tom, (fundo, borda) in TOM_RITMO.items())
        + '[class*="st-key-cardv_"] [data-testid="stMetricChart"] svg '
          '{ background-color: transparent !important; }</style>')


def _card_vendedor(r):
    """Um vendedor de relance, na ordem em que o gestor pergunta: em que ritmo
    está (grande, no canto) → quanto vendeu e como foram os dias → o cadastro
    bate com a venda? (início/fim) → a que distância de cada nível (régua) →
    o próximo passo em R$/dia contra a média atual → PA, ticket, 1 peça e
    conjunto contra a loja → onde vende. Compacto (dez/2026): 10 cards eram
    4 telas de rolagem."""
    loja_v = r["Loja"]
    cal_v = [metas.calendario_da_loja(config, loja_v)]
    _ini = int(r.get("Inicio Dia")) if pd.notna(r.get("Inicio Dia")) else 1
    _fim = int(r.get("Fim Dia")) if pd.notna(r.get("Fim Dia")) else dias_no_mes
    # Dias de loja da JANELA dele no mês (início/fim do cadastro), até hoje.
    dias_v = [date(ano_c, mes_c, d) for d in range(_ini, min(dia_atual, _fim) + 1)
              if metas.peso_do_dia(date(ano_c, mes_c, d), cal_v) > 0]
    vend_v = vendas_comp_rede[vendas_comp_rede["VendedorID"] == r["VendedorID"]]
    por_dia = vend_v.groupby(vend_v["Data"].dt.date)["Valor"].sum()
    serie = [float(por_dia.get(d, 0.0)) for d in dias_v]
    tem_meta = pd.notna(r["Meta Ouro"]) and bool(r["Meta Ouro"])
    # Trabalhou no dia mesmo que a venda esteja fora da meta (loja trocada).
    _dias_vend = set(vendas_rede_todas.loc[(vendas_rede_todas["VendedorID"] == r["VendedorID"])
                                           & (vendas_rede_todas["Valor"] > 0), "Data"].dt.date)
    sinais = (sinais_de_janela(dias_v, _dias_vend, hoje,
                               tem_inicio=_ini > 1, tem_fim=_fim < dias_no_mes)
              if eh_mes_corrente else {"inicio_tardio": None, "parado": False})

    _ritmo = r["Nivel Projetado"] if eh_mes_corrente else r["Nivel"]
    _tom = ("neutro" if not tem_meta or sinais["parado"] else (_ritmo or "abaixo").lower())
    with st.container(border=True, key=f"cardv_{_tom}_{r['VendedorID']}"):
        # ---- quem é ----
        # A loja já está no título do grupo (ou no filtro): só o nível.
        _sub = r["Nivel Vendedor"] or ""
        st.markdown(f"**{r['Vendedor']}**" + (f" · :gray[{_sub}]" if _sub else ""))

        # ---- quanto vendeu (com os dias) + o RITMO em destaque, lado a lado ----
        # Lado a lado e não empilhados: o ritmo sozinho no cabeçalho deixava um
        # vão de ~90 px sob o nome em todo card.
        with st.container(horizontal=True, vertical_alignment="top"):
            # `ontem` = último dia de loja antes de hoje (calculado na Reunião do dia).
            _ontem_v = float(por_dia.get(ontem, 0.0)) if eh_mes_corrente else None
            st.metric("Vendido no mês", _brl(r["Vendido"]),
                      delta=(f"{_rot_ontem} {_brl(_ontem_v)}" if _ontem_v is not None else None),
                      delta_color="primary", delta_arrow="off",
                      chart_data=serie if any(serie) else None, chart_type="bar",
                      help="Barras: venda de cada dia de loja do mês até hoje.", width="stretch")
            if tem_meta and not eh_mes_corrente:
                _n = r["Nivel"]
                st.metric(f"Fechou em {_n}" if _n else "Abaixo da Prata", EMOJI_NIVEL.get(_n, "🔴"),
                          width="content")
            elif sinais["parado"]:
                st.metric("Sem venda", "⏸️", width="content",
                          help="Sem venda há vários dias de loja: a projeção não se aplica.")
            elif tem_meta:
                _n = r["Nivel Projetado"]
                # Rótulo curto: "Ritmo abaixo da Prata" empurrava o emoji para baixo.
                st.metric(f"Ritmo {_n}" if _n else "Abaixo da Prata", EMOJI_NIVEL.get(_n, "🔴"),
                          width="content",
                          help="Nível em que fecharia o mês mantendo a média diária atual "
                               f"(projeção {_brl(r['Run Rate'])}).")

        if r["Fora Meta"]:
            st.caption(f":gray[:material/swap_horiz:] Mais **{_brl_md(r['Fora Meta'])}** registrados "
                       "na loja errada: fora da meta.")

        # ---- o cadastro bate com a venda? ----
        # Sem início/fim cadastrado a meta conta o mês inteiro: quem entrou no
        # dia 9 parecia atrasado e quem saiu seguia "no ritmo Ouro" (dez/2026).
        if sinais["inicio_tardio"]:
            st.caption(f":orange[:material/info:] 1ª venda do mês em "
                       f"{sinais['inicio_tardio']:%d/%m}, mas a meta conta o mês inteiro. "
                       "Entrou depois? Registre o início em *Configurações → Comercial*.")
        if sinais["parado"]:
            _desde = (f"desde {sinais['parado_desde']:%d/%m}" if sinais["parado_desde"]
                      else "no mês")
            st.caption(f":orange[:material/pause_circle:] Sem venda {_desde} "
                       f"({sinais['dias_parado']} dias de loja). Saiu ou está de folga? "
                       "Registre o fim em *Configurações → Comercial*.")

        if not tem_meta:
            st.caption("Sem meta nesta competência.")
        else:
            # ---- régua com os níveis ----
            _pct = r["Vendido"] / r["Meta Ouro"] * 100
            _projetar = eh_mes_corrente and not sinais["parado"]
            st.caption(f"**{_pct:.0f}%** da meta 🥇 Ouro"
                       + (f" · ┊ = projeção {_brl_md(r['Run Rate'])}" if _projetar else ""))
            _regua_vendedor(r, projetar=_projetar)

            # ---- próximo passo: quanto precisa por dia × média atual ----
            if eh_mes_corrente:
                _faz = r["Media Dia"]
                _media_txt = (f"média atual **{_brl_md(_faz)}**" if pd.notna(_faz) else "")
                _ordem = ["Prata", "Ouro", "Diamante"]
                _prox = r["Proximo Nivel"]
                if _prox:
                    _linhas = [f"Próximo: {_badge_nivel(_prox)} — falta "
                               f"**{_brl_md(r['Falta Proximo'])}**"]
                    _por_dia = []
                    if pd.notna(r["Ritmo Necessario"]):
                        _por_dia.append(f"{EMOJI_NIVEL[_prox]} **{_brl_md(r['Ritmo Necessario'])}**")
                    # O nível do RITMO, quando fica ACIMA do próximo: quanto precisa
                    # por dia para fechar nele.
                    _proj = r["Nivel Projetado"]
                    if (not sinais["parado"] and _proj in _ordem and _prox in _ordem
                            and _ordem.index(_proj) > _ordem.index(_prox)
                            and pd.notna(r["Dias Restantes"]) and r["Dias Restantes"] > 0):
                        _req = max(float(r[f"Meta {_proj}"]) - r["Vendido"], 0) / r["Dias Restantes"]
                        _por_dia.append(f"{EMOJI_NIVEL[_proj]} **{_brl_md(_req)}**")
                    if _por_dia or _media_txt:
                        _linhas.append("Por dia: " + " · ".join(
                            _por_dia + ([_media_txt] if _media_txt else [])))
                    st.markdown("  \n".join(_linhas))
                else:
                    st.markdown("💎 **Diamante batido**" + (f" · {_media_txt}" if _media_txt else ""))

        # ---- contra a loja dele + onde vende (uma legenda só) ----
        ref = _ref_loja.get(loja_v, {})
        _pv = _pa_vend.loc[r["VendedorID"]] if r["VendedorID"] in _pa_vend.index else None
        _pl = _pa_loja_por.get(loja_v)
        _partes = [
            f"PA **{_num(r['PA'], 2)}** {_seta(r['PA'], ref.get('PA'))}",
            f"ticket **{_brl_md(r['Ticket Medio'])}** {_seta(r['Ticket Medio'], ref.get('Ticket Medio'))}",
        ]
        if _pv is not None and _pl is not None:
            _partes += [
                f"1 peça **{_pv['% 1 peça']:.0f}%** {_seta(_pv['% 1 peça'], _pl['% 1 peça'], True)}",
                f"conjunto **{_pv['% conjunto']:.0f}%** {_seta(_pv['% conjunto'], _pl['% conjunto'])}",
            ]
        _legenda = " · ".join(_partes) + f" · {_num(r['Pedidos'])} pedidos"
        tot_v = vend_v["Valor"].sum()
        if tot_v > 0:
            top_c = vend_v.groupby("Colegio")["Valor"].sum().sort_values(ascending=False).head(3)
            _legenda += "  \n:material/school: " + " · ".join(
                f"{c} {v / tot_v * 100:.0f}%" for c, v in top_c.items())
        st.caption(_legenda)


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
        _css_cards()
        # Com mais de uma loja na tela, um grupo por loja (na ordem do cadastro).
        _por_linha = 3
        _grupos = [(l, vend_sel[vend_sel["Loja"] == l]) for l in COR_LOJA if l in set(vend_sel["Loja"])]
        for loja_g, grupo in _grupos:
            if len(_grupos) > 1:
                st.markdown(f"**:material/store: {loja_g}** · {len(grupo)} vendedor(es)")
            for i in range(0, len(grupo), _por_linha):
                for col, (_, r) in zip(st.columns(_por_linha),
                                       grupo.iloc[i:i + _por_linha].iterrows()):
                    with col:
                        _card_vendedor(r)
        st.caption("▲▼ comparam com a loja do vendedor (verde = melhor; em *1 peça*, menos é melhor). "
                   "┊ na régua = onde o ritmo atual fecha o mês. Fundo do card = "
                   + ("ritmo" if eh_mes_corrente else "nível em que fechou")
                   + ": azul 💎, amarelo 🥇, cinza 🥈, rosado abaixo da Prata, branco parado ou sem meta.")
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
        # Três grupos que NÃO se sobrepõem (conjunto tem 2+ peças): somam 100.
        _conj, _uma = (round(_pa_loja.iloc[0][c]) for c in ("% conjunto", "% 1 peça"))
        st.caption(
            f":material/lightbulb: **PA na prática** (loja, no mês): de cada 100 pedidos, "
            f"**{_conj}** levam o conjunto (cima + baixo), **{_uma}** saem com uma peça só e "
            f"**{100 - _conj - _uma}** levam 2 ou mais peças sem formar conjunto. Oferecer a outra "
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

with st.container(border=True):
    # =================================================================
    # BLOCO 3 — COLÉGIOS (competência)
    # =================================================================
    st.subheader(f":material/school: Colégios — {rotulo_comp}", anchor=False)

    if len(vendas_comp_todas) > 0:
        por_colegio = (
            vendas_comp_todas.groupby("Colegio")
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
        # Base pequena não compara: R$ 300 → R$ 4.000 é "+1.233%" e não diz
        # nada. Abaixo de R$ 1 mil no ano anterior a célula fica vazia.
        # round + 0.0: −0,3% virava "−0%" na tela.
        por_colegio["Var"] = [round((v / a - 1) * 100) + 0.0 if a >= 1000 else None
                              for v, a in zip(por_colegio["Valor"], por_colegio["Ano Anterior"])]
        total_col = por_colegio["Valor"].sum()
        por_colegio["Participacao"] = (por_colegio["Valor"] / total_col * 100) if total_col else 0
        por_colegio["PA"] = por_colegio["Pecas"] / por_colegio["Pedidos"].replace(0, pd.NA)
        por_colegio = por_colegio.sort_values("Valor", ascending=False)

        # Tabela mais larga que o gráfico: com metade da tela ela cortava
        # colunas (Peças, PA) e o nome "Sem Colégio".
        col_g, col_t = st.columns([2, 3])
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
            "ponto do mês); sem variação quando o ano anterior vendeu menos de R\\$ 1 mil. "
            "Colégio não tem meta própria — é o detalhamento da venda da loja."
            + (f" Inclui {_brl_md(fora_da_meta['Valor'].sum())} de loja trocada, que não contam na meta."
               if len(fora_da_meta) else "")
        )
    else:
        st.info(f"Sem vendas registradas em {rotulo_comp} para as lojas selecionadas.")

# --- Falta de produto que custa venda (foto de AGORA) ---
# A mesma fila da Reposição de Loja (Estoque-Alvo): produto ZERADO na loja que
# tem venda prevista. Ou o CD tem (repor hoje) ou falta na rede (fábrica).
@st.cache_data(show_spinner=False, max_entries=2)
def _fila_reposicao(_dados, _config, fp_config, dia, v_dados):
    return logistica.processar_logistica(_dados, _config, data_hoje=dia)


with st.container(border=True):
    st.subheader(":material/pending_actions: Para resolver agora", anchor=False)
    st.caption("Foto de agora: não segue a competência nem o período — segue as lojas e o colégio.")

    _rep = _fila_reposicao(dados, config, fingerprint_config(config),
                           pd.Timestamp(hoje).strftime("%Y-%m-%d"), versao_dados(dados))
    _rup = _rep[_rep["Loja"].isin(lojas_selecionadas) & (_rep["EstoqueLoja"] <= 0)
                & (_rep["DemandaJanela"] > 0)]
    if colegio_selecionado != "Todos":
        _rup = _rup[_rup["Colegio"] == colegio_selecionado]
    # Saldo negativo é erro de cadastro, não falta: conta à parte (a Logística trata).
    _n_corrigir = int((_rup["Acao"] == logistica.ACAO_CORRIGIR).sum())
    _rup = _rup[_rup["Acao"] != logistica.ACAO_CORRIGIR].sort_values("DemandaJanela", ascending=False)
    _no_cd = int((_rup["EstoqueCentral"] > 0).sum())

    # --- Fila de pedidos: foto de AGORA (não segue o período) ---
    # Pedido em aberto desde o mês passado sumia quando o período era "Este mês".
    # Dois grupos (dez/2026): a fila RECENTE (até 30 dias) é o trabalho de hoje;
    # o que passou disso é pendência antiga para fechar no Bling. Em dez/2026 os
    # 28 pedidos da fila tinham todos mais de 30 dias (alguns de 2022) e
    # mascaravam a fila real. Encomenda especial vive na loja "Encomendas".
    _limite_velho = pd.Timestamp(hoje) - pd.Timedelta(days=30)
    _ROTULO_FILA = {"pronto_retirada": "Pronto p/ retirada", "em_andamento": "Em andamento",
                    "em_aberto": "Em aberto"}
    _fila_df = pd.concat([
        df_loja[df_loja["id_situacao"] == status_ids[k]].assign(Fila=r, _ordem=i, _chave=k)
        for i, (k, r) in enumerate(_ROTULO_FILA.items())
    ])
    _fila_df = _fila_df.assign(Dias=(pd.Timestamp(hoje) - _fila_df["Data"]).dt.days)
    _recentes = _fila_df[_fila_df["Data"] >= _limite_velho]
    _antigos = _fila_df[_fila_df["Data"] < _limite_velho]

    def _fila(chave, rotulo, icone):
        _n = int((_recentes["_chave"] == chave).sum())
        _v = int((_antigos["_chave"] == chave).sum())
        st.metric(f"{icone} {rotulo}", _n,
                  delta=(f"+{_v} antigos (limpar no Bling)" if _v else "nenhum antigo"),
                  delta_color="off", delta_arrow="off",
                  help="Pedidos dos últimos 30 dias nesta situação, de qualquer período. "
                       "Os mais antigos contam à parte: quase sempre é cadastro esquecido no Bling.")


    s1, s2, s3, s4 = st.columns(4)
    with s1:
        _fila("em_aberto", "Em aberto", ":material/assignment:")
    with s2:
        _fila("em_andamento", "Em andamento", ":material/hourglass_top:")
    with s3:
        _fila("pronto_retirada", "Pronto p/ retirada", ":material/inventory_2:")
    with s4:
        st.metric(":material/production_quantity_limits: Em falta na loja", len(_rup),
                  delta=(f"{_no_cd} dá para repor do CD" if len(_rup) else "nada zerado"),
                  delta_color="off", delta_arrow="off",
                  help="Produtos zerados na loja que têm venda prevista (fila da Reposição de Loja).")

    _COLS_FILA = {
        "Fila": col_texto("Situação"),
        "Dias": col_pecas("Dias parado", ajuda="Dias desde a data do pedido."),
        "Cliente": col_texto("Cliente", largura="medium"),
        "Pedido": col_texto("Pedido"),
        "Vendedor": col_texto("Vendedor"),
        "LojaConfig": col_texto("Loja"),
        "Data": col_data("Data"),
        "Valor": col_moeda("Valor"),
    }
    # Pronto p/ retirada primeiro: é o que se resolve com um telefonema.
    _recentes = _recentes.sort_values(["_ordem", "Dias"], ascending=[True, False])
    _n_retirar = int(((_recentes["Fila"] == "Pronto p/ retirada") & (_recentes["Dias"] > 7)).sum())
    with st.expander(
            f"Pedidos na fila — últimos 30 dias ({len(_recentes)})"
            + (f" — {_n_retirar} prontos há mais de 7 dias" if _n_retirar else ""),
            icon=":material/call:"):
        if len(_recentes) == 0:
            st.success("Nenhum pedido dos últimos 30 dias parado em aberto, em andamento "
                       "ou pronto para retirada.", icon=":material/check_circle:")
        else:
            exibir(_recentes[list(_COLS_FILA)], FILA, _COLS_FILA)
            st.caption("Mais antigos primeiro, dentro de cada situação.")
    if len(_antigos):
        with st.expander(f"Pendências antigas no Bling — mais de 30 dias ({len(_antigos)})",
                         icon=":material/history:"):
            st.caption("Pedidos que ficaram nessas situações há mais de um mês. Quase sempre "
                       "já foram resolvidos e só falta fechar no Bling — enquanto ficam "
                       "abertos, escondem a fila de verdade.")
            exibir(_antigos.sort_values("Dias", ascending=False)[list(_COLS_FILA)], FILA, _COLS_FILA)


    with st.expander("Produtos em falta na loja agora", icon=":material/production_quantity_limits:"):
        if len(_rup) == 0:
            st.success("Nenhum produto com venda prevista está zerado na loja.",
                       icon=":material/check_circle:")
        else:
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

with st.container(border=True):
    # =================================================================
    # ANÁLISE LIVRE (período) — o Período mora aqui, na única seção que ele rege
    # =================================================================
    _ini_comp = date(ano_c, mes_c, 1)
    _fim_comp = min(date(ano_c, mes_c, dias_no_mes), hoje)
    PERIODOS = {
        "Mês da competência": (_ini_comp, _fim_comp),
        "Esta semana": (hoje - timedelta(days=hoje.weekday()), hoje),
        "Últimos 30 dias": (hoje - timedelta(days=30), hoje),
        "Últimos 90 dias": (hoje - timedelta(days=90), hoje),
        "Personalizado": None,
    }
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader(":material/bar_chart: Análise livre", anchor=False, width="content")
        periodo_nome = st.selectbox(
            "Período (análise)", list(PERIODOS.keys()), index=0, key="daily_periodo",
            label_visibility="collapsed", width=210,
        )
        if periodo_nome == "Personalizado":
            data_inicio, data_fim = _ini_comp, _fim_comp
            _intervalo = st.date_input("De / até", value=(_ini_comp, _fim_comp), format="DD/MM/YYYY",
                                       key="daily_intervalo", label_visibility="collapsed", width=240)
            if isinstance(_intervalo, (tuple, list)) and len(_intervalo) == 2:
                data_inicio, data_fim = _intervalo
        else:
            data_inicio, data_fim = PERIODOS[periodo_nome]
            st.caption(f"{data_inicio:%d/%m/%Y} a {data_fim:%d/%m/%Y}", width="content")
    st.caption("Segue o período ao lado, as lojas e o colégio.")

    dt_inicio = pd.Timestamp(data_inicio)
    dt_fim = pd.Timestamp(data_fim) + pd.Timedelta(hours=23, minutes=59, seconds=59)
    df_periodo = df_loja[(df_loja["Data"] >= dt_inicio) & (df_loja["Data"] <= dt_fim)]
    df_vendas_periodo = df_periodo[df_periodo["id_situacao"].isin(situacoes_venda)]

    # --- Vendas por horário ---
    # A hora vem de `Hora Venda` (etl/daily.hora_da_venda: o `created_at` do
    # webhook, só quando é a hora da venda e não a de uma recarga do espelho).
    st.markdown("**:material/schedule: Vendas por horário**")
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
            # De manhã o dia de hoje tem uma barra só: abre no último dia FECHADO
            # (hoje segue na lista). À tarde já vale abrir em hoje.
            _idx_dia = (1 if (len(_dias_com_hora) > 1 and _dias_com_hora[0] == hoje
                              and pd.Timestamp.now(tz="America/Fortaleza").hour < 12) else 0)
            # A key leva o período: trocar o período troca a lista de dias, e a
            # escolha antiga não pode sobreviver apontando para fora dela.
            dia_h = st.selectbox(
                "Dia", _dias_com_hora, index=_idx_dia,
                format_func=lambda d: f"{_DIAS_SEM[d.weekday()]}, {d:%d/%m/%Y}",
                key=f"daily_dia_hora_{data_inicio}_{data_fim}",
                help="Dias do período com venda. A referência cinza é a média das últimas "
                     "8 vezes em que a loja abriu nesse mesmo dia da semana.",
            )
            _do_dia = _vend_hora[_vend_hora["Dia"] == dia_h]

            # PERFIL do dia típico (etl/daily.perfil_do_dia): mesmas lojas e colégio,
            # qualquer que seja o período, e só dias do MESMO horário de funcionamento.
            _desde = metas.inicio_do_horario(config, dia_h)
            perfil, _n_perfil = perfil_do_dia(
                df_loja[df_loja["id_situacao"].isin(situacoes_venda)], dia_h, _desde)
            _nome_dia = _DIAS_SEM[dia_h.weekday()]
            _tipico_txt = (f"um {_nome_dia} típico" if dia_h.weekday() >= 5
                           else f"uma {_nome_dia} típica")

            # Total que o perfil reparte: o do dia, se já fechou; hoje, a PROJEÇÃO
            # (vendido ÷ fração que um dia típico já fez até a hora do dado). Antes
            # de ~10% do dia a projeção é ruído — não se mostra.
            _feito = float(_do_dia["Valor"].sum())
            _total_ref, _frac_agora = _feito, None
            _correndo = dia_h == hoje and not hoje_encerrado
            if _correndo and len(perfil):
                _frac_agora = fracao_do_dia(perfil, dado_em)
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
                            f"(média das últimas {_n_perfil}), na escala do total deste dia.")
                if _correndo:
                    # Hoje: a pergunta de quem está na loja à tarde — "como fecha o dia?"
                    _meta_txt = ""
                    if (agg_fat["metas"] and colegio_selecionado == "Todos" and dias_tot
                            and (hoje.year, hoje.month) == (ano_c, mes_c)):
                        _meta_dia = agg_fat["metas"]["ouro"] * metas.peso_do_dia(hoje, calendarios_sel) / dias_tot
                        _meta_txt = f" · meta 🥇 do dia {_brl_md(_meta_dia)}"
                    if _total_ref:
                        st.caption(
                            f"Hoje até as {dado_em:%H:%M}: **{_brl_md(_feito)}**. Em {_tipico_txt}, "
                            f"até essa hora sai **{_frac_agora * 100:.0f}%** do dia → deve fechar perto "
                            f"de **{_brl_md(_total_ref)}**{_meta_txt}. A linha cinza reparte essa "
                            f"projeção como {_tipico_txt} (últimas {_n_perfil}).")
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
