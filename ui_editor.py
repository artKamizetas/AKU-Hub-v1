"""
ui_editor.py — Tabela editável que grava sozinha a cada célula.

Para quem digita do papel, item a item: nada se perde ao trocar de tela e não há
botão de salvar. O DADO entregue ao `data_editor` fica congelado enquanto a pessoa
digita (mudá-lo troca a identidade do widget e apaga a edição em curso); o valor
novo vive na edição do widget e no banco. Desenhe dentro de um `st.fragment`.
"""

import pandas as pd
import streamlit as st

from ui_tabelas import EDITOR, padrao_tabela

_ESTADO = "_editor_auto"          # um editor por vez na tela
BUSCA_A_PARTIR_DE = 15            # linhas


def mudancas(ids: list, edited_rows: dict, atuais: dict) -> dict:
    """{id: {campo: valor}} do que foi digitado e ainda não é o valor atual. Vazio = zero."""
    saida = {}
    for pos, campos in (edited_rows or {}).items():
        ident = ids[int(pos)]
        for campo, valor in campos.items():
            valor = 0 if valor is None or pd.isna(valor) else int(valor)
            if int(atuais[ident][campo]) != valor:
                saida.setdefault(ident, {})[campo] = valor
    return saida


def _gravar_edicao(chave_widget: str, atuais: dict, gravar) -> None:
    estado = st.session_state.get(_ESTADO) or {}
    if estado.get("chave_widget") != chave_widget:
        return
    novas = mudancas(estado["ids"], (st.session_state.get(chave_widget) or {}).get("edited_rows"), atuais)
    estado["erro"] = None
    if not novas:
        return
    try:
        gravar(novas)
    except Exception as e:
        estado["erro"] = str(e)
    else:
        for ident, campos in novas.items():
            atuais[ident].update(campos)
        estado["salvo"] = True


def tudo_salvo() -> bool:
    """Falso = a última edição não foi gravada: não avance de etapa."""
    return not (st.session_state.get(_ESTADO) or {}).get("erro")


def editor_autosalvo(chave: str, linhas: list, colunas: dict, editaveis: list, gravar) -> None:
    """
    `linhas`: dicts com `id`, os campos de `colunas` e os `editaveis` já com o valor
    atual. `gravar({id: {campo: valor}})` persiste; se levantar, a tela avisa.
    """
    termo = ""
    if len(linhas) > BUSCA_A_PARTIR_DE:
        termo = st.text_input("Buscar", key=f"{chave}_busca", placeholder="Buscar SKU ou produto",
                              label_visibility="collapsed", icon=":material/search:").strip().lower()
    visiveis = [l for l in linhas if termo in f"{l['sku']} {l['produto']}".lower()]
    if not visiveis:
        st.info("Nenhum produto com esse texto.", icon=":material/search:")
        return
    atuais = {l["id"]: l for l in linhas}
    ids = [l["id"] for l in visiveis]

    estado = st.session_state.get(_ESTADO) or {}
    mesmo = estado.get("chave") == chave and estado.get("ids") == ids
    if mesmo and not estado.get("erro"):
        # Outra pessoa gravou por baixo: o que está na tela já não é o que vale
        edicao = (st.session_state.get(estado["chave_widget"]) or {}).get("edited_rows") or {}
        na_tela = {l["id"]: {c: l[c] for c in editaveis} for l in estado["base"]}
        for pos, campos in edicao.items():
            na_tela[ids[int(pos)]].update({c: 0 if v is None else int(v) for c, v in campos.items()})
        mesmo = all(int(na_tela[i][c]) == int(atuais[i][c]) for i in ids for c in editaveis)
    if not mesmo:
        vez = st.session_state.get("_editor_vez", 0) + 1
        st.session_state["_editor_vez"] = vez
        estado = {"chave": chave, "ids": ids, "base": [dict(l) for l in visiveis],
                  "chave_widget": f"{chave}_{vez}", "erro": None,
                  "salvo": estado.get("salvo") if estado.get("chave") == chave else False}
        st.session_state[_ESTADO] = estado

    if estado["erro"]:                      # acima da tabela: é o que impede de avançar
        st.error(f"A última edição **não foi salva**: {estado['erro']}", icon=":material/error:")
        st.button("Tentar salvar de novo", icon=":material/refresh:", key=f"{chave}_tentar",
                  on_click=_gravar_edicao, args=(estado["chave_widget"], atuais, gravar))
    df = pd.DataFrame(estado["base"])[["id"] + list(colunas)]
    st.data_editor(
        df, key=estado["chave_widget"], column_config={"id": None, **colunas},
        disabled=[c for c in df.columns if c not in editaveis],
        on_change=_gravar_edicao, args=(estado["chave_widget"], atuais, gravar),
        **padrao_tabela(EDITOR, len(df)))
    if estado["erro"]:
        st.caption(":red[:material/error:] Há edição não salva.")
    elif estado["salvo"]:
        st.caption(":green[:material/check_circle:] Tudo salvo. Pode sair e continuar depois.")
    else:
        st.caption("O que você digitar é salvo na hora.")
