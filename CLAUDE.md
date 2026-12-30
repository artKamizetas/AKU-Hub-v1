# Bling Dashboard — Contexto do Projeto

## O que é este projeto
Dashboard Streamlit que substitui o fluxo Google Apps Script + Looker Studio da AK Uniformes.
Lê dados do **Supabase** (Postgres espelhado da pipeline Bling→Supabase, mantida por outra equipe), processa via pandas e exibe análises de estoque, PCP e vendas.
Empresa: **AK Uniformes** (varejo, do Grupo AK) — lojas em Natal e Mossoró (RN). A fábrica própria do grupo é a **Art Kamizetas** (referida quando o assunto é produção/PCP).

> **Documentação humana detalhada em [`docs/`](docs/README.md)**: arquitetura, dados, regras de negócio, metodologia de PCP (order-up-to) e log de decisões. Este CLAUDE.md é o resumo orientado a agente; ao mudar metodologia/arquitetura, atualize também o doc correspondente e registre em `docs/decisoes.md`.

## Como rodar
```bash
# Ativar venv (Windows)
venv\Scripts\activate

# Rodar o dashboard
streamlit run app.py
```

**Origem dos dados:** Supabase via PostgREST (`postgrest`), credenciais em `st.secrets["supabase"]` (`url` + `service_key`).

## Arquitetura

```
app.py                      # Ponto de entrada — registra as páginas
config.yaml                 # DEFAULTS estruturais (Categoria A: IDs, situações, thresholds) — os parâmetros do gestor vivem no Supabase (app.parametros)
auth.py                     # Login Google (OIDC nativo do Streamlit) + autorização por role
auth_store.py               # Porta de app.usuario (allowlist de acesso); PURO exceto o cache
ui_carga.py                 # Porta ÚNICA de carregamento das páginas (spinner + rodapé de frescor)
ui_ajuste_venda.py          # Janelas que corrigem no Bling o estoque de venda na loja errada
ui_vendas_conferir.py       # Daily, aba "Vendas a conferir": decidir → corrigir estoque → resolvido
ui_recebimento.py           # Baixa do recebimento e Divergências da página Transferências
ui_revisao.py               # Aba Revisão de estoque da página Transferências
ui_editor.py                # data_editor que grava cada célula na hora (Transferências)
ui_seletor.py               # Seletor com contagem no rótulo sem perder a escolha
ui_tabelas.py               # Padrão ÚNICO das tabelas: tipo (fila/memória/placar/editor), altura, colunas prontas, números pt-BR
data/                       # Saídas locais opcionais (ex: Estoque_Alvo.xlsx via scripts/exportar_estoque_alvo.py), não sincronizado com Bling
etl/
  loader.py                 # Lê Supabase (via PostgREST) e valida → retorna dict de DataFrames
                            # Paginação PARALELA em fila plana (117s → 11s); fingerprint_config()
                            # Mapas TABELAS_SUPABASE / COLUNAS_SUPABASE convertem nomes para o SCHEMA
                            # carregar_config() = ponto ÚNICO de leitura de config (yaml ← app.parametros)
  config_store.py           # Persistência dos parâmetros no Supabase (app.parametros + historico); deep_merge/extrair_parametros
  config_edicao.py          # Regras PURAS de escrita dos editores de Colégios (só vira override o que foi digitado)
  loja_trocada.py           # Puro: vendas registradas na loja errada (aviso, decisão do admin, regra de contar ou não na meta)
  daily.py                  # Comercial: monta detalhado + metas por Loja e por Vendedor (aceita `competencia`)
  metas.py                  # Motor PURO das metas escalonadas (níveis, cotas do vendedor, agregação)
  logistica.py              # Reposição de Loja: orquestra a fila por loja × SKU (alvo, separar, falta, excesso)
  reposicao.py              # Regras PURAS do Estoque-Alvo da loja (demanda por loja, gavetas, sortimento, rateio do CD)
  encerramento.py           # Puro: o que falta para concluir a saída de um colégio "Encerrando"
  relatorio_separacao.py    # Puro: fila da Logística → lista de separação impressa (HTML A4)
  demanda.py                 # Motor único de demanda por SKU × Colégio × Mês (sazonalidade, crescimento, janela de cobertura) — usado por fabrica.py e planejamento.py
  fabrica.py                # Sugestão tática de produção por SKU (PCP)
  planejamento.py           # Simulação estratégica de rodadas de produção anuais (bottom-up, a partir de demanda.py)
pedidos/                    # Domínio TRANSACIONAL de Pedidos de Compra (etl/ segue analítico read-only)
  estados.py                # Máquina de estados pura (RASCUNHO→PRONTO→COMPRA_EMITINDO→COMPRA_EMITIDA→VENDA_EMITINDO→EMITIDO; pós-emissão: EM_ALTERACAO→ALTERACAO_PRONTA, *_ENVIANDO; CANCELADO→RASCUNHO só pela guarda; badges)
  revisoes.py               # Puro: revisões do pedido — linha de base ("o que está nos ERPs"), envio parcial, diff emitido × novo
  builder.py                # Puro: DataFrame do processar_fabrica → snapshot + grupos Colégio×SuperCategoria
  grade.py                  # Puro: itens ↔ grade SKU pai × tamanho (pivot, diff por id, ordem dos tamanhos por regra)
  catalogo.py               # Puro: catálogo vivo p/ inclusão manual de itens (escopo Colégio×SuperCategoria, células novas → SKU)
  repositorio.py            # ÚNICA porta de escrita/leitura do schema `app` do Supabase (gravável)
  emissor.py                # Casos de uso: emissão (compra Bling → venda Olist) + pós-emissão (alterar/cancelar sobrepondo os ERPs), locks CAS + rollback
  integracoes/
    repositorio.py          # app.integracao (credenciais/tokens OAuth) + app.integracao_evento (auditoria)
    oauth.py                # Fluxo OAuth2 genérico Bling/Olist (httpx injetável; state no banco)
    bling_estoque.py        # Saldos ao vivo e POST /estoques (recusado × indisponível × incerto)
    bling.py                # Cliente API v3 Bling — POST /pedidos/compras (payload PURO + HTTP)
    olist.py                # Cliente API v3 Olist/Tiny — POST /pedidos + mapeamento SKU→id
transferencias/             # Transferências entre depósitos (schema app + lançamento no Bling)
  regras.py                 # Puro: estados, quantidade efetiva, diferenças, reserva (movimentos)
  lancador.py               # Caso de uso: saída + entrada por SKU no Bling, retomável
  revisao.py                # Revisão de estoque: o que contar (calculado), contagem × Bling, correção pela diferença
  repositorio.py            # Porta de app.transferencia/_item (herda GatewayApp de pedidos/repositorio)
premiacao/                  # Premiação variável: plano do mês → folha → fechamento (schema app, DDL 017)
  planos.py / motor.py      # Puros: regras (comissão por cargo × nível, bônus) e o cálculo com a conta de cada valor
  contexto.py               # Puro: resultado de cada pessoa a partir do processar_daily (supervisor = a loja)
  fechamento.py / folha.py  # Puros: pendências e foto do mês; impressão A4 e CSV
  repositorio.py            # Porta de app.premio_*
pages/
  0_Home.py                 # Tela inicial / status do sistema
  1_Daily.py                # Dashboard Comercial — metas, reunião do dia, vendedores, colégios, fila/falta, análise livre
  2_Logistica.py            # Reposição de Loja — um lote por loja; filas (separar / falta no CD / recolher) → gera a transferência
  3_Fabrica.py              # "Simulador de Produção" — PCP tático (Sugestão por SKU) + planejamento anual (Visão Geral/rodadas), ambos usando etl/demanda.py como base comum; botão admin "Congelar rodada" → pedidos/
  4_Pedidos.py              # (Admin) Pedidos de Compra — rodadas congeladas, rascunhos, edição, PRONTO, emissão Bling+Olist
  6_Transferencias.py       # Transferências: ajustar, separar, conferir, finalizar
  7_Premiacao.py            # Quanto cada um ganha, regras do mês e fechamento (só `app.usuario.premiacao`)
  5_Configuracoes.py        # (Admin) 7 seções por decisão: Comercial, Reposição, Produção, Colégios e Crescimento, Integrações, Usuários, Sistema
scripts/                    # Utilitários de linha de comando (rodar da raiz: python scripts/<nome>.py)
  exportar_estoque_alvo.py  # Exporta data/Estoque_Alvo.xlsx (fila integral da Reposição de Loja)
  memoria_calculo.py        # Memória de cálculo passo a passo do Estoque-Alvo p/ um SKU, por loja (aceita data simulada)
  memoria_calculo_fabrica.py# Memória de cálculo passo a passo do PCP (order-up-to) p/ um SKU
  seed_parametros.py        # Semeia app.parametros com a Categoria B do config.yaml (rodar 1x pós-DDL 002)
  migrar.py                 # Aplica docs/sql/*.sql no Supabase via Management API (PAT em .env/env SUPABASE_ACCESS_TOKEN, NÃO em secrets); subcomandos status/aplicar/marcar; ledger app.schema_migrations
docs/sql/                   # DDL versionada do schema `app` (aplicar com `python scripts/migrar.py aplicar`, fora do runtime do app)
```

## Fluxo de dados padrão
1. `loader.py::carregar_dados()` lê **Supabase** via PostgREST e retorna um `dict` de DataFrames com chaves/colunas no formato do `SCHEMA`
2. `TABELAS_SUPABASE` mapeia aba do SCHEMA → tabela real do Supabase; `COLUNAS_SUPABASE` renomeia colunas (IDs usados são os `*_bling`, não os surrogate `id` UUID)
3. Páginas importam funções dos módulos `etl/` e passam os DataFrames
4. Config é sempre lido via `loader.carregar_config()` = `deep_merge(config.yaml ← app.parametros do Supabase)`, cache 5 min, degradação graciosa (Supabase fora → yaml puro). **Nunca** abra `config.yaml` direto em páginas/scripts
5. **Nunca** leia tabelas Supabase diretamente nas páginas — sempre passe pelo `loader.py()`

## DataFrames disponíveis após `carregar_dados()`
- `dados["pedidos"]` — Pedidos (Loja ID, Data, Total Venda, id_situacao; `Criado Em` = hora local da criação no espelho — hora da venda desde mar/2026, só confiável quando cai no mesmo dia de `Data`)
- `dados["itens"]` — Itens dos pedidos (ID_pedido, ID_produto, Quantidade)
- `dados["produtos"]` — Produtos ATIVOS (situacao == "A")
- `dados["estoque"]` — Saldo físico por depósito (ID_deposito, ID_produto, saldoFisico)
- `dados["detalhes"]` — Detalhes do produto (categoria, Super_categoria, Grupo, Tamanho)
- `dados["vendedores"]`, `dados["lojas"]`, `dados["situacoes"]`, `dados["depositos"]`

## IDs importantes (config.yaml)
- Lojas (usado em Pedidos): Natal = `203379922`, Mossoró = `203575032`
- Depósitos (usado em EstoqueV3): Natal = `7011018386`, Mossoró = `14887086441`, CD = `11105614627`
- Situações de venda efetiva: `[9]` (Atendido)
- Situações de backlog: `[6, 15]`

## Regras de negócio críticas
- **Loja ID ≠ Depósito ID**: loja aparece em Pedidos, depósito em EstoqueV3
- **SKU format**: código alfanumérico sem padrão fixo, mas normalmente `CATEGORIA-TAMANHO`
- **Produtos**: só trabalhar com `dados["produtos"]` (ativos)
- **IDs como string**: IDs do Bling são sempre tratados como string após `limpar_id()` — nunca compare como int
- **Datas**: coluna `Data` já convertida para datetime no loader

## Convenções de código
- Pandas para toda manipulação de dados
- `st.cache_data` nos carregamentos pesados (leitura do Supabase via `loader.py`, TTL=3600)
- **Tabela é desenhada por `ui_tabelas`**, nunca com `st.dataframe`/`column_config`
  na mão: leitura → `exibir(df, TIPO, colunas)`; editor → `st.data_editor(df,
  **padrao_tabela(EDITOR, n), ...)`. Colunas pelas prontas (`col_sku`, `col_pecas`,
  `col_moeda`, …) e texto de KPI/legenda por `num()`/`brl()` — não crie outro
  formatador de R$ nem escolha altura (`height=`/`row_height=`) na página
- **Ícone de interface é Material Symbols** (`:material/nome:`, nativo do
  Streamlit), não emoji: em `icon=` nos botões/alertas/expanders/páginas e inline
  nos textos markdown. Emoji só onde markdown não renderiza (célula/cabeçalho de
  tabela, opção de `selectbox`, Plotly) ou onde a cor é a informação (🥈🥇💎,
  🔴🟡🟢). Reuse o vocabulário de `docs/decisoes.md` (2026-10) e rode
  `tests/test_icones.py` — nome errado não quebra na importação, aparece cru na tela
- **Páginas carregam por `ui_carga.carregar_com_feedback()`**, nunca chamando
  `carregar_dados()`+`carregar_config()` na mão (era o `_carregar()` duplicado em 4 telas)
- **Nunca `st.cache_data.clear()` global** ao salvar: use `carregar_config.clear()`
  (parâmetros) ou `loader.invalidar_cache_dados()` (dados). O global levava junto a
  leitura de 1h do Supabase e cada "Salvar" custava uma carga fria. Só os botões
  "Forçar recarga" usam o global, que é a intenção deles
- **Função de página cacheada que recebe `_config`** deve receber TAMBÉM
  `fingerprint_config(config)` como argumento sem underscore — é o que entra na cache
  key. Sem ele o resultado fica preso ao config antigo (o clear global mascarava isso).
  Idem para `_dados`: passe `versao_dados(dados)` (o `carregado_em` da leitura) e
  ponha `max_entries`. Sem ela o resultado ficava preso à 1ª leitura do processo —
  o Daily só mostrava as vendas do dia depois de o servidor reiniciar (nov/2026)
- **IDs entre tabelas Supabase**: sempre usar `limpar_id()` ANTES de comparar/joinar — postgrest devolve colunas int com NULL como `float64`, e `astype(str)` direto gera `'123.0'` que quebra merges com IDs vindos como int64 puros
- Configurações sempre de `carregar_config()` (yaml defaults + Supabase), nunca hardcoded nas páginas
- **Autenticação:** `auth.py` — login Google via `st.login()`/`st.user` (OIDC nativo, secrets
  `[auth]`+`[auth.google]`); a allowlist `app.usuario` decide quem entra e com qual role.
  Páginas usam `exigir_login()`, `identidade_atual()`, `e_admin()` ou `exigir_admin()` —
  **nunca** releiam role de secrets/session_state (era a duplicação que existia em 3 páginas)
- **Configuração dinâmica:** página `5_Configuracoes.py` salva no Supabase via `etl/config_store.py` (`app.parametros` + histórico de auditoria; admin only). No merge, coleções (`colegios`, `colegios_alias`, `grupo_segmento`, `excecoes_sku`, `planejamento.cobertura_override`) substituem o bloco inteiro
- Nomes de variáveis e comentários em português (padrão do projeto)
- Cada módulo ETL recebe DataFrames e o dicionário `config` — não abre arquivos diretamente

## Metas Escalonadas — Comercial (etl/metas.py + etl/daily.py + pages/1_Daily.py)

Meta comercial em **três níveis** (Prata < Ouro < Diamante) por **loja × mês**, em
**Faturamento e PA**. Spec: `docs/requisitos/metas-escalonadas.md`.

- **`etl/metas.py` é PURO** (sem streamlit/pandas — só dicts): `chave_competencia`,
  `metas_da_loja`, `atribuicao_vendedores`, `metas_do_vendedor`, `classificar_nivel`,
  `resumo_faturamento`/`resumo_pa`, `agregar_faturamento`/`agregar_pa`,
  `validar_metas_mensais`, `competencias_anteriores`/`historico_atingimento`
  (série de 12 meses) e as duas de ESCRITA — `aplicar_edicao_metas` /
  `aplicar_edicao_vendedores`, que transformam o que sai do `data_editor` no dict
  gravado em `app.parametros`. Essas duas vivem aqui, e não na página, porque um
  bug nelas corrompe a configuração de todo mundo: são o caminho de escrita e
  precisam de teste sem Streamlit nem Supabase (casos que APAGAM dado — mês
  limpo, loja removida, competência órfã — têm cobertura dedicada).
  **Nunca duplique essa regra na página** — foi exatamente a
  duplicação ETL↔página que a refatoração eliminou.
- **Meta é só por loja.** Colégio é recorte de leitura do realizado, nunca meta
  cadastrada. **A meta do vendedor é uma COTA (fração) da meta da loja**:
  `meta(v) = cota(v) × meta(loja)`. **PA não se rateia** (razão): a meta de PA do
  vendedor é a mesma da loja.
- **Cotas (dez/2026, `docs/requisitos/cotas-vendedor.md`):** peso efetivo =
  `daily.niveis_vendedor[nivel]` (Nível 1/2/3; sem nível = 1,0) × `peso` (fator
  individual/jornada — dado antigo sem nível dá o mesmo resultado de antes) × fração
  de dias (`inicio`/`fim`). **Antes de definir**, cota = rateio ao vivo (fecha 100%).
  **"Definir cotas"** (`definir_cotas`, por loja × mês) congela: grava `cota`
  (governa) + `meta_definida`/`meta_loja_definida`/`definida_em`/`origem_cota`
  (auditoria — NÃO governam). Quem entra depois ganha `cota_de_entrada` (mesma
  unidade da equipe definida × dias restantes) **por cima**: a soma passa de 100% e
  ninguém muda. Quem sai (`fim`) mantém a cota; a equipe não absorve. Corrigir a meta
  da loja propaga pelo percentual; `auditoria_cotas` mostra a diferença. **Cota e
  janela de dias não herdam** (`CAMPOS_DO_MES`); quem tem `fim` não é herdado.
  A tela da 5_Configuracoes calcula a prévia em R$ chamando `metas_do_vendedor`
  sobre a edição — nunca reimplemente o rateio na página. No Daily, run rate e
  ritmo do vendedor usam a janela de dias dele.
- **PA não é aditivo**: agregar é `Σpeças / Σpedidos` (média ponderada), nunca a média
  dos PAs; e PA não tem run rate — o PA parcial do mês já é a projeção.
- **Ritmo e projeção contam DIAS DE LOJA** (dez/2026): `metas.calendario_da_loja` /
  `dias_de_loja_no_mes` — domingo e feriados fechados (municipal só na loja da
  cidade; com várias lojas na tela vale fração do dia), sobrescrevível por
  `daily.calendario`. `resumo_faturamento(vendido, metas, dias_decorridos,
  dias_totais)` recebe dias de loja — **nunca** passe dias de calendário (prometia
  R$/dia 40% menor). Hoje conta como decorrido. Média do histórico diário e retas do
  *Ritmo do mês* usam o mesmo calendário. Vendedor que vende em outra loja FÍSICA: a venda
  conta para a meta PESSOAL dele ("venda é venda"); Encomendas e outros canais, não.
- **Tela do Daily (dez/2026):** filtros numa linha só (Competência · Lojas ·
  Colégio, sem rótulo em cima); seções em `st.container(border=True)` com o título
  dentro, na ordem Meta de hoje → Metas → Reunião do dia → Vendedores → Colégios → Para resolver
  agora → Análise livre. **Vendedores fica SEM o retângulo** (os cards já são
  caixas — caixa dentro de caixa só somava margem). Card do vendedor: ritmo
  (nível projetado) grande no canto, `st.metric` com `chart_data` e `ontem`
  (`delta_color="primary"`), régua 🥈🥇💎 nas metas DELE com a projeção pontilhada,
  "Próximo: falta R$" + "Por dia: 🥈 R$ · 💎 R$ · média atual R$" (`Media Dia` do
  ETL) e ▲▼ contra a loja dele. O ritmo fica AO LADO do "Vendido no mês" (no
  cabeçalho sozinho deixava um vão). Fundo do card = tom pastel do ritmo (`TOM_RITMO`,
  cores dos níveis; parado/sem meta fica neutro). **Cadastro × venda:** `daily.sinais_de_janela`
  (puro) avisa no card quem teve a 1ª venda depois de 3+ dias de loja sem
  `inicio` cadastrado e quem está 3+ dias de loja sem vender sem `fim` (ritmo
  vira ⏸️ e a régua perde a projeção); o ETL expõe `Inicio Dia`/`Fim Dia`.
  Hoje, no gráfico do mês, é barra clara "até HH:MM", fora da média, da
  contagem de dias na meta e do % da semana. Ranking do dia em 1º/2º/3º (🥇🥈🥉
  são os NÍVEIS). Fila de pedidos: só os últimos 30 dias contam; o resto é
  "pendência antiga no Bling" à parte (encomenda especial vive na loja Encomendas). Card e mapa colégio × vendedor usam a venda na
  REDE ("venda é venda"). Cor por loja fixa pela ordem do cadastro (`COR_LOJA`).
  Texto markdown com R$ usa `_brl_md` (dois cifrões na linha viram LaTeX).
- **Venda registrada na loja errada** (`etl/loja_trocada.py`, puro): o admin confirma no
  Daily (aba "Vendas a conferir") e o pedido passa a ser lido na loja certa (`Loja Bling` guarda a do Bling, que não
  muda). Regra do gestor: por padrão **aparece mas NÃO conta** para a meta da loja nem do
  vendedor (`daily.loja_trocada.conta_na_meta`, chave na própria tela, vale para todos).
  Todo número comparado com meta filtra `~Fora da Meta` (`vendas_comp`,
  `vendas_comp_rede`, `Vendido` do ETL; o valor volta em `Fora Meta`); colégios e análise
  livre incluem. **Vendedor errado** (loja certa, nome errado): conta para a
  loja e para nenhum vendedor (`VendedorID` = `ID_SEM_DONO`). O aviso nunca corrige sozinho. Corrigido no Bling, a decisão perde o efeito. Grava por
  `RepositorioParametros.atualizar_chave` (relê o banco antes), nunca pelo config em cache.
- **Relógio do Daily:** use `metas.agora_na_loja()` e `ui_carga.hora_local()` — o servidor
  do Cloud é UTC e às 21h já está em amanhã. Hoje só é dia FECHADO quando o dado foi LIDO
  30 min depois de a loja fechar (`metas.dia_encerrado`; 17h na semana, 16h no sábado,
  `daily.calendario.fechamento`).
- **"Como o mês está andando"** (seção Metas): Dia a dia × Acumulado. O Dia a dia é
  UM gráfico de faturamento (eixo único — o eixo duplo foi recusado de novo),
  valor escrito na barra, peças embaixo da data, semanas seg–sáb em faixas
  alternadas com total e % da meta da semana, só a meta 🥇 do dia como linha (a
  média vai para a frase de resumo) e ano anterior opcional (traço, −364 dias).
  Segue a COMPETÊNCIA e a loja inteira, não o Período nem o colégio.
- **Hora da venda:** use `Hora Venda` do `df_detalhado` (`daily.hora_da_venda`),
  nunca `Criado Em` cru — ele só vale no mesmo dia de `Data` e fora de lote de
  recarga (4+ pedidos no mesmo minuto). O "dia típico" do gráfico por hora é
  PERFIL (fração do dia), não R$ — R$ misturaria baixa e pico.
  Só compara dias do mesmo horário de funcionamento (`metas.inicio_do_horario`;
  o sábado virou dia inteiro em 16/12/2026).
- **PA na prática:** `daily.indicadores_pa` (% 1 peça, % conjunto cima+baixo
  pela super categoria — `daily.conjunto(config)`); o `df_detalhado` traz
  `Tem Cima`/`Tem Baixo` por pedido. A falta de produto do Daily é a fila da
  Reposição (`processar_logistica`), não um cálculo próprio.
- **Filtros do Daily:** Competência rege metas/ritmo/vendedores/colégios e o
  gráfico do mês; o **Período mora no cabeçalho da Análise livre** (a única seção
  que ele rege: horário e rankings). O Colégio recorta a fila, a falta de produto e
  a análise livre — metas, vendedores e colégios são sempre da loja inteira (o bloco
  Colégios destaca o escolhido). "Para resolver agora" (fila + falta de produto) é
  a foto de agora — não segue competência nem período.
- **Persistência em `app.parametros`** (`daily.metas_mensais` + `daily.vendedores_loja`
  + `daily.niveis_vendedor`), todos em `CHAVES_PARAMETROS["daily"]` **e** em `CAMINHOS_SUBSTITUICAO` — sem a
  substituição, um mês/vendedor apagado na UI ressuscitaria do yaml no `deep_merge`.
  Chave de competência = `"AAAA-MM"`.
- **Herança assimétrica, de propósito:** meta **nunca** herda entre meses (mês sem
  cadastro é lacuna sinalizada; Julho herdar Janeiro seria pior que nada). A
  **atribuição vendedor→loja herda** da competência editada mais recente ≤ a pedida —
  o gestor só edita quando alguém entra/sai/troca, e revisar Março não sofre com uma
  contratação de Agosto. Fallback do formato antigo (`daily.metas`): vira o Ouro de
  faturamento (Prata 0,85× / Diamante 1,20×), rotulado `origem="estimada"` na tela.
- **`processar_daily(dados, config, competencia=None)`** retorna
  `(df_detalhado, df_metas_loja, df_metas_vendedor)` — 3 valores, não 2. Colunas de
  TEXTO saem como `""` (nunca None: o pandas as converteria em NaN numa coluna string);
  colunas numéricas sem meta saem NaN (célula vazia, correto).
- **A tela separa dois regimes temporais**: `Competência` (mês/ano, permite reabrir
  meses fechados) rege as metas; `Período` rege a análise livre. Antes se misturavam
  sem aviso — os KPIs eram sempre do mês corrente enquanto o filtro de Período mandava
  no resto da página.
- **Gráficos:** bullet chart com faixas em **rampa neutra sequencial** (prata/ouro/
  diamante é escala ordinal, não identidade — a identidade vem do emoji 🥈🥇💎, nunca
  da cor sozinha) e **nada de eixo duplo** (o histórico usa seletor de métrica em eixo
  único; R$ e peças em escalas diferentes no mesmo gráfico distorcem a comparação).
- **Caveat de dados (RESOLVIDO set/2026):** o espelho tinha o histórico até fev/2026
  em códigos de situação órfãos (`1` = 95% da base) enquanto `daily.situacoes_venda`
  é `[9]` — a coluna "Realizado ano anterior" ficava vazia e o *Propor* desabilitado.
  A pipeline aplicou o backfill (`1 → 9`): zero órfãos, 12 meses de histórico reais.
  **Nada mudou no dashboard** — a degradação levantou sozinha, que era o desenho.
  Registro em `docs/requisitos/backfill-situacao-pedidos.md`.

## Motor de Demanda + Abastecimento (etl/demanda.py)

Fonte única usada tanto pela aba tática ("Sugestão por SKU") quanto pela estratégica ("Visão Geral"/rodadas) do Simulador de Produção. Metodologia: **demanda ancorada na alta + política order-up-to (R,S) com projeção forward** (ref. Silver-Pyke-Peterson; newsvendor; aggregate planning). Fundamentação e decisões da diretoria no plano `~/.claude/plans/ethereal-whistling-prism.md`.

- **Demanda ancorada na ALTA** (`calcular_demanda_mensal_por_sku`): a alta define forma e magnitude, a baixa só adiciona volume — o dado esparso da baixa nunca entra no nível do SKU.
  - Meses de alta (`config["demanda"]["janela_alta"]`, ex: [12,1,2]): `vendas reais da última temporada de alta completa × crescimento` (a grade de tamanhos é preservada porque cada SKU é um tamanho).
  - Meses de baixa: `demanda de baixa` = demanda de alta × `proporção da baixa`, espalhada pela `distribuicao_mensal_baixa()` agregada. A proporção é **global** (`calcular_proporcao_baixa()` = Σbaixa/Σalta da empresa, últimos 2 ciclos ≈ 0,43) com **cascata de override manual** (`proporcao_baixa_efetiva(sku, colegio, config, base)`): `excecoes_sku[sku].proporcao_baixa → colegios[COL].proporcao_baixa → global`. Backtest (2023-25): fatiar por categoria/SKU não melhora (teto ~48%); global + override nos poucos gigantes de cauda curta é o que sustenta. Editável na tela só no nível do colégio (Configurações → Colégios e Crescimento → Por colégio); o nível SKU segue no motor, mas sem cadastro na tela (a aba de exceções foi retirada).
- **Crescimento por (colégio × série)** (`taxa_crescimento_efetiva(colegio, config, grupo, ativo, observado)`): cascata híbrida (manual do planejador SEMPRE vence os dados): `crescimento_grupos[grupo] (manual) → taxa_crescimento colégio (manual) → observado colégio×segmento → observado colégio → 1+fabrica.crescimento_pct/100`. A **camada observada** (`calcular_crescimento_observado`) mede o crescimento realizado nas ALTAS (alta-sobre-alta, sinal limpo — a baixa tem ruptura), por colégio e por segmento, clamp [0.5,2.0], gate de volume ≥30. O mapa grupo→segmento (`mapa_grupo_segmento(config)`) tem default no código (`SEGMENTO_POR_GRUPO`) sobrescrito por `config["grupo_segmento"]` — editável na página de Configurações (baldes atuais: Infantil, Inf+Fund, Fundamental, Médio, Tempo Integral, Diário, Ed. Física, Esporte, Outros). Desligável em `config["demanda"]["crescimento_observado_ativo"]` (→ volta ao +10% cego). `ativo=False` desliga tudo (toggle p/ comparar). Vale p/ fábrica e Reposição de Loja. Não muda o total da rede (~+11%), **redistribui** para o mix certo (ex: NEV Médio +51% vs LMN −29%).
- **Política order-up-to** (`simular_politica_reabastecimento`): motor comum. Por SKU, caminha as rodadas mantendo estoque projetado (`estoque − backlog`, consumido mês a mês, reabastecido a cada chegada). Em cada rodada r: `DemandaPeriodo` = demanda até a próxima chegar; `EstoqueSeguranca = estoque_seguranca(DemandaPeriodo, contém_alta, config)` (Fator de Serviço × Variação da Demanda × DemandaPeriodo); `EstoqueAlvo = DemandaPeriodo + EstoqueSeguranca`; `Pedido = par_ceil(EstoqueAlvo − EstoqueProjetado_na_chegada)`. As colunas do DataFrame retornado usam esses nomes (`DemandaPeriodo`/`EstoqueSeguranca`/`EstoqueAlvo`/`EstoqueProjetado`; antes eram `DI`/`SS`/`S`/`OH`). Sugestão por SKU = Pedido da rodada selecionada; Visão Geral = soma por rodada. **Cobertura Alvo** (antecipação deliberada, `planejamento.cobertura_override` = {data_disparo ISO → fração 0-1 da demanda anual da rede}): estende o fim de proteção da rodada até a demanda acumulada da rede atingir o alvo (`_data_por_demanda_acumulada`; clamp piso=natural, teto=1.0) — a rodada seguinte encolhe SOZINHA (order-up-to é auto-liquidante; Σ produção do horizonte se conserva). Colunas `FimCobertura`/`CoberturaPct` no retorno. A **Visão Geral é o cockpit único do plano de rodadas**: edita o calendário de disparos (`rodadas_datas`, **multiselect de mês/ano** — pills; disparos são sempre 1º-de-mês) E as coberturas na mesma tela, onde o efeito é visível ao vivo (config de simulação usa as datas do preview antes de salvar). A tabela tem DUAS colunas de cobertura — "Cobertura natural (%)" read-only (piso) + "Cobertura alvo (%)" editável e **vazia quando não há antecipação** (preenchida = intenção deliberada). Preview de sessão para datas e coberturas; um botão "Salvar plano" (admin) persiste `rodadas_datas` + `cobertura_override` juntos. Spec: `docs/requisitos/cobertura-alvo-rodada.md`. **On-order/em-trânsito** (pendência conhecida, EM DISCUSSÃO — não implementar ainda): hoje o motor abre em `estoque − backlog` e recalcula o pedido a cada chegada, então a decisão manual do gestor (congelou 65 no lugar de 70) não retroalimenta a próxima rodada. A spec `docs/requisitos/posicao-estoque-on-order.md` explora somar o termo em-trânsito à posição de partida, com o Tiny/Olist como fonte da verdade da execução (qtd/data reais deslizam na fábrica) e a regra de ouro da reconciliação (baixar o on-order quando vira estoque físico).
- **Nível de serviço** (`config["demanda"]["nivel_servico_alta"/"nivel_servico_baixa"/"variacao_demanda"]`): alta ~99% ("não pode faltar"), baixa ~92%. Fator de Serviço pela criticidade do intervalo.
- `planejamento.periodo_historico_inicio`/`fim` = período histórico único (sazonalidade agregada + distribuição mensal da baixa + base dos SKUs só-de-baixa). Define o FORMATO do ano, não o tamanho do pico. Calendário de rodadas: `planejamento.rodadas_datas` (datas ISO explícitas de disparo, este ano + próximo, SEM repetição anual — a última data só fecha o intervalo da penúltima; 2+ datas obrigatórias) é a **fonte única**. O antigo fallback mensal (`planejamento.rodadas`, meses fixos que repetiam todo ano) e o override `rodadas_meses` foram removidos — havia duas metodologias divergindo na UI (Visão Geral por meses × Sugestão por SKU por datas). Sem `rodadas_datas`, a Visão Geral só avisa e a Sugestão por SKU cai na cobertura fixa (`fabrica.cobertura_meses`). A simulação expõe `DemandaPeriodoAlta`/`DemandaPeriodoBaixa`/`MesesIntervalo`/`data_chegada_seguinte` (split pico/baixa usado pela UI da Sugestão por SKU).

## Pedidos de Compra (pedidos/ + pages/4_Pedidos.py)

Ponte Simulador → ERPs. Fluxo: na 3_Fabrica (admin), **"Congelar rodada"** recalcula
`processar_fabrica` FRESCO (nunca o cache — o motor ancora em `Timestamp.now()`),
tira **snapshot imutável** (resultado integral por SKU + config completo + data de
referência) e gera **pedidos rascunho por Colégio × SuperCategoria** (1 pedido nosso ↔
1 pedido de compra no Bling ↔ 1 pedido de venda no Olist). Revisão/edição na 4_Pedidos:
`quantidade_sugerida` (imutável, snapshot) vs `quantidade_final` (editável só em
RASCUNHO — trigger no banco é a trava real), depois PRONTO → emissão. Cada item
carrega também `memoria_sugerida` (jsonb, DDL 004) — cópia CURADA e enxuta dos
drivers order-up-to que geraram a sugestão (demanda do período alta/baixa,
estoque de segurança, estoque-alvo, estoque da rede, backlog, projetado na
chegada, nível de serviço). É o "por que essa quantidade" exibido na revisão do
rascunho SEM carregar o `resultado_skus` pesado da rede; congelada no INSERT,
nunca atualizada. Como item só nasce de sugestão > 0, os SKUs ZERADOS do grupo
não têm essa memória: o painel "Por que essas quantidades?" os busca no snapshot
atrás de um toggle (`builder.memoria_do_grupo` + `repositorio.obter_resultado_skus`,
coluna **Situação**: no pedido / coberto pelo estoque / sem demanda) — é a única
leitura do schema `app` cacheada na 4_Pedidos, porque o snapshot é imutável.
Zerado NÃO vira item de pedido (entraria na grade, nos totais e na emissão).

- **Duas visões dos itens** (`st.segmented_control` Lista × Grade por tamanho,
  dentro do mesmo fragment): a grade (`pedidos/grade.py`) pivota SKU pai ×
  tamanho com `quantidade_final` e é editável — a volta é por **id do item**
  (`diff_grade`), nunca por posição. A ordem das colunas vem de
  `grade.chave_tamanho` (REGRA: P desce, M zero, G sobe, X empurra; números pelo
  valor; `Único` no fim) — não crie lista fixa de tamanhos. `grade.identificar`
  é a regra ÚNICA de "em que linha/coluna cai este SKU", usada pela grade e pelo
  catálogo: se divergirem, o tamanho digitado na grade não acha o SKU. Trocar de
  visão com edição pendente é desfeito no callback (os editores são widgets
  diferentes e a edição se perderia calada). Toda `key` de editor leva a
  revisão `_rev()`: incluir/remover item muda o nº de linhas e a edição
  guardada por posição reapareceria em outro SKU. O `data_editor` NÃO tem dica
  por célula (só `help` no cabeçalho); uma tabela-espelho de indicadores foi
  testada e descartada — não a recrie (ver `docs/decisoes.md`).
- **Área de trabalho = UMA seção titulada** (`Pedidos da rodada`, molde das
  outras seções): modo, filtros e pedido dentro da mesma `st.container(border=True)`
  em `_area_trabalho`; `_secao_pedido`/`_secao_lote` NÃO têm borda nem título
  próprios (caixa dentro de caixa). Título + seletor de modo e resumo + seletor
  de visão são linhas flexíveis (`st.container(horizontal=True)`), não colunas —
  em coluna de fração fixa o `segmented_control` quebrava empilhado em tela estreita.
- **Tela do pedido: escolher → conferir → agir → apoio.** O seletor é o título
  do pedido (`Colégio · Super categoria — peças · R$ · Status`: colégio na
  frente porque a lista é ordenada por ele); os totais ficam numa linha acima da
  tabela (lugar reservado, preenchido depois do editor) e as ações coladas nela
  — não volte com h3 de título, métricas grandes no fim nem blocos recolhíveis
  entre a tabela e o Salvar. Filtros de Colégio/Super Categoria/Status
  (`_filtrar_pedidos`) valem para os dois modos e entram na `key` da tabela de
  lote (seleção é por posição). Trocar de pedido com edição pendente é desfeito
  e avisado (`_ao_trocar_pedido`).
- **Destaque do que foi alterado** (final ≠ sugerida, salvo OU digitado): âmbar +
  negrito via `ui_tabelas.destacar` (Styler), calculado por `grade.divergencias`
  sobre `grade.aplicar_edicoes(df, edited_rows)` ANTES de desenhar o editor. O
  Streamlit só aplica estilo em coluna NÃO editável: no rascunho pinta a
  Sugerida (Lista) ou o SKU da linha + legenda (Grade); com o pedido travado
  pinta a própria célula. **Não troque por coluna "Δ" calculada:** mudar o DADO
  do `data_editor` muda a identidade do widget e apaga o que está sendo
  digitado; o Styler não entra na identidade.
- **`_memo(chave, ler)`**: leitura do Supabase repetida entre reruns do FRAGMENT
  (itens do pedido aberto, prontidão/mapa do Olist, preview) é feita uma vez por
  rerun de app. A bolsa é zerada no topo da página — por isso toda ação de
  escrita PRECISA terminar em `st.rerun()` de app, nunca `scope="fragment"`.
- **Inclusão manual de itens** (só RASCUNHO; DDL 007): "Adicionar produto"
  (escolhe o produto, digita a grade inteira) ou digitar numa célula vazia da
  grade. `repositorio.adicionar_itens` IMPÕE `origem=MANUAL`,
  `quantidade_sugerida=0`, memória vazia e `adicionado_por/em`; o trigger do
  banco cobre INSERT/UPDATE/DELETE. Item da SIMULAÇÃO nunca é apagado (zera-se);
  só o manual sai (`remover_itens_manuais`). Seletor filtrado pelo Colégio ×
  SuperCategoria do pedido (o título vai ao Bling), com checkbox de escape.
  Catálogo = `dados["produtos"]`+`dados["detalhes"]` VIVOS via
  `ui_carga.carregar_com_feedback()`, carregado só atrás do toggle. Sem o DDL
  007 a tela funciona em leitura e a inclusão responde `MigracaoPendente`.
- **Persistência**: schema **`app`** do Supabase (gravável) — `rodada_congelada`
  (snapshot, jsonb), `pedido_compra`, `pedido_compra_item`, `integracao`
  (credenciais/tokens OAuth), `integracao_evento` (auditoria), `olist_produto_cache`
  (SKU→id do Olist, DDL 005 — otimização da emissão, degrada se ausente). DDL numerada em
  `docs/sql/00N_*.sql` (aplicar manual no SQL Editor; `app` já exposto na Data API).
  O `public` segue 100% espelho read-only da pipeline externa.
- **Escrita no Supabase SÓ via portas** `pedidos/repositorio.py` (pedidos) e
  `pedidos/integracoes/repositorio.py` (integrações) — ambas reusam `_conn_app`.
  Consistência sem transação: unique parcial = 1 congelamento vivo por rodada
  (23505 → `RodadaJaCongelada`); `CONGELANDO`→`ABERTA` = commit lógico; transições
  por compare-and-swap (`transicionar_pedido` retorna False = corrida perdida).
- **Leitura com retry, escrita sem** (`pedidos/repositorio.py`): todo SELECT passa
  por `_ler_com_retry` (3×, só em 5xx do gateway/queda de rede — SQLSTATE e PGRST
  sobem na hora). Escrita NUNCA é repetida: um 502 pode chegar depois de o banco
  gravar. Somar itens de vários pedidos é por `_selecionar_in` (uma leitura em
  lote, paginada com `.order("id")` por causa do corte de 1.000 linhas) — **não
  volte ao laço de `listar_itens` por pedido**: eram 70 requests em série por
  rerun na rodada de out/2026 (20 s, e um único 502 derrubava a tela).
- **Emissão em DOIS momentos** (`pedidos/emissor.py`): compra no **Bling** (conta AK
  Uniformes, `POST /pedidos/compras`) → depois venda no **Olist/Tiny** (conta Art
  Kamizetas, `POST /pedidos`; `numeroOrdemCompra` = nº do Bling — ordem obrigatória).
  Estados: RASCUNHO→PRONTO→COMPRA_EMITINDO→COMPRA_EMITIDA→VENDA_EMITINDO→EMITIDO
  (`*_EMITINDO` = lock CAS anti duplo-clique, igual ao CONGELANDO). Falha ANTES do
  POST → rollback ao estado anterior; falha DEPOIS → fica travado em `*_EMITINDO`, UI
  oferece "Destravar" com aviso de conferir no ERP. Idempotência por `bling_id`/
  `olist_id` já gravado. SKUs idênticos nos 2 sistemas → mapa SKU→id Olist
  resolvido por `emissor.resolver_ids_olist` em CAMADAS (mais barato → mais caro):
  **(1) cache** `app.olist_produto_cache` (DDL 005, id imutável — SKU já visto = 0
  chamadas; degrada se o DDL não existe); **(2) por família**
  (`olist.mapear_por_familia`): deriva o SKU pai (corta o `-TAMANHO`), `?codigo=`
  acha o pai e `GET /produtos/{id}` traz a grade INTEIRA (`variacoes[]`), ~2
  chamadas por família de ~7 tamanhos e aquece os irmãos no cache; **(3) fallback
  exato** `?codigo=<SKU>` (match EXATO local, o filtro pode ser parcial) para o
  que sobrou. NUNCA varre o catálogo — a varredura estourava o rate limit (Olist
  v3 = 60 req/min → 429). Todo GET/POST passa por `_requisitar`, que em 429
  respeita `Retry-After` e reemite (backoff limitado). No modo LOTE, a 4_Pedidos
  resolve todos os SKUs UMA vez e passa o superset a cada `emitir_venda_olist`
  (mapa_sku=None refazia por pedido). O cache é a ponte para a fonte definitiva
  (espelho do catálogo do Tiny): popule a tabela por fora e a API nem é tocada.
  Pré-validação lista faltantes antes de habilitar a venda.
  **Pré-validação simétrica** (`validar_pre_emissao_bling`/`_olist` em `emissor.py`):
  checks puros (config incompleta — `fornecedor_id`/`contato_id` etc, nada a emitir,
  itens sem id de produto) que dão o feedback ANTES do clique — lista vazia = pode
  emitir. A UI da 4_Pedidos oferece **dois modos** num `st.segmented_control`
  (editar UM pedido × ação em LOTE), ambos dentro de um único `@st.fragment`
  (`_area_trabalho`) para trocar de modo sem re-ler o topo (sem cache) e sem o
  "piscar"; NÃO em `st.tabs` (fragment-que-rerroda dentro de tabs vaza conteúdo,
  bug #9158/#9313 do Streamlit). Emissões usam `st.status` com progresso.
- **Integrações** (`pedidos/integracoes/`): OAuth2 authorization_code; chaves e tokens
  vivem em `app.integracao` (NÃO em secrets.toml — filesystem do Cloud é efêmero),
  geridas na seção Integrações de 5_Configuracoes. `state` anti-CSRF no banco (a sessão
  Streamlit morre no redirect); callback no topo da 5_Configuracoes lê `?code&state`.
  Redirect URI = URL do app + `/configuracoes` (`url_path` fixo em app.py). Clientes
  HTTP com `http` injetável (testes sem rede). App no portal Bling e no Olist a
  registrar (pré-requisito; ver `docs/decisoes.md`).
- **Observações padronizadas**: `pedido_compra.titulo`
  (`COLÉGIO - SUPERCAT - Rmm/aaaa`) persistido; bloco completo SEMPRE
  recomposto por `builder.montar_observacoes_bling` no momento do uso (nunca
  pré-gravado — envelheceria ao editar quantidades). `ref: <uuid>` = chave de
  reconciliação com o espelho futuro. **Mapeamento nos dois ERPs**: o título
  curto vai em `observacoesInternas` (é a coluna "Observação interna" da
  listagem de compras do Bling e alimenta a busca por pedido); o bloco completo
  vai em `observacoes`. A 1ª linha do bloco repete o título de propósito, para
  ficar autocontido. Por ITEM, `descricaoDetalhada` recebe a memória de cálculo
  em uma linha (`builder.montar_descricao_item`, derivada da `memoria_sugerida`):
  `Alvo 42 = demanda 30 + segurança 12 - projetado 0 | final 40 | R08/2026`.
- **Campos de compra do Bling**: `codigoFornecedor` = nosso SKU; `unidade` vem de
  `unidade_padrao` no config da integração (default `PÇ` — o espelho não traz
  unidade do cadastro); pagamento = parcela única com `dataVencimento` = emissão +
  `prazo_pagamento_dias` (default 30) e `formaPagamento.id` (`forma_pagamento_id`,
  selectbox por nome via `GET /formas-pagamentos`). Os três moram na aba
  Integrações — são fixos do acordo comercial, não decisão por rodada.
- **Data prevista nos ERPs** (DDL 010): `dataPrevista` do Bling e do Olist sai de
  `builder.data_prevista(rodada)` — a `data_prevista_erp` escolhida na rodada
  (4_Pedidos, "Mudar data prevista", só rodada ABERTA, via
  `repositorio.definir_data_prevista`) ou, vazia, a `data_chegada` do cálculo.
  Nunca leia `rodada["data_chegada"]` direto num payload: ela segue sendo o início
  da janela de cobertura (snapshot imutável). Pedido já emitido só recebe a data
  nova num envio de alteração (a tela avisa ao salvar). Sem o DDL a leitura cai
  na `data_chegada` (42703 → relê sem a coluna) e salvar dá `MigracaoPendente`.
- **Campos de venda do Olist**: `dataPrevista` = a MESMA de `builder.data_prevista`
  que vai no Bling (os dois ERPs não podem divergir sobre quando a mercadoria chega);
  `produto.tipo = "P"` nos itens; `infoAdicional` = SKU (a memória de cálculo é
  só do Bling — a fábrica não precisa dela). **Modo de preenchimento**
  (`modo_itens` na config da integração Olist, default `sku`): no modo `oc`,
  `infoAdicional` leva só o número do modelo (`olist.numero_do_sku`:
  `ADC012MCIEDF-GG` → `012`) e a última linha de `observacoes` recebe
  `tag{ OC:<4 dígitos>; PRORROGAVEL:S; }` (`olist.observacoes_venda`), com a OC
  do colégio do pedido em `oc_por_colegio` (editor em Integrações → Olist).
  Colégio sem OC ou SKU fora do padrão BLOQUEIA (`olist.problemas_modo_oc`,
  também avisado em PRONTO, antes da compra irreversível). Emissão e alteração
  passam a mesma `cfg` — não monte itens do Olist sem ela.
- **Marcadores da venda no Olist** (filtro na listagem, nos DOIS modos):
  `AKU_<colégio>`, `SCAT - <super categoria do app>` e `Rmm/aaaa` (mês do
  disparo, igual ao título) — `olist.marcadores_venda`. O `POST /pedidos` NÃO
  aceita marcadores: vão depois, por `olist.aplicar_marcadores` (GET + POST só
  do que falta, sem diferenciar maiúsculas). **Nunca use o PUT
  `/pedidos/{id}/marcadores`**: ele substitui todos e apagaria os postos à mão.
  A API só recebe o NOME (não lista os da conta) — grafia diferente cria
  marcador novo; o acerto de grafia é feito no Olist. Na emissão e na
  alteração é melhor esforço (`res["marcadores_erro"]`, evento `marcadores`);
  `emissor.marcar_venda_olist` + lote "Marcadores Olist" da 4_Pedidos aplicam
  retroativamente e reaplicam. O pagamento espelha a parcela única
  do Bling, mas o SHAPE é OUTRO: objeto aninhado `pagamento.{formaRecebimento,
  meioPagamento, parcelas[]}` — no Olist é forma de **recebimento**, não
  `formaPagamento` no topo. `forma_recebimento_id` (obrigatório p/ gerar o bloco),
  `meio_pagamento_id` (opcional) moram na seção Integrações. A forma de recebimento
  é um **selectbox por nome** (`olist.listar_formas_recebimento` = `GET
  /formas-recebimento`, só ativas, id por conta — igual ao selectbox de forma de
  pagamento do Bling), com degradação para text_input se desconectado/GET falhar;
  o id inválido digitado à mão foi o que fez a 1ª venda reprovar ("Forma de
  recebimento não encontrada"). O `meio_pagamento_id` segue digitado — a API v3
  NÃO lista os meios e a numeração de id é própria do Olist. **O prazo NÃO se
  configura no Olist**: a compra e a venda são
  o mesmo acordo, então `emissor.py` injeta o `prazo_pagamento_dias` do config do
  **Bling** em `montar_payload_venda(prazo_dias=...)` e os dois vencimentos batem
  por construção — um campo editável em dois lugares divergiria.

## Reposição de Loja (etl/reposicao.py + etl/logistica.py + pages/2_Logistica.py)

Um número por **loja × SKU**: o **Estoque-Alvo** (o antigo "VM + Pulmão" e o
`etl/vm_dinamico.py` saíram em out/2026). Spec: `docs/requisitos/reposicao-loja-v2.md`.

```
Demanda da loja    = demanda da rede (demanda.calcular_demanda_mensal_por_sku) × participação da loja no SKU
Janela de proteção = cobertura da fase (alta|baixa) + prazo de entrega da loja      [dias, para FRENTE]
Segurança          = Fator de Serviço × √(demanda da janela × PA)
Alvo ideal         = max(exposição mínima, ⌈demanda da janela + segurança⌉)
Alvo               = alvo ideal limitado pelo espaço (arara + gavetas do modelo)
Separar            = max(Alvo − estoque da loja, 0), rateado pelo saldo do CD
```

- **`etl/reposicao.py` é PURO** (regras pequenas, todas testadas); `processar_logistica(dados,
  config, em_transito=None, data_hoje=None)` só costura. Colunas em `logistica.COLUNAS`;
  ações em `logistica.ACAO_*` — a página compara com as constantes, nunca com o texto.
- **Demanda é a do Simulador.** Não reintroduza cálculo próprio de venda diária na
  logística: o motor antigo somava TODAS as altas desde 2019 e dividia por 180 dias. A
  participação da loja tem a rede inteira no denominador — é o que tira a venda
  institucional (loja "Encomendas") sem filtro explícito.
- **Fase = `demanda.janela_alta`** (dez–fev). A janela olha para frente
  (`fracionar_janela_por_mes`): no fim de dezembro já carrega janeiro.
- **Sortimento**: `reposicao.sortimento = {loja: [colégios]}` (cadastro manual). É a
  PRESENÇA da chave da loja que significa "cadastro" — sem ela vale o derivado das vendas
  (colégio com 30+ peças na loja em 12 meses) e a tela avisa. Produto sem colégio fica onde
  a loja o vende. Só produto com demanda na rede ganha a exposição mínima (o Bling mantém
  produto morto como ativo).
- **Espaço (dez/2026) — duas decisões separadas.** *Quem tem gaveta*: o mapa da loja,
  UMA vaga por modelo (SKU pai) para quem mais vende na ALTA (`sugerir_mapa` sobre
  `DemandaAlta`), anual e independente de CD e calendário — gaveta vazia segue reservada.
  Salvo na Logística (admin, via `config_store`) em `reposicao.mapa_gavetas = {loja:
  [modelos]}`; a PRESENÇA da chave é o que vale (lista vazia ≠ nunca confirmado) e, salvo,
  ele manda. **Não volte a distribuir pela venda dos próximos dias** (trocava dezenas de
  donos por mês). *Quanto vai dentro*: o alvo do dia, até a capacidade da vaga. Vaga por
  super categoria: inteira, meia (`meia_gaveta`) ou nenhuma (`so_arara = {tipo: peças por
  tamanho}`, ex.: Moletom). Arara de `exposicao_minima` (2) a `exposicao_maxima` (3), a 3ª
  só para o que a gaveta não cobriu. `gavetas` AUSENTE = vale `capacidade_pecas` (abaixo) ou, sem ela, sem teto;
  `0` = só a arara. `logistica.mapa_de_gavetas` recebe a fila INTEIRA (filtro não muda
  gaveta); o editor é validado por `config_edicao.aplicar_edicao_mapa`.
- **Dois objetivos, um motor** (`processar_logistica(encher=, cobertura_dias=)`, escolha no topo da Logística):
  *Repor por cobertura* e *Encher a loja* (uma loja por vez: `encher=(nome,)`). Encher parte do alvo da cobertura e o sobe até lotar a vaga
  (`reposicao.alvos_para_encher`), só com o que sobra no CD depois da cobertura de TODAS as lojas, até o menor entre
  a venda da alta e a do horizonte; tamanho sem CD cede o lugar. Não crie um segundo cálculo de demanda. Os dias
  valem só para o lote; o rótulo vai em `transferencia.modo` (DDL 013, informativo), escrito por
  `regras.descrever_calculo`/`descrever_recolhimento` e lido na tela sempre por `regras.calculo(t)`.
- **Loja com capacidade em peças** (`lojas[loja].capacidade_pecas`, Mossoró 1.500; só sem `gavetas`): o teto é da loja
  inteira, **só para fardamento**: `reposicao.tipo_do_produto` separa Fardamento (tem colégio ou super categoria) de
  Tênis (`capacidade_tenis`) e Miudeza (sem limite); só fardamento se recolhe, ocupa gaveta e vem em atado. `_max_envio` limita cada SKU antes do rateio; o corte vai em `NaoCoube`, nunca em `Falta` (que é do CD).
  Encher = `reposicao.encher_loja` (mesmos dias para todos, em atados). Recolhimento só libera espaço quando o
  carro sai (`ASair`, 3º item de `movimentos`). `logistica.lotacao` alimenta a linha de ocupação; passe a fila INTEIRA.
- **Rateio "quem zera primeiro"** (`ratear_cd`): só quando o CD não cobre as lojas; peça a
  peça pela menor cobertura em dias. Invariante com teste: **Σ Separar ≤ saldo do CD** (o
  motor antigo prometia o mesmo estoque às duas lojas).
- **Atados** (`separar_em_atados`, `pecas_por_atado` = 5): o CD guarda atados de 5 + um menor
  com a sobra. Depois do rateio, Separar SOBE até fechar atado (ou levar o menor inteiro) só
  se couber na arara/gaveta sem tomar o alvo de outro tamanho, se a loja vender no horizonte
  (ou numa alta inteira, a mesma folga do Excesso) e se o CD tiver saldo; senão sai o exato, solto — nunca desce. A
  capacidade em peças da loja (`capacidade_pecas`) NÃO trava o arredondamento, salvo `lojas[loja].fechar_atado = False`.
- **Tudo do CD** (`reposicao.mandar_tudo = {loja: [colégios]}`, marcado no sortimento): o lote leva o saldo do CD, à frente do
  resto e passando do limite, mas para em `piso_da_loja` — a MESMA conta do Excesso, senão a peça recolhida voltaria no
  lote seguinte. Regra nova da reposição nasce como parâmetro com tela, não como constante. `Separar` pode passar da
  `Necessidade`; `Alvo` não muda. Colunas `Atados` (texto) e `DesfazAtado`.
- **Excesso** só conta o que passa da venda de `recolher_horizonte_dias` (120, para a frente) **e de uma alta inteira
  com segurança** (`venda_das_altas`: a projetada ou a melhor das 2 últimas). Não volte só ao horizonte: em abril ele
  não vê a alta e recolheria o que dezembro vende. Fica sempre 1 de cada tamanho (`reserva_tamanho`; nº de altas em `altas_na_sobra`) e o que está a
  caminho não se recolhe. A tela indica; nada é movimentado.
- **Saldo negativo** (loja ou CD) → `Corrigir estoque`, sem sugestão.
- **Em trânsito**: o espelho NÃO tem pedidos de compra. `em_transito=` é a porta pronta; a
  fonte decidida é a pipeline (`docs/requisitos/espelho-pedidos-compra.md`). Não sincronize
  do Bling por conta própria nem some o termo no Simulador sem fechar
  `docs/requisitos/posicao-estoque-on-order.md`.
- **Tela × papel**: a tela decide (KPIs + uma fila por vez em `segmented_control`); o papel
  separa (`etl/relatorio_separacao.py` → HTML A4 por loja, Colégio → Modelo, tamanhos lado a
  lado: quantidade em destaque | `est:` do CD | espaço em branco p/ anotar o separado; pouco saldo = borda grossa, sem cor (impressão
  P&B); colunas de largura fixa; os atados ficam só na tela). Imprimir = `st.iframe` de 1 px com o documento que chama `window.print()`; segue a
  loja e os filtros da tela. O cache da página leva o DIA na chave (o alvo depende do calendário).
- **Parâmetros legados**: `vm.*` e `logistica.vm_padrao` não têm leitor. `vm` segue em
  `CHAVES_PARAMETROS` só para trafegar o que já estava gravado; o primeiro "Salvar" da
  seção Reposição o remove (`_fechar_reposicao`). `reposicao.parametros(config)` é o ponto
  único de leitura (com fallback para `vm.nivel_servico_default`/`aplicar_crescimento`).

## Transferências (transferencias/ + pages/6_Transferencias.py)

Spec: `docs/requisitos/transferencias.md`. Nasce na Logística ("Gerar transferência", uma por loja).
- **Processo:** envio = supervisor aprova → CD separa → **"Carro saiu" lança no Bling** → loja "Recebi tudo"; no
  recolhimento a loja conta e despacha, e o CD recebe. Quem faz o quê: `regras.visivel/pode_aprovar/pode_despachar/
  pode_receber` com `auth.local_atual()` (`app.usuario.local`, DDL 014; vazio = todos). Não decida por role na página.
- **Calendário** (`reposicao.lojas[loja].envio_alta/envio_baixa/lote_minimo`): `reposicao.cobertura_do_lote` dá os dias
  de cada loja (até o envio seguinte, sem feriado, piso na fase) e entra em `cobertura_dias={loja: dias}`. Mínimo só avisa.
  `lojas` é gravado inteiro por DOIS blocos da 5_Configuracoes: cada um devolve os campos do outro.
- **Estados:** RASCUNHO → EM_SEPARACAO → SEPARADA → LANCANDO → FINALIZADA (CANCELADA até SEPARADA), por
  compare-and-swap. `quantidade_pedida` só muda em RASCUNHO e `quantidade_separada` só em EM_SEPARACAO
  (trigger do DDL 011). `quantidade_separada` nula = igual à pedida: use `regras.quantidade_efetiva`.
- **Reserva:** `repositorio.movimentos(lido_em)` → `(saindo, chegando)` → `processar_logistica(
  movimentos=...)`. É lida SEM cache e entra na cache key da Logística. `EstoqueCentral` já sai
  descontado. Finalizada segue contando até o espelho ter 90 min de folga (`ATRASO_ESPELHO`).
- **Lançar no Bling** (`lancador.lancar`): `POST /estoques` não é idempotente e não se apaga. A perna é
  reclamada (PENDENTE → ENVIANDO) ANTES do envio; `LancamentoIncerto` (timeout/5xx) fica em ENVIANDO e só
  uma pessoa resolve na tela — **nunca reenvie sozinho**. Só 429 é repetido. Vão 3 SKUs em paralelo
  (`SIMULTANEOS`) com freio de 0,4 s entre envios e ~25 s de insistência no 429; `progresso` só na thread principal e entre SKUs: o
  Streamlit interrompe o script em chamada de tela. Operação `B` (balanço) é proibida: sobrescreve saldo.
- **Recebimento e divergências** (DDL 012): `recebimento` PENDENTE → RECEBIDA é gestão interna. Diferença vira
  `app.transferencia_pendencia`; `repo.resolver` aplica a decisão e cria o AJUSTE (ou PERDA, que só tem
  saída: use `regras.pernas(t)`, nunca `PERNAS` direto) já SEPARADA, para lançar pelo mesmo caminho. "Trocada"
  = FALTOU + SOBROU. Cancelar o ajuste reabre a pendência (trigger). Perfil `loja` só vê o que chega nela e os recolhimentos dela.
- **Revisão de estoque** (`revisao.py`, `ui_revisao.py`, DDL 016): `a_contar` CALCULA a lista (separou menos que o pedido,
  divergência já resolvida; negativos por interruptor) — não grave divergência de separação em `transferencia_pendencia`: as
  decisões de lá desfazem lançamento que nunca existiu. Só a contagem é gravada, com o saldo do Bling lido na hora, e vai ao Bling
  a DIFERENÇA (+ já separadas), só por supervisor/admin. `em_movimento` recusa produto cuja peça não se sabe de que lado está
  (fica fora da folha, com aviso). A folha traz só o tamanho que falhou, não o modelo (decisão do Diogo). `contados_desde`
  desmarca na correção de venda do Daily o que já foi contado depois dela.
- **Tela:** lista → trilha → botões → tabela. `ui_editor.editor_autosalvo` grava por célula: o DataFrame-base fica
  congelado (mudá-lo apaga a edição) e `tudo_salvo()` trava o avanço se a gravação falhou. O lançamento roda em
  `st.dialog`. `st.iframe` de impressão vai FORA da linha de botões. A loja confere pela folha
  (`relatorio_separacao.montar_conferencia_html`) e a digitação fica em `recebimento_rascunho` até confirmar.
- **Venda na loja errada** (Daily; DDL 015): `ajuste_venda.py` (puro) + `repo.criar_ajuste_venda` geram um AJUSTE
  sem `vinculo_id` (`regras.de_venda`): saída na loja CERTA, entrada na REGISTRADA, conte ou não para a meta. O
  unique de `app.venda_ajuste_estoque` impede corrigir o pedido duas vezes. Toda decisão mora na aba "Vendas a
  conferir" do Daily (admin); o acompanhamento só mostra uma linha de aviso — não devolva botões para dentro de Metas.
  Mudar de aba por código: `ui_seletor.escolher` (só mexer no session_state não troca o widget).
- Sem o DDL 011 a Logística funciona sem o botão e a página responde `MigracaoPendente`.
- **Seletor cujo rótulo muda** (contagem, status) perde a escolha no Streamlit: use
  `ui_seletor.seletor_com_contagem` ou versione a `key` como na 6_Transferencias. O AppTest não pega.

## Premiação (premiacao/ + pages/7_Premiacao.py)

Spec e entregas: `docs/requisitos/premiacao-variavel.md`. Meta (quanto vender) e plano (quanto paga) só se ligam pelo
**nível atingido**.
- **Um motor** (`motor.apurar`) para tela, folha e fechamento; cada parcela arredonda em centavos (meio sobe) antes de somar.
  A venda vem do `processar_daily`: não recalcule. Só **loja física** conta para meta e comissão; canal vai em `sobras`, à vista.
- **Supervisor** ganha pela loja e sai da lista de vendedores, mas mantém a cota (tirá-la muda a meta dos outros).
- **Cargo ≠ nível**: `premio_equipe.cargos` escolhe o percentual; o `nivel` das Configurações pesa na meta.
- **Fechamento** é uma linha só, com a folha que estava na tela (nunca recalcule mês fechado). FECHADO → PAGO ou REABERTO
  (com motivo; fecha-se outra versão). Trigger trava plano, equipe e ajustes do mês fechado.
- **Toda escrita leva `visto`** (`fechamento.versao_do_mes` da execução ANTERIOR da página: o que a pessoa tinha na tela)
  e o repositório recusa com `MesMudou` se alguém mexeu. Fechar ainda confere `assinatura_da_folha`.
- Venda que não paga ninguém (loja errada, canal, sem vendedor, pedido sem peça) sempre vira aviso em `pendencias`.
- **Acesso** por `auth.exigir_premiacao()` / `app.usuario.premiacao`, NÃO por role: admin sem a marca não vê nem se dá acesso.
- **O repositório é PÚBLICO:** percentual, bônus, nome e venda reais não entram em código, teste nem documento.
- Regra de dinheiro não vai em `app.parametros` (a tela de Configurações regrava o bloco a partir do cache).

## Colégio encerrando (etl/encerramento.py)

`colegios[COL].encerrando = True` (coluna **Situação** em Colégios e Crescimento → Por
colégio) tira o colégio de linha. Ponto único: `demanda.colegios_encerrando(config)`.
- `calcular_demanda_mensal_por_sku` **omite** o SKU (não grava demanda 0): com linha na
  projeção, o order-up-to pediria produção para cobrir saldo negativo/backlog.
- `reposicao.sortimento_efetivo` o tira de toda loja, mesmo cadastrado → tudo vira Recolher;
  `logistica.modelos_encerrando` (lê o cadastro, não a fila) libera a gaveta no mapa.
- **Desativar no Bling é o ÚLTIMO passo**: inativo some do loader e o saldo da loja sumiria
  junto. `resumo_encerramento` só libera com lojas + CD zerados e sem saldo negativo;
  pedidos do Hub só avisam (EMITIDO já recebido nunca sai desse status).

## Tabelas (ui_tabelas.py)

A página diz qual é o TRABALHO da tabela e recebe o desenho. Decisão e porquês em
`docs/decisoes.md` (2026-10); vocabulário das colunas em `docs/glossario.md`.

- **Quatro tipos:** `FILA` (percorre e age — Logística, Sugestão por SKU, lote de
  Pedidos), `MEMORIA` (confere a conta — sempre atrás de expander/toggle),
  `PLACAR` (compara poucos itens — Daily), `EDITOR` (digita). Linha de **28 px só
  em FILA e MEMORIA**; EDITOR fica em 35 px de propósito (linha apertada = clique
  na célula errada, e ali o erro vira quantidade emitida).
- **Ordem das colunas:** identidade → decisão → evidência. A sugestão/ação vem
  logo depois de SKU/Produto/Tam./Colégio, não no fim.
- **Números:** `format="localized"` (segue o idioma do navegador: `125.430` em
  pt-BR). O printf (`"R$ %.0f"`) NÃO agrupa milhar — não volte a ele. Unidade no
  cabeçalho (`col_moeda("Investimento")` → "Investimento (R$)").
- **`exibir()` arredonda antes de mostrar** porque o Streamlit TRUNCA na precisão
  da coluna. Com Styler (cor de exceção) o número é formatado no próprio Styler
  com `num` — é o único caso em que o formato não vem do `column_config`.
- **Célula sem valor fica vazia** (`placeholder=""` no molde); o default do
  Streamlit escreve "None".
- **Cor só para exceção** (ruptura, negativo). Não pinte linha "normal".
- **Armadilha:** não nomeie variável de página como `exibir`, `num` ou `brl` — o
  import é escondido e o erro só aparece ao renderizar (aconteceu na 3_Fabrica
  com o filtro "Exibir").
- **CSVs exportados não seguem o molde:** cabeçalho e ordem antigos são contrato
  com quem os consome (`COLS_EXPORT` na 3_Fabrica).

## Carregamento de dados (etl/loader.py + ui_carga.py)

A leitura do Supabase era **117 s** e dominava 99% de toda espera do app (os
motores de cálculo somam 0,02–5 s). Hoje são **~11 s**. Spec:
`docs/requisitos/carregamento-e-feedback.md`.

- **Fila plana de páginas**: `_ler_supabase` conta as 9 tabelas em paralelo,
  monta `planejar_paginas()` = `[(tabela, offset)…]` (162 hoje) e busca TODAS
  numa `ThreadPoolExecutor(16)`, consumindo com `as_completed()` **na thread
  principal**. Antes paralelizava entre TABELAS e paginava em série dentro de
  cada uma — o relógio virava a corrente serial de `itens` (166 requests).
  Aumentar a página não adianta: o Supabase corta em 1.000 (`max-rows`).
- **`.order("id")` é obrigatório** em toda página. Sem ORDER BY explícito o
  PostgREST não garante ordem estável entre requests e páginas paralelas podem
  duplicar/pular linhas. `montar_dataframe` ainda ordena e deduplica: a ordem
  precisa ser determinística porque `Produtos_detalhes` faz
  `drop_duplicates(keep="last")`.
- **`FILTROS_NAO_NULOS`** empurra para o servidor o que o loader descartaria no
  `dropna` (`itens.id_pedido_bling`: 41% das linhas). A MESMA condição vale no
  count e nas páginas — divergir desalinha os offsets e some com dados **sem
  erro nenhum**. É o modo de falha mais perigoso da mudança; tem teste dedicado.
- **Retry por página** (3×): o fan-out foi de ~9 para ~162 requests, e um 5xx
  transitório que antes era raro derrubaria a carga inteira.
- **`converter_serie_data`** vetoriza a conversão de datas (era 5,8 s de `apply`
  linha a linha em 140k linhas). `converter_data_flexivel` continua sendo o
  fallback por elemento.
- **`carregar_dados(_progresso=…)`**: callback opcional `(feitas, total, etapa)`,
  chamado só da thread principal. O prefixo `_` o mantém fora do hash da cache
  key. **A UI não o usa** — desenhar dentro de função cacheada faz o
  `st.cache_data` reproduzir os elementos no cache hit (element replay), e
  desenhar em bloco criado fora é proibido (`CacheReplayClosureError`). Serve a
  chamadores fora do Streamlit.
- **`ui_carga.carregar_com_feedback()`** é a porta das páginas: spinner com
  cronômetro (fora do cache, imune a replay) dizendo que é a primeira carga da
  hora e quanto leva. `rodape_frescor(dados)` mostra a idade do dado e recarrega
  via `invalidar_cache_dados()` — que limpa os DOIS caches encadeados
  (`carregar_dados` → `_ler_supabase`); limpar só o de fora não recarregaria nada.
  `rodape_frescor(dados, config)` e `botao_atualizar(key)` (o Daily o tem no título).
- **Idade máxima do dado depende da fase** (`ui_carga.intervalo_releitura`):
  15 min na alta (`demanda.janela_alta`, ~25 pedidos/h no pico), 60 min na baixa.
  O TTL do `_ler_supabase` segue 1 h (decorator é fixo); na alta
  `carregar_com_feedback` vê `carregado_em` vencido e chama `invalidar_cache_dados()`
  antes do TTL. A pipeline Bling→Supabase já entrega de hora em hora — o gargalo
  de frescor é o nosso cache, não ela.

## Autenticação (auth.py + auth_store.py + app.usuario)

Login **Google** pelo OIDC nativo do Streamlit (`st.login("google")`/`st.user`) —
não há fluxo OAuth escrito à mão. O callback é a rota `/oauth2callback`, servida
pelo servidor do Streamlit; **não** colide com o `/configuracoes?code&state` das
integrações Bling/Olist (paths diferentes, e aquele bloco no topo da página segue
intacto). Quem autoriza é a allowlist **`app.usuario`** (DDL 006), não o secrets.

- **`auth.py` tem um núcleo PURO** (`resolver_acesso`, `paginas_do_role`,
  `validar_edicao_usuarios`) testável sem Streamlit nem Supabase, e uma casca que
  fala com `st.user`. Estados: `AUTORIZADO` / `INATIVO` / `NAO_AUTORIZADO` /
  `INDISPONIVEL`, cada um com sua tela (sempre mostrando o e-mail logado e um
  botão Sair — o caso comum é ter entrado com a conta Google errada e ficar preso
  ao cookie).
- **Sem auto-cadastro.** E-mail fora da tabela vê "peça acesso ao administrador"
  e **nada é escrito no banco**. O formulário da seção Usuários é a única entrada.
- **Fail-closed com break-glass.** Se a allowlist não puder ser lida
  (`fonte_ok=False`), ninguém entra — exceto os e-mails de
  `st.secrets["acesso"]["admins"]`, que passam antes de qualquer consulta. Essa
  lista é SOBERANA: tirar alguém dela faz parte de revogar o acesso. Dentro de uma
  sessão já autorizada há fail-soft (usa o último acesso conhecido), porque a
  5_Configuracoes chama `st.cache_data.clear()` em vários pontos e um piscar do
  Supabase logo após um "Salvar" expulsaria o próprio admin no meio da edição.
- **Cache da allowlist inteira** (`@st.cache_data(ttl=300)`), não por e-mail: são
  poucas linhas, o `cache_data` é global entre sessões (1 query/5 min para o app
  todo) e a invalidação vira global — `invalidar_cache_usuarios()` ao salvar faz
  o próximo rerun de QUALQUER sessão ler o estado novo, sem esperar o TTL. Use-a,
  nunca o `st.cache_data.clear()` global (levaria o cache de dados de 1h junto).
- **`PAGINAS_POR_ROLE` mora aqui**, e `paginas_do_role()` devolve tupla VAZIA para
  role desconhecido — nunca `None`. O `.get()` que existia no app.py devolvia
  `None` para role fora do mapa, e `None` significa "libera tudo".
- **A tupla de identidade é `(nome, email, role)`** — o 2º elemento é o E-MAIL
  (antes era o `username` do streamlit-authenticator). É ele que vai para
  `atualizado_por`/`congelada_por`/`criado_por` em todas as escritas.
- **Por que não `auth.users` do Supabase:** o app conecta com a `service_key`
  (ignora RLS) e autoriza em Python, então o benefício do GoTrue não seria usado;
  o schema `auth` não é exposto no PostgREST (exigiria a Admin API); e o GoTrue
  não guarda perfil — a doc do próprio Supabase manda criar uma tabela
  companheira, ou seja, `app.usuario` existiria de todo jeito. Ver `docs/decisoes.md`.

## Página de Configuração (5_Configuracoes.py)

**Admin only** — `auth.exigir_admin()` no topo da página.

Organizada pela **decisão do gestor**, não pelo formato do widget. Sete seções num
`st.segmented_control`; **só a seção ativa é executada** (`if/elif`, como na
4_Pedidos — com `st.tabs` todas as abas rodavam a cada rerun, incluindo o
crescimento observado e a gravação de `state` OAuth). A seção fica espelhada em
`?secao=<slug>` (deep-link); o retorno do OAuth abre em Integrações. Sub-abas por
`st.pills` só em Comercial e em Colégios e Crescimento — máximo 2 níveis.
Navegação sempre por `_seletor()`: os dois widgets permitem desmarcar, e ele
devolve a última escolha em vez de deixar a tela sem dono.

| Seção (`slug`) | Pergunta do gestor | Parâmetros |
|---|---|---|
| **Comercial** (`comercial`) | Qual a meta do mês e quem responde por ela? | `daily.metas_mensais` · `daily.vendedores_loja` |
| **Reposição de Loja** (`reposicao`) | A loja está abastecida demais/de menos? | Alvo: `reposicao.exposicao_minima`, `cobertura_dias_alta/baixa`, `nivel_servico_default`, `recolher_horizonte_dias` · `logistica.dias_analise_giro` · Prazo e espaço: `reposicao.lojas`, `reposicao.capacidade_gaveta` · Sortimento: `reposicao.sortimento` |
| **Produção** (`producao`) | A fábrica vai produzir demais/de menos? | `demanda.nivel_servico_alta/baixa`, `variacao_demanda`, `janela_alta` · `planejamento.lead_time_semanas`, `periodo_historico_*` · Avançado: `fabrica.cobertura_meses`, `fabrica.correcao_manual` · rodadas: só leitura + link p/ o Simulador |
| **Colégios e Crescimento** (`colegios`) | Quanto cada colégio vai crescer? | Regras gerais: `demanda.crescimento_observado_ativo`, `fabrica.crescimento_pct`, `demanda.aplicar_crescimento_fabrica`, `reposicao.aplicar_crescimento` · Por colégio / Por série: `colegios` · Nomes e segmentos: `colegios_alias`, `grupo_segmento` |
| **Integrações** (`integracoes`) | Bling e Olist estão prontos para emitir? | `app.integracao` (fora de `app.parametros`) |
| **Usuários** (`usuarios`) | Quem entra e o que vê? | `app.usuario` |
| **Sistema** (`sistema`) | Está no ar? De onde vêm os IDs? | `daily.status_ids` (Mapeamento do Bling) · recarga · backup |

- **Cada parâmetro tem UM endereço.** Tudo de crescimento mora em *Colégios e
  Crescimento*, na ordem da cascata de `taxa_crescimento_efetiva` (do geral ao
  específico) — antes estava em seis lugares e `crescimento_observado_ativo` não
  tinha tela. Reposição e Produção só apontam para lá.
- **Cada bloco tem o seu Salvar** (formulários de parâmetros fecham em
  `_salvar_secao()` = `validar_config` + `salvar_parametros` + `carregar_config.clear()`).
  Todos gravam o MESMO blob (`app.parametros`): o que a seção não edita trafega de
  volta intacto. Edição não salva se perde ao trocar de seção — é o preço de não
  executar as seções ocultas.
- **Colégios: só vira override o que foi DIGITADO** (`etl/config_edicao.py`, puro e
  testado). *Por colégio*: célula vazia = segue a regra geral; preenchida = decisão
  fixa. *Por série*: a célula já vem com o que o motor aplica; só o que DIFERE do
  "Sem ajuste" vira ajuste. Na cascata, a simples presença de `taxa_crescimento`
  vence o medido — a tela antiga gravava o default (1,0) em TODOS os colégios e
  teria desligado o crescimento observado no primeiro "Salvar".
- **A matriz por série pergunta ao motor** (`taxa_crescimento_efetiva` sem o
  `crescimento_grupos` do colégio) em vez de reimplementar a cascata: é o que
  garante que o número na tela é o aplicado. Multiplicadores em 2 casas, as mesmas
  do editor — ele TRUNCA a exibição na precisão do `step`.
- **Uma alta só**: a Reposição usa a `demanda.janela_alta` da Produção (*Pico de
  vendas*). A antiga *Temporada da loja* (`vm.inicio_alta/fim_alta`) saiu com o VM.
- **Exceções por SKU não têm mais tela** (out/2026 — funcionalidade não usada; a
  coluna `correcao_manual` tinha dois significados: peças no PCP, fator no VM). Os
  motores ainda leem `excecoes_sku` (vazio = sem efeito) e a chave segue em
  `CHAVES_PARAMETROS`.
- **Metas Mensais / Vendedores por Loja** (Comercial): pills de Ano +
  `segmented_control` de Loja, grade 12 meses × 6 colunas com "Realizado ano
  anterior" read-only, atalhos *Propor* / *Copiar* / *Replicar* e preview de sessão;
  atribuição de vendedores com vigência mensal e prévia do rateio.
- **Integrações**: um card por plataforma. Sem conexão, as credenciais OAuth vêm
  primeiro (setup); conectado, sobem Conexão e *Dados do pedido* e as credenciais
  ficam atrás de um interruptor. Tudo via `pedidos/integracoes/repositorio.py`.
- **Usuários**: formulário **➕ Adicionar usuário** (única porta de entrada) +
  `data_editor` `num_rows="fixed"`; `auth.validar_edicao_usuarios` barra o lockout.

O `config.yaml` do git NÃO é escrito pela UI — é só a fonte dos defaults (Categoria A).
Falha no Supabase → erro na tela, nada é salvo.

## Alterar e cancelar pedido já emitido (pedidos/emissor.py + pedidos/revisoes.py)

Depois de emitido o pedido ainda pode ser **alterado** ou **cancelado** pela
4_Pedidos, e o app **sobrepõe** o Bling e o Olist. Spec e porquês:
`docs/requisitos/alteracao-pos-emissao.md` e `docs/decisoes.md` (2026-10).

- **O filtro é o status nativo de cada ERP**, e só ele: compra "Em aberto" no
  Bling (`situacao.valor == 0`) e venda "Aberta" no Olist (`situacao == 0`) —
  `emissor.avaliar_abertura`. Não crie outra trava por cima (prazo, status nosso).
- **Estados:** estado emitido → `EM_ALTERACAO` (repouso EDITÁVEL) →
  `ALTERACAO_PRONTA` (digitação concluída, itens TRAVADOS — o PRONTO do
  pós-emissão, DDL 009) → `ALTERACAO_ENVIANDO` → estado emitido; estado emitido →
  `CANCELAMENTO_ENVIANDO` → `CANCELADO`. "Estado emitido" é DERIVADO por
  `estados.estado_emitido(pedido)` (`EMITIDO` se há `olist_id`, senão
  `COMPRA_EMITIDA`) — nunca grave o estado de origem. **Não reuse `RASCUNHO`**
  para o pós-emissão: ele significa "não existe nos ERPs" e libera cancelar
  pedido e rodada.
- **O envio SÓ sai de `ALTERACAO_PRONTA`** (`emissor.enviar_alteracao` recusa
  EM_ALTERACAO). Falha antes de tocar ERP volta a PRONTA (a origem); "Voltar a
  editar" do lock vai a EM_ALTERACAO. Descartar só de EM_ALTERACAO (reescreve
  itens, que em PRONTA estão travados) — reabra antes. `estados.em_alteracao()`
  cobre os dois repousos: use-o onde a pergunta é "há versão pendente contra a
  linha de base" (tela, KPI), não `== EM_ALTERACAO`.
- **Reabrir pedido cancelado** (`CANCELADO → RASCUNHO`): só pedido que NUNCA foi
  aos ERPs (sem `bling_id`/`olist_id`) numa rodada `ABERTA` —
  `estados.impedimentos_reabrir`, imposta por `repositorio.reabrir_cancelado`.
  `transicionar_pedido` genérico RECUSA sair de CANCELADO (nenhum botão pula a
  guarda). Cancelado nos ERPs é registro: o grupo volta numa próxima rodada.
  Rodada cancelada libera novo congelamento — reabrir ali duplicaria o grupo.
- **`quantidade_final` deixou de ser sempre "o que está nos ERPs".** Em
  `EM_ALTERACAO` é rascunho não enviado. O emitido é a **linha de base**:
  última revisão concluída em `app.pedido_compra_revisao` (DDL 008),
  `revisoes.linha_de_base`. Quem precisar do comprometido (on-order) lê de lá.
- **`pedidos/revisoes.py` é PURO** e responde três perguntas diferentes — não
  as confunda: `linha_de_base` (o que está nos ERPs), `confirmada_no_erp` (o
  que AQUELE ERP recebeu por último) e `envio_parcial` (os dois em versões
  diferentes). A detecção de edição manual compara com `confirmada_no_erp`,
  não com a linha de base — senão o nosso próprio envio parcial pareceria
  edição feita no ERP.
- **Olist primeiro, Bling depois** (o inverso da emissão): é o lado da fábrica;
  se ele recusar, nada mudou em lugar nenhum. Tudo o que pode falhar sem tocar
  ERP (filtro, divergência, tokens, payloads, SKU→id) roda ANTES do 1º PUT.
- **Falha depois de tocar um ERP → fica no lock e a tela oferece "Concluir"**
  (reexecuta; PUT/PATCH são idempotentes). É o oposto do "Destravar" da
  emissão, que avisa de duplicata — por isso `enviando_alteracao()` é separado
  de `emitindo()`. Falha antes de tocar → rollback e a revisão órfã é removida.
- **Edição feita direto no ERP não bloqueia:** levanta `DivergenciaNoErp` (uma
  pergunta, não um erro — sem evento de falha), a tela mostra a diferença e o
  envio só segue com `sobrepor=True`.
- **O PUT do Bling substitui o pedido inteiro.** `bling.montar_payload_alteracao_compra`
  devolve o que precisa sobreviver: `numero` (sem ele o Bling renumera e o
  `numeroOrdemCompra` do Olist fica órfão), `data`, parcelas (mesmas
  datas, valores refeitos pelo total novo) e frete/desconto/categoria lançados
  lá. A **situação não vai no PUT**: o Bling devolve `situacao.id = 0` na
  maioria das compras (só o `valor` vem preenchido) — decida sempre pelo
  `situacao.valor`, nunca pelo id. No Olist os itens têm endpoint próprio (`PUT /pedidos/{id}/itens`) e
  `olist.montar_itens_venda` é a MESMA função do POST da emissão.
- **Cancelar muda a situação, não exclui**; `bling_id`/`olist_id` ficam como
  trilha. No Bling o PATCH pede o ID da situação no módulo (por conta —
  `situacao_cancelado_id`, selectbox em Integrações) e o app confere com um GET
  que ficou de fato Cancelado. "Já cancelado no ERP" conta como feito.
- **Revisão 1 nasce na emissão, em melhor esforço** (`_registrar_revisao_emissao`
  nunca derruba a emissão) e, se faltar, é reconstruída em
  `repositorio.abrir_alteracao` — fora de RASCUNHO/EM_ALTERACAO os itens estão
  travados, então são o que foi emitido.
- **Item já emitido não se remove numa alteração** (nem o manual): zera-se.
- **Lote com ERP = `_rodar_lote_erp`** (4_Pedidos; compra, venda, marcadores e
  envio de alteração): desenha num contêiner da largura da seção (`_area_lote`,
  FORA do popover que só confirma) título "i de N — pedido · ~tempo restante",
  barra, a etapa atual numa linha que se reescreve (o `progresso` do emissor) e
  uma linha por pedido; `dormir` injetado mostra a pausa do rate limit do Olist.
  O resultado fica na tabela "Último lote" (`pc_lote_resultado`) até "Dispensar".
  `fn(row, etapa, dormir)` → (True | False | `PULADO`, msg). Passe
  `expanded=True` em todo `st.status.update` — sem ele a caixa recolhe. Sem
  botão de parar no meio (decisão do Diogo). Lotes só de banco (aprovar,
  reabrir, cancelar, marcar pronta) seguem no `_executar_lote` simples.
- **Lote:** "Abrir alteração (n)" (`emissor.abrir_alteracao_verificada`:
  confere o status nativo nos ERPs ANTES de abrir; fora de aberto = pulado),
  "Alteração pronta (n)" e "Enviar aos ERPs (n)" (motivo opcional
  comum). "Reenviar sem mudar quantidades" (`marcar_alteracao_pronta(
  sem_diferenca=True)`) é a ÚNICA porta para alteração sem diferença — a trava
  mora no repositório; o envio confia na Alteração pronta. O lote NUNCA passa `sobrepor=True`: `DivergenciaNoErp` pula o pedido
  para o modo de um pedido. Motivo da alteração é opcional; o do cancelamento não.
- **Tela:** "Verificar nos ERPs" é sob demanda (chamada de API; o Olist tem 60
  req/min) e mora na bolsa do `_memo`. Com dois "R$" na mesma linha de markdown
  os cifrões precisam ser escapados (`\$`) — senão viram um bloco LaTeX.
- **Validado contra os ERPs reais em 09/10/2026** (DDL 008 aplicado; resultado
  na spec, §9). Sem o DDL a tela funciona em leitura/emissão e o pós-emissão
  responde `MigracaoPendente`. O token do Bling NÃO tem o escopo de Situações
  (`GET /situacoes/modulos` → 403): por isso "Testar conexão" do Bling falha e
  o seletor "Situação de cancelado" cai no campo de texto (valor da conta: 34).

---

## Não faça sem perguntar
- Alterar `config.yaml` manualmente (use a página de Configurações, ou pergunte ao usuário)
- Alterar a estrutura de retorno de `loader.py::carregar_dados()` (quebra todas as páginas)
- Renomear colunas dos DataFrames
- Adicionar dependências ao `requirements.txt`
- Escrever no Supabase fora das portas: `pedidos/repositorio.py` (pedidos), `pedidos/integracoes/repositorio.py` (integrações/tokens), `transferencias/repositorio.py` (transferências), `premiacao/repositorio.py` (premiação), `etl/config_store.py` (parâmetros) e `auth_store.py` (usuários/allowlist); o schema `public` é read-only SEMPRE
- Alterar o DDL do schema `app` sem criar um novo arquivo numerado em `docs/sql/` (migrations versionadas; aplicadas por `python scripts/migrar.py aplicar`, que registra no ledger `app.schema_migrations`)

---

## Dependências (requirements.txt)
```
streamlit
pandas
openpyxl
pyyaml
plotly
postgrest
Authlib
```

`openpyxl` continua porque `scripts/exportar_estoque_alvo.py` exporta `data/Estoque_Alvo.xlsx`.

---

## Testes (`tests/`)
Suíte `pytest` focada no **motor de demanda/PCP** (`etl/demanda.py`), nos utilitários, no **padrão de tabelas** (`tests/test_ui_tabelas.py` — altura por tipo, arredondamento antes de exibir, formatadores pt-BR) e na **paginação paralela** do `loader.py` (`tests/test_loader_paginacao.py` — planejamento de páginas, montagem a partir de lotes fora de ordem, filtro simétrico count/página, retry e cauda, com fake do cliente PostgREST), nas **regras de escrita dos Colégios e da Reposição** (`tests/test_config_edicao.py` — salvar sem editar não grava override; limpar a célula remove; gavetas vazio ≠ zero; toda loja sai com chave no sortimento), na **Reposição de Loja** (`tests/test_reposicao.py` — regras puras e orquestrador com as fixtures `config_reposicao`/`dados_reposicao`, sempre com `data_hoje` fixa: institucional fora da loja, gavetas, rateio com Σ Separar ≤ CD, excesso; `tests/test_relatorio_separacao.py`), no **Comercial/metas** (`etl/metas.py` puro + `etl/daily.py` com competência fixa via fixtures `config_daily`/`dados_daily` do conftest — o default é o mês corrente, que não serviria para teste determinístico), no **domínio de pedidos** (`pedidos/` — builder, estados, grade e catálogo puros (`tests/test_pedidos_grade.py`: ordem dos tamanhos, volta da grade por id, célula nova → SKU); repositório testado com fake do gateway `_inserir/_atualizar/_selecionar/_deletar`, sem Supabase) e nas **integrações/emissão** (`pedidos/integracoes/` + `emissor.py` — payloads puros, OAuth e clientes HTTP com fake injetável, emissor com repo+cliente fakes; zero rede), incluindo o **pós-emissão** (`tests/test_pedidos_revisoes.py` — linha de base e envio parcial; em `tests/test_emissor.py`, o filtro de "em aberto", a divergência com o ERP, envio feliz / falha antes / falha depois / concluir, e o cancelamento). Sem Supabase/secrets. Instalar dev deps com `uv pip install -r requirements-dev.txt` (o venv usa **uv**, não pip) e rodar `pytest` na raiz. `tests/conftest.py` monta `config` e `dados` sintéticos; o determinismo vem de ancorar as altas em `now()` de forma constante e desligar o crescimento (ver docstring do conftest). Os fakes reusam os `RepoFake` de `test_pedidos_repositorio`/`test_integracoes_repositorio` e o `HttpFake` de `test_integracoes_payloads`. Ao mexer no motor, rode a suíte e atualize os testes junto.

---

## Secrets esperados (streamlit/secrets.toml)
```toml
# Supabase (Project Settings → API)
[supabase]
url = "https://<PROJECT_REF>.supabase.co"
service_key = "<SERVICE_ROLE_KEY>"
schema = "public"
schema_app = "app"   # schema gravável (pedidos de compra) — requer DDL aplicado + schema exposto na Data API

# Autenticação — login Google (OIDC nativo do Streamlit)
# App em console.cloud.google.com → Credentials → OAuth client ID → Web application.
# O redirect_uri TEM de terminar em /oauth2callback e estar cadastrado lá.
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"  # Cloud: https://<app>.streamlit.app/oauth2callback
cookie_secret = "<32+ BYTES ALEATÓRIOS>"               # fixo: trocar desloga todo mundo

[auth.google]
client_id = "<...apps.googleusercontent.com>"
client_secret = "<GOCSPX-...>"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

# Break-glass: entra como admin mesmo com o Supabase fora. Lista SOBERANA —
# tirar alguém daqui faz parte de revogar o acesso.
[acesso]
admins = ["<email-do-admin>"]
```

**Migrações (`scripts/migrar.py`) NÃO usam secrets.toml.** O Personal Access Token
que aplica DDL é lido de `SUPABASE_ACCESS_TOKEN` — do **arquivo `.env` na raiz**
(git-ignored; `cp .env.example .env` e preencha) ou do ambiente (a env do sistema
vence). Fica fora do runtime do app — o dashboard só carrega a `service_key`
CRUD-only, e nada lê o `.env` além do script. O project ref sai de
`SUPABASE_PROJECT_REF` ou é extraído de `[supabase].url`. Nunca ponha o PAT no
secrets.toml: ele iria para o app e ampliaria o raio de dano (pode `DROP TABLE`).
