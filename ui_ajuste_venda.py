"""
ui_ajuste_venda.py — Daily: corrigir no Bling o estoque das vendas de loja errada.

Janela com o saldo AO VIVO e o que muda → lança pelo mesmo motor das Transferências.
Parou no meio: `janela_concluir` envia só o que falta. Quem abre as janelas é a aba
"Vendas a conferir" (ui_vendas_conferir.py). Regras em transferencias/ajuste_venda.py.
"""

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitPageNotFoundError

from auth import identidade_atual
from etl.demanda import aplicar_alias_colegio
from pedidos import catalogo
from pedidos.integracoes import bling_estoque, oauth
from pedidos.integracoes.repositorio import obter_repositorio_integracoes
from pedidos.repositorio import MigracaoPendente
from transferencias import ajuste_venda as av
from transferencias import lancador, regras, revisao
from transferencias.repositorio import obter_repositorio_transferencias
from ui_tabelas import EDITOR, col_pecas, col_produto, col_sku, col_texto, num, padrao_tabela


def s(n: int, palavra: str) -> str:
    return f"{num(n)} {palavra}{'s' if n != 1 else ''}"


def ajustes_dos_pedidos(ids) -> dict | None:
    """{pedido: ajuste}, ou None se não deu para ler (o aviso já saiu na tela)."""
    try:
        return obter_repositorio_transferencias().ajustes_de_venda(list(ids))
    except MigracaoPendente as e:
        st.warning(str(e), icon=":material/warning:")
    except Exception as e:
        st.warning(f"Não consegui ler as correções de estoque: {e}", icon=":material/warning:")
    return None


@st.cache_data(ttl=120, show_spinner=False, max_entries=4)
def ajustes_em_cache(ids: tuple) -> dict:
    """Só para o contador do Daily, que reexecuta a cada clique. Quem decide lê fresco."""
    return obter_repositorio_transferencias().ajustes_de_venda(list(ids))


@st.dialog("Corrigir estoque no Bling", width="large", icon=":material/build:")
def janela_corrigir(certa: dict, registrada: dict, ids: list, desde, dados: dict, config: dict) -> None:
    area = st.empty()
    nc, nr = certa["nome"], registrada["nome"]
    if "av_saldos" not in st.session_state:                   # a edição da tabela reexecuta a janela
        try:
            with area.container(), st.spinner("Lendo o saldo atual no Bling..."):
                cat = catalogo.montar_catalogo(dados["produtos"], aplicar_alias_colegio(dados["detalhes"], config))
                itens = av.montar_itens(ids, dados["itens"], dados["pedidos"], cat, registrada["loja_id"])
                token = oauth.obter_access_token("bling", obter_repositorio_integracoes())
                saldos = bling_estoque.consultar_saldos(token, [i["id_produto_bling"] for i in itens])
                contagens = obter_repositorio_transferencias().listar_contagens()
        except Exception as e:
            area.error(f"Nada foi lançado. Não consegui ler o saldo no Bling: {e}", icon=":material/error:")
            return
        contados = revisao.contados_desde(contagens, desde, (certa["deposito_id"], registrada["deposito_id"]))
        st.session_state["av_saldos"] = (itens, saldos, contados)
    itens, saldos, contados = st.session_state["av_saldos"]
    tab = av.conferencia(itens, saldos, certa["deposito_id"], registrada["deposito_id"], contados)

    with area.container():
        st.markdown(f"As peças saíram de **{nc}**, mas o Bling baixou **{nr}**. O Hub devolve a {nr} e baixa de {nc}.")
        if (pd.Timestamp.now() - pd.Timestamp(desde)).days > av.DIAS_ALERTA_CONTAGEM:
            st.warning(f"Há venda de {pd.Timestamp(desde):%d/%m/%Y}. Se as lojas contaram o estoque depois disso, "
                       "a contagem já acertou o saldo: não corrija de novo.", icon=":material/warning:")
        duvidas = int((~tab["corrigir"]).sum())
        if duvidas:
            st.info(f"**{s(duvidas, 'produto')} fora da seleção:** foi contado depois da venda, ou {nr} não costuma "
                    "vender e o saldo de lá não está negativo. O saldo pode já estar certo. Marque se tiver certeza.", icon=":material/help:")
        ed = st.data_editor(
            tab, key="av_tabela", disabled=[c for c in tab.columns if c != "corrigir"],
            column_config={
                "id": None, "corrigir": st.column_config.CheckboxColumn("Corrigir", width="small"), "sku": col_sku(),
                "pecas": col_pecas("Peças"), "la": col_pecas(f"{nr} hoje"), "la_depois": col_pecas(f"{nr} depois"),
                "ca": col_pecas(f"{nc} hoje"), "ca_depois": col_pecas(f"{nc} depois"),
                "aviso": col_texto("Atenção"), "produto": col_produto()},
            **padrao_tabela(EDITOR, len(tab)))
        marcados = set(ed.loc[ed["corrigir"], "id"])
        escolhidos = [i for i in itens if i["id_produto_bling"] in marcados]
        pecas = sum(i["quantidade_pedida"] for i in escolhidos)
        segundos = int(len(escolhidos) * 2 * bling_estoque.INTERVALO_S) + 1
        st.caption(f"Leva cerca de {segundos} segundos. Lançamento no Bling não se apaga. Os pedidos ficam marcados como corrigidos, inclusive os "
                   "produtos desmarcados. Depois disso, não troque a loja desses pedidos no Bling: o estoque "
                   "seria mexido de novo.")
        confirmou = st.button(f"Lançar no Bling: {s(pecas, 'peça')}, {s(len(escolhidos), 'produto')}",
                              type="primary", icon=":material/check_circle:", disabled=not escolhidos)
    if confirmou:
        _lancar(area, certa, registrada, escolhidos, ids)


def _lancar(area, certa: dict, registrada: dict, itens: list, ids: list) -> None:
    nome, usuario, _ = identidade_atual()
    repo = obter_repositorio_transferencias()
    with area.container():
        st.markdown("**Lançando no Bling.** Deixe esta janela aberta até terminar.")
        barra = st.progress(0.0, text="Começando…")
        for _ in range(6):                                    # apaga o que a janela mostrava antes
            st.empty()
    try:
        t = repo.criar_ajuste_venda(certa, registrada, itens, ids, usuario)
    except Exception as e:
        st.session_state["av_msg"] = ("error", f"Nada foi lançado: {e}")
        st.rerun()
    ajustes_em_cache.clear()          # se parar no meio, o aviso do Daily já sabe
    _enviar(repo, t, usuario, nome, barra)


def _enviar(repo, t: dict, usuario: str, nome: str, barra) -> None:
    """Lança o que falta e recarrega a tela com o resultado."""
    cod = regras.codigo(t["numero"])
    try:
        res = lancador.lancar(
            repo, obter_repositorio_integracoes(), t, usuario, nome=nome,
            progresso=lambda n, total, i: barra.progress(n / total, text=f"{n + 1} de {total} · {i['sku']}"))
    except Exception as e:
        st.session_state["av_msg"] = ("error", f"{cod}: o lançamento parou. {e} O que já foi lançado está gravado.")
    else:
        st.session_state["av_msg"] = (
            ("success", f"Estoque corrigido no Bling ({cod}). O Hub mostra o saldo novo na próxima atualização "
                        "dos dados, em até 1 hora e meia.") if res["finalizada"] else
            ("warning", f"{cod}: ainda falta lançar {s(res['faltam'], 'produto')}. O motivo de cada um está em "
                        "Transferências."))
    ajustes_em_cache.clear()
    st.rerun()


@st.dialog("Concluir a correção de estoque", width="medium", icon=":material/play_arrow:")
def janela_concluir(t: dict) -> None:
    """Só envia o que falta. Produto sem resposta do Bling não é reenviado: uma pessoa confere."""
    nome, usuario, _ = identidade_atual()
    repo = obter_repositorio_transferencias()
    itens = repo.listar_itens([t["id"]])
    duvidas = [i for i in regras.a_lancar(t, itens) if regras.perna_incerta(i)]
    faltam = len(regras.a_lancar(t, itens)) - len(duvidas)
    if duvidas:
        st.warning(f"**{s(len(duvidas), 'produto')} sem resposta do Bling:** pode ter lançado ou não. Confira em "
                   "Transferências, que mostra o que procurar no Bling.", icon=":material/help:")
        try:
            st.page_link("pages/6_Transferencias.py", label="Abrir Transferências", icon=":material/swap_horiz:")
        except StreamlitPageNotFoundError:
            pass
        if not faltam:
            return
    if st.button(f"Lançar {s(faltam, 'produto')} que falta{'m' if faltam != 1 else ''}" if faltam else "Finalizar",
                 type="primary", icon=":material/check_circle:"):
        _enviar(repo, repo.obter([t["id"]])[0], usuario, nome, st.progress(0.0, text="Começando…"))
