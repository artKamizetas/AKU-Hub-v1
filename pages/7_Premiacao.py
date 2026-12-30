"""
Página: Premiação — quanto cada pessoa ganha no mês, e o fechamento.

Só entra quem tem `app.usuario.premiacao` (independe do perfil). A conta é do
premiacao/motor.py; aqui só se escolhe o mês, as regras e se confirma. Mês fechado
mostra o que foi GRAVADO, nunca um recálculo.
"""

import pandas as pd
import streamlit as st

import auth
from etl import loja_trocada, metas
from etl.daily import processar_daily
from etl.loader import fingerprint_config, versao_dados
from pedidos.repositorio import MigracaoPendente
from premiacao import contexto, fechamento, folha, motor, planos
from premiacao.repositorio import MesJaFechado, MesMudou, obter_repositorio_premiacao
from ui_carga import carregar_com_feedback, hora_local, rodape_frescor
from ui_seletor import seletor_com_contagem
from ui_tabelas import (
    EDITOR, PLACAR, brl, col_moeda, col_numero, col_texto, exibir, num, padrao_tabela,
)

nome, usuario, _ = auth.exigir_premiacao()
repo = obter_repositorio_premiacao()


def _md(v) -> str:
    """R$ em markdown: dois cifrões na mesma linha viram fórmula."""
    return brl(v, 2).replace("$", r"\$")


def _avisar(nivel: str, texto: str) -> None:
    st.session_state["pr_msg"] = (nivel, texto)


def _agir(fn, sucesso: str) -> None:
    try:
        ok = fn()
    except (MesJaFechado, MesMudou, ValueError) as e:
        _avisar("error", str(e))
    except Exception as e:
        _avisar("error", f"Não foi possível gravar: {e}")
    else:
        if ok is False:
            _avisar("warning", "Outra pessoa mudou este mês antes. A tela já mostra a situação atual.")
        else:
            _avisar("success", sucesso)
    st.rerun()


# ---------------------------------------------------------------------
# Mês
# ---------------------------------------------------------------------
agora = metas.agora_na_loja()
try:
    com_plano, fechadas = repo.meses()
except MigracaoPendente as e:
    st.title(":material/workspace_premium: Premiação")
    st.warning(str(e), icon=":material/warning:")
    st.stop()

with st.container(horizontal=True, vertical_alignment="bottom", horizontal_alignment="distribute"):
    st.title(":material/workspace_premium: Premiação", width="content")
    opcoes = fechamento.competencias(com_plano, agora)
    inicial = fechamento.competencia_inicial(com_plano, fechadas, agora)
    competencia = st.selectbox("Mês", opcoes, index=opcoes.index(inicial), key="pr_mes",
                               format_func=fechamento.nome_mes, width=220)

if "pr_msg" in st.session_state:
    _nivel, _texto = st.session_state.pop("pr_msg")
    if _nivel == "success":
        st.toast(_texto, icon=":material/check_circle:", duration="long")
    else:
        getattr(st, _nivel)(_texto)

mes = repo.ler_mes(competencia)
fechado = fechamento.vivo(mes["fechamentos"])
# O que a pessoa TINHA na tela ao clicar é a execução anterior, não esta: outra pessoa pode
# ter gravado no meio. Toda gravação leva `visto`, e o repositório recusa se já não vale.
versao = fechamento.versao_do_mes(mes)
_chave_visto = f"pr_visto_{competencia}"
visto = st.session_state.get(_chave_visto, versao)
st.session_state[_chave_visto] = versao


# ---------------------------------------------------------------------
# A folha
# ---------------------------------------------------------------------
def _quadro(linhas: list, venda_lojas: float) -> None:
    """KPIs, tabela por pessoa e a conta de quem estiver selecionado."""
    r = fechamento.resumo(linhas)
    c = st.columns(4)
    c[0].metric("Total", brl(r["total"], 2))
    c[1].metric("Vendedores", brl(r["vendedores"], 2))
    c[2].metric("Supervisores", brl(r["supervisores"], 2))
    c[3].metric("Sobre a venda das lojas", f"{num(100 * r['total'] / venda_lojas, 2)}%" if venda_lojas else "—")
    df = pd.DataFrame([{
        "Pessoa": l["nome"], "Loja": l["unidade"],
        "Função": planos.FUNCOES[l["funcao"]] + (f" {l['cargo']}" if l["cargo"] else ""),
        "Venda": l["venda"], "Meta": planos.NOMES_NIVEL.get(l["nivel"], ""), "Comissão": l["comissao"],
        "Bônus": l["bonus"], "Ajuste": l["ajuste"], "Total": l["total"]} for l in linhas])
    evento = exibir(df, PLACAR, {
        "Pessoa": col_texto("Pessoa", fixa=True),
        "Venda": col_moeda("Venda", casas=2, ajuda="Vendedor: a venda dele. Supervisor: a venda da loja."),
        "Meta": col_texto("Meta atingida"), "Comissão": col_moeda("Comissão", casas=2),
        "Bônus": col_moeda("Bônus", casas=2), "Ajuste": col_moeda("Ajuste", casas=2),
        "Total": col_moeda("Total", casas=2)},
        max_linhas=20, on_select="rerun", selection_mode="single-row", key=f"pr_folha_{competencia}_{len(df)}")
    sel = evento.selection.rows
    if not sel or sel[0] >= len(linhas):
        st.caption("Marque uma pessoa para ver a conta.")
        return
    l = linhas[sel[0]]
    st.markdown(f"**{l['nome']}** — " + " + ".join(
        f"{m['rotulo'].lower()} {_md(m['valor'])} ({m['conta'].replace('$', chr(92) + '$')})" for m in l["memoria"])
        + f" = **{_md(l['total'])}**")
    if l["metas"]:
        st.caption("Metas do mês: " + " · ".join(
            f"{planos.NOMES_NIVEL[n]} {_md(l['metas'][n])}" for n in planos.NIVEIS[1:])
            + f" · {num(l['dias'])} de {num(l['dias_mes'])} dias de loja · {len(l['pedidos'])} vendas")


def _saidas(linhas: list, situacao: str) -> None:
    """Imprimir e baixar. O documento invisível fica fora da linha de botões."""
    area = st.empty()
    with st.container(horizontal=True):
        if st.button("Imprimir folha e recibos", icon=":material/print:"):
            area.iframe(folha.montar_html(linhas, competencia, situacao, imprimir_ao_abrir=True), height=1)
        st.download_button("Baixar planilha", folha.montar_csv(linhas), f"premiacao_{competencia}.csv",
                           "text/csv", icon=":material/download:")


def _quando(iso: str) -> str:
    return f"{pd.Timestamp(iso).tz_convert('America/Fortaleza'):%d/%m/%Y às %H:%M}"


if fechado:
    situacao = f"Fechado em {_quando(fechado['fechado_em'])} por {fechado['fechado_por']}"
    if fechado["status"] == fechamento.PAGO:
        situacao += f" · pago em {_quando(fechado['pago_em'])}"
        st.success(situacao, icon=":material/paid:")
    else:
        st.info(f"{situacao}. Nada muda até alguém reabrir.", icon=":material/lock:")
    with st.container(border=True):
        st.subheader(f"Folha de {fechamento.nome_mes(competencia)}")
        _quadro(fechado["linhas"], fechado["foto"].get("venda_lojas") or 0)
        _saidas(fechado["linhas"], situacao)
        if fechado["foto"].get("avisos_aceitos"):
            with st.expander("Avisos aceitos no fechamento"):
                for a in fechado["foto"]["avisos_aceitos"]:
                    st.markdown("- " + a.replace("$", r"\$"))
    if fechado["status"] == fechamento.FECHADO:
        with st.container(horizontal=True):
            with st.popover("Marcar como pago", icon=":material/paid:", type="primary"):
                st.markdown("Depois de pago, o mês não reabre. Diferenças entram como ajuste no mês seguinte, mesmo para quem já saiu.")
                if st.button("Confirmar pagamento", type="primary"):
                    _agir(lambda: repo.marcar_pago(fechado["id"], usuario), "Mês marcado como pago.")
            with st.popover("Reabrir", icon=":material/lock_open:"):
                _motivo = st.text_input("Motivo", key="pr_reabrir")
                if st.button("Reabrir o mês", disabled=not _motivo.strip()):
                    _agir(lambda: repo.reabrir(fechado["id"], _motivo, usuario),
                          "Mês reaberto. A folha anterior ficou guardada.")
    st.stop()


# ---------------------------------------------------------------------
# Mês aberto: cálculo ao vivo
# ---------------------------------------------------------------------
dados, config = carregar_com_feedback()


@st.cache_data(ttl=3600, max_entries=4, show_spinner="Calculando o mês...")
def _processar(_dados, _config, versao, fp, comp, dia):
    return processar_daily(_dados, _config, competencia=comp)


df_det, df_loja, df_vend = _processar(dados, config, versao_dados(dados), fingerprint_config(config),
                                      competencia, agora.date())
nomes = dados["vendedores"].set_index("ID")["nome"].to_dict()
lojas = [l["nome"] for l in config["depositos"]["lojas"]]
equipe = mes["equipe"] or {"cargos": {}, "supervisores": []}

contextos, sobras = contexto.montar(df_det, df_loja, df_vend, nomes, config, competencia, equipe, agora.date())
linhas = fechamento.marcar_cargos(motor.apurar(contextos, mes["ativacoes"], mes["ajustes"]), mes["ativacoes"])

do_mes = df_det[df_det["Data"].dt.strftime("%Y-%m") == competencia]
_susp = loja_trocada.suspeitas(do_mes[do_mes["id_situacao"].isin(config["daily"]["situacoes_venda"])],
                               config, competencia)
_status = config["daily"]["status_ids"]
_abertos = do_mes[do_mes["id_situacao"].isin(list(_status.values()))]
lido_em = hora_local(dados["carregado_em"])
pend = fechamento.pendencias(
    competencia, linhas, sobras, {"pedidos": int(_susp["Pedidos"].sum()), "valor": float(_susp["Valor"].sum())},
    {"pedidos": _abertos["ID_pedido"].nunique(), "valor": float(_abertos["Valor"].sum())},
    contexto.valores_estranhos(contexto.vendas_do_mes(df_det, config, competencia)), lojas, agora, lido_em.to_pydatetime())
bloqueios = [p for p in pend if p["tipo"] == fechamento.BLOQUEIA]
avisos = [p for p in pend if p["tipo"] == fechamento.AVISA]
venda_lojas = float(df_loja.loc[df_loja["Loja"] != "TOTAL", "Vendido"].sum())


@st.dialog("Fechar o mês")
def _confirmar(linhas_vistas: list, avisos_vistos: list, versao_vista: str) -> None:
    """Grava exatamente a folha que estava na tela quando a janela abriu."""
    total = motor.total(linhas_vistas)
    st.markdown(f"**{fechamento.nome_mes(competencia)}** · {len(linhas_vistas)} pessoas · **{_md(total)}**")
    st.markdown("Os valores ficam gravados. Venda, meta ou plano que mudar depois não altera esta folha.")
    aceito = True
    if avisos_vistos:
        aceito = st.checkbox("Conferi o aviso e quero fechar assim." if len(avisos_vistos) == 1
                             else f"Conferi os {len(avisos_vistos)} avisos e quero fechar assim.")
    if st.button("Fechar o mês", type="primary", disabled=not aceito, icon=":material/lock:"):
        foto = fechamento.foto(competencia, mes["ativacoes"], equipe, config, avisos_vistos)
        foto["venda_lojas"] = venda_lojas
        _agir(lambda: bool(repo.fechar(competencia, linhas_vistas, foto, total,
                                       lido_em.tz_localize(metas.FUSO_LOJA).isoformat(), usuario, versao_vista)),
              "Mês fechado.")


# O clique em "Fechar" reexecuta a página, e o dado pode ter sido relido nesse instante
_assinatura = fechamento.assinatura_da_folha(linhas, [a["texto"] for a in avisos])
_conferida = st.session_state.get(f"pr_conferida_{competencia}", _assinatura)
st.session_state[f"pr_conferida_{competencia}"] = _assinatura

# --- Quanto pagar ---
with st.container(border=True):
    st.subheader("Quanto cada um ganha")
    st.caption("Prévia ao vivo: muda com as vendas até o mês ser fechado.")
    if linhas:
        _quadro(linhas, venda_lojas)
        _saidas(linhas, f"PRÉVIA de {agora:%d/%m/%Y às %H:%M} — não vale como pagamento")
    else:
        st.info("Ninguém na equipe deste mês. Cadastre em *Configurações → Comercial → Vendedores por loja*.",
                icon=":material/info:")

# --- Antes de fechar ---
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
        st.subheader("Antes de fechar", width="content")
        if st.button("Fechar o mês", type="primary", icon=":material/lock:", disabled=bool(bloqueios),
                     help="Resolva o que está em vermelho primeiro." if bloqueios else None):
            if _conferida == _assinatura:
                _confirmar(linhas, [a["texto"] for a in avisos], versao)
            else:
                st.session_state["pr_mudou"] = True
    if st.session_state.pop("pr_mudou", False):
        st.warning("Os valores mudaram desde que você abriu a tela (venda nova ou mudança de outra pessoa). "
                   "A tabela acima já está atualizada: confira e clique de novo.", icon=":material/sync_problem:")
    for p in bloqueios:
        st.markdown(f":red[:material/block:] {p['texto']}".replace("R$", r"R\$"))
    for p in avisos:
        st.markdown(f":orange[:material/warning:] {p['texto']}".replace("R$", r"R\$"))
    if not pend:
        st.markdown(":green[:material/check_circle:] Tudo certo para fechar.")


# ---------------------------------------------------------------------
# Regras do mês
# ---------------------------------------------------------------------
def _bloco_plano(funcao: str) -> None:
    ativas = [a for a in mes["ativacoes"] if a["funcao"] == funcao]
    ref = ativas[0] if ativas else None
    base, prop = planos.desmontar(ref["regras"] if ref else None, funcao)
    colunas = (planos.TODOS,) if funcao == planos.SUPERVISOR else planos.CARGOS
    if ref:
        st.caption(f"Vale em {' e '.join(sorted(a['unidade'] for a in ativas))} · "
                   f"{ref['nome']} · {ref['atualizado_por']}, {_quando(ref['atualizado_em'])}")
    if len({str(a["regras"]) for a in ativas}) > 1:
        st.warning("As lojas estão com planos diferentes. Salvar aqui iguala as duas.", icon=":material/warning:")
    df = pd.DataFrame(base)
    df.insert(0, "Nível", df.pop("nivel").map(planos.NOMES_NIVEL))
    df = df.astype({c: float for c in (*colunas, "bonus")})
    with st.form(f"pr_plano_{funcao}", border=False):
        ed = st.data_editor(df, **padrao_tabela(EDITOR, len(df)), column_config={
            "Nível": col_texto("Meta atingida"),
            **{c: col_numero("Comissão (%)" if c == planos.TODOS else f"{c} (%)", casas=2,
                             min_value=0.0, max_value=planos.PCT_MAXIMO,
                             ajuda="Sobre a venda da loja no mês inteiro." if c == planos.TODOS
                             else "Sobre toda a venda da pessoa no mês. Em branco = cargo fora do plano.")
               for c in colunas},
            "bonus": col_moeda("Bônus", casas=2, min_value=0.0)},
            disabled=["Nível"], key=f"pr_ed_{funcao}_{competencia}_{ref['atualizado_em'] if ref else 0}")
        proporcional = st.checkbox("Bônus proporcional aos dias de loja trabalhados", prop)
        motivo = st.text_input("Motivo da mudança", disabled=not ref,
                               placeholder="" if ref else "Só é pedido quando o plano já está valendo")
        if st.form_submit_button("Salvar plano do mês", type="primary", icon=":material/save:"):
            linhas_ed = [{"nivel": n, **{c: r[c] for c in (*colunas, "bonus")}}
                         for n, r in zip(planos.NIVEIS, ed.to_dict("records"))]
            regras = planos.montar(linhas_ed, funcao, proporcional)
            _agir(lambda: repo.ativar(competencia, lojas, funcao,
                                      f"{planos.FUNCOES[funcao]} {fechamento.nome_mes(competencia)}",
                                      regras, usuario, visto, motivo), "Plano do mês salvo.")


def _bloco_equipe() -> None:
    ultimo = metas.dias_do_mes(competencia)
    # Homônimos existem no Bling: o rótulo precisa levar a UMA pessoa
    repetidos = {n for n in nomes.values() if list(nomes.values()).count(n) > 1}
    rotulo = {str(i): f"{n} ({i})" if n in repetidos else n for i, n in nomes.items() if isinstance(n, str)}
    id_de = {r: i for i, r in rotulo.items()}
    sups = [{**s, "Supervisor": rotulo.get(str(s["vendedor_id"]))} for s in equipe["supervisores"]]
    sups += [{"unidade": l} for l in lojas if l not in {s["unidade"] for s in sups}]
    df_sup = pd.DataFrame({
        "Loja": [s["unidade"] for s in sups], "Supervisor": [s.get("Supervisor") for s in sups]}, dtype=object)
    for col, campo in (("Entrada", "inicio"), ("Saída", "fim")):
        df_sup[col] = pd.array([s.get(campo) for s in sups], dtype="Int64")
    vend = df_vend[df_vend["Loja"].isin(lojas)] if len(df_vend) else pd.DataFrame(
        columns=["Vendedor", "Loja", "VendedorID"])
    df = pd.DataFrame({"Pessoa": vend["Vendedor"].tolist(), "Loja": vend["Loja"].tolist(),
                       "Cargo": [equipe["cargos"].get(str(v)) for v in vend["VendedorID"]]}, dtype=object)
    with st.form("pr_equipe", border=False):
        st.markdown("**Supervisores**")
        st.caption("Ganham pela loja, só nos dias em que a supervisionaram. Trocou no meio do mês? "
                   "Acrescente uma linha e preencha a saída de um e a entrada do outro.")
        ed_sup = st.data_editor(df_sup, num_rows="dynamic", width="stretch", placeholder="", column_config={
            "Loja": st.column_config.SelectboxColumn("Loja", options=lojas),
            "Supervisor": st.column_config.SelectboxColumn("Supervisor", options=sorted(id_de)),
            "Entrada": col_numero("Entrada (dia)", min_value=1, max_value=ultimo, ajuda="Em branco = desde o dia 1º."),
            "Saída": col_numero("Saída (dia)", min_value=1, max_value=ultimo, ajuda="Em branco = até o fim do mês.")},
            key=f"pr_sups_{competencia}_{mes['equipe_em']}")
        st.markdown("**Cargo dos vendedores**")
        st.caption("O cargo escolhe o percentual do plano. Meta, entrada e saída dos vendedores continuam em "
                   "*Configurações → Comercial → Vendedores por loja*.")
        ed = st.data_editor(df, **padrao_tabela(EDITOR, len(df)), disabled=["Pessoa", "Loja"], column_config={
            "Cargo": st.column_config.SelectboxColumn("Cargo", options=list(planos.CARGOS),
                                                      help="Quem é supervisor não precisa de cargo.")},
            key=f"pr_cargos_{competencia}_{mes['equipe_em']}")
        if st.form_submit_button("Salvar equipe do mês", type="primary", icon=":material/save:"):
            cargos = {str(v): c for v, c in zip(vend["VendedorID"], ed["Cargo"]) if c in planos.CARGOS}
            novos, erros = planos.montar_supervisores([{
                "vendedor_id": id_de.get(r["Supervisor"]) if isinstance(r["Supervisor"], str) else None,
                "unidade": r["Loja"] if isinstance(r["Loja"], str) else None,
                "inicio": None if pd.isna(r["Entrada"]) else r["Entrada"],
                "fim": None if pd.isna(r["Saída"]) else r["Saída"]} for r in ed_sup.to_dict("records")], ultimo)
            if erros:
                for e in dict.fromkeys(erros):
                    st.error(e, icon=":material/error:")
            else:
                _agir(lambda: repo.salvar_equipe(competencia, {"cargos": cargos, "supervisores": novos},
                                                 usuario, visto), "Equipe do mês salva.")


def _bloco_ajustes() -> None:
    st.caption("Acréscimo ou desconto fora do plano. O motivo sai no recibo da pessoa.")
    for a in mes["ajustes"]:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{a['nome']}** · {_md(a['valor'])} · {a['motivo']}", width="stretch")
            if st.button("Remover", key=f"pr_rm_{a['id']}", icon=":material/delete:", type="tertiary"):
                _agir(lambda: repo.remover_ajuste(a["id"]), "Ajuste removido.")
    # A folha primeiro; depois os demais do Bling: quem já saiu também pode ter diferença a acertar
    por_id = {l["vendedor_id"]: l["nome"] for l in linhas}
    por_id |= {str(i): f"{n} (fora da folha)" for i, n in sorted(nomes.items(), key=lambda x: str(x[1]))
               if str(i) not in por_id and isinstance(n, str)}
    with st.form("pr_ajuste", border=False, clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 3])
        quem = c1.selectbox("Pessoa", list(por_id), format_func=por_id.get)
        valor = c2.number_input("Valor (R$)", value=0.0, step=10.0, format="%.2f", help="Negativo desconta.")
        porque = c3.text_input("Motivo")
        if st.form_submit_button("Adicionar ajuste", icon=":material/add:"):
            _agir(lambda: repo.criar_ajuste(competencia, quem, por_id[quem].removesuffix(" (fora da folha)"), valor, porque, usuario),
                  "Ajuste incluído.")


with st.container(border=True):
    st.subheader("Regras do mês")
    contagens = {"Plano dos vendedores": None, "Plano dos supervisores": None, "Equipe": None,
                 "Ajustes": len(mes["ajustes"])}
    visao = seletor_com_contagem("Regras", contagens, "pr_regras", label_visibility="collapsed")
    if visao == "Equipe":
        _bloco_equipe()
    elif visao == "Ajustes":
        _bloco_ajustes()
    else:
        _bloco_plano(planos.SUPERVISOR if visao == "Plano dos supervisores" else planos.VENDEDOR)

if any(f["status"] == fechamento.REABERTO for f in mes["fechamentos"]):
    with st.expander("Folhas anteriores deste mês"):
        for f in mes["fechamentos"]:
            st.markdown(f"Versão {f['versao']} · {_md(f['total'])} · fechada por {f['fechado_por']} em "
                        f"{_quando(f['fechado_em'])} · reaberta por {f['reaberto_por']}: {f['motivo']}")

rodape_frescor(dados, config)
