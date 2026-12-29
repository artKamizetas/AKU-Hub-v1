"""ui_seletor.py — Seletores cujo RÓTULO muda sozinho (contagem, status)."""

import streamlit as st

from ui_tabelas import num


def escolher(chave: str, valor: str) -> None:
    """Troca a escolha por código (um botão que leva a outra aba). Só mudar o
    session_state não basta: o widget já desenhado devolveria a escolha antiga."""
    st.session_state[chave] = valor
    st.session_state[chave + "_vez"] = st.session_state.get(chave + "_vez", 0) + 1


def seletor_com_contagem(rotulo: str, contagens: dict, chave: str, **kwargs) -> str:
    """`segmented_control` cujo rótulo leva a contagem ("Separar (182)").

    O Streamlit guarda a escolha PELO RÓTULO: quando a contagem muda (trocar a loja,
    finalizar uma transferência) o botão marcado volta calado para o primeiro. Por
    isso a escolha mora em `st.session_state[chave]` e o widget é refeito, já nela,
    a cada contagem nova. Desmarcar mantém a última escolha.
    """
    opcoes = list(contagens)
    if st.session_state.get(chave) not in opcoes:
        st.session_state[chave] = opcoes[0]
    escolha = st.segmented_control(
        rotulo, opcoes, default=st.session_state[chave],
        key=f"{chave}_{st.session_state.get(chave + '_vez', 0)}_{'_'.join(map(str, contagens.values()))}",
        format_func=lambda v: v if contagens[v] is None else f"{v} ({num(contagens[v])})", **kwargs)
    if escolha is None:                      # desmarcou: refaz o widget com a escolha de antes
        st.session_state[chave + "_vez"] = st.session_state.get(chave + "_vez", 0) + 1
        st.rerun()
    st.session_state[chave] = escolha
    return escolha
