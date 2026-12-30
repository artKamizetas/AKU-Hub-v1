"""
repositorio.py — ÚNICA porta de app.premio_* (DDL 017).

Mesmo gateway dos pedidos: leitura com retry, escrita nunca repetida. Cada operação é
UMA gravação, então não há estado pela metade; mês fechado é travado por trigger.
"""

from pedidos.repositorio import (
    GatewayApp, MigracaoPendente, _agora_iso, _conn_app, _e_tabela_ausente, _e_violacao_unique,
)
from premiacao import fechamento, planos

TAB_ATIV, TAB_EQUIPE = "premio_ativacao", "premio_equipe"
TAB_AJUSTE, TAB_FECH = "premio_ajuste", "premio_fechamento"
_MSG_DDL = ("A Premiação exige a migração docs/sql/017_app_premiacao.sql — rode "
            "`python scripts/migrar.py aplicar`.")


class MesJaFechado(Exception):
    """O mês foi fechado (por outra pessoa ou outra tela) antes desta gravação."""


class MesMudou(Exception):
    """Alguém mexeu no plano, na equipe ou nos ajustes depois que a tela foi desenhada."""


def obter_repositorio_premiacao() -> "RepositorioPremiacao":
    return RepositorioPremiacao(_conn_app())


def _travado(exc: Exception) -> bool:
    return "já foi fechada" in str(exc)


class RepositorioPremiacao(GatewayApp):
    # ---- leitura ----
    def meses(self) -> tuple:
        """(competências com plano, competências fechadas)."""
        try:
            com = {a["competencia"] for a in self._selecionar(TAB_ATIV, None, "competencia")}
            fech = {f["competencia"] for f in self._selecionar(TAB_FECH, None, "competencia,status")
                    if f["status"] in fechamento.VIVOS}
        except Exception as exc:
            if _e_tabela_ausente(exc):
                raise MigracaoPendente(_MSG_DDL) from exc
            raise
        return sorted(com), sorted(fech)

    def ler_mes(self, competencia: str) -> dict:
        f = {"competencia": competencia}
        equipe = self._selecionar(TAB_EQUIPE, f)
        return {
            "ativacoes": self._selecionar(TAB_ATIV, f),
            "equipe": equipe[0]["dados"] if equipe else None,
            "equipe_em": equipe[0]["atualizado_em"] if equipe else None,
            "ajustes": sorted(self._selecionar(TAB_AJUSTE, f), key=lambda a: a["criado_em"]),
            "fechamentos": sorted(self._selecionar(TAB_FECH, f), key=lambda x: -x["versao"]),
        }

    # ---- escrita ----
    def _gravar(self, fn):
        try:
            return fn()
        except Exception as exc:
            if _travado(exc):
                raise MesJaFechado("Este mês já foi fechado. Reabra para mudar.") from exc
            raise

    def _conferir(self, competencia: str, visto: str) -> dict:
        """Relê o mês e recusa se não for mais o que a pessoa tinha na tela (`fechamento.versao_do_mes`)."""
        mes = self.ler_mes(competencia)
        if fechamento.versao_do_mes(mes) != visto:
            raise MesMudou("Outra pessoa mudou este mês enquanto a tela estava aberta. "
                           "Nada foi gravado: confira a situação atual e repita.")
        return mes

    def ativar(self, competencia: str, unidades: list, funcao: str, nome: str, regras: dict,
               usuario: str, visto: str, motivo: str = "") -> None:
        """As regras passam a valer no mês, nas `unidades`. O que existia vai para o histórico (trigger)."""
        erros = planos.validar(regras, funcao)
        if erros:
            raise ValueError(" ".join(erros))
        valores = {"nome": nome, "regras": regras, "motivo": motivo.strip(),
                   "atualizado_em": _agora_iso(), "atualizado_por": usuario}
        tem = {a["unidade"] for a in self._conferir(competencia, visto)["ativacoes"] if a["funcao"] == funcao}
        if tem & set(unidades) and not motivo.strip():
            raise ValueError("Diga o motivo da mudança: o plano deste mês já estava valendo.")

        def grava():
            alvo = {"competencia": competencia, "funcao": funcao}
            if tem and tem <= set(unidades):            # todas de uma vez: não ficam com planos diferentes
                self._atualizar(TAB_ATIV, alvo, valores)
            else:
                for u in tem & set(unidades):
                    self._atualizar(TAB_ATIV, {**alvo, "unidade": u}, valores)
            novas = [{"competencia": competencia, "funcao": funcao, "unidade": u, **valores}
                     for u in unidades if u not in tem]
            if novas:
                self._inserir(TAB_ATIV, novas)
        self._gravar(grava)

    def salvar_equipe(self, competencia: str, dados: dict, usuario: str, visto: str) -> None:
        self._conferir(competencia, visto)
        valores = {"dados": dados, "atualizado_em": _agora_iso(), "atualizado_por": usuario}

        def grava():
            if not self._atualizar(TAB_EQUIPE, {"competencia": competencia}, valores):
                self._inserir(TAB_EQUIPE, {"competencia": competencia, **valores})
        self._gravar(grava)

    def criar_ajuste(self, competencia: str, vendedor_id: str, nome: str, valor: float, motivo: str,
                     usuario: str) -> None:
        if not motivo.strip() or not round(float(valor), 2):
            raise ValueError("O ajuste precisa de um valor e de um motivo.")
        self._gravar(lambda: self._inserir(TAB_AJUSTE, {
            "competencia": competencia, "vendedor_id": str(vendedor_id), "nome": nome,
            "valor": round(float(valor), 2), "motivo": motivo.strip(), "criado_por": usuario}))

    def remover_ajuste(self, ajuste_id: str) -> None:
        self._gravar(lambda: self._deletar(TAB_AJUSTE, {"id": ajuste_id}))

    def fechar(self, competencia: str, linhas: list, foto: dict, total: float, lido_em: str,
               usuario: str, visto: str) -> dict:
        """Grava a folha que estava na tela. `visto`: a versão do mês que gerou essa folha."""
        versoes = [f["versao"] for f in self._conferir(competencia, visto)["fechamentos"]]
        try:
            return self._inserir(TAB_FECH, {
                "competencia": competencia, "versao": max(versoes, default=0) + 1, "linhas": linhas,
                "foto": foto, "total": total, "lido_em": lido_em, "fechado_por": usuario})[0]
        except Exception as exc:
            if _e_violacao_unique(exc):
                raise MesJaFechado("Este mês já foi fechado por outra pessoa.") from exc
            raise

    def _mudar(self, fechamento_id: str, valores: dict) -> bool:
        """Compare-and-swap a partir de FECHADO. False = alguém mudou antes."""
        return bool(self._atualizar(TAB_FECH, {"id": fechamento_id, "status": fechamento.FECHADO}, valores))

    def marcar_pago(self, fechamento_id: str, usuario: str) -> bool:
        return self._mudar(fechamento_id, {"status": fechamento.PAGO, "pago_em": _agora_iso(), "pago_por": usuario})

    def reabrir(self, fechamento_id: str, motivo: str, usuario: str) -> bool:
        if not motivo.strip():
            raise ValueError("Diga o motivo para reabrir.")
        return self._mudar(fechamento_id, {"status": fechamento.REABERTO, "reaberto_em": _agora_iso(),
                                           "reaberto_por": usuario, "motivo": motivo.strip()})
