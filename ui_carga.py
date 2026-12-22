"""
ui_carga.py — Carregamento de dados com feedback visível ao usuário.

Porta ÚNICA de carregamento das páginas. Antes cada página repetia a mesma
função `_carregar()` e o mesmo `st.spinner("Carregando dados...")` — um spinner
genérico que, em cache frio, girava ~2 minutos sem dizer nada. O usuário
concluía, razoavelmente, que o sistema tinha travado.

Hoje a carga fria leva ~10 s (ver `etl/loader.py`), mas o princípio vale igual:
espera sem expectativa vira suspeita de defeito. Esta tela mostra progresso
real, diz que é a PRIMEIRA carga da hora e diz quanto costuma demorar.

Uso nas páginas:
    from ui_carga import carregar_com_feedback
    dados, config = carregar_com_feedback()
"""

import pandas as pd
import streamlit as st

from etl.loader import carregar_dados, carregar_config, invalidar_cache_dados
from etl.reposicao import FASE_ALTA, fase_atual


# Expectativa mostrada ao usuário. Medido em 02/set/2026: ~11 s de rede + ~1 s
# de transformação. Arredondado para cima de propósito — prometer menos do que
# entrega é o que mantém a mensagem confiável.
SEGUNDOS_ESPERADOS = 15

# Idade máxima do dado na tela, por fase (`demanda.janela_alta`, a mesma do
# Simulador). Na alta entram ~25 pedidos/hora (pico de 281/dia em jan/2025):
# 1 h de atraso deixava o Daily dezenas de vendas atrás. Na baixa (3-7/dia) a
# hora basta e poupa a carga fria de ~12 s. 60 = o TTL do `_ler_supabase`.
MINUTOS_RELEITURA_ALTA = 15
MINUTOS_RELEITURA_BAIXA = 60


def intervalo_releitura(config: dict, agora) -> pd.Timedelta:
    """De quanto em quanto tempo o dado é relido do Supabase, pela fase do ano."""
    alta = fase_atual(config, agora) == FASE_ALTA
    return pd.Timedelta(
        minutes=MINUTOS_RELEITURA_ALTA if alta else MINUTOS_RELEITURA_BAIXA)


def hora_local(quando) -> pd.Timestamp:
    """O instante da leitura (relógio do servidor) na hora de Natal/Mossoró. O
    Cloud roda em UTC: sem isto a tela dizia "Dados das 19:50" às 16:50."""
    from etl.metas import agora_na_loja
    return pd.Timestamp(agora_na_loja()) - (pd.Timestamp.now() - pd.Timestamp(quando))


def dados_vencidos(carregado_em, agora, intervalo: pd.Timedelta) -> bool:
    """True se a leitura passou da idade máxima. Sem instante = não vence
    (não há como medir; o TTL do loader segue valendo)."""
    if carregado_em is None or pd.isna(carregado_em):
        return False
    return (pd.Timestamp(agora) - pd.Timestamp(carregado_em)) >= intervalo


def carregar_com_feedback():
    """
    Config + dados, com feedback visível enquanto carrega.

    Retorna (dados, config) — a MESMA ordem do `_carregar()` que substituiu.

    POR QUE SPINNER E NÃO BARRA DE PROGRESSO. O loader sabe reportar progresso
    página a página (`carregar_dados(_progresso=...)`), mas o Streamlit fecha as
    duas portas para exibi-lo aqui:

    * desenhar DENTRO da função cacheada funciona, mas o `st.cache_data` grava
      esses elementos e os REPRODUZ no cache hit (element replay) — a barra
      reapareceria pronta em toda carga quente de 0,1 s, o "piscar" que
      queremos evitar;
    * desenhar num bloco criado FORA e preenchido de dentro é proibido —
      `CacheReplayClosureError`.

    Sobraria rodar a carga numa thread e fazer polling do progresso na thread
    principal: muita máquina para uma carga que hoje leva ~10 s (eram 117 s).
    O spinner com cronômetro é criado FORA do cache, some sozinho no fim e não
    sofre replay. O `_progresso` do loader continua existindo para chamadores
    fora do Streamlit (scripts CLI), onde nada disso se aplica.
    """
    config = carregar_config()

    def _ler():
        with st.spinner(
            f"Lendo dados do Bling (Supabase) — releitura periódica, "
            f"~{SEGUNDOS_ESPERADOS}s. As próximas são instantâneas.",
            show_time=True,
        ):
            return carregar_dados()

    dados = _ler()

    # O TTL do cache é fixo (1 h, decorator); a idade máxima varia com a fase.
    # Na alta o dado vence antes do TTL: derruba o cache (global — a primeira
    # sessão relê por todas) e lê de novo. Recém-lido nunca vence, então não há
    # laço; duas sessões no mesmo instante custam, no pior caso, uma leitura a mais.
    agora = pd.Timestamp.now()
    if dados_vencidos(dados.get("carregado_em"), agora,
                      intervalo_releitura(config, agora)):
        invalidar_cache_dados()
        dados = _ler()

    return dados, config


def botao_atualizar(key: str, rotulo: str = "Recarregar", **kwargs) -> None:
    """Força a releitura do Supabase agora (para todo mundo) e redesenha a página.

    Limpa só o cache de dados (`invalidar_cache_dados`), nunca o global — o
    config e a allowlist de acesso não têm por que voltar ao banco."""
    if st.button(rotulo, icon=":material/refresh:", key=key, **kwargs):
        invalidar_cache_dados()
        st.rerun()


def rodape_frescor(dados: dict, config: dict | None = None) -> None:
    """
    Rodapé discreto com a idade dos dados + botão de recarga.

    Torna o cache VISÍVEL em vez de mágico: sem isso o usuário não tem como
    saber se o número na tela é de agora ou de 50 minutos atrás — o que é uma
    questão de confiança no dado, não só de conforto.
    """
    quando = dados.get("carregado_em")
    if quando is None:
        return

    intervalo = (intervalo_releitura(config, quando) if config is not None
                 else pd.Timedelta(minutes=MINUTOS_RELEITURA_BAIXA))
    quando = hora_local(quando)
    col_txt, col_btn = st.columns([5, 1])
    with col_txt:
        st.caption(
            f"Dados lidos às {quando:%H:%M} · releitura automática a partir das "
            f"{(quando + intervalo):%H:%M}"
        )
    with col_btn:
        botao_atualizar("recarregar_dados", width="content")
