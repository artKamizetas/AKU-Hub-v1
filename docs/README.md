# Documentação — AKU Dashboard (AK Uniformes)

Documentação de arquitetura, dados, regras de negócio e metodologia do dashboard
de gestão (estoque, PCP e vendas) da AK Uniformes — varejo de uniforme escolar
em Natal e Mossoró (RN), empresa do Grupo AK. A fábrica própria do grupo é a
Art Kamizetas (aparece nos contextos de produção/PCP).

> **Para quem é:** time de produto/negócio e desenvolvimento. É a fonte canônica
> "humana". O `CLAUDE.md` na raiz é a versão orientada a agente/IA (mais enxuta).

## Índice

| Documento | Conteúdo |
|---|---|
| [arquitetura.md](arquitetura.md) | Visão de processos, camadas, fluxo de dados ponta a ponta, como rodar |
| [dados.md](dados.md) | Fonte (Supabase), tabelas, DataFrames, IDs, tipagem, cache/custo |
| [regras-de-negocio.md](regras-de-negocio.md) | Regras de domínio (loja≠depósito, SKU, situações, alta temporada, colégios…) |
| [metodologia-pcp.md](metodologia-pcp.md) | **Metodologia de demanda + abastecimento** (order-up-to ancorado na alta) — o coração do sistema |
| [decisoes.md](decisoes.md) | Log cronológico de decisões (o "porquê" de cada escolha) |
| [migracao-supabase.md](migracao-supabase.md) | **Decisões congeladas** da futura migração das configs (persistência) para o Supabase — a implementar |
| [glossario.md](glossario.md) | Termos técnicos e de negócio |
| [bling-app-descricao.md](bling-app-descricao.md) | Texto de descrição do app no portal Bling (integração OAuth de Pedidos de Compra) |
| [requisitos/normalizacao-colegios.md](requisitos/normalizacao-colegios.md) | **Requisito (proposta)** — tabela configurável para normalizar o colégio (`Marca_sku`), jogando ruído em `Outros` |
| [requisitos/cobertura-alvo-rodada.md](requisitos/cobertura-alvo-rodada.md) | **Spec (implementada)** — Cobertura Alvo por rodada: antecipação deliberada em % da demanda anual; a rodada seguinte encolhe sozinha |
| [requisitos/posicao-estoque-on-order.md](requisitos/posicao-estoque-on-order.md) | **Exploração (não implementar ainda)** — on-order/em-trânsito na posição de estoque do motor + reconciliação com o Tiny |
| [requisitos/reposicao-loja-v2.md](requisitos/reposicao-loja-v2.md) | **Spec (implementada)** — Reposição de Loja v2: Estoque-Alvo por loja × SKU, gavetas, sortimento, rateio do CD, relatório de separação |
| [requisitos/espelho-pedidos-compra.md](requisitos/espelho-pedidos-compra.md) | **Pedido à pipeline (ABERTO)** — espelhar os pedidos de compra do Bling para o "em trânsito" |
| [requisitos/alteracao-pos-emissao.md](requisitos/alteracao-pos-emissao.md) | **Spec (implementada e validada nos ERPs)** — alterar e cancelar pedido de compra já emitido, sobrepondo Bling e Olist enquanto está em aberto nos dois |
| [requisitos/transferencias.md](requisitos/transferencias.md) | **Spec (implementada; lançamento testado no Bling)** — transferências entre depósitos: fluxo, reserva, fatos da API do Bling e divergências no recebimento |
| [requisitos/metas-escalonadas.md](requisitos/metas-escalonadas.md) | **Spec (implementada)** — Metas Prata/Ouro/Diamante por loja × mês (Faturamento e PA); meta do vendedor rateada da loja |
| [requisitos/premiacao-variavel.md](requisitos/premiacao-variavel.md) | **Spec (entrega 1 implementada)** — Premiação: planos de comissão e bônus por mês × unidade × função, simulação, fechamento e tela do vendedor |
| [requisitos/backfill-situacao-pedidos.md](requisitos/backfill-situacao-pedidos.md) | **Achado de dados (ABERTO, para a pipeline)** — `pedidos.id_situacao_bling` tem duas codificações incompatíveis; histórico ≤ fev/2026 usa códigos órfãos. Requer backfill |

## Mapa rápido do código

```
app.py                 Entrada — registra páginas e autenticação
config.yaml            TODAS as configurações (metas, IDs, parâmetros de PCP…)
etl/loader.py          Lê Supabase → dict de DataFrames
etl/demanda.py         Motor único de demanda + política order-up-to (PCP)
etl/fabrica.py         Sugestão tática de produção por SKU
etl/planejamento.py    Visão anual de rodadas (agrega o motor)
etl/reposicao.py       Regras puras do Estoque-Alvo da loja (demanda, gavetas, rateio)
etl/logistica.py       Reposição de loja — fila por loja × SKU (separar, falta, excesso)
etl/relatorio_separacao.py  Lista de separação impressa
etl/daily.py           Comercial / metas (monta os DataFrames por competência)
etl/metas.py           Regra pura das metas escalonadas (níveis, rateio, agregação)
pages/                 Telas Streamlit (Home, Daily, Logística, Simulador, Config)
```

## Manutenção desta documentação

- Atualize o doc relevante **junto com** a mudança de código (mesmo PR/commit).
- Toda decisão de negócio ou metodológica relevante entra em [decisoes.md](decisoes.md)
  com data e justificativa.
- Fórmulas e parâmetros: [metodologia-pcp.md](metodologia-pcp.md) é a referência.
