"""
repositorio.py — ÚNICA porta de app.transferencia / app.transferencia_item.

Mesmo gateway dos pedidos (leitura com retry, escrita NUNCA repetida) e as mesmas
garantias sem transação: mudança de status por compare-and-swap, e a trava de
edição por status mora num trigger do banco (DDL 011).
"""

import pandas as pd

from pedidos.repositorio import (
    GatewayApp, MigracaoPendente, TransicaoInvalida,
    _agora_iso, _conn_app, _e_tabela_ausente, _e_coluna_ausente, _e_violacao_unique, _ler_com_retry, ItemJaExiste,
)
from transferencias import regras

TAB = "transferencia"
TAB_ITEM = "transferencia_item"
TAB_PEND = "transferencia_pendencia"          # DDL 012
TAB_CONT = "contagem_estoque"                 # DDL 016
_MSG_DDL = ("Transferências exigem a migração docs/sql/011_app_transferencia.sql — rode "
            "`python scripts/migrar.py aplicar`.")
TAB_VENDA = "venda_ajuste_estoque"            # DDL 015
_MSG_DDL_015 = ("Corrigir o estoque de vendas exige a migração docs/sql/015_app_venda_ajuste_estoque.sql — "
                "rode `python scripts/migrar.py aplicar`.")
_LOTE_IDS = 100


def obter_repositorio_transferencias() -> "RepositorioTransferencias":
    return RepositorioTransferencias(_conn_app())


class RepositorioTransferencias(GatewayApp):
    # ---- gateway extra (os testes falsificam) ----
    def _atualizar_in(self, tabela: str, ids: list, valores: dict) -> list:
        return self._client.from_(tabela).update(valores).in_("id", ids).execute().data or []

    def _recentes(self, limite: int) -> list:
        return _ler_com_retry(lambda: self._client.from_(TAB).select("*")
                              .order("numero", desc=True).limit(limite))

    # ---- leitura ----
    def listar(self, limite: int = 60) -> list:
        """
        Cabeçalhos das abertas e das que esperam recebimento (TODAS) e das `limite` mais recentes, da mais nova
        para a mais antiga. As abertas vêm à parte: nenhuma reserva pode se perder
        porque o histórico cresceu.
        """
        try:
            por_id = {t["id"]: t for t in self._recentes(limite)}
            for t in self._selecionar_in(TAB, "status", list(regras.ABERTAS)):
                por_id[t["id"]] = t
            if any("recebimento" in t for t in por_id.values()):        # DDL 012 aplicado
                for t in self._selecionar(TAB, {"status": regras.FINALIZADA,
                                                "recebimento": regras.RECEBER}):
                    por_id[t["id"]] = t
        except Exception as exc:
            if _e_tabela_ausente(exc):
                raise MigracaoPendente(_MSG_DDL) from exc
            raise
        return sorted(por_id.values(), key=lambda t: -int(t["numero"]))

    def obter(self, ids: list) -> list:
        return self._selecionar_in(TAB, "id", ids) if ids else []

    def listar_itens(self, ids: list) -> list:
        return self._selecionar_in(TAB_ITEM, "transferencia_id", ids) if ids else []

    def movimentos(self, lido_em) -> tuple:
        """`regras.movimentos` do que o estoque lido em `lido_em` ainda não reflete."""
        validas = [t for t in self.listar() if regras.reserva_vale(t, lido_em)]
        return regras.movimentos(validas, self.listar_itens([t["id"] for t in validas]), lido_em)

    # ---- escrita ----
    def criar(self, origem: dict, destino: dict, itens: list, usuario: str,
              tipo: str = regras.REPOSICAO, vinculo_id: str = None, modo: str = "") -> dict:
        """
        `origem`/`destino` = {nome, deposito_id}. Falhou nos itens → apaga o cabeçalho.
        Só a AVULSA nasce vazia (os produtos são incluídos na tela).
        `modo`: com que objetivo o lote foi calculado (informativo, DDL 013).
        """
        if not itens and tipo != regras.AVULSA:
            raise ValueError("Nada a transferir.")
        if str(origem["deposito_id"]) == str(destino["deposito_id"]):
            raise ValueError("Origem e destino são o mesmo depósito.")
        extra = {} if tipo == regras.REPOSICAO else {"tipo": tipo, "vinculo_id": vinculo_id}
        if tipo in regras.DE_DIVERGENCIA:
            extra["recebimento"] = regras.NAO_SE_APLICA
        if modo:
            extra["modo"] = modo
        linha = {
            "origem": origem["nome"], "origem_deposito_id": str(origem["deposito_id"]),
            "destino": destino["nome"], "destino_deposito_id": str(destino["deposito_id"]),
            "criado_por": usuario, "atualizado_por": usuario, **extra}
        try:
            cab = self._inserir(TAB, linha)[0]
        except Exception as exc:
            if "modo" not in linha or not _e_coluna_ausente(exc):
                raise
            linha.pop("modo")                  # sem o DDL 013 o lote sai igual, só sem o rótulo
            cab = self._inserir(TAB, linha)[0]
        if not itens:
            return cab
        try:
            self._inserir(TAB_ITEM, [{**{c: i[c] for c in regras.COLS_ITEM},
                                      "transferencia_id": cab["id"]} for i in itens])
        except Exception:
            self._deletar(TAB, {"id": cab["id"]})
            raise
        return cab

    def adicionar_item(self, transferencia_id: str, item: dict) -> None:
        try:
            self._inserir(TAB_ITEM, {**{c: item[c] for c in regras.COLS_ITEM},
                                     "origem_item": "MANUAL", "quantidade_sugerida": 0,
                                     "transferencia_id": transferencia_id})
        except Exception as exc:
            if _e_violacao_unique(exc):
                raise ItemJaExiste(f"{item['sku']} já está nesta transferência.") from exc
            raise

    def salvar_quantidades(self, campo: str, novos: dict) -> int:
        """
        Grava {id: valor} em `quantidade_pedida` ou `quantidade_separada`, agrupando
        por valor: são poucas quantidades distintas, então 130 itens viram ~10
        gravações em vez de 130.
        """
        if campo not in ("quantidade_pedida", "quantidade_separada"):
            raise ValueError(campo)
        por_valor = {}
        for item_id, valor in novos.items():
            por_valor.setdefault(int(valor), []).append(item_id)
        gravados = 0
        for valor, ids in por_valor.items():
            for i in range(0, len(ids), _LOTE_IDS):
                gravados += len(self._atualizar_in(TAB_ITEM, ids[i:i + _LOTE_IDS], {campo: valor}))
        if gravados != len(novos):
            raise RuntimeError(f"Só {gravados} de {len(novos)} quantidades foram gravadas. "
                               "Recarregue a página e confira.")
        return gravados

    def transicionar(self, transferencia_id: str, de: str, para: str, usuario: str) -> bool:
        """Compare-and-swap do status. False = outra pessoa mudou antes."""
        if not regras.pode_transicionar(de, para):
            raise TransicaoInvalida(f"{de} → {para}")
        agora = _agora_iso()
        valores = {"status": para, "atualizado_em": agora, "atualizado_por": usuario}
        if para == regras.SEPARADA:
            valores.update(separada_em=agora, separada_por=usuario)
        if para == regras.FINALIZADA:
            valores.update(finalizada_em=agora, finalizada_por=usuario)
        return bool(self._atualizar(TAB, {"id": transferencia_id, "status": de}, valores))


    def voltar_rascunho(self, transferencia_id: str, usuario: str) -> bool:
        """
        EM_SEPARACAO → RASCUNHO, para mudar a lista. O que já foi contado é apagado
        antes (o banco só aceita mexer nele em EM_SEPARACAO): vale a pedida de novo.
        """
        ids = [i["id"] for i in self.listar_itens([transferencia_id]) if i.get("quantidade_separada") is not None]
        for i in range(0, len(ids), _LOTE_IDS):
            self._atualizar_in(TAB_ITEM, ids[i:i + _LOTE_IDS], {"quantidade_separada": None})
        return self.transicionar(transferencia_id, regras.EM_SEPARACAO, regras.RASCUNHO, usuario)

    # ---- recebimento e divergências ----
    def listar_pendencias(self) -> list:
        """Divergências esperando decisão. Sem o DDL 012: nenhuma."""
        try:
            return sorted(self._selecionar(TAB_PEND, {"status": "ABERTA"}),
                          key=lambda p: (p["transferencia_id"], p["sku"], p["motivo"]))
        except Exception as exc:
            if _e_tabela_ausente(exc):
                return []
            raise

    def receber(self, t: dict, pendencias: list, usuario: str, obs: str = "") -> bool:
        """
        Confirma o recebimento e grava as divergências. False = outra pessoa já
        confirmou. Falhou ao gravar as divergências → o recebimento é desfeito.
        """
        ok = self._atualizar(
            TAB, {"id": t["id"], "status": regras.FINALIZADA, "recebimento": regras.RECEBER},
            {"recebimento": regras.RECEBIDA, "recebida_em": _agora_iso(), "recebida_por": usuario,
             "recebimento_obs": obs.strip() or None, "recebimento_rascunho": None})
        if not ok:
            return False
        if pendencias:
            try:
                self._inserir(TAB_PEND, [{**p, "transferencia_id": t["id"], "criado_por": usuario}
                                         for p in pendencias])
            except Exception:
                self._atualizar(TAB, {"id": t["id"]}, {
                    "recebimento": regras.RECEBER, "recebida_em": None, "recebida_por": None})
                raise
        return True

    def salvar_rascunho_recebimento(self, transferencia_id: str, rascunho: dict) -> None:
        """O que a loja já digitou: {"linhas": {item: {recebida, defeito}}, "extras": [...]}."""
        if not self._atualizar(TAB, {"id": transferencia_id, "recebimento": regras.RECEBER},
                               {"recebimento_rascunho": rascunho}):
            raise RuntimeError("Este recebimento já foi confirmado. Recarregue a página.")

    def resolver(self, t: dict, pendencias: list, resolucao: str, usuario: str) -> dict:
        """
        Aplica UMA decisão a pendências da transferência `t`. Cada pendência é
        reclamada por compare-and-swap: duas pessoas nunca geram dois ajustes.
        Retorna o ajuste criado (SEPARADA, falta lançar no Bling) ou {}.
        """
        minhas = [p for p in pendencias if self._atualizar(
            TAB_PEND, {"id": p["id"], "status": "ABERTA"},
            {"status": "RESOLVIDA", "resolucao": resolucao, "resolvida_em": _agora_iso(),
             "resolvida_por": usuario})]
        plano = regras.ajuste(t, resolucao)
        if not minhas or not plano:
            return {}
        origem, destino, tipo = plano
        cab = None
        try:
            cab = self.criar(origem, destino, [
                {**p, "origem_item": "MANUAL", "quantidade_sugerida": 0,
                 "quantidade_pedida": p["quantidade"], "estoque_origem": None} for p in minhas],
                usuario, tipo, t["id"])
            for p in minhas:
                self._atualizar(TAB_PEND, {"id": p["id"]}, {"ajuste_id": cab["id"]})
            for de, para in ((regras.RASCUNHO, regras.EM_SEPARACAO), (regras.EM_SEPARACAO, regras.SEPARADA)):
                self.transicionar(cab["id"], de, para, usuario)
        except Exception:
            for p in minhas:
                self._atualizar(TAB_PEND, {"id": p["id"]}, {
                    "status": "ABERTA", "resolucao": None, "resolvida_em": None,
                    "resolvida_por": None, "ajuste_id": None})
            if cab:
                self._deletar(TAB, {"id": cab["id"]})
            raise
        return cab

    # ---- venda registrada na loja errada (Daily) ----
    def ajustes_de_venda(self, pedidos: list) -> dict:
        """{id do pedido: transferência de ajuste} dos que já têm correção de estoque."""
        try:
            elos = self._selecionar_in(TAB_VENDA, "id_pedido_bling", [str(p) for p in pedidos])
        except Exception as exc:
            if _e_tabela_ausente(exc):
                raise MigracaoPendente(_MSG_DDL_015) from exc
            raise
        por_id = {t["id"]: t for t in self.obter(sorted({e["transferencia_id"] for e in elos}))}
        return {e["id_pedido_bling"]: por_id[e["transferencia_id"]] for e in elos
                if e["transferencia_id"] in por_id}

    def criar_ajuste_venda(self, certa: dict, registrada: dict, itens: list, pedidos: list,
                           usuario: str) -> dict:
        """
        Ajuste SEPARADA (falta lançar): sai de `certa`, entra em `registrada`. O
        unique do pedido é a trava contra corrigir duas vezes; falhou → nada fica.
        """
        cab = self.criar(certa, registrada, itens, usuario, regras.AJUSTE)
        try:
            self._inserir(TAB_VENDA, [{"id_pedido_bling": str(p), "transferencia_id": cab["id"],
                                       "criado_por": usuario} for p in pedidos])
            for de, para in ((regras.RASCUNHO, regras.EM_SEPARACAO), (regras.EM_SEPARACAO, regras.SEPARADA)):
                if not self.transicionar(cab["id"], de, para, usuario):
                    raise RuntimeError("Não foi possível preparar o ajuste.")
        except Exception as exc:
            self._deletar(TAB, {"id": cab["id"]})
            if _e_violacao_unique(exc):
                raise ItemJaExiste("O estoque de um destes pedidos já foi corrigido. Recarregue a página.") from exc
            if _e_tabela_ausente(exc):
                raise MigracaoPendente(_MSG_DDL_015) from exc
            raise
        return self.obter([cab["id"]])[0]

    # ---- lançamento no Bling (cada passo é compare-and-swap) ----
    def reclamar_perna(self, item_id: str, perna: str) -> bool:
        """PENDENTE → ENVIANDO, ANTES do envio. False = outra tela já pegou."""
        return bool(self._atualizar(
            TAB_ITEM, {"id": item_id, f"{perna}_estado": regras.PENDENTE},
            {f"{perna}_estado": regras.ENVIANDO, f"{perna}_em": _agora_iso(), "lancamento_erro": None}))

    def concluir_perna(self, item_id: str, perna: str, lancamento_id: str) -> None:
        if not self._atualizar(
                TAB_ITEM, {"id": item_id, f"{perna}_estado": regras.ENVIANDO},
                {f"{perna}_estado": regras.FEITA, f"{perna}_id": str(lancamento_id),
                 f"{perna}_em": _agora_iso(), "lancamento_erro": None}):
            raise RuntimeError(f"O lançamento {lancamento_id} foi feito no Bling, mas não ficou gravado aqui.")

    def liberar_perna(self, item_id: str, perna: str, erro: str = None) -> bool:
        """ENVIANDO → PENDENTE: só quando se SABE que o Bling não lançou."""
        return bool(self._atualizar(
            TAB_ITEM, {"id": item_id, f"{perna}_estado": regras.ENVIANDO},
            {f"{perna}_estado": regras.PENDENTE, f"{perna}_em": None,
             "lancamento_erro": str(erro)[:300] if erro else None}))

    def anotar_erro(self, item_id: str, erro: str) -> None:
        self._atualizar(TAB_ITEM, {"id": item_id}, {"lancamento_erro": str(erro)[:300]})


    # ---- revisão de estoque (DDL 016) ----
    def itens_ajustados(self, ids: list) -> list:
        """Só os itens em que alguém digitou a separada (o resto saiu igual ao pedido)."""
        linhas, passo = [], 1000
        for i in range(0, len(ids), _LOTE_IDS):
            inicio = 0
            while True:
                pagina = _ler_com_retry(
                    lambda: self._client.from_(TAB_ITEM).select("*").in_("transferencia_id", ids[i:i + _LOTE_IDS])
                    .not_.is_("quantidade_separada", "null").order("id").range(inicio, inicio + passo - 1))
                linhas.extend(pagina)
                if len(pagina) < passo:
                    break
                inicio += passo
        return linhas

    def pendencias_de(self, ids: list) -> list:
        """Divergências (abertas e resolvidas) das transferências."""
        return self._selecionar_in(TAB_PEND, "transferencia_id", ids) if ids else []

    def listar_contagens(self):
        """Contagens vivas e encerradas; None = falta aplicar o DDL 016."""
        try:
            return self._selecionar_in(TAB_CONT, "status", ["CONTADA", "ENVIANDO", "FEITA"])
        except Exception as exc:
            if _e_tabela_ausente(exc):
                return None
            raise

    def gravar_contagens(self, linhas: list) -> list:
        agora = _agora_iso()
        try:
            return self._inserir(TAB_CONT, [
                {**l, "resolvido_em": agora if l["status"] == "FEITA" else None} for l in linhas])
        except Exception as exc:
            if _e_tabela_ausente(exc):
                raise MigracaoPendente("A contagem exige a migração docs/sql/016_app_contagem_estoque.sql.") from exc
            if _e_violacao_unique(exc):
                raise ItemJaExiste("Outra pessoa acabou de registrar um destes produtos. "
                                   "Nada foi gravado: recarregue a página.") from exc
            raise

    def mudar_contagem(self, contagem_id: str, de: str, para: str, usuario: str,
                       lancamento_id: str = None, erro: str = None) -> bool:
        """Compare-and-swap do status. False = outra pessoa mudou antes."""
        valores = {"status": para, "resolvido_por": usuario, "resolvido_em": _agora_iso(),
                   "lancamento_erro": str(erro)[:300] if erro else None}
        if lancamento_id:
            valores["lancamento_id"] = str(lancamento_id)
        return bool(self._atualizar(TAB_CONT, {"id": contagem_id, "status": de}, valores))


def lido_em_utc(carregado_em) -> pd.Timestamp:
    """`dados["carregado_em"]` (hora local sem fuso) → UTC, pela idade da leitura."""
    agora = pd.Timestamp.now(tz="UTC")
    if carregado_em is None or pd.isna(carregado_em):
        return agora
    return agora - (pd.Timestamp.now() - pd.Timestamp(carregado_em))
