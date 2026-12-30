"""
ui_revisao.py — Aba "Revisão de estoque" da página Transferências.

Imprimir → contar → digitar → o supervisor manda a diferença para o Bling. A lista se
monta sozinha a partir das transferências. Regras em transferencias/revisao.py.
"""

import pandas as pd
import streamlit as st

from etl import relatorio_separacao
from etl.loader import carregar_config
from pedidos import catalogo
from pedidos.integracoes.repositorio import obter_repositorio_integracoes
from transferencias import revisao
from transferencias.repositorio import lido_em_utc
from ui_carga import carregar_com_feedback
from ui_tabelas import (EDITOR, FILA, col_pecas, col_produto, col_sku, col_tamanho, col_texto, exibir, num,
                        padrao_tabela)


def carregar(repo, transferencias: list, local: str = "") -> dict:
    """{linhas a contar, contagens vivas, encerradas, pronta (DDL 016 aplicado)} do que a pessoa pode ver."""
    contagens = repo.listar_contagens()
    ids = [t["id"] for t in transferencias]
    linhas = revisao.a_contar(transferencias, repo.itens_ajustados(ids), repo.pendencias_de(ids), contagens or [])
    meu = lambda l: not local or l["local"] == local
    return {"linhas": [l for l in linhas if meu(l)], "todas": contagens or [], "pronta": contagens is not None,
            "vivas": [c for c in contagens or [] if c["status"] in revisao.VIVAS and meu(c)],
            "feitas": [c for c in contagens or [] if c["status"] == revisao.FEITA and meu(c)]}


def _plural(n: int, um: str, varios: str) -> str:
    return f"{num(n)} {um if n == 1 else varios}"


def secao_revisao(repo, dados_rev: dict, usuario: str, nome: str, role: str, local: str, avisar) -> None:
    dep = carregar_config()["depositos"]
    locais = {"CD": str(dep["central"]["deposito_id"]), **{l["nome"]: str(l["deposito_id"]) for l in dep["lojas"]}}
    with st.container(horizontal=True, vertical_alignment="center"):
        onde = local if local in locais else st.segmented_control(
            "Local", list(locais), default="CD", key="rv_local", label_visibility="collapsed") or "CD"
        com_negativos = st.toggle("Incluir saldos negativos", key="rv_neg")
    if not dados_rev["pronta"]:
        st.warning("A lista já funciona, mas registrar a contagem depende da migração "
                   "016_app_contagem_estoque.sql no banco.", icon=":material/warning:")
    vivas = [c for c in dados_rev["vivas"] if c["local"] == onde]
    if vivas:
        _a_corrigir(repo, vivas, usuario, nome, role, avisar)

    linhas = [l for l in dados_rev["linhas"] if l["local"] == onde]
    if com_negativos:
        from etl.demanda import aplicar_alias_colegio
        dados, config = carregar_com_feedback()
        cat = catalogo.montar_catalogo(dados["produtos"], aplicar_alias_colegio(dados["detalhes"], config))
        ja = {l["id"] for l in linhas}
        linhas = revisao.ordenar(linhas + [
            n for n in revisao.negativos(dados["estoque"], cat, locais[onde], onde, dados_rev["todas"],
                                         lido_em_utc(dados.get("carregado_em"))) if n["id"] not in ja])
    try:
        presos, _ = revisao.movimento_agora(repo, locais[onde])
    except Exception:
        presos = {}                                       # só filtra a tela; registrar confere de novo
    esperando = [{**l, "espera": presos[l["id_produto_bling"]]} for l in linhas if l["id_produto_bling"] in presos]
    linhas = [l for l in linhas if l["id_produto_bling"] not in presos]
    lugar = "no CD" if onde == "CD" else f"em {onde}"
    with st.container(border=True):
        st.subheader(f"A contar {lugar}")
        if esperando:
            st.info(f"**{_plural(len(esperando), 'produto espera', 'produtos esperam')} outra transferência andar** e "
                    f"{'entra' if len(esperando) == 1 else 'entram'} na lista depois: contar agora daria diferença falsa.",
                    icon=":material/schedule:")
            if st.toggle("Ver quais", key=f"rv_esp_{onde}"):
                exibir(pd.DataFrame(esperando)[["sku", "tamanho", "espera", "motivo", "produto"]], FILA, {
                    "sku": col_sku(), "tamanho": col_tamanho(), "espera": col_texto("Esperando", largura="medium"),
                    "motivo": col_texto("Por que contar", largura="medium"), "produto": col_produto(largura="large")})
        if linhas:
            _a_contar(repo, linhas, onde, dados_rev["pronta"], usuario, avisar)
        elif not esperando:
            st.info(f"Nada a contar {lugar}. Quando a separação achar menos que o pedido, o produto aparece aqui.",
                    icon=":material/check_circle:")
    feitas = sorted((c for c in dados_rev["feitas"] if c["local"] == onde), key=lambda c: c["criado_em"], reverse=True)
    if feitas and st.toggle(f"Ver o que já foi revisado ({num(len(feitas))})", key="rv_feitas"):
        df = pd.DataFrame(feitas)
        df["quando"] = pd.to_datetime(df["criado_em"], utc=True).dt.tz_convert("America/Fortaleza").dt.strftime("%d/%m %H:%M")
        exibir(df[["sku", "tamanho", "diferenca", "contado", "separadas", "saldo_bling", "quando", "criado_por",
                   "resolvido_por", "produto"]], FILA, {
            **_COLS, "quando": col_texto("Contado em", largura="small"), "criado_por": col_texto("Contou"),
            "resolvido_por": col_texto("Encerrou")})


_COLS = {"sku": col_sku(), "tamanho": col_tamanho(),
         "diferenca": col_pecas("Diferença", ajuda="O que entra (+) ou sai (−) no Bling. Zero = bateu."),
         "contado": col_pecas("Contado"),
         "separadas": col_pecas("Já separadas", ajuda="Fora do nicho, esperando o carro: ainda estão no saldo do Bling."),
         "saldo_bling": col_pecas("Bling", ajuda="Saldo no momento em que a contagem foi registrada."),
         "produto": col_produto(largura="large")}


@st.fragment
def _a_contar(repo, linhas: list, onde: str, pronta: bool, usuario: str, avisar) -> None:
    papel, acoes = st.empty(), st.container(horizontal=True, vertical_alignment="center")
    st.caption("Imprima, conte e digite só o que contou; 0 = não achou nenhuma. Em branco continua na lista. "
               "**Registre logo depois de contar:** o Hub compara com o Bling daquele instante, e uma venda no meio "
               "do caminho vira diferença falsa.")
    df = pd.DataFrame(linhas)[["id", "sku", "tamanho", "motivo", "produto"]]
    df.insert(3, "contado", pd.array([None] * len(df), dtype="Int64"))
    editado = st.data_editor(
        df, key=f"rv_ed_{onde}_{hash(tuple(df['id']))}", disabled=["sku", "tamanho", "motivo", "produto"],
        column_config={"id": None, "sku": col_sku(), "tamanho": col_tamanho(),
                       "contado": col_pecas("Contado", min_value=0),
                       "motivo": col_texto("Por que contar", largura="medium"), "produto": col_produto(largura="large")},
        **padrao_tabela(EDITOR, len(df)))
    contados = {i: int(v) for i, v in zip(editado["id"], editado["contado"]) if pd.notna(v)}
    with acoes:
        if st.button("Imprimir folha de contagem", icon=":material/print:", type="secondary" if contados else "primary"):
            papel.iframe(relatorio_separacao.montar_contagem_html(linhas, onde, imprimir_ao_abrir=True), height=1)
        clicou = st.button(f"Registrar contagem ({num(len(contados))})", icon=":material/check_circle:",
                           type="primary" if contados else "secondary", disabled=not contados or not pronta)
        faltou = sum(l["faltou"] for l in linhas)
        st.markdown(f"**{_plural(len(linhas), 'produto', 'produtos')}**" + (
            f" · {_plural(faltou, 'peça pedida que não saiu', 'peças pedidas que não saíram')}" if faltou else ""))
    if not clicou:
        return
    try:
        with st.spinner("Lendo o saldo no Bling..."):
            res = revisao.registrar(repo, obter_repositorio_integracoes(), linhas, contados, usuario)
    except Exception as e:
        st.error(f"Nada foi registrado: {e}", icon=":material/error:")
        return
    a_corrigir = res["gravadas"] - res["bateram"]
    texto = f"{_plural(res['bateram'], 'bateu', 'bateram')} com o Bling, {num(a_corrigir)} com diferença para corrigir."
    if res["recusadas"]:
        avisar("warning", texto + " **Não registrados:** " + "; ".join(f"{s} ({m})" for s, m in res["recusadas"])
               + ". Conte de novo depois.")
    else:
        avisar("success", texto)
    st.rerun()


def _a_corrigir(repo, vivas: list, usuario: str, nome: str, role: str, avisar) -> None:
    """Contadas esperando o supervisor, e as que ficaram sem resposta do Bling."""
    contadas = revisao.ordenar([c for c in vivas if c["status"] == revisao.CONTADA])
    duvidas = [c for c in vivas if c["status"] == revisao.ENVIANDO]
    gestor = revisao.pode_corrigir(role)

    def _mudar(c: dict, para: str, texto: str, **k) -> None:
        try:
            ok = repo.mudar_contagem(c["id"], c["status"], para, usuario, **k)
        except Exception as e:
            avisar("error", f"Não foi possível concluir: {e}")
        else:
            avisar("success" if ok else "warning", texto if ok else "Outra pessoa mudou antes. Confira a tela.")
        st.rerun()

    with st.container(border=True):
        st.subheader("Diferenças para corrigir no Bling")
        if duvidas:
            st.warning("**Sem resposta do Bling.** Pode ter lançado ou não (se alguém clicou agora em outra tela, espere 2 "
                       "minutos). Procure “Revisão de estoque” nos lançamentos do produto.", icon=":material/help:")
        for c in duvidas:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown(f"**{c['sku']}** · {c['diferenca']:+d} em {c['local']}")
                if gestor and st.button("Está no Bling", key=f"rv_sim_{c['id']}", icon=":material/check_circle:"):
                    _mudar(c, revisao.FEITA, f"{c['sku']}: marcado como lançado.", lancamento_id=f"conferido por {usuario}")
                if gestor and st.button("Não está", key=f"rv_nao_{c['id']}", icon=":material/cancel:"):
                    _mudar(c, revisao.CONTADA, f"{c['sku']}: volta para a fila.")
        if not contadas:
            return
        acoes = st.container(horizontal=True, vertical_alignment="center")
        df = pd.DataFrame(contadas)
        df["erro"] = df["lancamento_erro"].fillna("")
        cols = {**_COLS, "criado_por": col_texto("Contou"), "erro": col_texto("Recusa do Bling")}
        ordem = ["sku", "tamanho", "diferenca", "contado", "separadas", "saldo_bling"] + (
            ["erro"] if df["erro"].any() else []) + ["criado_por", "produto"]
        marcadas = exibir(df[ordem], FILA, {c: cols[c] for c in ordem}, key=f"rv_cor_{hash(tuple(df['id']))}",
                          on_select="rerun", selection_mode="multi-row").selection.rows
        alvo = [contadas[i] for i in marcadas] or contadas
        with acoes:
            if st.button(f"Corrigir no Bling ({num(len(alvo))})", type="primary", icon=":material/check_circle:",
                         disabled=not gestor, help=None if gestor else "Quem corrige é o supervisor."):
                _janela(repo, alvo, usuario, nome, avisar)
            if marcadas and st.button(f"Contar de novo ({num(len(marcadas))})", icon=":material/undo:"):
                n = sum(repo.mudar_contagem(c["id"], revisao.CONTADA, revisao.DESCARTADA, usuario) for c in alvo)
                avisar("success", f"{_plural(n, 'produto voltou', 'produtos voltaram')} para a contagem.")
                st.rerun()
            st.markdown("Só as marcadas" if marcadas else "Marque linhas para corrigir ou recontar só algumas")


@st.dialog("Corrigir no Bling", width="medium", icon=":material/fact_check:")
def _janela(repo, alvo: list, usuario: str, nome: str, avisar) -> None:
    area = st.empty()
    with area.container():
        entra = sum(max(c["diferenca"], 0) for c in alvo)
        sai = -sum(min(c["diferenca"], 0) for c in alvo)
        st.markdown(f"**{_plural(len(alvo), 'produto', 'produtos')} em {alvo[0]['local']}:** entram {num(entra)} e "
                    f"saem {num(sai)} peças. O Hub lança só a diferença: vendas feitas depois da contagem continuam valendo.")
        st.caption("Lançamento não se apaga. Se alguém já acertou um destes no Bling depois da contagem, feche, marque o "
                   "produto e use Contar de novo.")
        if not st.button("Lançar no Bling", type="primary", icon=":material/check_circle:"):
            return
    with area.container():
        st.markdown("**Lançando.** Deixe esta janela aberta até terminar.")
        barra = st.progress(0.0, text="Começando…")
        for _ in range(3):
            st.empty()
    try:
        r = revisao.corrigir(repo, obter_repositorio_integracoes(), alvo, usuario, nome,
                             progresso=lambda n, t, c: barra.progress(n / t, text=f"{n + 1} de {t} · {c['sku']}"))
    except Exception as e:
        avisar("error", f"O lançamento parou: {e} O que já foi lançado está gravado.")
    else:
        ruim = r["recusadas"] + r["duvidas"]
        avisar("warning" if ruim else "success", f"{_plural(r['feitas'], 'produto corrigido', 'produtos corrigidos')} no Bling."
               + (f" {num(ruim)} precisam de atenção: veja abaixo." if ruim else ""))
    st.rerun()
