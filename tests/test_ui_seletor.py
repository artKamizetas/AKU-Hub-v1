"""A escolha não pode se perder quando o número do rótulo muda."""

from streamlit.testing.v1 import AppTest

SCRIPT = '''
import streamlit as st
from ui_seletor import seletor_com_contagem
n = st.number_input("n", value=1)
st.write("escolha=" + seletor_com_contagem("Fila", {"A": int(n), "B": int(n) * 2}, "fila"))
'''


def _escolha(at):
    assert not at.exception
    return at.markdown[0].value


def test_contagem_nova_mantem_a_escolha():
    at = AppTest.from_string(SCRIPT).run()
    assert _escolha(at) == "escolha=A"
    at.segmented_control[0].set_value("B").run()
    assert _escolha(at) == "escolha=B"
    at.number_input[0].set_value(5).run()
    assert _escolha(at) == "escolha=B"
    assert at.segmented_control[0].value == "B"


def test_desmarcar_mantem_a_ultima_escolha():
    at = AppTest.from_string(SCRIPT).run()
    at.segmented_control[0].set_value("B").run()
    at.segmented_control[0].set_value(None).run()
    assert _escolha(at) == "escolha=B" and at.segmented_control[0].value == "B"
