"""
Página: Transferências entre depósitos

Pergunta da tela: o que falta para esta transferência sair?
Nasce na Logística ("Gerar transferência"), aqui se ajusta, separa, confere e
finaliza. Regras em transferencias/regras.py; spec em
docs/requisitos/transferencias.md. Nenhuma leitura em cache: a tela é usada por
mais de uma pessoa e cada ação termina em st.rerun().
"""

import streamlit as st
from auth import exigir_login, identidade_atual
exigir_login()
import pandas as pd

from etl import relatorio_separacao
from etl.demanda import aplicar_alias_colegio
from pedidos import builder, catalogo
from pedidos.integracoes.repositorio import obter_repositorio_integracoes
from pedidos.repositorio import ItemJaExiste, MigracaoPendente
from transferencias import lancador, regras
from transferencias.repositorio import obter_repositorio_transferencias
from ui_carga import carregar_com_feedback
from ui_seletor import seletor_com_contagem
from ui_tabelas import (
    EDITOR, FILA, exibir, num, padrao_tabela,
    col_colegio, col_pecas, col_produto, col_sku, col_tamanho, col_texto,
)

usuario = identidade_atual()[1]
repo = obter_repositorio_transferencias()

PASSOS = {
    regras.RASCUNHO: "Ajuste as quantidades. Zero = não vai. As peças já estão reservadas.",
    regras.EM_SEPARACAO: "Imprima, separe e corrija só o que saiu diferente. Zero = não achou.",
    regras.SEPARADA: "Conferida. Ao finalizar, o Hub lança a saída e a entrada no Bling.",
    regras.LANCANDO: "O lançamento no Bling começou e ainda não terminou.",
    regras.FINALIZADA: "Estoque movimentado no Bling.",
    regras.CANCELADA: "Cancelada: as peças voltaram para a sugestão.",
}


def _msg(nivel: str, texto: str) -> None:
    st.session_state["tr_msg"] = (nivel, texto)


def _agir(acao, sucesso: str) -> None:
    """Roda a escrita e recarrega a tela com o resultado (nunca engole a falha)."""
    try:
        ok = acao()
    except Exception as e:
        _msg("error", f"Não foi possível concluir: {e}")
    else:
        if ok is False:
            _msg("warning", "Outra pessoa mudou esta transferência antes. A tela foi atualizada: confira.")
        else:
            _msg("success", sucesso)
    st.rerun()


def _hora(quando) -> str:
    return pd.Timestamp(quando).tz_convert("America/Fortaleza").strftime("%d/%m %H:%M")


st.title(":material/swap_horiz: Transferências")

if "tr_msg" in st.session_state:
    _nivel, _texto = st.session_state.pop("tr_msg")
    getattr(st, _nivel)(_texto)

try:
    todas = repo.listar()
except MigracaoPendente as e:
    st.warning(str(e), icon=":material/warning:")
    st.stop()
except Exception as e:
    st.error(f"Não foi possível ler as transferências: {e}", icon=":material/error:")
    st.stop()

if not todas:
    st.info("Nenhuma transferência ainda. Gere a primeira na Logística, a partir da fila Separar.",
            icon=":material/info:")
    st.page_link("pages/2_Logistica.py", label="Abrir a Logística", icon=":material/local_shipping:")
    st.stop()

abertas = [t for t in todas if t["status"] in regras.ABERTAS]
fechadas = [t for t in todas if t["status"] not in regras.ABERTAS]
aberta_id = st.session_state.pop("tr_aberta", None)
if aberta_id:
    st.session_state["tr_visao"] = "Em aberto"
visao = seletor_com_contagem(
    "Mostrar", {"Em aberto": len(abertas), "Histórico": len(fechadas)}, "tr_visao",
    label_visibility="collapsed")
lista = abertas if visao == "Em aberto" else fechadas
if not lista:
    st.info("Nada por aqui.", icon=":material/check_circle:")
    st.stop()

por_id = {t["id"]: t for t in lista}
if aberta_id in por_id:
    st.session_state["tr_escolhida"] = aberta_id
    st.session_state["tr_vez"] = st.session_state.get("tr_vez", 0) + 1
elif st.session_state.get("tr_escolhida") not in por_id:
    st.session_state["tr_escolhida"] = lista[0]["id"]
# O status está no rótulo, e o Streamlit guarda a escolha PELO RÓTULO: quando ele muda,
# a escolha cairia calada na 1ª da lista (outra transferência). Por isso a escolha mora
# em tr_escolhida e o widget é refeito, já nela, sempre que algum rótulo muda.
_ids = list(por_id)
_versao = hash((st.session_state.get("tr_vez", 0), *((i, por_id[i]["status"]) for i in _ids)))
t = por_id[st.selectbox(
    "Transferência", _ids, key=f"tr_sel_{_versao}",
    index=_ids.index(st.session_state["tr_escolhida"]),
    format_func=lambda i: (f"{regras.codigo(por_id[i]['numero'])} · {por_id[i]['origem']} → "
                           f"{por_id[i]['destino']} · {regras.ROTULOS[por_id[i]['status']]} · "
                           f"{_hora(por_id[i]['criado_em'])}"))]
st.session_state["tr_escolhida"] = t["id"]
status, cod = t["status"], regras.codigo(t["numero"])
itens = regras.ordenar(repo.listar_itens([t["id"]]))


# =================================================================
# AÇÕES
# =================================================================
def _mudar(para: str, sucesso: str) -> None:
    _agir(lambda: repo.transicionar(t["id"], status, para, usuario), sucesso)


def _imprimir(tipo: str = "secondary") -> None:
    if st.button("Imprimir", icon=":material/print:", type=tipo):
        st.iframe(relatorio_separacao.montar_html(
            regras.para_impressao(t, itens), data=pd.Timestamp.now(), imprimir_ao_abrir=True,
            codigo=cod), height=1)


def _cancelar() -> None:
    with st.popover("Cancelar transferência", icon=":material/cancel:"):
        st.markdown("As peças deixam de estar reservadas e voltam para a sugestão da Logística.")
        if st.button(f"Confirmar: cancelar {cod}", type="primary"):
            _mudar(regras.CANCELADA, f"{cod} cancelada.")


def _lancar() -> None:
    """Lança no Bling com o andamento na tela. Interromper é seguro: Concluir continua."""
    with st.status(f"Lançando {cod} no Bling. Deixe esta tela aberta.", expanded=True):
        barra = st.progress(0.0)

        def progresso(n, total, item):
            barra.progress(n / total, text=f"{n + 1} de {total} · {item['sku']}")

        try:
            res = lancador.lancar(repo, obter_repositorio_integracoes(), t, usuario, progresso=progresso)
        except Exception as e:
            _msg("error", f"O lançamento parou: {e} O que já foi lançado está gravado.")
        else:
            if res["finalizada"]:
                _msg("success", f"{cod} finalizada: estoque movimentado no Bling.")
            else:
                _msg("warning", f"{cod}: ainda falta lançar {num(res['faltam'])} SKU{'s' if res['faltam'] > 1 else ''}. Veja o motivo abaixo.")
    st.session_state.pop("tr_faltas", None)
    st.rerun()


def _finalizar() -> None:
    """Confere o saldo AO VIVO antes; se faltar, a tela pergunta em vez de lançar."""
    try:
        with st.spinner("Conferindo o saldo no Bling..."):
            faltas = lancador.conferir_saldo(repo, obter_repositorio_integracoes(), t)
    except Exception as e:
        _msg("error", f"Nada foi lançado. Não consegui conferir o saldo: {e}")
        st.rerun()
    if faltas:
        st.session_state["tr_faltas"] = (t["id"], faltas)
        st.rerun()
    _lancar()


def _secao_faltas(faltas: list) -> None:
    st.warning(f"**Falta saldo em {t['origem']} no Bling para {num(len(faltas))} SKU{'s' if len(faltas) > 1 else ''}.** Nada foi "
               f"lançado. Se as peças saíram mesmo, lançar deixa {t['origem']} negativo até corrigir o "
               "estoque. Se não saíram, volte para a conferência.", icon=":material/warning:")
    exibir(pd.DataFrame(faltas)[["sku", "produto", "sai", "saldo"]], FILA, {
        "sku": col_sku(), "produto": col_produto(largura="large"),
        "sai": col_pecas("Sai"), "saldo": col_pecas("Saldo Bling")})
    if st.button("Lançar mesmo assim", icon=":material/warning:"):
        _lancar()


def _secao_lancamento() -> None:
    """O que falta lançar, o que ficou em dúvida e as saídas possíveis."""
    faltam = regras.a_lancar(itens)
    agora = pd.Timestamp.now(tz="UTC")
    em_curso = [i for i in faltam if regras.envio_em_curso(i, agora)]
    duvidas = [i for i in faltam if regras.perna_incerta(i) and i not in em_curso]
    total = sum(regras.quantidade_efetiva(i) > 0 for i in itens)
    st.progress((total - len(faltam)) / total if total else 1.0,
                text=f"{num(total - len(faltam))} de {num(total)} SKUs lançados")
    if em_curso:
        st.info("Há um envio acontecendo agora, talvez em outra tela. Espere 2 minutos e recarregue.",
                icon=":material/hourglass_top:")
    if duvidas:
        st.warning(f"**Sem resposta do Bling em {num(len(duvidas))} SKU{'s' if len(duvidas) > 1 else ''}.** Pode ter lançado ou não. Abra o produto "
                   f"no Bling e procure a observação “{cod}”.", icon=":material/help:")
    for i in duvidas:
        perna = regras.perna_incerta(i)
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{i['sku']}** · " + ("saída de " if perna == "saida" else "entrada de ")
                        + f"{num(regras.quantidade_efetiva(i))} em {t['origem' if perna == 'saida' else 'destino']}")
            if st.button("Está no Bling", key=f"tr_sim_{i['id']}", icon=":material/check_circle:"):
                _agir(lambda: repo.concluir_perna(i["id"], perna, f"conferido por {usuario}"),
                      f"{i['sku']}: marcado como lançado.")
            if st.button("Não está", key=f"tr_nao_{i['id']}", icon=":material/cancel:"):
                _agir(lambda: repo.liberar_perna(i["id"], perna), f"{i['sku']}: volta para a fila de envio.")
    erros = [i for i in faltam if i.get("lancamento_erro") and not regras.perna_incerta(i)]
    if erros:
        st.error(f"**O Bling recusou {num(len(erros))} SKU{'s' if len(erros) > 1 else ''}.** Corrija o motivo no Bling e conclua.",
                 icon=":material/error:")
        exibir(pd.DataFrame([{"sku": i["sku"], "falta": "Entrada" if regras.perna_estado(i, "saida") == regras.FEITA
                              else "Saída e entrada", "motivo": i["lancamento_erro"]} for i in erros]), FILA,
               {"sku": col_sku(), "falta": col_texto("Falta"), "motivo": col_texto("Motivo", largura="large")})
    with st.container(horizontal=True):
        if not em_curso and len(faltam) > len(duvidas) or not faltam:
            if st.button("Concluir lançamento", icon=":material/play_arrow:", type="primary"):
                _lancar()
        if regras.nada_enviado(itens) and st.button("Voltar para separada", icon=":material/undo:"):
            _mudar(regras.SEPARADA, f"{cod}: nada foi lançado.")


def _editor(campo: str, rotulo: str, ajuda: str, colunas: list) -> list:
    """Tabela com uma coluna editável; devolve as linhas como ficaram na tela."""
    df = pd.DataFrame(itens)
    if campo == "quantidade_separada":            # já vem igual à pedida: só se digita a diferença
        df = df[df["quantidade_pedida"] > 0].copy()
        df[campo] = [regras.quantidade_efetiva(i) for i in df.to_dict("records")]
    df = df[["id", "sku", "produto", "tamanho", "colegio"] + colunas + [campo, "estoque_origem"]]
    config_colunas = {
        "id": None, "sku": col_sku(), "produto": col_produto(largura="large"),
        "tamanho": col_tamanho(), "colegio": col_colegio(),
        "quantidade_sugerida": col_pecas("Sugerida"), "quantidade_pedida": col_pecas("Pedida"),
        "estoque_origem": col_pecas(f"Est. {t['origem']}", ajuda="Saldo quando a transferência foi gerada."),
    }
    config_colunas[campo] = col_pecas(rotulo, ajuda=ajuda, min_value=0)
    editado = st.data_editor(
        df, column_config=config_colunas, disabled=[c for c in df.columns if c != campo],
        # atualizado_em + nº de itens: incluir produto não pode reaproveitar edição por posição
        key=f"tr_ed_{t['id']}_{campo}_{t['atualizado_em']}_{len(df)}",
        **padrao_tabela(EDITOR, len(df)))
    return editado.to_dict("records")


def _salvar(campo: str, linhas: list, para: str = None) -> bool:
    novos = regras.alteracoes(itens, linhas, campo)
    finais = {l["id"]: novos.get(l["id"], regras.quantidade_efetiva(l) if campo == "quantidade_separada"
                                 else l[campo]) for l in linhas}
    if para and not any(finais.values()):
        raise ValueError("todas as quantidades estão zeradas. Cancele a transferência se ela não vai sair.")
    if novos:
        repo.salvar_quantidades(campo, novos)
    return repo.transicionar(t["id"], status, para, usuario) if para else True


with st.container(border=True):
    pedidas = sum(int(i["quantidade_pedida"]) for i in itens)
    saem = sum(regras.quantidade_efetiva(i) for i in itens)
    n_skus = sum(regras.quantidade_efetiva(i) > 0 for i in itens)
    st.markdown(f"**{cod} · {t['origem']} → {t['destino']} · {regras.ROTULOS[status]}** — "
                f"{num(n_skus)} SKUs · {num(saem)} peças"
                + (f" ({num(pedidas)} pedidas)" if saem != pedidas else ""))
    trilha = [f"criada por {t['criado_por']} em {_hora(t['criado_em'])}"]
    if t.get("separada_em"):
        trilha.append(f"separada por {t['separada_por']} em {_hora(t['separada_em'])}")
    if t.get("finalizada_em"):
        trilha.append(f"finalizada por {t['finalizada_por']} em {_hora(t['finalizada_em'])}")
    st.caption(PASSOS[status] + " · " + " · ".join(trilha))

    if status in (regras.RASCUNHO, regras.EM_SEPARACAO):
        rascunho = status == regras.RASCUNHO
        campo = "quantidade_pedida" if rascunho else "quantidade_separada"
        with st.form(f"tr_form_{t['id']}_{status}", border=False):
            if rascunho:
                linhas = _editor(campo, "Enviar", "Zero = não vai.", ["quantidade_sugerida"])
            else:
                linhas = _editor(campo, "Saiu", "Já vem igual à pedida. Mude só o que saiu "
                                                    "diferente; zero = não achou.", ["quantidade_pedida"])
            with st.container(horizontal=True):
                avancar = st.form_submit_button(
                    "Iniciar separação" if rascunho else "Concluir separação",
                    icon=":material/play_arrow:" if rascunho else ":material/check_circle:", type="primary")
                salvar = st.form_submit_button("Só salvar", icon=":material/save:")
        if avancar:
            para = regras.EM_SEPARACAO if rascunho else regras.SEPARADA
            _agir(lambda: _salvar(campo, linhas, para),
                  f"{cod}: " + ("em separação. Imprima a lista." if rascunho else "separação concluída."))
        if salvar:
            _agir(lambda: _salvar(campo, linhas), "Quantidades salvas.")
        with st.container(horizontal=True):
            if not rascunho:
                _imprimir()
            _cancelar()
    else:
        if status == regras.LANCANDO:
            _secao_lancamento()
        dif = regras.diferencas(itens)
        if dif and status != regras.CANCELADA:
            st.warning(
                f"**Saiu diferente do pedido em {num(len(dif))} SKU{'s' if len(dif) > 1 else ''}.** Onde faltou, "
                "confira o estoque da origem no Bling: a peça pode não existir.", icon=":material/warning:")
        colunas = {
            "sku": col_sku(), "produto": col_produto(largura="large"), "tamanho": col_tamanho(),
            "colegio": col_colegio(), "quantidade_separada": col_pecas("Saiu"),
            "quantidade_pedida": col_pecas("Pedida"),
            "estoque_origem": col_pecas(f"Est. {t['origem']}", ajuda="Saldo quando foi gerada."),
        }
        so_dif = bool(dif) and st.toggle("Só as diferenças", key=f"tr_dif_{t['id']}")
        tabela = pd.DataFrame(dif if so_dif else [i for i in itens if i["quantidade_pedida"]
                                                  or regras.quantidade_efetiva(i)],
                              columns=list(colunas))
        exibir(tabela, FILA, colunas)
        confirmou = False
        with st.container(horizontal=True):
            if status == regras.SEPARADA:
                with st.popover("Finalizar no Bling", icon=":material/check_circle:", type="primary"):
                    st.markdown(f"O Hub vai lançar **no Bling** a saída de **{num(saem)} peças** de {t['origem']} e a "
                                f"entrada em {t['destino']} ({num(n_skus)} SKUs). Lançamento não se apaga: "
                                "para desfazer, só com outra transferência.")
                    confirmou = st.button(f"Confirmar: lançar {cod}", type="primary")
                if st.button("Voltar para a conferência", icon=":material/undo:"):
                    _mudar(regras.EM_SEPARACAO, f"{cod} reaberta para conferência.")
            _imprimir()
            st.download_button(
                "Baixar CSV", icon=":material/download:", mime="text/csv", file_name=f"{cod}.csv",
                data=pd.DataFrame([{"SKU": i["sku"], "Quantidade": regras.quantidade_efetiva(i)}
                                   for i in itens if regras.quantidade_efetiva(i)])
                .to_csv(index=False, sep=";").encode("utf-8-sig"))
            if status == regras.SEPARADA:
                _cancelar()
        if confirmou:                       # fora do popover: o andamento usa a largura da seção
            _finalizar()
        de_quem, faltas = st.session_state.get("tr_faltas", (None, None))
        if status == regras.SEPARADA and de_quem == t["id"]:
            _secao_faltas(faltas)


# =================================================================
# INCLUIR PRODUTO (só no rascunho) — o catálogo só carrega se pedir
# =================================================================
if status == regras.RASCUNHO and st.toggle("Incluir produto que não está na lista", key="tr_incluir"):
    dados, config = carregar_com_feedback()
    cat = catalogo.montar_catalogo(dados["produtos"], aplicar_alias_colegio(dados["detalhes"], config))
    cat = cat[~cat["id_produto_bling"].astype(str).isin({str(i["id_produto_bling"]) for i in itens})]
    rotulos = dict(zip(cat["id_produto_bling"].astype(str), cat["sku"] + " · " + cat["produto"]))
    with st.form("tr_form_incluir", clear_on_submit=True):
        c1, c2 = st.columns([4, 1])
        escolhido = c1.selectbox("Produto", list(rotulos), index=None, format_func=rotulos.get,
                                 placeholder="Digite o SKU ou o nome")
        qtd = c2.number_input("Peças", min_value=1, value=1)
        incluir = st.form_submit_button("Incluir", icon=":material/add:")
    if incluir and escolhido:
        l = cat[cat["id_produto_bling"].astype(str) == escolhido].iloc[0]
        est = dados["estoque"]
        saldo = est[(est["ID_produto"] == escolhido)
                    & (est["ID_deposito"].astype(str).str.strip() == t["origem_deposito_id"])]["saldoFisico"].sum()
        item = {"id_produto_bling": escolhido, "sku": l["sku"], "produto": l["produto"],
                "modelo": l["familia"], "tamanho": l["tamanho_grade"],
                "colegio": "" if l["colegio"] == builder.SEM_COLEGIO else l["colegio"],
                "origem_item": "MANUAL", "quantidade_sugerida": 0, "quantidade_pedida": int(qtd),
                "estoque_origem": int(saldo)}
        try:
            repo.adicionar_item(t["id"], item)
        except ItemJaExiste as e:
            _msg("warning", str(e))
        except Exception as e:
            _msg("error", f"Não foi possível incluir: {e}")
        else:
            _msg("success", f"{l['sku']} incluído." + (
                f" Atenção: {t['origem']} tem {num(saldo)} em estoque." if saldo < qtd else ""))
        st.rerun()
