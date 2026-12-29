"""
Página: Transferências entre depósitos

Pergunta da tela: onde está cada transferência e quem precisa agir?
Lista no topo → a escolhida abre abaixo (trilha → ações → tabela). Nasce na
Logística ("Gerar transferência"); aqui se ajusta, separa, confere, finaliza e
dá baixa. Regras em transferencias/regras.py; spec em
docs/requisitos/transferencias.md. Nenhuma leitura em cache: a tela é usada por
mais de uma pessoa e cada ação termina em st.rerun().
"""

import streamlit as st
from auth import exigir_login, identidade_atual, local_atual
exigir_login()
import pandas as pd

from etl import relatorio_separacao
from etl.loader import carregar_config
from pedidos.integracoes.repositorio import obter_repositorio_integracoes
from pedidos.repositorio import ItemJaExiste, MigracaoPendente
from transferencias import lancador, regras
from transferencias.repositorio import obter_repositorio_transferencias
from ui_editor import editor_autosalvo, tudo_salvo
from ui_recebimento import escolher_produto, imprimir_conferencia, secao_divergencias, secao_receber
from ui_revisao import carregar as carregar_revisao, secao_revisao
from ui_seletor import seletor_com_contagem
from ui_tabelas import (
    FILA, exibir, num,
    col_colegio, col_pecas, col_produto, col_sku, col_tamanho, col_texto,
)

nome, usuario, role = identidade_atual()
local = local_atual()
repo = obter_repositorio_transferencias()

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
    if _nivel == "success":                 # flutua: visível de qualquer altura da página
        st.toast(_texto, icon=":material/check_circle:", duration="long")
    else:
        getattr(st, _nivel)(_texto)

try:
    todas = repo.listar()
    minhas = [t for t in todas if regras.visivel(t, role, local)]
except MigracaoPendente as e:
    st.warning(str(e), icon=":material/warning:")
    st.stop()
except Exception as e:
    st.error(f"Não foi possível ler as transferências: {e}", icon=":material/error:")
    st.stop()


def _nova_transferencia() -> None:
    """Loja → loja, loja → CD ou o que for: nasce vazia e os produtos são incluídos abaixo."""
    dep = carregar_config()["depositos"]
    locais = {"CD": dep["central"]["deposito_id"], **{l["nome"]: l["deposito_id"] for l in dep["lojas"]},
              regras.DEPOSITO_DEFEITO["nome"]: regras.DEPOSITO_DEFEITO["deposito_id"]}
    with st.popover("Nova transferência", icon=":material/add:"):
        de = st.selectbox("De", list(locais), index=1, key="tr_nova_de")
        para = st.selectbox("Para", [n for n in locais if n != de], key="tr_nova_para")
        if st.button("Criar", type="primary"):
            try:
                cab = repo.criar({"nome": de, "deposito_id": locais[de]},
                                 {"nome": para, "deposito_id": locais[para]}, [], usuario, regras.AVULSA)
            except Exception as e:
                _msg("error", f"Não foi possível criar: {e}")
            else:
                st.session_state.update(tr_aberta=cab["id"], tr_incluir=True)
                _msg("success", f"Criada: {regras.codigo(cab['numero'])} ({de} → {para}). Inclua os produtos abaixo.")
            st.rerun()


try:
    pendencias = repo.listar_pendencias()
except Exception as e:
    pendencias = []
    st.warning(f"Não foi possível ler as divergências: {e}", icon=":material/warning:")

so_loja = role == "loja"
andamento = [t for t in minhas if regras.espera_recebimento(t) or t["status"] in regras.ABERTAS]
historico = [t for t in minhas if t["status"] not in regras.ABERTAS and not regras.espera_recebimento(t)]
aberta_id = st.session_state.pop("tr_aberta", None)
if aberta_id:
    st.session_state["tr_visao"] = "Em andamento"
try:
    revisao_ = carregar_revisao(repo, todas, local)
except Exception as e:
    revisao_ = None
    st.warning(f"Não foi possível montar a revisão de estoque: {e}", icon=":material/warning:")
contagens = {"Em andamento": len(andamento)}
if not so_loja:
    contagens["Divergências"] = len(pendencias)
if revisao_ and (local or not so_loja):
    contagens["Revisão de estoque"] = len(revisao_["linhas"]) + len(revisao_["vivas"])
if not so_loja:
    contagens["Histórico"] = len(historico)
with st.container(horizontal=True, vertical_alignment="center"):
    visao = seletor_com_contagem("Mostrar", contagens, "tr_visao", label_visibility="collapsed")
    if not so_loja:
        _nova_transferencia()

if visao == "Divergências":
    if not pendencias:
        st.info("Nenhuma divergência esperando decisão.", icon=":material/check_circle:")
        st.stop()
    faltantes = {p["transferencia_id"] for p in pendencias} - {t["id"] for t in todas}
    secao_divergencias(repo, pendencias, {t["id"]: t for t in todas + repo.obter(list(faltantes))},
                       usuario, role, _msg)
    st.stop()

if visao == "Revisão de estoque":
    secao_revisao(repo, revisao_, usuario, nome, role, local, _msg)
    st.stop()

lista = historico if visao == "Histórico" else andamento
if not lista:
    if so_loja:
        st.info("Nada a receber nem a recolher agora. Quando o carro sair do CD, o envio aparece aqui.",
                icon=":material/check_circle:")
    elif visao == "Histórico":
        st.info("Nenhuma transferência encerrada ainda.", icon=":material/info:")
    else:
        st.info("Nenhuma transferência em andamento. Gere uma na Logística, a partir da fila Separar.",
                icon=":material/check_circle:")
        st.page_link("pages/2_Logistica.py", label="Abrir a Logística", icon=":material/local_shipping:")
    st.stop()


# =================================================================
# LISTA — tudo de uma vez: onde está e quem precisa agir
# =================================================================
por_id = {t["id"]: t for t in lista}
_ids = list(por_id)
if aberta_id in por_id:
    st.session_state["tr_escolhida"] = aberta_id
    st.session_state["tr_vez"] = st.session_state.get("tr_vez", 0) + 1
elif st.session_state.get("tr_escolhida") not in por_id:
    st.session_state["tr_escolhida"] = _ids[0]
# No histórico os itens não são lidos (seriam milhares): as peças aparecem ao abrir
itens_de = {}
if visao != "Histórico":
    for i in repo.listar_itens(_ids):
        itens_de.setdefault(i["transferencia_id"], []).append(i)
agora = pd.Timestamp.now(tz="UTC")
com_divergencia = {p["transferencia_id"] for p in pendencias}


def _linha(t: dict) -> dict:
    base = {"numero": regras.codigo(t["numero"]), "trajeto": f"{t['origem']} → {t['destino']}",
            "calculo": regras.calculo(t)}
    if visao == "Histórico":
        return {**base, "situacao": regras.ROTULOS[t["status"]],
                "recebimento": "Divergência aberta" if t["id"] in com_divergencia else
                "Recebida" if t.get("recebimento") == regras.RECEBIDA else "",
                "quando": _hora(t.get("finalizada_em") or t["atualizado_em"]),
                "quem": t.get("finalizada_por") or t["atualizado_por"]}
    return {**base, "passo": regras.proximo_passo(t),
            "pecas": sum(regras.quantidade_efetiva(i) for i in itens_de.get(t["id"], [])),
            "parada": ("🟠 " if regras.atrasada(t, agora) else "") + regras.parada_ha(t, agora)}


COLUNAS_LISTA = {
    "numero": col_texto("Nº", largura="small"), "trajeto": col_texto("Trajeto"),
    "calculo": col_texto("Como foi calculada", largura="medium"),
    "situacao": col_texto("Situação"), "recebimento": col_texto("Recebimento"),
    "passo": col_texto("Próximo passo", largura="medium"), "pecas": col_pecas("Peças"),
    "parada": col_texto("Parada há", largura="small"), "quando": col_texto("Quando", largura="small"),
    "quem": col_texto("Por"),
}
tabela_lista = pd.DataFrame([_linha(t) for t in lista])
# A seleção é por POSIÇÃO: mudou a lista ou a etapa de alguém, o widget é refeito já na escolhida
_versao = hash((visao, st.session_state.get("tr_vez", 0), *((i, por_id[i]["status"]) for i in _ids)))
_sel = exibir(tabela_lista, FILA, {c: COLUNAS_LISTA[c] for c in tabela_lista.columns}, max_linhas=6,
              key=f"tr_lista_{_versao}", on_select="rerun", selection_mode="single-row",
              selection_default={"selection": {
                  "rows": [_ids.index(st.session_state["tr_escolhida"])], "columns": []}}).selection.rows
if _sel:
    st.session_state["tr_escolhida"] = _ids[_sel[0]]
t = por_id[st.session_state["tr_escolhida"]]
status, cod = t["status"], regras.codigo(t["numero"])
itens = regras.ordenar(itens_de.get(t["id"], []) if visao != "Histórico" else repo.listar_itens([t["id"]]))
de_divergencia = t.get("tipo") in regras.DE_DIVERGENCIA
perda = t.get("tipo") == regras.PERDA
recolhe = t.get("tipo") == regras.RECOLHIMENTO


# =================================================================
# AÇÕES
# =================================================================
def _mudar(para: str, sucesso: str) -> None:
    _agir(lambda: repo.transicionar(t["id"], status, para, usuario), sucesso)


def _imprimir(area, tipo: str = "secondary") -> None:
    """`area` fica fora da linha de botões: o documento, mesmo invisível, ocuparia lugar nela."""
    # A marca vem do callback: no mesmo clique o destaque passa para "Concluir separação"
    if st.button("Imprimir lista de separação" if t["origem"] == "CD" else "Imprimir lista de recolhimento", icon=":material/print:", type=tipo, key=f"tr_print_{t['id']}",
                 on_click=lambda: st.session_state.update({f"tr_impressa_{t['id']}": True})):
        area.iframe(relatorio_separacao.montar_html(
            regras.para_impressao(t, itens), data=pd.Timestamp.now(), imprimir_ao_abrir=True,
            codigo=cod, origem=t["origem"]), height=1)


def _cancelar() -> None:
    with st.popover("Cancelar", icon=":material/cancel:"):
        st.markdown("Os pedidos voltam a esperar a correção de estoque no Daily." if regras.de_venda(t) else
                    "A divergência volta para a fila de decisão." if de_divergencia else
                    "As peças deixam de estar reservadas e voltam para a sugestão da Logística.")
        if st.button(f"Confirmar: cancelar {cod}", type="primary"):
            _mudar(regras.CANCELADA, f"{cod} cancelada.")


def _lancar(area) -> None:
    """Lança com o andamento em `area`. Interromper é seguro: Concluir continua de onde parou."""
    with area.container():
        st.markdown(f"**Lançando {cod} no Bling.** Deixe esta janela aberta até terminar.")
        barra = st.progress(0.0, text="Começando…")
        for _ in range(3):                  # apaga o que a janela mostrava antes (senão o botão fica na tela)
            st.empty()

    def progresso(n, total, item):
        barra.progress(n / total, text=f"{n + 1} de {total} · {item['sku']}")

    st.session_state.pop("tr_faltas", None)
    try:
        res = lancador.lancar(repo, obter_repositorio_integracoes(), t, usuario, progresso=progresso, nome=nome)
    except Exception as e:
        _msg("error", f"O lançamento parou: {e} O que já foi lançado está gravado.")
    else:
        if res["finalizada"]:
            _msg("success", f"{cod} lançada no Bling." + (
                "" if de_divergencia else f" Falta {t['destino']} confirmar que recebeu."))
        else:
            _msg("warning", f"{cod}: ainda falta lançar {num(res['faltam'])} "
                            f"SKU{'s' if res['faltam'] > 1 else ''}. Veja o motivo abaixo.")
    st.rerun()


@st.dialog("Lançar no Bling", width="medium", icon=":material/local_shipping:")
def _janela_finalizar(direto: bool = False) -> None:
    """
    Janela por cima da tela: a barra fica à vista de qualquer altura da página.
    Confere o saldo AO VIVO antes; se faltar, pergunta em vez de lançar.
    """
    area = st.empty()
    if direto:
        _lancar(area)
    faltas = st.session_state.get("tr_faltas")
    with area.container():
        if faltas:
            st.warning(f"**Falta saldo em {t['origem']} no Bling para {num(len(faltas))} "
                       f"SKU{'s' if len(faltas) > 1 else ''}.** Nada foi lançado. Se as peças saíram mesmo, lançar "
                       f"deixa {t['origem']} negativo até corrigir o estoque. Se não saíram, feche e corrija.",
                       icon=":material/warning:")
            exibir(pd.DataFrame(faltas)[["sku", "sai", "saldo"]], FILA, {
                "sku": col_sku(), "sai": col_pecas("Sai"), "saldo": col_pecas("Saldo Bling")}, max_linhas=8)
            confirmou = st.button("Lançar mesmo assim", icon=":material/warning:")
        else:
            st.markdown(
                f"**{t['origem']} → {t['destino']}:** {num(saem)} peça{'s' if saem != 1 else ''}, {num(n_skus)} "
                f"SKU{'s' if n_skus != 1 else ''}. " + ("Só a saída: a perda não entra em lugar nenhum." if perda else
                                                       "O Hub lança a saída e a entrada."))
            if not de_divergencia:
                st.markdown("Confirme só quando o carro estiver saindo com as peças.")
            st.caption("Lançamento não se apaga. Para desfazer, só com outra transferência.")
            confirmou = st.button("Lançar no Bling" if de_divergencia else "Carro saiu: lançar no Bling", type="primary",
                                  icon=":material/check_circle:")
    if not confirmou:
        return
    if not faltas:
        try:
            with area.container(), st.spinner("Conferindo o saldo no Bling..."):
                faltas = lancador.conferir_saldo(repo, obter_repositorio_integracoes(), t)
        except Exception as e:
            area.error(f"Nada foi lançado. Não consegui conferir o saldo: {e}", icon=":material/error:")
            return
        if faltas:
            st.session_state["tr_faltas"] = faltas
            st.rerun(scope="fragment")
    _lancar(area)


def _secao_lancamento() -> None:
    """O que falta lançar, o que ficou em dúvida e as saídas possíveis."""
    faltam = regras.a_lancar(t, itens)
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
                              else ("Saída" if perda else "Saída e entrada"), "motivo": i["lancamento_erro"]} for i in erros]), FILA,
               {"sku": col_sku(), "falta": col_texto("Falta"), "motivo": col_texto("Motivo", largura="large")})
    with st.container(horizontal=True):
        if not em_curso and len(faltam) > len(duvidas) or not faltam:
            if st.button("Concluir lançamento", icon=":material/play_arrow:", type="primary"):
                _janela_finalizar(direto=True)
        if regras.nada_enviado(itens) and st.button("Voltar para separada", icon=":material/undo:"):
            _mudar(regras.SEPARADA, f"{cod}: nada foi lançado.")


@st.fragment
def _area_edicao() -> None:
    """Rascunho e separação: ações em cima, tabela que grava sozinha embaixo."""
    rascunho = status == regras.RASCUNHO
    campo = "quantidade_pedida" if rascunho else "quantidade_separada"
    impressa = st.session_state.get(f"tr_impressa_{t['id']}")
    papel = st.empty()
    with st.container(horizontal=True, vertical_alignment="center"):
        if rascunho:
            aprova = regras.pode_aprovar(t, role)
            avancar = st.button("Começar a contar" if recolhe else "Aprovar e separar", icon=":material/play_arrow:",
                                type="primary", disabled=not aprova,
                                help=None if aprova else "Quem aprova é o supervisor. Você já pode ajustar a lista.")
        else:
            _imprimir(papel, "secondary" if impressa else "primary")
            avancar = st.button("Contagem concluída" if recolhe else "Separação concluída", icon=":material/check_circle:",
                                type="primary" if impressa else "secondary")
            if st.button("Mudar a lista", icon=":material/undo:",
                         help="Volta para o rascunho, onde dá para incluir produto. O que já foi digitado aqui é apagado."):
                _agir(lambda: repo.voltar_rascunho(t["id"], usuario), f"{cod} voltou para o rascunho.")
        if not so_loja:
            _cancelar()
        total = sum(regras.quantidade_efetiva(i) for i in itens)
        n_dif = len(regras.diferencas(itens))
        st.markdown(f"**{num(total)} peças**" + (f" · :orange[{num(n_dif)} diferente{'s' if n_dif > 1 else ''} "
                                                 "da pedida]" if n_dif and not rascunho else ""))
    st.caption("Ajuste o que vai. Zero = não vai." if rascunho else
               "Conte cada produto da lista e digite só o que for diferente. Zero = não achou." if recolhe else
               "Já vem igual à pedida: digite só o que saiu diferente. Zero = não achou.")

    linhas = [{**i, campo: regras.quantidade_efetiva(i)} for i in itens
              if rascunho or int(i["quantidade_pedida"]) > 0]

    def _gravar(mudou: dict) -> None:
        repo.salvar_quantidades(campo, {ident: c[campo] for ident, c in mudou.items()})
        for i in itens:
            if i["id"] in mudou:
                i[campo] = mudou[i["id"]][campo]

    colunas = {"sku": col_sku(), "tamanho": col_tamanho()}
    if rascunho:
        colunas["quantidade_sugerida"] = col_pecas("Sugerida")
    else:
        colunas["quantidade_pedida"] = col_pecas("Pedida")
    colunas[campo] = col_pecas("Enviar" if rascunho else "Saiu", min_value=0)
    colunas["estoque_origem"] = col_pecas(f"Est. {t['origem']}", ajuda="Saldo quando a transferência foi gerada.")
    colunas["produto"] = col_produto(largura="large")
    colunas["colegio"] = col_colegio()
    editor_autosalvo(f"tr_ed_{t['id']}_{campo}", linhas, colunas, [campo], _gravar)

    if avancar and tudo_salvo():
        if not any(regras.quantidade_efetiva(i) for i in itens):
            st.error("Todas as quantidades estão zeradas. Cancele a transferência se ela não vai sair.",
                     icon=":material/error:")
        elif rascunho:
            _mudar(regras.EM_SEPARACAO, f"{cod}: imprima a lista para {'contar' if recolhe else 'separar'}.")
        else:
            _mudar(regras.SEPARADA, f"{cod} pronta. Avise aqui quando o carro sair.")


def _tabela_itens() -> None:
    """Só leitura: o que saiu (e, onde faz sentido, a diferença para o pedido)."""
    dif = regras.diferencas(itens)
    if dif and status != regras.CANCELADA:
        st.warning(f"**Saiu diferente do pedido em {num(len(dif))} SKU{'s' if len(dif) > 1 else ''}.** Onde faltou, "
                   "confira o estoque da origem no Bling: a peça pode não existir.", icon=":material/warning:")
    so_dif = bool(dif) and st.toggle("Só as diferenças", key=f"tr_dif_{t['id']}")
    linhas = [{**i, "saiu": regras.quantidade_efetiva(i)} for i in (dif if so_dif else itens)
              if i["quantidade_pedida"] or regras.quantidade_efetiva(i)]
    colunas = {"sku": col_sku(), "tamanho": col_tamanho(), "saiu": col_pecas("Saiu"),
               "quantidade_pedida": col_pecas("Pedida"),
               "estoque_origem": col_pecas(f"Est. {t['origem']}", ajuda="Saldo quando foi gerada."),
               "produto": col_produto(largura="large"), "colegio": col_colegio()}
    if de_divergencia:                      # nasce conferido: o que sai é o pedido
        colunas.pop("quantidade_pedida")
        colunas.pop("estoque_origem")
    exibir(pd.DataFrame(linhas, columns=list(colunas)), FILA, colunas)


# =================================================================
# A TRANSFERÊNCIA ABERTA — trilha → ações → tabela
# =================================================================
ICONE_ETAPA = {"feita": ":green[:material/check_circle:] {}", "atual": ":blue[:material/play_circle:] **{}**",
               "depois": ":gray[:material/radio_button_unchecked: {}]"}
saem = sum(regras.quantidade_efetiva(i) for i in itens)
n_skus = sum(regras.quantidade_efetiva(i) > 0 for i in itens)

with st.container(border=True):
    historia = [f"criada por {t['criado_por']} em {_hora(t['criado_em'])}"]
    for campo_h, texto_h in (("separada", "separada"), ("finalizada", "carro saiu, lançada no Bling"), ("recebida", "recebida")):
        if t.get(f"{campo_h}_em"):
            historia.append(f"{texto_h} por {t[f'{campo_h}_por']} em {_hora(t[f'{campo_h}_em'])}")
    mae = next((x for x in todas if x["id"] == t.get("vinculo_id")), None)
    st.subheader(f"{cod} · {t['origem']} → {t['destino']}", help=" · ".join(historia))
    trilha = [ICONE_ETAPA[e].format(n) for n, e in regras.etapas(t)]
    st.markdown(("&nbsp; → &nbsp;".join(trilha) if trilha else ":gray[Cancelada]")
                + (f" &nbsp;·&nbsp; ajuste da {regras.codigo(mae['numero'])}" if mae else ""))

    if not so_loja:
        st.caption(f":material/calculate: **Como foi calculada:** {regras.calculo(t)}")

    if regras.espera_recebimento(t):
        if regras.pode_receber(t, local):
            secao_receber(repo, t, itens, usuario, _agir)
        else:
            st.markdown(f"**{num(saem)} peças** já lançadas no Bling. Falta {t['destino']} confirmar que recebeu.")
            papel = st.empty()
            imprimir_conferencia(papel, t, itens)
            _tabela_itens()
    elif not itens:
        st.info("Ainda sem produtos. Inclua abaixo.", icon=":material/info:")
        _cancelar()
    elif status in regras.ABERTAS and not regras.pode_despachar(t, local):
        st.info(f"Esta etapa é de {t['origem']}.", icon=":material/hourglass_top:")
        _tabela_itens()
    elif status in (regras.RASCUNHO, regras.EM_SEPARACAO):
        _area_edicao()
    else:
        if status == regras.LANCANDO:
            _secao_lancamento()
        elif status == regras.SEPARADA:
            papel_conf = st.empty()
            with st.container(horizontal=True, vertical_alignment="center"):
                if st.button("Lançar no Bling" if de_divergencia else "Carro saiu", type="primary",
                             icon=":material/check_circle:" if de_divergencia else ":material/local_shipping:"):
                    st.session_state.pop("tr_faltas", None)
                    _janela_finalizar()
                if not de_divergencia and st.button("Voltar para a separação", icon=":material/undo:"):
                    _mudar(regras.EM_SEPARACAO, f"{cod} voltou para a separação.")
                if not so_loja:
                    _cancelar()
                if not de_divergencia:
                    imprimir_conferencia(papel_conf, t, itens)
                st.markdown(f"**{num(saem)} peça{'s' if saem != 1 else ''}** · {num(n_skus)} "
                            f"SKU{'s' if n_skus != 1 else ''}")
        elif itens:
            st.download_button(
                "Baixar CSV", icon=":material/download:", mime="text/csv", file_name=f"{cod}.csv",
                data=pd.DataFrame([{"SKU": i["sku"], "Quantidade": regras.quantidade_efetiva(i)}
                                   for i in itens if regras.quantidade_efetiva(i)])
                .to_csv(index=False, sep=";").encode("utf-8-sig"))
        _tabela_itens()


# =================================================================
# INCLUIR PRODUTO (só no rascunho) — o catálogo só carrega se pedir
# =================================================================
if status == regras.RASCUNHO and not so_loja and st.toggle("Incluir produto que não está na lista", key="tr_incluir"):
    novo = escolher_produto("tr_form_incluir", {str(i["id_produto_bling"]) for i in itens})
    if novo:
        l, qtd, dados = novo
        est = dados["estoque"]
        saldo = est[(est["ID_produto"] == l["id_produto_bling"])
                    & (est["ID_deposito"].astype(str).str.strip() == t["origem_deposito_id"])]["saldoFisico"].sum()
        item = {**l, "origem_item": "MANUAL", "quantidade_sugerida": 0, "quantidade_pedida": qtd,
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
