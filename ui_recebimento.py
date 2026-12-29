"""
ui_recebimento.py — Recebimento e divergências na página Transferências.

A loja confere o que chegou (gestão interna: o Bling já foi movimentado) e só
sinaliza; quem decide o ajuste é outra pessoa. Regras em transferencias/regras.py.
"""

import pandas as pd
import streamlit as st

from etl import relatorio_separacao
from pedidos import builder, catalogo
from transferencias import regras
from ui_carga import carregar_com_feedback
from ui_editor import editor_autosalvo, tudo_salvo
from ui_tabelas import FILA, exibir, col_pecas, col_produto, col_sku, col_tamanho, num


def escolher_produto(chave: str, excluir: set, rotulo_botao: str = "Incluir"):
    """
    Formulário de busca no catálogo (só carrega quando desenhado). Retorna
    (item sem quantidade_pedida, peças, dados) ao clicar, ou None.
    """
    from etl.demanda import aplicar_alias_colegio

    dados, config = carregar_com_feedback()
    cat = catalogo.montar_catalogo(dados["produtos"], aplicar_alias_colegio(dados["detalhes"], config))
    cat = cat[~cat["id_produto_bling"].astype(str).isin(excluir)]
    rotulos = dict(zip(cat["id_produto_bling"].astype(str), cat["sku"] + " · " + cat["produto"]))
    with st.form(chave, clear_on_submit=True):
        c1, c2 = st.columns([4, 1])
        escolhido = c1.selectbox("Produto", list(rotulos), index=None, format_func=rotulos.get,
                                 placeholder="Digite o SKU ou o nome")
        qtd = c2.number_input("Peças", min_value=1, value=1)
        clicou = st.form_submit_button(rotulo_botao, icon=":material/add:")
    if not clicou or not escolhido:
        return None
    l = cat[cat["id_produto_bling"].astype(str) == escolhido].iloc[0]
    return {"id_produto_bling": escolhido, "sku": l["sku"], "produto": l["produto"],
            "modelo": l["familia"], "tamanho": l["tamanho_grade"],
            "colegio": "" if l["colegio"] == builder.SEM_COLEGIO else l["colegio"]}, int(qtd), dados


def imprimir_conferencia(area, t: dict, itens: list, tipo: str = "secondary") -> None:
    """`area`: lugar fora da linha de botões, para o documento invisível não empurrá-los."""
    if st.button("Imprimir folha de conferência", icon=":material/print:", type=tipo,
                 help="A lista do que foi enviado, com espaço para anotar o que chegou."):
        area.iframe(relatorio_separacao.montar_conferencia_html(
            regras.para_impressao(t, itens), regras.codigo(t["numero"]), t["origem"], t["destino"],
            imprimir_ao_abrir=True), height=1)


@st.fragment
def secao_receber(repo, t: dict, itens: list, usuario: str, agir) -> None:
    """"Recebi tudo" num clique; a conferência item a item só abre se houver diferença."""
    cod = regras.codigo(t["numero"])
    rascunho = t.get("recebimento_rascunho") or {"linhas": {}, "extras": []}
    extras = rascunho["extras"]
    linhas = []
    for i in itens:
        env = regras.quantidade_efetiva(i)
        if env > 0:
            linhas.append({"id": i["id"], "sku": i["sku"], "tamanho": i["tamanho"], "enviada": env,
                           "recebida": env, "defeito": 0, "produto": i["produto"],
                           **rascunho["linhas"].get(i["id"], {})})

    def _guardar(linhas_novas: dict, extras_novos: list) -> None:
        novo = {"linhas": linhas_novas, "extras": extras_novos}
        repo.salvar_rascunho_recebimento(t["id"], novo)
        t["recebimento_rascunho"] = novo

    def _gravar(mudou: dict) -> None:
        todas = {k: dict(v) for k, v in rascunho["linhas"].items()}
        for ident, campos in mudou.items():
            todas.setdefault(ident, {}).update(campos)
        _guardar(todas, extras)

    tem_dif = f"tr_temdif_{t['id']}"
    enviadas = sum(l["enviada"] for l in linhas)
    if not (st.session_state.get(tem_dif) or rascunho["linhas"] or extras):
        papel = st.empty()
        st.markdown(f"**{num(enviadas)} peças** saíram {'do CD' if t['origem'] == 'CD' else 'de ' + t['origem']}. Conferir é opcional: basta avisar que chegou.")
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("Recebi tudo", icon=":material/check_circle:", type="primary"):
                agir(lambda: repo.receber(t, [], usuario), f"{cod} recebida em {t['destino']}.")
            if st.button("Tem diferença", icon=":material/difference:"):
                st.session_state[tem_dif] = True
                st.rerun(scope="fragment")
            imprimir_conferencia(papel, t, itens)
        exibir(pd.DataFrame(linhas)[["sku", "tamanho", "enviada", "produto"]], FILA, {
            "sku": col_sku(), "tamanho": col_tamanho(), "enviada": col_pecas("Enviada"),
            "produto": col_produto(largura="large")})
        return

    try:
        n, problema = len(regras.divergencias(itens, linhas, extras)), ""
    except ValueError as e:
        n, problema = 0, str(e)
    papel = st.empty()
    with st.container(horizontal=True, vertical_alignment="center"):
        confirmar = st.button("Confirmar recebimento", icon=":material/check_circle:", type="primary",
                              disabled=bool(problema))
        if not (rascunho["linhas"] or extras) and st.button("Voltar", icon=":material/undo:"):
            st.session_state.pop(tem_dif, None)
            st.rerun(scope="fragment")
        imprimir_conferencia(papel, t, itens)
        st.markdown(f":orange[**{num(n)} diferença{'s' if n > 1 else ''}** anotada{'s' if n > 1 else ''}]" if n
                    else "Sem diferenças até agora")
    if problema:
        st.error(problema, icon=":material/error:")
    st.caption("Já vem tudo igual ao enviado: digite só o que a folha mostra diferente. Peça com defeito conta em "
               "Chegou e também em Defeito.")
    editor_autosalvo(f"tr_rec_{t['id']}", linhas, {
        "sku": col_sku(), "tamanho": col_tamanho(), "enviada": col_pecas("Enviada"),
        "recebida": col_pecas("Chegou", ajuda="Zero = não veio.", min_value=0),
        "defeito": col_pecas("Defeito", ajuda="Das que chegaram, quantas têm defeito.", min_value=0),
        "produto": col_produto(largura="large")}, ["recebida", "defeito"], _gravar)

    for k, e in enumerate(extras):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f":material/add_circle: Fora da lista: **{e['sku']}** · {num(e['quantidade'])} pç")
            if st.button("Tirar", key=f"tr_tirar_{e['id_produto_bling']}", type="tertiary"):
                agir(lambda: _guardar(rascunho["linhas"], extras[:k] + extras[k + 1:]), "Anotação retirada.")
    if st.toggle("Chegou produto que não está na lista", key=f"tr_fora_{t['id']}"):
        ja = {str(i["id_produto_bling"]) for i in itens if regras.quantidade_efetiva(i) > 0} | {
            e["id_produto_bling"] for e in extras}
        novo = escolher_produto(f"tr_form_fora_{t['id']}", ja, "Anotar")
        if novo:
            agir(lambda: _guardar(rascunho["linhas"], extras + [{**novo[0], "quantidade": novo[1]}]),
                 f"{novo[0]['sku']} anotado.")
    obs = st.text_input("Observação para quem vai resolver (opcional)", key=f"tr_obs_{t['id']}")

    if confirmar and tudo_salvo():
        agir(lambda: repo.receber(t, regras.divergencias(itens, linhas, extras), usuario, obs),
             f"{cod} recebida em {t['destino']}" + (
                 f", com {num(n)} divergência{'s' if n > 1 else ''} para resolver." if n else ", tudo certo."))


def secao_divergencias(repo, pendencias: list, transferencias: dict, usuario: str, role: str, avisar) -> None:
    """Uma caixa por transferência; cada linha pede uma decisão."""
    st.caption("A loja sinalizou, mas nada mudou no Bling ainda. A decisão pode criar um ajuste, que você confere e "
               "lança em seguida. Tamanho trocado aparece em duas linhas: a que faltou e a que veio.")
    grupos = {}
    for p in pendencias:
        grupos.setdefault(p["transferencia_id"], []).append(p)
    for tid, grupo in grupos.items():
        t = transferencias.get(tid)
        if not t:
            continue
        with st.container(border=True):
            st.markdown(f"**{regras.codigo(t['numero'])} · {t['origem']} → {t['destino']}** · conferida por "
                        f"{t.get('recebida_por') or grupo[0]['criado_por']}")
            if t.get("recebimento_obs"):
                st.caption(f"Observação: {t['recebimento_obs']}")
            decisoes = {}
            for p in grupo:
                c1, c2 = st.columns([3, 2], vertical_alignment="center")
                c1.markdown(f"**{p['sku']}** · {regras.ROTULOS_MOTIVO[p['motivo']]}: **{num(p['quantidade'])} pç**  \n"
                            f":gray[{p['produto']}]")
                decisoes[p["id"]] = c2.selectbox(
                    f"Decisão {p['sku']}", regras.resolucoes_permitidas(p["motivo"], role), index=None,
                    format_func=lambda x: regras.rotulo_resolucao(x, t), key=f"tr_dec_{p['id']}",
                    placeholder="O que houve?", label_visibility="collapsed")
            escolhidas = {k: v for k, v in decisoes.items() if v}
            if st.button(f"Resolver ({num(len(escolhidas))})", key=f"tr_res_{tid}", type="primary",
                         icon=":material/check_circle:", disabled=not escolhidas):
                _resolver(repo, t, grupo, escolhidas, usuario, avisar)
            if role not in ("admin", "supervisor") and any(p["motivo"] == regras.FALTOU for p in grupo):
                st.caption("Dar baixa como perda: só admin ou supervisor.")


def _resolver(repo, t: dict, grupo: list, escolhidas: dict, usuario: str, avisar) -> None:
    """Uma decisão igual em vários SKUs vira UM ajuste só."""
    ajustes, erro = [], None
    for resolucao in dict.fromkeys(escolhidas.values()):
        try:
            a = repo.resolver(t, [p for p in grupo if escolhidas.get(p["id"]) == resolucao], resolucao, usuario)
        except Exception as e:
            erro = str(e)
            break
        if a:
            ajustes.append(a)
    if ajustes:
        st.session_state["tr_aberta"] = ajustes[0]["id"]
    cods = ", ".join(regras.codigo(a["numero"]) for a in ajustes)
    feito = f"Ajuste criado: {cods}. Falta lançar no Bling" + (
        ", um de cada vez." if len(ajustes) > 1 else ".") if ajustes else "Divergência encerrada. Nada mudou no Bling."
    if erro:
        avisar("error", f"Não foi possível resolver tudo: {erro}" + (f" Já criado: {cods}." if ajustes else ""))
    else:
        avisar("success", feito)
    st.rerun()
