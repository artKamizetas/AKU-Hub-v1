"""
repositorio.py — ÚNICA porta de app.transferencia / app.transferencia_item.

Mesmo gateway dos pedidos (leitura com retry, escrita NUNCA repetida) e as mesmas
garantias sem transação: mudança de status por compare-and-swap, e a trava de
edição por status mora num trigger do banco (DDL 011).
"""

import pandas as pd

from pedidos.repositorio import (
    GatewayApp, MigracaoPendente, TransicaoInvalida,
    _agora_iso, _conn_app, _e_tabela_ausente, _e_violacao_unique, _ler_com_retry, ItemJaExiste,
)
from transferencias import regras

TAB = "transferencia"
TAB_ITEM = "transferencia_item"
_MSG_DDL = ("Transferências exigem a migração docs/sql/011_app_transferencia.sql — rode "
            "`python scripts/migrar.py aplicar`.")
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
        Cabeçalhos das abertas (TODAS) e das `limite` mais recentes, da mais nova
        para a mais antiga. As abertas vêm à parte: nenhuma reserva pode se perder
        porque o histórico cresceu.
        """
        try:
            por_id = {t["id"]: t for t in self._recentes(limite)}
            for t in self._selecionar_in(TAB, "status", list(regras.ABERTAS)):
                por_id[t["id"]] = t
        except Exception as exc:
            if _e_tabela_ausente(exc):
                raise MigracaoPendente(_MSG_DDL) from exc
            raise
        return sorted(por_id.values(), key=lambda t: -int(t["numero"]))

    def listar_itens(self, ids: list) -> list:
        return self._selecionar_in(TAB_ITEM, "transferencia_id", ids) if ids else []

    def movimentos(self, lido_em) -> tuple:
        """`regras.movimentos` do que o estoque lido em `lido_em` ainda não reflete."""
        validas = [t for t in self.listar() if regras.reserva_vale(t, lido_em)]
        return regras.movimentos(validas, self.listar_itens([t["id"] for t in validas]), lido_em)

    # ---- escrita ----
    def criar(self, origem: dict, destino: dict, itens: list, usuario: str) -> dict:
        """`origem`/`destino` = {nome, deposito_id}. Falhou nos itens → apaga o cabeçalho."""
        if not itens:
            raise ValueError("Nada a transferir.")
        cab = self._inserir(TAB, {
            "origem": origem["nome"], "origem_deposito_id": str(origem["deposito_id"]),
            "destino": destino["nome"], "destino_deposito_id": str(destino["deposito_id"]),
            "criado_por": usuario, "atualizado_por": usuario})[0]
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


def lido_em_utc(carregado_em) -> pd.Timestamp:
    """`dados["carregado_em"]` (hora local sem fuso) → UTC, pela idade da leitura."""
    agora = pd.Timestamp.now(tz="UTC")
    if carregado_em is None or pd.isna(carregado_em):
        return agora
    return agora - (pd.Timestamp.now() - pd.Timestamp(carregado_em))
