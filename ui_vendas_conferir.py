"""
ui_vendas_conferir.py — Daily, aba "Vendas a conferir" (só admin).

Um caso por vez, do começo ao fim: ver os pedidos → decidir o que houve → corrigir
o estoque no Bling. O Daily só avisa que há caso; tudo o que é decisão mora aqui.
Regras em etl/loja_trocada.py (decisão) e transferencias/ajuste_venda.py (estoque).
"""

import pandas as pd
import streamlit as st

from auth import identidade_atual
from etl import loja_trocada as lt
from etl import metas
from etl.config_store import obter_repositorio_parametros
from etl.loader import carregar_config
from transferencias import ajuste_venda as av
from transferencias import regras
from ui_ajuste_venda import (
    ajustes_dos_pedidos, ajustes_em_cache, janela_concluir, janela_corrigir, s,
)
from ui_seletor import escolher, seletor_com_contagem
from ui_tabelas import (
    EDITOR, FILA, PLACAR, arredondar_para_exibicao, brl, col_colegio, col_data, col_moeda, col_pecas, col_texto,
    exibir, padrao_tabela,
)

ABA = "Vendas a conferir"
MESES_VARRIDOS = 3          # caso não conferido mais velho que isso não aparece: já houve contagem
DECIDIR, CORRIGIR, CONCLUIR = "Decidir o que houve", "Corrigir o estoque", "Concluir o lançamento"


def levantar(vendas: pd.DataFrame, config: dict, ajustes: dict | None) -> list:
    """Casos abertos: os que esperam decisão e os decididos com estoque por corrigir."""
    hoje = metas.agora_na_loja().date()
    casos = []
    for comp in metas.competencias_anteriores(metas.chave_competencia(hoje.year, hoje.month), MESES_VARRIDOS):
        do_mes = vendas[(vendas["Data"].dt.year == int(comp[:4])) & (vendas["Data"].dt.month == int(comp[5:7]))]
        casos += [{**g, "Etapa": DECIDIR, "ajuste": None} for g in lt.suspeitas(do_mes, config, comp).to_dict("records")]
    trocadas = vendas[vendas["Loja Trocada"]]
    if ajustes is not None and len(trocadas):
        ids = trocadas["ID_pedido"].astype(str)
        sit = ids.map(lambda i: av.situacao(ajustes.get(i)))
        aberto = trocadas[sit != av.CORRIGIDO].assign(
            _aj=ids.map(lambda i: ajustes[i]["id"] if av.situacao(ajustes.get(i)) == av.INCOMPLETO else ""))
        # Lançamento incompleto é UM caso, mesmo que junte dias diferentes
        aberto["_dia"] = aberto["Data"].dt.normalize().where(aberto["_aj"] == "", pd.Timestamp(0))
        for (_, de, para, aj), g in aberto.groupby(["_dia", "Loja Bling", "LojaConfig", "_aj"]):
            lista = sorted(g["ID_pedido"].astype(str).unique())
            casos.append({
                "Data": g["Data"].min().normalize(), "Registrada em": de, "Loja do vendedor": para,
                "Vendedores": ", ".join(sorted({n.split()[0] for n in g["Vendedor"]})), "Pedidos": len(lista),
                "Valor": float(g["Valor"].sum()), "IDs": lista, "Etapa": CONCLUIR if aj else CORRIGIR,
                "ajuste": ajustes[lista[0]] if aj else None})
    ordem = {CONCLUIR: 0, CORRIGIR: 1, DECIDIR: 2}
    return sorted(casos, key=lambda c: (ordem[c["Etapa"]], -c["Data"].value))


def casos_abertos(vendas: pd.DataFrame, config: dict) -> list:
    """Para o contador e o aviso do Daily: leitura do banco em cache curto, sem mensagem de erro."""
    ids = tuple(sorted(vendas.loc[vendas["Loja Trocada"], "ID_pedido"].astype(str).unique()))
    try:
        ajustes = ajustes_em_cache(ids) if ids else {}
    except Exception:
        ajustes = None              # a aba lê de novo e explica o que houve
    return levantar(vendas, config, ajustes)


def aviso(casos: list) -> None:
    """A linha do Daily. Some quando não há nada a resolver."""
    if not casos:
        return
    c, n = casos[0], sum(x["Pedidos"] for x in casos)
    texto = (f"**{s(c['Pedidos'], 'venda')} de {c['Data']:%d/%m}** ({brl(c['Valor']).replace('$', chr(92) + '$')}): "
             + {DECIDIR: f"vendedores de {c['Loja do vendedor']} vendendo em {c['Registrada em']}. Pode ser erro de lançamento.",
                CORRIGIR: f"loja errada confirmada. Falta corrigir o estoque de {c['Registrada em']}.",
                CONCLUIR: "a correção de estoque parou no meio."}[c["Etapa"]])
    if len(casos) > 1:
        texto += f" Mais {s(len(casos) - 1, 'caso')}."
    with st.container(horizontal=True, vertical_alignment="center"):
        st.warning(texto, icon=":material/warning:", width="stretch")
        if st.button("Resolver", icon=":material/arrow_forward:", type="primary", key="vc_ir"):
            escolher("daily_aba", ABA)
            escolher("vc_visao", "A resolver")
            st.rerun()


def _gravar(fn) -> bool:
    try:
        obter_repositorio_parametros().atualizar_chave("daily", "loja_trocada", fn, usuario=identidade_atual()[1])
    except Exception as e:
        st.error(f"Não foi possível salvar: {e}", icon=":material/error:")
        return False
    carregar_config.clear()
    return True


def _chave(c: dict) -> str:
    return f"{c['Etapa']}|{c['Data']:%Y%m%d}|{c['Registrada em']}|{c['Loja do vendedor']}|{(c['ajuste'] or {}).get('id', '')}"


def _pedidos(vendas: pd.DataFrame, ids) -> pd.DataFrame:
    """Uma linha por pedido."""
    v = vendas[vendas["ID_pedido"].astype(str).isin(set(ids))].sort_values("Hora Venda")
    return v.assign(id=v["ID_pedido"].astype(str)).groupby("id", sort=False, as_index=False).agg(
        {"Pedido": "first", "Data": "first", "Hora Venda": "first", "Vendedor Bling": "first",
         "Colegio": lambda x: ", ".join(sorted({str(i) for i in x if i})), "Valor": "sum"})


_COLS = {
    "id": None, "Pedido": col_texto("Pedido"), "Data": col_data("Data"),
    "Hora Venda": st.column_config.DatetimeColumn("Hora", format="HH:mm"),
    "Vendedor Bling": col_texto("Vendedor no Bling"), "Colegio": col_colegio(), "Valor": col_moeda("Valor")}


def _trilha(etapa: str) -> None:
    atual = {DECIDIR: 0, CORRIGIR: 1, CONCLUIR: 1}[etapa]
    st.markdown(" :material/chevron_right: ".join(
        f":green[:material/check_circle: {n}]" if i < atual else f"**:blue[{i + 1}. {n}]**" if i == atual
        else f":gray[{i + 1}. {n}]" for i, n in enumerate(("Decidir o que houve", "Corrigir o estoque", "Resolvido"))))


def _decidir(c: dict, vendas: pd.DataFrame) -> None:
    de, para = c["Registrada em"], c["Loja do vendedor"]
    st.markdown(f"No Bling estas vendas estão em **{de}**, mas quem vendeu é da equipe de **{para}**. "
                "Desmarque os pedidos que não fazem parte do erro: eles continuam aqui para conferir depois.")
    tab = arredondar_para_exibicao(_pedidos(vendas, c["IDs"]), _COLS)      # o editor trunca, não arredonda
    tab.insert(1, "incluir", True)
    ed = st.data_editor(
        tab, key=f"vc_ed_{_chave(c)}_{len(tab)}", disabled=[x for x in tab.columns if x != "incluir"],
        column_config={**_COLS, "incluir": st.column_config.CheckboxColumn("Incluir", width="small")},
        **padrao_tabela(EDITOR, len(tab), 12))
    ids = set(ed.loc[ed["incluir"], "id"])
    st.markdown(f"**O que aconteceu com {'este pedido' if len(ids) == 1 else f'estes {len(ids)} pedidos'}?**")
    opcoes = (
        (lt.LOJA_ERRADA, "Loja errada", ":material/swap_horiz:",
         f"A venda foi em {para}. O próximo passo corrige o estoque."),
        (lt.VENDEDOR_ERRADO, "Vendedor errado", ":material/person_off:",
         f"A venda foi mesmo em {de}, com o nome trocado. Sai da meta do vendedor; o estoque está certo."),
        (lt.ESTA_CERTO, "Está certo", ":material/check:", "Loja e vendedor corretos. Nada muda."))
    for col, (decisao, rotulo, icone, efeito) in zip(st.columns(3), opcoes):
        with col:
            clicou = st.button(rotulo, icon=icone, disabled=not ids, width="stretch", key=f"vc_{decisao}")
            st.caption(efeito)
        if clicou:
            pares = [(i, v) for i, v in zip(c["IDs"], c["IDs Vendedor"]) if i in ids]
            grupo = {**c, "IDs": [i for i, _ in pares], "IDs Vendedor": [v for _, v in pares]}
            quem, quando = identidade_atual()[1], metas.agora_na_loja().isoformat(timespec="seconds")
            if _gravar(lambda b: lt.registrar(b, [grupo], decisao, quem, quando)):
                if decisao == lt.LOJA_ERRADA:        # segue direto para a conferência do estoque
                    st.session_state["vc_abrir"] = True
                    st.session_state["vc_caso"] = _chave({**c, "Etapa": CORRIGIR})
                else:
                    st.session_state["av_msg"] = ("success", f"{s(len(ids), 'pedido')}: {rotulo.lower()}. "
                                                             "Está em Resolvidas, onde dá para desfazer.")
                st.rerun()


def _corrigir(c: dict, vendas: pd.DataFrame, dados: dict, config: dict) -> None:
    de, para = c["Registrada em"], c["Loja do vendedor"]
    lojas = {l["nome"]: l for l in config["depositos"]["lojas"]}
    st.markdown(f"A venda foi em **{para}**, mas a peça saiu do estoque de **{de}** no Bling. A correção lança "
                f"**entrada em {de}** e **saída em {para}**.")
    with st.container(horizontal=True):
        abrir = st.button("Conferir e corrigir estoque", icon=":material/build:", type="primary", key="vc_corrigir")
        if st.button("Desfazer a decisão", icon=":material/undo:", key="vc_desfazer"):
            _desfazer(c["IDs"])
    exibir(_pedidos(vendas, c["IDs"]), FILA, _COLS, max_linhas=12)
    if abrir or st.session_state.pop("vc_abrir", False):
        st.session_state.pop("av_saldos", None)       # abre sempre com o saldo de agora
        janela_corrigir(lojas[para], lojas[de], c["IDs"], c["Data"], dados, config)


def _concluir(c: dict, vendas: pd.DataFrame) -> None:
    st.error(f"**O lançamento {regras.codigo(c['ajuste']['numero'])} parou no meio.** O que já foi ao Bling está "
             "gravado e não se repete.", icon=":material/error:")
    if st.button("Concluir lançamento", icon=":material/play_arrow:", type="primary", key="vc_concluir"):
        janela_concluir(c["ajuste"])
    exibir(_pedidos(vendas, c["IDs"]), FILA, _COLS, max_linhas=12)


def _desfazer(ids: list) -> None:
    """Relê na hora: outra tela pode ter corrigido o estoque agora há pouco."""
    ajustes = ajustes_dos_pedidos(ids)
    if ajustes is None:
        return
    if ajustes:
        st.error(f"{s(len(ajustes), 'pedido')} já com o estoque corrigido no Bling. Desfazer deixaria o estoque "
                 "trocado, então nada mudou.", icon=":material/error:")
    elif _gravar(lambda b: lt.desfazer(b, ids)):
        st.session_state["av_msg"] = ("success", "Decisão desfeita: a venda voltou a valer como está no Bling.")
        st.rerun()


def _resolvidas(feitas: pd.DataFrame, config: dict, ajustes: dict | None) -> None:
    if not len(feitas):
        st.info("Nenhuma venda resolvida ainda.", icon=":material/info:")
        return
    dec, ajustes = lt.decisoes(config), ajustes or {}
    t = _pedidos(feitas, feitas["ID_pedido"].astype(str)).sort_values(
        ["Data", "Hora Venda"], ascending=[False, True]).reset_index(drop=True)
    vend = set(feitas.loc[feitas["Vendedor Errado"], "ID_pedido"].astype(str))
    d = [dec.get(i) or {} for i in t["id"]]
    t.insert(2, "Resultado", ["Vendedor errado" if i in vend else
                              "Loja errada" if i in ajustes else "Está certo" for i in t["id"]])
    t.insert(3, "Ajuste", [regras.codigo(ajustes[i]["numero"]) if i in ajustes else "" for i in t["id"]])
    fora = set(feitas.loc[feitas["Fora da Meta"], "ID_pedido"].astype(str))
    loja = dict(zip(feitas["ID_pedido"].astype(str), feitas["LojaConfig"]))
    t.insert(3, "Meta", ["Não" if i in fora else f"Só loja ({loja[i]})" if i in vend
                         else f"Sim, em {loja[i]}" for i in t["id"]])
    t["Por"], t["Em"] = [x.get("por", "") for x in d], pd.to_datetime([x.get("em") for x in d])
    ev = exibir(t, FILA, {**_COLS, "Resultado": col_texto("Resultado"), "Meta": col_texto("Conta na meta"),
                          "Ajuste": col_texto("Estoque corrigido"),
                          "Por": col_texto("Decidido por"), "Em": col_data("Em")},
                on_select="rerun", selection_mode="multi-row", key=f"vc_feitas_{len(t)}")
    ids = t.iloc[[i for i in ev.selection.rows if i < len(t)]]["id"].tolist()
    if st.button("Desfazer a decisão", icon=":material/undo:", disabled=not ids, key="vc_desfazer_feita",
                 help="Selecione os pedidos na tabela. Com o estoque já corrigido, não dá para desfazer."):
        _desfazer(ids)


def _regra(config: dict) -> None:
    conta = lt.conta_na_meta(config)
    novo = st.toggle(
        "Contar na meta as vendas de loja errada", value=conta, key=f"vc_conta_{conta}",
        help="Desligado: a venda aparece no Daily, mas não conta para a meta da loja nem do vendedor. Ligado: conta "
             "na loja certa e para quem vendeu. Vale para todos os meses. O estoque é corrigido nos dois casos.")
    if novo != conta and _gravar(lambda b: lt.definir_conta_na_meta(b, novo)):
        st.rerun()


def aba(vendas: pd.DataFrame, dados: dict, config: dict) -> None:
    """`vendas` = df_detalhado inteiro, já nas situações de venda."""
    msg = st.session_state.pop("av_msg", None)
    if msg:
        getattr(st, msg[0])(msg[1])
    conferidas = vendas[vendas["Loja Conferida"]]
    trocadas = vendas.loc[vendas["Loja Trocada"], "ID_pedido"].astype(str).unique()
    ajustes = ajustes_dos_pedidos(trocadas) if len(trocadas) else {}
    casos = levantar(vendas, config, ajustes)
    abertos = set(trocadas) if ajustes is None else {i for c in casos if c["Etapa"] != DECIDIR for i in c["IDs"]}
    feitas = conferidas[~conferidas["ID_pedido"].astype(str).isin(abertos)]

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader(":material/fact_check: Vendas lançadas com erro")
            visao = seletor_com_contagem("Mostrar", {"A resolver": len(casos), "Resolvidas": feitas["ID_pedido"].nunique()},
                                         "vc_visao", label_visibility="collapsed")
        if visao == "Resolvidas":
            _regra(config)               # junto da coluna que ela muda
            _resolvidas(feitas, config, ajustes)
        elif not casos:
            st.success("Nenhuma venda a conferir.", icon=":material/check_circle:")
        else:
            por_chave = {_chave(c): c for c in casos}
            chaves = list(por_chave)
            if st.session_state.get("vc_caso") not in por_chave:
                st.session_state["vc_caso"] = chaves[0]
            if len(casos) > 1:
                st.caption("Escolha um caso. Ele abre logo abaixo.")
                lista = pd.DataFrame([{
                    "Data": c["Data"], "Passo": c["Etapa"], "Loja": f"{c['Registrada em']} (equipe de {c['Loja do vendedor']})",
                    "Vendedores": c["Vendedores"], "Pedidos": c["Pedidos"], "Valor": c["Valor"]} for c in casos])
                sel = exibir(lista, PLACAR, {
                    "Data": col_data("Data"), "Passo": col_texto("Próximo passo"), "Loja": col_texto("Loja no Bling"),
                    "Vendedores": col_texto("Vendedores"), "Pedidos": col_pecas("Pedidos"), "Valor": col_moeda("Valor")},
                    on_select="rerun", selection_mode="single-row",
                    key=f"vc_lista_{hash(tuple(chaves))}_{st.session_state.get('vc_vez', 0)}",
                    selection_default={"selection": {"rows": [chaves.index(st.session_state["vc_caso"])], "columns": []}}
                ).selection.rows
                if sel:
                    st.session_state["vc_caso"] = chaves[sel[0]]
            c = por_chave[st.session_state["vc_caso"]]
            st.markdown(f"#### {c['Data']:%d/%m/%Y} · {s(c['Pedidos'], 'pedido')} · {brl(c['Valor'])}")
            _trilha(c["Etapa"])
            if c["Etapa"] == DECIDIR:
                _decidir(c, vendas)
            elif c["Etapa"] == CORRIGIR:
                _corrigir(c, vendas, dados, config)
            else:
                _concluir(c, vendas)
    if visao != "Resolvidas":
        _regra(config)
