# Log de Decisões

Registro cronológico das decisões de arquitetura, metodologia e negócio — o
"porquê" de cada escolha. Formato leve inspirado em ADR (Architecture Decision
Records). Adicione no topo as mais recentes.

> Datas em AAAA-MM. Marque decisões revertidas com ~~tachado~~ e um ponteiro para a
> que a substituiu.

---

## 2026-12 · Premiação variável: plano por mês, cálculo único e folha congelada
Página Premiação (spec `docs/requisitos/premiacao-variavel.md`, DDL 017). O plano vale por competência × loja ×
função e só se liga à meta pelo nível atingido. **Por quê:** a política muda todo mês (sazonalidade, testes) e
mudar o prêmio não pode mexer na meta, nem o contrário.
- **Folha gravada inteira numa linha**, e não em cabeçalho + itens: sem transação no PostgREST, uma queda no meio
  deixaria meia folha. O trigger impede mudar plano, equipe ou ajuste de mês fechado; pago não reabre.
- **Tabelas próprias, não `app.parametros`:** Configurações regrava o bloco todo a partir de um cache de 5 min.
- **Acesso por marca na pessoa, fora do perfil:** o perfil admin é amplo demais para isso.
  Provisório até a revisão dos perfis (entrega 3).
- **Dezembro (decisão do Diogo):** meta igual para Júnior e Pleno, cargo só muda o percentual; supervisor ganha pela
  loja (percentual menor sem a Prata) e mantém a cota de venda; bônus proporcional aos dias de loja.
- **Valores e nomes ficam só no banco:** o repositório é público. Testes e documentos usam números fictícios.
- **Encomendas saiu da meta do vendedor** também no Daily: terá plano e visão próprios. Antes somava sem aviso.

## 2026-12 · Daily: corrigir no Bling o estoque da venda na loja errada
Venda de Natal digitada em Mossoró baixa o depósito de Mossoró. Conferido no caso de 14/12:
quase todo produto que Mossoró nunca vende ficou negativo exatamente no que foi vendido. O
faturamento segue só na leitura do Daily, mas **o estoque é corrigido de verdade, conte ou não
a venda para a meta**: é físico, e a Reposição de Loja decide em cima dele.

- **É um AJUSTE das Transferências** (saída na loja certa, entrada na registrada), pelo mesmo
  lançador: retomável, sem reenvio do que ficou em dúvida, observação própria no Bling.
- **Um pedido só é corrigido uma vez:** unique em `app.venda_ajuste_estoque` (DDL 015).
- **Mora numa aba do Daily ("Vendas a conferir", só admin), não no meio dos números.** A 1ª
  versão punha aviso, botão, chave e duas tabelas dentro de Metas e confundia: o Daily é
  leitura, isto é decisão. No acompanhamento fica UMA linha com "Resolver"; na aba, um caso
  por vez: decidir → corrigir → resolvido. Transferências foi avaliada e perdeu: a decisão é
  comercial e tiraria o gestor do Daily.
- **A escolha é pedido a pedido:** o que for desmarcado continua a conferir. "Está certo" e
  "Vendedor errado" podem ser desfeitos em Resolvidas.
- **Um clique abre a conferência, outro lança.** Lançamento não se apaga, e parte pode já ter
  sido corrigida à mão: produto que a loja não vende e não está negativo lá vem desmarcado.
- **Não se troca a loja do pedido no Bling:** mexe em nota e parcelas e movimentaria o
  estoque de novo. "Vendedor errado" não tem correção: a loja, e portanto o estoque, está certa.
- Depois de corrigido, a decisão não pode mais ser desfeita no Daily (o estoque ficaria trocado).

## 2026-12 · Regras de reposição saem do código para a tela
Reserva por tamanho, número de altas da sobra, fechar atado por loja e "Tudo do CD" (colégio × loja) viraram parâmetros
em Configurações → Reposição de Loja. "Tudo do CD" para na mesma conta do recolhimento: ao pé da letra, o DRM que a
T-0008 devolve seria mandado de volta no lote seguinte. Travas do Bling e ordem das etapas seguem fixas, de propósito.

## 2026-12 · Fechar atado vale mais que o limite de peças da loja
A T-0010 encheu Mossoró até 1.500 e, sem espaço para arredondar, 31 de 52 SKUs saíram com atado quebrado. O limite é
uma estimativa e abrir atado custa trabalho ao CD: o arredondamento agora pode passar do limite (nunca do que a loja
vende numa alta). Loja já cheia continua sem receber nada.

## 2026-12 · Recolhimento guarda uma alta inteira na loja
Pedido do Diogo ao ver a T-0008. A sobra era medida só pelos próximos 120 dias: em 29/12 faltava dezembro, e entre
março e julho a janela não veria a alta e recolheria o que ela vende. Agora também fica uma alta inteira com segurança, a
projetada ou a melhor das duas últimas. No mesmo dia, a sugestão caiu de 679 para 396 peças em Natal (já com a reserva abaixo).
Fica também 1 peça de cada tamanho, mesmo sem venda, como reserva caso apareça procura.

## 2026-12 · Revisão de estoque: a lista se monta sozinha e só a diferença vai ao Bling
A T-0005 e a T-0009 saíram com 41 SKUs a menos que o pedido (163 peças) e nada cobrava a conferência do CD.
- **Lista calculada das transferências, só a contagem é gravada.** Gravar cada divergência exigiria carga
  retroativa e um segundo lugar para manter em dia.
- **Diferença, não balanço**: o balanço apagaria as vendas entre a contagem e o lançamento.
- **Bling mais paciente** (29/12): a T-0010 parou em 12 de 52 SKUs por 429 com 6 s de espera. O limite é da conta,
  dividido com a pipeline; agora são 0,4 s entre envios e até ~25 s insistindo (429 garante que não lançou).
- **Liberada em 30/12**: DDL 016 aplicado e teste real de 1 peça no CD (SES019SSIEDF-G, 16 → 17 → 16).
- **A folha traz só o tamanho que falhou** (Diogo, 30/12). O modelo inteiro pegaria troca de tamanho no mesmo nicho,
  mas deixaria a folha maior.
- **Fora da aba Divergências**: lá a decisão desfaz lançamento feito no destino, e estas peças nunca foram lançadas.
Spec: `docs/requisitos/transferencias.md`, entrega 4.

## 2026-12 · Reposição e Transferências revistas a partir do processo
As telas nasceram parte a parte; o Diogo pediu o processo de negócio antes de mais melhorias. **Decisões dele:**
dias de envio e lote mínimo por loja, configuráveis (hoje: Natal de segunda a sábado, sem mínimo por ser perto;
Mossoró terça e sexta, 100 peças); o supervisor do CD aprova, uma vez só, e o resto é autonomia do CD; a loja
conta e despacha o recolhimento e o CD recebe; o Bling é lançado quando o **carro sai**; a loja avisa que recebeu e
só confere se quiser.
- **Mínimo e dias orientam, não bloqueiam.** O piso da cobertura continua sendo o da fase.
- **O espaço só é liberado quando o recolhimento sai da loja.** Substitui a chave "Contar com o recolhimento":
  em 29/12 a tela dizia 1.099 peças em Mossoró com 450 ainda na prateleira (eram 1.549, acima do limite).
- **Um lote é de uma loja**, escolhida no topo; gerar mostra o resumo antes. A Logística deixou de imprimir a
  separação: papel sem transferência não reserva nada e permitia separar a mesma peça duas vezes.
- **`app.usuario.local`** (DDL 014) diz onde a pessoa trabalha: a loja só vê e recebe o que é dela.
- **Próxima entrega:** aba Revisão de estoque (diferença no recebimento, peça não achada, saldo negativo →
  contagem → correção). Uma diferença, uma correção; o Hub lança só a DIFERENÇA, nunca o balanço do Bling, que
  apagaria uma venda feita entre a contagem e o lançamento.

## 2026-12 · Mossoró: a loja inteira é uma gaveta de 1.500 peças
Mossoró não tem gavetas, então não tinha limite: a cobertura de 15 dias levaria a loja a 1.822 peças e "encher"
não fazia nada lá. **Decisão (Diogo):** cabem 1.500 peças na loja toda (`capacidade_pecas`). Encher reparte o espaço
para todos os tamanhos durarem o mesmo tempo, em atados; a cobertura não passa do limite e avisa o que não coube.
~~O que está para recolher ocupa lugar até alguém dizer o contrário (chave na tela)~~ (ver acima): em 28/12 eram 734 de 1.236
peças, e contar com esse espaço sem recolher lotaria a loja. Enche-se **uma loja por vez**: duas juntas
disputariam a mesma sobra do CD, e a primeira do cadastro levaria tudo.
**As 1.500 são só fardamento (Diogo, 28/12):** tênis tem limite próprio (100 pares) e meia, cueca e papelaria não
contam. Só fardamento se recolhe. Antes, produto sem colégio era lido como um colégio chamado "nan", que loja nenhuma
atende, e por isso 251 meias, tênis e cadernos apareciam para recolher em Mossoró.
O lote e o recolhimento são **duas transferências**, cada uma com seu papel; o do recolhimento diz de onde sai.

## 2026-12 · Cada transferência diz como foi calculada
Pedido do Diogo, para saber o que foi pensado em cada envio. A lista e a transferência aberta mostram os dias de
cobertura, a entrega somada e se era para encher a loja; no recolhimento, o horizonte da sobra. Vale o que foi usado
no dia: mudar as Configurações depois não altera o texto.

## 2026-12 · Venda lida pela metade sai da conta
Um item chegou sem o pedido (gravado durante a leitura), ficou sem data e parou a Logística e o Simulador. O loader
descarta item sem data; a venda entra inteira na leitura seguinte.

## 2026-12 · Reposição com dois objetivos: cobrir dias ou encher gavetas
O 1º lote de Natal não encheu as gavetas: a meta era 4 dias de venda e a gaveta só entrava como limite.
**Decisão (Diogo):** escolher o objetivo por lote. É um motor só com duas metas, para os números não divergirem.
Aumentar a cobertura não bastava: a 15 dias 18 de 54 gavetas passavam de 80%; enchendo, 25, com o CD como limite.
Encher nunca tira a cobertura de outra loja nem passa do que a loja vende na alta. Espaço de SKU com saldo
negativo fica guardado.


## 2026-12 · Daily: venda na loja errada, meta de hoje e situação por loja
**O caso:** na tarde de 14/12/2026, 23 pedidos (R$ 9.103) de seis vendedoras de Natal
saíram no Bling como Mossoró. Mossoró aparecia com Diamante batido e Natal ficava sem a
venda. Houve caso parecido em 12/05/2026.

**Decisão do Diogo:** a venda registrada errado **aparece no painel, mas não conta** para
a meta da loja nem dos vendedores. Uma chave na tela (`conta_na_meta`, desligada por
padrão) permite contar, por decisão gerencial. **Por que não corrigir no Bling:** os
pedidos já têm nota e parcelas; a correção é só de leitura do Daily. **Por que o app não
corrige sozinho:** pode ser a loja ou o vendedor que está errado. Os pedidos de Natal em nome
do Marcos (supervisor de Mossoró, que também vende e tem meta) são de Natal com o vendedor
errado: contam para a loja e para nenhum vendedor. O app avisa ("Erro provável" com 2+
vendedores no mesmo dia) e o admin responde: loja errada, vendedor errado ou está certo.
A Reposição de Loja ainda lê a loja do Bling.

**Também mudou:** seção *Meta de hoje* no topo; situação de cada loja sob os KPIs (o total
dizia "fecharia em Prata" com Natal abaixo); o dia fecha 30 min após o fechamento (17h; sábado
16h, horário novo desde 16/12); hora local em vez da do servidor (UTC no Cloud); nível e linhas
de meta do histórico só em mês com meta cadastrada; "PA na prática" em três grupos que somam 100.

- **Card do vendedor com fundo pastel pelo ritmo** (azul 💎, amarelo 🥇, cinza 🥈, rosado
  abaixo da Prata; neutro se parado ou sem meta). Segue o RITMO, não o nível já batido; em
  mês fechado, o nível em que fechou. Tons claros porque no aperto a maioria fica abaixo
  da Prata, e o emoji com o texto continua (cor nunca é o único sinal). É CSS porque o
  `st.container` não tem cor de fundo; se um upgrade do Streamlit mudar as classes, o card
  só volta a ser branco.

## 2026-12 · Transferências entre depósitos no Hub
A tela de transferência em lote do Bling é ruim, e o Hub já sabia o que mandar mas esquecia assim que
imprimia. **Decisão (Diogo):** a fila Separar vira uma transferência salva (rascunho → separação →
conferida → finalizada), e o Hub fará o lançamento no Bling quando o **CD** finalizar; o ok da loja é
só gestão interna. A API não tem transferência: são dois lançamentos por SKU, que não se apagam e não são
idempotentes. Por isso cada um é anotado antes do envio, e resposta perdida vira pergunta, nunca reenvio.
**Quem envia é o Streamlit**, não uma função no Supabase: a conexão já vive ali, e dois sistemas
disputariam a renovação do token; em troca, a tela fica aberta durante o envio. **A
transferência aberta reserva a peça:** sem isso, gerar duas no mesmo dia prometeria o mesmo estoque.
**A reserva dura 90 min depois de finalizar**, até o espelho refletir o movimento.
**Loja confere no papel (Diogo):** folha impressa na mesma ordem da tela, baixa no computador. A tela grava cada
célula na hora (saiu o "Só salvar", que perdia o digitado ao trocar de transferência) e o lançamento foi para
uma janela: em linha, a barra ficava fora da área visível e parecia travado.

**Divergência no recebimento:** a loja só sinaliza e outra pessoa decide; o ajuste é uma transferência comum
ligada à original, então herda a conferência de saldo e a retomada sem código próprio. Perda só admin e
supervisor. Spec: `docs/requisitos/transferencias.md`.

## 2026-12 · Seletor com número no rótulo perde a escolha
O Streamlit guarda a escolha de `selectbox`/`segmented_control` pelo RÓTULO. Se ele leva contagem ou
status e isso muda, a escolha volta calada para a primeira opção: na tela de Transferências o operador
cairia em outra transferência; na Logística, trocar de loja marcava "Separar" com a tabela de Recolher.
O AppTest não pegou, só o navegador. **Regra:** a escolha mora em chave própria do `session_state` e o
widget é refeito quando o rótulo muda (`ui_seletor.seletor_com_contagem`).

## 2026-12 · Reposição arredonda para o atado do CD
O CD amarra as peças em atados de 5 (Diogo). Na fila de 22/12, 109 das 140 linhas saíam em peça
solta; com a regra são 63, com 99 peças a mais. **Só para cima e só quando cabe:** para baixo
criaria falta, e sempre para cima passaria do limite da arara nos modelos de Natal sem gaveta (a
maior parte das 63 que continuam soltas). O excedente não é estoque
perdido: antecipa a reposição dos próximos dias, então o SKU volta menos vezes à lista. O `Alvo`
continua sendo a necessidade da loja — o atado é regra de separação, não de demanda.

## 2026-12 · Colégio "Encerrando": como tirar um colégio de linha
O colégio LMN fechou e não havia como dizer isso ao Hub. **Desativar no Bling logo de cara é o
passo errado:** produto inativo some do loader, então as peças que ainda estão na loja deixam de
aparecer em "Recolher" — somem da tela, não da prateleira. **Decisão (Diogo):** uma situação por
colégio, `colegios[COL].encerrando`, em Configurações → Colégios e Crescimento → Por colégio.
Marcado, o colégio sai da projeção de demanda (Produção e Reposição de uma vez), do sortimento de
toda loja e do mapa de gavetas; o estoque da loja vira "Recolher" com motivo próprio. O painel
mostra o que falta (lojas, CD, saldo negativo, pedidos no Hub) e só com o estoque zerado diz que
já pode desativar no Bling. **O SKU sai da projeção em vez de ficar com demanda zero** porque a
política order-up-to pediria produção para cobrir saldo negativo ou backlog. **Pedidos não travam
o veredito:** pedido emitido e já recebido fica EMITIDO para sempre no Hub. **Por colégio, não por
modelo** — é o caso que existe; produto avulso segue sendo desativado na fonte.

## 2026-12 · Reposição: mapa de gavetas pelo perfil da alta
A gaveta é espaço de armazenamento, então **quem a ocupa não depende do CD nem do mês**
(decisão do Diogo). O dono da vaga sai da venda prevista da ALTA na loja e vale o ano todo; o
alvo do dia só decide quanto vai dentro. **Descartado na mesma semana:** distribuir pela venda
dos próximos dias com preferência de 20% a quem já estava — a simulação trocava dezenas de donos
entre dezembro e fevereiro. Os dados sustentam o perfil fixo: 38 dos 40 modelos mais vendidos em
Natal se repetem entre as duas últimas altas. **Uma vaga por modelo** (53 modelos, 80% da venda
da alta × 33 e 65% com várias vagas para os campeões). **Outras decisões do Diogo:** Natal tem 46
gavetas; Mossoró não tem (nichos + estoque de fundo) e fica sem teto até a fase 2;
Calça/Camiseta/Polo/Vestido na gaveta inteira, Calção/Short-Saia/Short/Regata/Legging/Maiô/
Sunga/Body em meia; **Moletom só na arara** (volumoso, pouco giro; limite provisório de 4 por
tamanho); arara de 2, até 3 se necessário. Capacidades da tabela do gaveteiro (Polo e Calça usam
o tecido que mais vende: 35).

## 2026-12 · Daily: ritmo por dia de loja, filtros coerentes e hora da venda no loader
Revisão da tela do Daily (Fase 1 de 4). **Bug de cálculo no uso principal:** o
"R$/dia nos dias restantes", a projeção e as retas do *Ritmo do mês* contavam dias
de CALENDÁRIO, mas a loja não abre domingo nem feriado (zero venda em 13 meses). Em
10/12/2026 a falta era dividida por 21 dias; dias de loja eram 15 — o R$/dia saía
**40% menor** que o necessário. **Correção:** calendário puro em `etl/metas.py`
(`calendario_da_loja`, `loja_aberta`, `dias_de_loja_no_mes`): domingo fechado,
feriados nacionais + 03/10 (RN) + Carnaval/Cinzas/Sexta Santa/Corpus Christi
(Páscoa calculada) + 24 e 31/12, e municipais SÓ na loja da cidade (Natal 21/11;
Mossoró 30/09 e 13/12). Todos conferidos contra as vendas de 2025-26. Com duas
lojas na tela, o feriado municipal vale meio dia. Sobrescrevível por
`daily.calendario` (`datas_abertas`/`datas_fechadas` para exceções pontuais), sem
tela por enquanto. **Decisões do Diogo:** sábado conta como dia inteiro (a loja
passa a abrir o dia todo a partir de 15/12/2026); vendedor que vender em outra loja
conta para a meta PESSOAL dele — "venda é venda" (já era o comportamento). Hoje
conta como dia decorrido (conservador: o R$/dia não conta com o que ainda entra
hoje); a Fase 3 pode fracionar o dia pela curva horária. A cota do vendedor
(fração de dias da janela) segue em dias de calendário — mudar mexeria em cota já
definida.

**Filtros:** (1) o Período subiu para o topo e o padrão é "Mês da competência" —
trocar o mês das metas deixava a análise em "Este mês"; (2) o histórico de
atingimento usava o realizado do COLÉGIO filtrado contra a meta da LOJA (todo mês
abaixo do Prata) — agora é sempre a loja inteira; (3) o bloco Colégios não recorta
pelo colégio (a ajuda dizia que sim): destaca o escolhido; (4) Em aberto / Em
andamento / Pronto p/ retirada são a fila de AGORA (não seguem o período) e
mostram quantos estão parados há mais de 30 dias — 23 dos 28 tinham mais de 90 dias
em dez/2026; (5) o aviso "sem atribuição" ignorava o filtro de loja. Histórico
diário: média e eixo só com dias de loja (o domingo zerado puxava a média ~10%),
eixo em categoria `dd/mm` e separadores pt-BR (`_pt`) nos gráficos do Daily. A
tabela de vendedores ganhou *Por dia*, *Projeção* e *Fecharia em* (já vinham do
ETL) e passou a ordenar pelo % da meta — cotas diferentes, o vendido favorecia a
cota maior.

**Hora da venda:** `pedidos.data` é só data, mas `created_at` é gravado pelo
webhook do Bling ~5 s depois do pedido (861 pedidos medidos) — confiável desde
mar/2026, com falhas em jul–ago/2026 (recargas); jan–fev/2026 é hora de recarga.
O loader passa a trazer `Criado Em` (hora local); regra de uso: só quando cai no
mesmo dia de `Data`. Pendência sugerida à pipeline: coluna própria com o
`event_date` do webhook, que recarga não sobrescreve.

**Fase 2 (feita):** (a) **cards por vendedor** ao lado da tabela
(`segmented_control` Cards × Tabela, mesma ordem): vendido com as vendas de cada
dia de loja em mini barras (`st.metric(chart_data=…)`), barra de % da meta Ouro,
semáforo da projeção (🟢 fecharia em Ouro/Diamante, 🟡 Prata, 🔴 abaixo — sempre
com o nível escrito), falta + R$/dia de loja para o próximo nível, PA e ticket
contra os da loja dele e os 3 colégios em que mais vende. Mês fechado mostra
"Fechou em". (b) **Colégio × vendedor** (expander): mapa de calor em que cada
linha soma 100% (onde está a venda de cada um) e o hover traz o índice vs equipe
(participação do colégio no vendedor ÷ na equipe). Ficou no nível do PEDIDO
(colégio dominante), não do item como previsto: é a mesma regra do bloco
Colégios, o erro é 1,1% do valor, e o item exigiria expor o mapa SKU→colégio do
ETL para a página. (c) **Histórico em dois painéis** (`make_subplots`, eixo X
compartilhado — nunca eixo duplo): faturamento em cima, peças embaixo,
empilhados por loja com cor FIXA pela ordem do cadastro (azul/laranja,
validados para daltonismo — desmarcar uma loja não repinta a outra); losango =
mesmo dia da semana no ano anterior (364 dias antes, mesmas lojas e colégio);
linha tracejada = meta Ouro do dia (meta ÷ dias de loja, só no mês da
competência e só sem filtro de colégio — recortada, a venda não é comparável à
meta); hover unificado com pedidos, ticket, PA e R$/peça do dia. Saiu o seletor
Faturamento/Peças.

**Armadilha:** texto markdown com dois "R$" na mesma linha vira LaTeX — nos cards
usa-se `_brl_md` (escapa o cifrão); `st.metric`/`st.progress` recebem `_brl`.

**Fase 3 (feita): vendas por horário.** A hora é `Hora Venda`
(`etl/daily.hora_da_venda`): o `Criado Em` só vale quando (1) cai no mesmo dia de
`Data` e (2) não faz parte de um LOTE — 4+ pedidos no mesmo minuto no espelho
inteiro (`LOTE_RECARGA_POR_MINUTO`). Só a regra (1) não bastava: em jan/2026, 625
pedidos "do mesmo dia" caíam em 27 minutos (até 95 no mesmo minuto) — recarga
feita no próprio dia. A loja nunca passou de 3 pedidos/minuto em 13 meses.
Cobertura: 100% desde mar/2026, salvo parte de jul–ago/2026; a tela avisa quando
o período tem venda sem hora. Na tela, dois quadros lado a lado:
(a) **um dia** (seletor com os dias do período) em barras por hora e loja, com o
**perfil** do mesmo dia da semana (8 últimas ocorrências) — em FRAÇÃO do dia, não
em R$: o valor absoluto comparava o sábado do pico com os 8 sábados da baixa e
dava "+150%" todo dia. Para hoje, projeta o fechamento (vendido ÷ fração que o
dia típico já fez até agora, só depois de 10% do dia) e mostra a meta Ouro do
dia; a hora "agora" é de America/Fortaleza (o Cloud roda em UTC). (b) **visão
geral**: dia da semana × hora (R$ médio por dia com venda) ou vendedor × hora
(total do período — escala e almoço). Os dois seguem lojas, período e colégio.
**Limitação conhecida:** o sábado passa a abrir o dia inteiro em 15/12/2026; até
haver sábados inteiros no histórico, o perfil do sábado ainda é o de meio
período e a projeção de sábado à tarde sai baixa.

**Fase 4 (feita): usos novos.** (a) **Reunião do dia** no topo (só no mês
corrente; loja inteira): ontem — o último dia de LOJA — contra a meta Ouro do
dia, os 3 destaques de ontem, quem está "a um dia bom" do próximo nível (falta
≤ média diária dele no mês) e, recolhido, quanto cada um precisa hoje.
(b) **Colégios × ano anterior**: mesmos dias da semana 52 semanas antes, até o
mesmo ponto do mês; colégio que vendeu lá e nada agora entra com −100% (escola
perdida?). Nova coluna pronta `ui_tabelas.col_variacao` (+12% / −8%).
(c) **PA na prática** (`daily.indicadores_pa`, puro e testado): % de pedidos de
1 peça e % que levou o CONJUNTO — peça de cima (Camiseta, Polo, Regata, Moletom)
E de baixo (Calça, Calção, Short-Saia, Short, Legging), pela super categoria
(`daily.CONJUNTO_PADRAO`, sobrescrevível por `daily.conjunto`). Medido mar–dez/
2026: 42% dos pedidos com 1 peça, 53% só com uma das metades. Nos cards (vendedor
× loja), na tabela e numa linha de leitura da loja. (d) **Fila com idade e
cliente**: tabela recolhida com Pronto p/ retirada primeiro (é o telefonema),
dias parado e nome do cliente. (e) **Produtos em falta na loja agora**: a fila
da Reposição de Loja (`processar_logistica`, cacheada por dia) filtrada em
estoque da loja ≤ 0 com venda prevista; separa "tem no CD" de "falta na rede";
saldo negativo vai à parte (é erro de estoque). Link para a Logística só para
quem tem a página (o `st.page_link` quebra se a página não está no menu).
(f) **Sábado em horário novo**: `metas.inicio_do_horario` (default
`{"sabado": "2026-12-15"}`, sobrescrevível em `daily.calendario.horario_mudou_em`)
— o perfil por hora só compara dias do mesmo horário e exige 2 deles; até lá
a tela avisa e não projeta.

**Interface (dez/2026, pedido do Diogo):** (1) filtros em UMA linha
(Competência · Lojas · Colégio, sem rótulo — o valor se explica); o Período foi
para o cabeçalho da Análise livre, a única seção que ele rege. (2) Seções em
retângulo com o título dentro, na ordem da leitura do gestor: Metas → Reunião do
dia → Vendedores → Colégios → Para resolver agora → Análise livre. Vendedores
ficou SEM retângulo: os cards já são caixas (autorizado pelo Diogo). A tabela
"Quanto cada um precisa hoje" saiu da reunião — os cards já dizem. Fila e falta
de produto saíram da análise do período (são foto de agora, não seguiam o
Período). (3) Card do vendedor: o RITMO (nível projetado) grande no canto; régua
com as metas 🥈🥇💎 dele e a projeção pontilhada (no lugar da barra até o Ouro);
"Próximo" + "Para fechar em <nível do ritmo>: precisa × faz por dia" — o card
antigo dizia "fecharia em Diamante" e logo abaixo "falta para Prata", sem dizer
qual era o alvo; ▲▼ verde/vermelho contra a loja dele; `ontem` no metric pinta o
mini gráfico na cor do tema; cards agrupados por loja. (4) Gráfico do mês: o
eixo duplo pedido foi recusado com o porquê (a escala de cada eixo é arbitrária
— o cruzamento barra × linha é efeito da régua); no lugar, um gráfico só de
faturamento com o valor escrito, peças embaixo da data, semanas em faixas com
total e % da meta, meta do dia como única linha e ano anterior opcional (traço).
Foi para a seção Metas, ao lado do Acumulado, e segue a competência.

**Ajuste fino antes da produção (dez/2026, revisão com dados reais):** a tela
"gritava sem motivo" em quatro lugares. (1) Cadastro sem início/fim: Marcos e
Nadja começaram a vender em 09–10/12 e a Elaine parou em 09/12, mas a meta de
todos contava o mês inteiro — Nadja em vermelho sem culpa, Elaine "no ritmo
Ouro". Não mudamos a conta (a correção é no cadastro): o card AVISA
(`daily.sinais_de_janela`, 3+ dias de loja) e o parado perde a projeção.
(2) A fila de pedidos era só pendência esquecida (todos com +30 dias, alguns de
2022): a fila conta 30 dias e o resto vai para "pendências antigas no Bling".
(3) Hoje às 9h parecia um desastre no gráfico do mês: barra clara e fora das
contas. (4) 🥇🥈🥉 do ranking colidiam com os níveis da meta: 1º/2º/3º. Também:
"Último dia de loja" na segunda; nível do faturamento separado do PA (5º KPI);
loja sem meta de PA mostra o realizado com "sem meta" em vez de sumir; horário
abre no último dia fechado antes do meio-dia; variação por colégio só com base
≥ R$ 1 mil; card ~20% mais baixo, com "média atual" no lugar de "hoje faz"
(o número é a média do mês, não o dia).

**Fica registrado para o futuro:** taxa de conversão (depende de contador de
fluxo na porta). Pendência à pipeline: coluna própria com o `event_date` do
webhook, que recarga não sobrescreve.

## 2026-12 · Meta do vendedor por nível e cota congelada no mês
Dois problemas. (1) A tela *Vendedores por loja* mostrava todos os vendedores
ativos do Bling como atribuídos: quem não estava salvo recebia a loja do cadastro
do Bling, peso 1 e "ativo" marcado, e o resumo do rateio era calculado sobre essa
tabela (nov/2026 dizia "Natal ÷ 7" quando o Daily dividia por 4). Um "Salvar" de
conferência gravaria as sugestões. (2) O rateio era recalculado a cada leitura:
entrar alguém no dia 20 baixava a meta de todos, retroativamente. **Decisão do
Diogo:** a diferença de meta entre vendedores vem do **nível** (Nível 1/2/3, pesos
sugeridos 1,0 / 1,25 / 1,5, ajustáveis); o sistema sugere a cota e o gestor
**define** o mês, que congela. Quem entra depois ganha cota proporcional aos dias,
**por cima** (soma > 100%, aceito); quem sai mantém a cota e a equipe **não
absorve**; a cota guarda **o percentual e o R$** — o percentual governa (corrigir a
meta da loja propaga), o R$ fica para auditar a correção. A sugestão do Bling
virou coluna à parte + botão "Preencher". Spec: `docs/requisitos/cotas-vendedor.md`.

## 2026-11 · Daily com as vendas do dia: cache versionado pelo dado e releitura de 15 min na alta
Queixa: as vendas só apareciam no Daily no dia seguinte. A pipeline não era a causa
(o espelho recebe os pedidos de hora em hora). O `_processar_daily` era cacheado
só por competência + `fingerprint_config`, com `_dados` fora do hash e sem TTL: o
loader relia o Supabase, o rodapé dizia "dados lidos às 14:05", e as metas seguiam
na primeira leitura do processo até o servidor reiniciar. O mesmo defeito estava no
`_processar` da 3_Fabrica, e na 2_Logistica só renovava por dia. **Correção:**
`loader.versao_dados(dados)` (o `carregado_em`) entra na cache key das três, com
`max_entries` para as versões antigas não se acumularem. **Alta:** com até ~280
pedidos/dia (jan/2025), 1 h de atraso pesa; a idade máxima passa a 15 min na
`demanda.janela_alta` e 60 min na baixa (`ui_carga.intervalo_releitura`), e o Daily
ganhou "Atualizar agora" no título. **Volume:** a base já tem seis altas (45 mil
pedidos, 98 mil itens); uma alta inteira soma ~10% — leitura de ~11 s para ~12 s,
sem mudança de algoritmo. **Alternativa descartada:** TTL de 15 min fixo no ano todo
(4× mais cargas frias de ~12 s na baixa, para 3-7 vendas/dia).

## 2026-10 · Data prevista dos ERPs escolhida por rodada
A `dataPrevista` do Bling e do Olist era sempre a `data_chegada` do snapshot
(disparo + lead time). Agora o gestor a escolhe **por rodada** na 4_Pedidos
(`app.rodada_congelada.data_prevista_erp`, DDL 010; vazio = a chegada do cálculo).
A regra de leitura é única (`builder.data_prevista`), usada pela emissão nos dois
ERPs, pelo envio de alteração e pela linha "chega" das observações — os dois ERPs
seguem sem poder divergir. **Por quê uma coluna nova:** `data_chegada` é o início
da janela de cobertura que gerou as quantidades e o snapshot é imutável; a data
dos ERPs é decisão de execução e não refaz a conta. **Só por rodada** (decisão do
Diogo): sem data por pedido. **Emitidos não são atualizados sozinhos:** ao salvar,
a tela avisa quantos já foram aos ERPs; a data nova chega a eles pelo lote
"Abrir alteração → Reenviar sem mudar quantidades → Enviar aos ERPs".
**Alternativa descartada:** botão que propaga a data aos emitidos numa ação só.

## 2026-10 · Reabrir pedido cancelado e estado "Alteração pronta"
**Reabrir cancelado** (`CANCELADO → RASCUNHO`) entrou para desfazer cancelamento
por engano — mas só para pedido que **nunca foi aos ERPs** e numa rodada **ABERTA**
(`estados.impedimentos_reabrir`). **Por quê:** RASCUNHO significa "não existe nos
ERPs"; reabrir um cancelado no Bling/Olist e reemitir criaria um 2º pedido lá e
apagaria o rastro do `bling_id`. E rodada cancelada libera novo congelamento
(`uq_rodada_congelada_ativa`): reabrir ali deixaria dois pedidos vivos do mesmo
Colégio × Super Categoria. A guarda mora no repositório e o `transicionar_pedido`
genérico recusa sair de CANCELADO, para nenhum botão (lote incluído) pulá-la. Volta
sempre como RASCUNHO, nunca PRONTO: quem reabre revisa. Sem DDL.

**`ALTERACAO_PRONTA`** (DDL 009) é o PRONTO do pós-emissão: não havia como sinalizar
que a alteração já foi digitada. É **obrigatório** antes do envio (mesmo desenho de
RASCUNHO → PRONTO → emitir) e **trava os itens** — o trigger do DDL 008 já só libera
RASCUNHO/EM_ALTERACAO. Falha do envio antes de tocar ERP volta a PRONTA (a origem,
como COMPRA_EMITINDO → PRONTO). Descartar exige reabrir. **Alternativa descartada:**
marcador opcional com envio liberado dos dois estados — sinalização que não
bloqueia vira ruído, e o "pronto" perderia o sentido de "conferido".

## 2026-10 · Marcadores no pedido de venda do Olist
Para filtrar a listagem do Olist, toda venda leva três marcadores: `AKU_<colégio>`,
`SCAT - <super categoria>` e a rodada `Rmm/aaaa` (mês do disparo, o mesmo do título
— escolhido no lugar de um ordinal R1/R2 para não depender de contar rodadas).
- **Endpoint próprio, depois da venda criada**: o `POST /pedidos` não tem o campo.
  Falha nos marcadores **não** derruba a emissão (a venda já existe): vira aviso +
  evento, e o lote "Marcadores Olist" reaplica — o mesmo botão marca as vendas
  emitidas antes desta mudança.
- **GET + POST do que falta, nunca PUT**: o PUT substitui todos e apagaria
  marcadores postos à mão no Olist.
- **Nome automático, sem tabela de-para**: a API recebe só o nome e não lista os
  marcadores da conta; onde a grafia do app difere ("Body de bebê"), o ajuste é
  feito no Olist (decisão do Diogo).

## 2026-10 · Pedido de venda do Olist com OC da fábrica (modo de preenchimento)
O padrão da fábrica mudou: em vez do SKU completo em "Informações adicionais" de
cada item, o sistema de produção da AK quer só o **número do modelo** (`ADC012MCIEDF-GG`
→ `012`) e, nas Observações do pedido, a tag `tag{ OC:0009; PRORROGAVEL:S; }` com a
**OC (ordem de criação)** do colégio. Os dois formatos convivem num seletor em
Integrações → Olist (`modo_itens`: `sku` = original e default, `oc` = novo).
- **A OC mora na config da integração** (`oc_por_colegio`, em `app.integracao`), não
  em `colegios` do `app.parametros`: é contrato com o sistema da fábrica, não
  parâmetro do motor de demanda. Chave = código do colégio no SKU (NEV, ADC…).
- **Tag na última linha** das Observações, depois do resumo da rodada (que segue
  intacto). `PRORROGAVEL:S` é fixo.
- **Bloqueia, não degrada:** colégio sem OC ou SKU fora do padrão `XXX999…` barra a
  venda (pré-validação + `ValueError` no payload). Como a compra no Bling é
  irreversível, a 4_Pedidos já avisa em PRONTO (e no lote de compras) — senão o
  problema só aparecia com a compra emitida.
- A alteração pós-emissão usa o mesmo modo (mesma `montar_itens_venda` + tag).

## 2026-10 · Reposição de Loja v2: Estoque-Alvo por loja no lugar de VM + Pulmão

**Contexto:** crítica da diretoria ao motor de reposição (VM Dinâmico + Pulmão): alvo
estático num negócio em que 5 semanas fazem ~70% da alta, demanda da rede aplicada igual às
duas lojas, o mesmo saldo do CD prometido às duas, e um bug que somava todas as altas desde
2019. Spec: `docs/requisitos/reposicao-loja-v2.md`.

- **Um número só, o Estoque-Alvo.** VM (prateleira) e Pulmão (armário) eram o mesmo estoque
  com dois nomes: em loja de uniforme a venda é assistida e a demanda é cativa — exposição é
  decisão de planograma (2 por tamanho), não de reposição. Virou o piso do alvo.
- **Demanda vem do motor do Simulador** (`etl/demanda.py`) × participação da loja no SKU.
  **Por quê:** loja e fábrica passam a usar a mesma previsão, e o bug das temporadas somadas
  some junto. A venda institucional fica no denominador e em loja nenhuma.
- **Uma alta só.** A "temporada da loja" (`vm.inicio_alta/fim_alta`, out–mar) acabou; a
  Reposição usa `demanda.janela_alta` (dez–fev). Fecha a pendência anotada na reorganização
  das Configurações.
- **Alvo olha para frente no calendário** (cobertura em dias por fase + prazo de entrega da
  loja). Descartado o alvo em fases fixas (pré-carga/pico/baixa): a janela para frente já
  carrega janeiro no fim de dezembro, com um parâmetro a menos.
- **Segurança por Poisson composto** (`Fator de Serviço × √(demanda × PA)`) no lugar do
  desvio-padrão diário: o SKU mediano vende 1×/semana no pico, e o desvio medido em anos de
  histórico media sazonalidade, não ruído.
- **Espaço é restrição, não sugestão.** Gavetas por loja e capacidade por super categoria; o
  sistema distribui as gavetas pelos modelos de maior fundo (decisão da diretoria, contra
  cadastrar à mão quem tem gaveta). O que não cabe aparece como "limitado por espaço".
- **Sortimento por cadastro manual** loja × colégio (decisão da diretoria). Sem cadastro, vale
  o derivado das vendas com gate de 30 peças — uma peça avulsa de colégio de outra cidade
  traria a grade inteira.
- **CD curto: recebe quem vai zerar primeiro** (decisão da diretoria), peça a peça pela menor
  cobertura em dias.
- **Excesso com horizonte de 120 dias.** Com 60, outubro mandava recolher o que janeiro vende.
- **Em trânsito: esperar o espelho da pipeline** (decisão da diretoria), não sincronizar por
  conta própria nem ler o Bling ao vivo. A porta fica pronta (`em_transito=`) e o pedido está
  em `docs/requisitos/espelho-pedidos-compra.md`. O Simulador não muda nesta entrega.
- **Saíram os gráficos da Logística** (distribuição por ação e o Pareto de eixo duplo): os
  KPIs e as filas respondem a mesma pergunta, e a tela agora termina num documento impresso.
- **Relatório de separação em HTML com CSS de impressão**, não PDF: sem dependência nova, e o
  navegador do operador já imprime.

---

## 2026-10 · Pedido emitido pode ser alterado e cancelado (sobrepondo Bling e Olist)

**Contexto:** o pedido ficava só-leitura assim que a compra ia ao Bling. Ajuste
pós-emissão era feito à mão nos dois ERPs e o dashboard não ficava sabendo.
Spec: `docs/requisitos/alteracao-pos-emissao.md`.

- **O filtro é o status nativo de cada ERP** (decisão da diretoria): compra "Em
  aberto" no Bling e venda "Aberta" no Olist. Nada além disso bloqueia — nem um
  status nosso, nem prazo. **Por quê:** quem sabe se o pedido já foi assumido é
  o ERP de quem o executa; uma regra nossa por cima envelheceria.
- **Estado novo (`EM_ALTERACAO`) em vez de voltar a `RASCUNHO`.** Rascunho
  significa "não existe nos ERPs" e libera cancelar pedido e rodada; reusá-lo
  quebraria essa garantia. O "estado emitido" de volta é **derivado** do
  `olist_id`, não gravado — não tem como divergir do que os ERPs têm.
- **Linha de base em tabela própria** (`app.pedido_compra_revisao`, DDL 008):
  uma linha por versão que foi aos ERPs, com carimbo por ERP. Descartada a
  alternativa de uma coluna `quantidade_emitida` no item: num envio parcial os
  dois ERPs ficam em versões diferentes, e uma coluna só não representa isso.
  A tabela ainda dá a auditoria (quem, quando, motivo) de graça.
- **Olist primeiro, Bling depois.** É o lado da fábrica, onde a recusa importa:
  se o Olist recusar, nada mudou em lugar nenhum. (Na emissão a ordem é a
  inversa por necessidade — a venda referencia o nº da compra.)
- **"Concluir" em vez de "Destravar".** PUT/PATCH são idempotentes: falha no
  meio se resolve reexecutando, sem o risco de duplicata do POST. O lock da
  emissão e o do pós-emissão têm helpers separados (`emitindo` ×
  `enviando_alteracao`) porque a mensagem ao usuário é oposta.
- **Edição manual no ERP não bloqueia: vira pergunta.** O envio compara cada
  ERP com o que nós enviamos a ELE por último e, se difere, mostra e pede um
  "sobrepor". Comparar com a linha de base acusaria como edição manual o nosso
  próprio envio parcial.
- **O PUT do Bling preserva o que não gerimos** (número, data, vencimento das
  parcelas, frete, desconto). Ele substitui o pedido inteiro: sem devolver o
  número o Bling renumera e o `numeroOrdemCompra` do Olist fica órfão.
- **Cancelar muda a situação, não exclui**, e confere com um GET que o pedido
  ficou de fato Cancelado no Bling — o id da situação é configuração, e um id
  errado moveria o pedido para outra situação sem erro nenhum. "Já cancelado no
  ERP" conta como feito: cancelar à mão lá e registrar aqui é o mesmo botão.
- **Fora do escopo:** alteração/cancelamento em lote (é exceção, não rotina) e
  refazer o grupo na mesma rodada depois de cancelar (a próxima rodada recompra).
- **Validado contra os ERPs reais em 09/10/2026** (DDL 008 aplicado; um pedido
  de teste percorreu emitir → alterar 3× → divergência → cancelar; resultado na
  spec, §9). O PUT do Bling **não envia a situação**: a API devolve
  `situacao.id = 0` na maioria das compras, então decide-se só pelo `valor`.

## 2026-10 · Pedidos de Compra: tela do pedido enxuta, filtros e fila
Revisar 69 pedidos um a um era lento por dois motivos: a tela repetia a mesma
informação (status e colégio × categoria apareciam três vezes antes da tabela)
e o que importa ficava longe — os totais e o **Salvar** nasciam no fim, depois
de três blocos recolhíveis, fora da área visível.

- **Ordem: escolher → conferir → agir → apoio.** O seletor é o título (status ·
  colégio · categoria · peças · R$); os totais ficam numa linha ACIMA da tabela
  e as ações coladas nela. Memória de cálculo, observações, preview e inclusão
  manual vão abaixo. O título do Bling e o "criado em/por" viraram rodapé.
- **Filtros de Colégio, Super Categoria e Status** valem para os dois modos
  (um pedido × lote). O status mostra a contagem — é a fila de trabalho.
- **Anterior/próximo** ao lado do seletor. Com filtro "Rascunho", marcar um
  pedido como Pronto o tira da lista e a tela cai no seguinte.
- **Trocar de pedido com edição pendente é desfeito e avisado** (mesma regra da
  troca Lista × Grade) — o editor que sai da tela perde o que foi digitado.
- **Uma ação primária por vez:** Salvar mostra quantas alterações há e fica
  apagado sem pendência; "Marcar como Pronto" fica bloqueado COM pendência (ele
  não grava a tabela, e a quantidade digitada se perdia sem aviso).
- **Sucesso vira toast**, aviso e erro continuam fixos no topo.
- **Uma seção titulada** (`Pedidos da rodada`): modo e filtros ficavam soltos
  acima de um retângulo sem título, e não se via que eram a mesma seção. Agora é
  uma caixa só, no molde de `Rodadas congeladas` / `Resumo da rodada`, sem caixa
  dentro de caixa.
- **Rótulo do seletor: `Colégio · Super categoria — peças · R$ · Status`.** Com
  o status na frente (textos de tamanhos diferentes) o colégio começava cada
  linha numa posição; a lista é ordenada por colégio e agora alinha à esquerda.
- **Quantidade alterada em âmbar + negrito** (final ≠ sugerida, ao vivo). O
  editor do Streamlit só aceita estilo em coluna **não editável**, então o sinal
  muda de lugar: no rascunho, a célula Sugerida (Lista) ou o SKU da linha + uma
  legenda com `sku 48→50` (Grade); com o pedido travado, a própria célula.
  Coluna "Δ" recalculada foi **descartada**: trocar o dado da tabela reinicia o
  editor e apaga a digitação (o dado entra na identidade do widget; a cor não —
  conferido com três edições seguidas no navegador).
- **Leituras uma vez por rerun de app** (`_memo`): digitar uma célula rerroda o
  fragment, e cada tecla relia os itens do pedido; em pedido Pronto eram 8 idas
  ao banco por interação (o corpo do expander de preview roda mesmo fechado —
  agora fica atrás de um interruptor). A bolsa é zerada no topo da página, que
  roda em todo `st.rerun()` de app — o mesmo que toda escrita dispara.

## 2026-10 · Pedidos de Compra: leitura em lote e retry só de leitura
A tela de Pedidos caiu com `502 Bad Gateway` do Supabase. A falha em si é
transitória (o gateway na frente do banco tropeça de vez em quando), mas a tela
estava exposta demais: `listar_pedidos` fazia **uma leitura por pedido** para
somar os itens — 70 requests em série na rodada de out/2026 (69 pedidos), a
cada clique, sem cache e sem retry. Bastava um falhar para derrubar a página, e
a soma levava ~20 s.

- **Leitura em lote** (`_selecionar_in`): os itens da rodada inteira vêm numa
  leitura só, com apenas as colunas dos totais (sem o jsonb `memoria_sugerida`).
  20 s → 1 s, mesmos números. Pagina com `.order("id")` porque o Supabase corta
  em 1.000 linhas sem avisar (a rodada de outubro já tem 550 itens) e fatia a
  lista de ids, que viaja na URL.
- **Retry só na LEITURA** (`_ler_com_retry`, 3 tentativas): cobre 5xx do gateway
  e queda de rede. Erro de verdade do banco (`23505`, `PGRST204`…) sobe na hora.
  **Escrita não tem retry, de propósito:** um 502 pode chegar depois de o banco
  já ter gravado — repetir duplicaria o insert ou faria o compare-and-swap
  parecer corrida perdida. É a mesma lógica do "Destravar" da emissão.

## 2026-10 · Ícones da interface: Material Symbols no lugar de emoji
Os ícones da interface (menu, títulos, botões, alertas, seletores) eram emoji. Emoji
é desenhado pelo sistema operacional — o 📦 do Windows do operador não é o do
celular da diretoria — e cada um tem traço, tamanho e cor próprios, então o menu
parecia colagem. Passaram a ser **Material Symbols**, que já vêm embutidos no
Streamlit (`:material/nome:`, sem dependência nova): mesmo traço em qualquer
máquina e a cor herda do texto/tema.

- **Onde entra:** em `icon=` (páginas, botões, alertas, expanders, popovers) e
  dentro de qualquer texto markdown (títulos, rótulos de widget e de métrica,
  opções de `segmented_control`/`pills`, legendas). Em alerta e botão o ícone vai
  no `icon=`, não no texto.
- **Onde o emoji fica, de propósito:**
  - células e cabeçalhos de tabela, opções de `selectbox` e textos do Plotly — não
    interpretam markdown, o Material apareceria como texto cru (por isso as ações
    da Logística, os estados de pedido/rodada e a legenda dos gráficos seguem em
    emoji, e os KPIs da Logística também, para casar com a coluna Ação);
  - 🥈🥇💎 e as bolinhas 🔴🟡🟢/🔵⚪ — ali a cor **é** a informação e o Material é
    monocromático.
- **Vocabulário (mesmo conceito, mesmo ícone):** página = o ícone do menu
  (`home`, `trending_up`, `local_shipping`, `factory`, `receipt_long`,
  `settings`); salvar `save`; baixar `download`; recarregar `refresh`; buscar
  `search`; memória de cálculo `calculate`; emitir `send`; aprovar/confirmar e
  sucesso `check_circle`; reabrir/descartar `undo`; cancelar `block`; remover
  `delete`; aviso `warning`; erro `error`; metas `target`; loja `store`; colégio
  `school`; calendário `calendar_month`.
- **Nome errado não quebra na importação** — em `icon=` só estoura ao renderizar e
  em markdown aparece cru, sem erro. `tests/test_icones.py` varre a UI e valida
  cada nome contra a lista do próprio Streamlit.
- **Status com spinner próprio (`st.status`) ficou sem ícone no rótulo** — dois
  ícones lado a lado era ruído.

## 2026-10 · Configurações reorganizadas por decisão (7 seções) e fim da tela de Exceções por SKU
A página cresceu por acréscimo: cada novidade entrou no fim da aba "Parâmetros
Gerais", que acabou com ~80% do módulo (1 formulário de 22 campos + 6 editores, 7
botões Salvar). A organização era **pelo formato do widget** (form × editor), não
pela pergunta do gestor: crescimento estava em seis lugares (e
`demanda.crescimento_observado_ativo` não tinha tela), o Comercial ficava partido
pela Produção, e havia rótulo que não batia com o motor (`dias_analise_giro` sob
"Fallback — SKU sem giro", quando calcula o giro de TODO SKU; nível de serviço por
colégio anunciado como "VM e Fábrica", quando só o VM lê).

- **Sete seções, uma pergunta cada**: Comercial · Reposição de Loja · Produção ·
  Colégios e Crescimento · Integrações · Usuários · Sistema. Cada parâmetro tem um
  endereço só; tudo de crescimento mora em *Colégios e Crescimento*, na ordem da
  cascata (geral → específico), e a própria tela explica a precedência.
- **`segmented_control` + `if/elif`, não `st.tabs`**: só a seção ativa executa. Com
  abas, as cinco rodavam a cada rerun (crescimento observado, leituras de integração,
  2 gravações de `state` OAuth). De quebra, some a classe de defeito das abas
  empilhadas (entrada abaixo). **Custo aceito:** edição não salva se perde ao trocar
  de seção (nas abas sobrevivia) — avisado na própria barra.
- **Colégios: só vira override o que foi digitado** (`etl/config_edicao.py`). A
  tabela antiga gravava `taxa_crescimento` (default 1,0) em TODOS os colégios a cada
  "Salvar", e na cascata a presença da chave vence o medido — o primeiro clique
  desligaria o crescimento observado da rede, com a matriz logo abaixo ainda
  exibindo "medido". **Não havia disparado** (`colegios` estava vazio no banco).
- **A matriz por série pergunta ao motor** em vez de reimplementar a cascata: a
  antiga mostrava 1,0 onde o motor aplicava a taxa padrão (1,10) e ignorava a taxa
  manual do colégio.
- **Status IDs do Bling foram para Sistema → Mapeamento do Bling** (são código de
  cadastro, não decisão de gestão), ao lado dos IDs de loja/depósito e das situações
  de venda/backlog, agora visíveis (leitura).
- **Exceções por SKU: tela retirada** (decisão da diretoria — não será usada). A
  coluna `correcao_manual` tinha dois significados (peças somadas no PCP, fator
  multiplicador no VM) e o upload truncava o fator com `int()`. `excecoes_sku`
  estava vazio: nada se perdeu. **Os motores não mudaram** — seguem lendo a chave
  (vazia = sem efeito); retirar o suporte é limpeza separada, se um dia valer.
- **Fora do alcance, de propósito:** unificar as duas "altas" (`vm.inicio_alta/
  fim_alta` Out–Mar × `demanda.janela_alta` Dez–Fev) — é metodologia; ficaram com
  nomes distintos (*Temporada da loja* × *Pico de vendas*) e nota cruzada. Nenhuma
  chave de `app.parametros` mudou: salvar qualquer seção sem editar grava o mesmo
  blob (conferido no app com a gravação desviada para arquivo).

## 2026-10 · Piso do Streamlit sobe para 1.59.2 (abas empilhadas na 5_Configuracoes)
Na 1.59.0, abrir e fechar qualquer `st.selectbox` dentro de uma aba fazia as outras
abas do `st.tabs` aparecerem todas juntas, uma embaixo da outra, até o F5. **Causa
(defeito do Streamlit, não do nosso código):** as abas inativas ficam montadas e
escondidas só por CSS preso ao atributo `inert`; o dropdown do selectbox, ao fechar,
"restaura" os vizinhos e apaga esse atributo. A 5_Configuracoes é a única página com
`st.tabs` e tem selectbox em quase todas as abas. **Corrigido na 1.59.2** (testado
também em 1.60.0, 1.61.1 e 1.65.0), daí `streamlit>=1.59.2` no `requirements.txt` —
não baixe o piso. É um bug diferente do "fragment dentro de tabs" (#9158/#9313) que
motivou o `segmented_control` da 4_Pedidos; aquela decisão continua valendo.

## 2026-10 · Padrão único das tabelas (`ui_tabelas.py`)
As 27 tabelas do app nasceram tela a tela: quatro alturas soltas (400/500/560/640),
cinco formatadores de R$ duplicados em quatro páginas, `R$ 125430` sem ponto de
milhar, KPIs em formato americano e a mesma grandeza com três nomes ("Sugestão Qtd",
"Sugestão (pares)", "Qtd Sugerida"). A Logística mostrava 10 linhas de uma lista de
quase 3 mil SKUs porque não definia altura.

- **A página declara o TRABALHO da tabela, não o desenho.** Quatro tipos:
  `FILA` (percorre e age), `MEMORIA` (confere a conta), `PLACAR` (compara poucos
  itens), `EDITOR` (digita). Cada um carrega altura de linha e teto de linhas.
- **Linha de 28 px só em FILA e MEMORIA**; PLACAR e EDITOR ficam em 35 px. Em
  editor, linha apertada aumenta o clique na célula errada — e ali o erro vira
  quantidade emitida. Operadores usam desktop Full HD (24 linhas de fila cabem
  sem rolar a página); em tela de toque o 28 teria de ser revisto.
- **`format="localized"`, não printf.** O printf do Streamlit não agrupa milhar em
  idioma nenhum. O `localized` segue o idioma do NAVEGADOR (`125.430` em pt-BR,
  `125,430` em inglês) — degradação aceita. A alternativa determinística (Styler
  do pandas) custa caro em tabela de milhares de linhas e não vale para coluna
  editável; ficou só onde já havia Styler por causa de cor (Mês a mês).
- **`exibir()` arredonda antes de mostrar.** O Streamlit TRUNCA o número na
  precisão da coluna (15.482,9 aparecia 15.482). Por isso tabela de leitura passa
  por `exibir()`, não por `st.dataframe` direto.
- **Unidade no cabeçalho** ("Investimento (R$)"), não repetida em cada célula.
- **Cor só para exceção.** Saiu o fundo verde da sugestão na Logística (pintava
  toda linha com sugestão > 0); ficou o vermelho/amarelo do estoque projetado
  negativo/zerado no Mês a mês.
- **"Peças", não "pares"**, em todo o app (decisão da diretoria).
- **Tabela de rodadas congeladas removida** da 4_Pedidos: o seletor logo abaixo
  fazia a mesma escolha; quem/quando virou legenda da rodada escolhida. No lote
  saiu a coluna Título, que dentro de uma rodada só repete Colégio + Super Categoria.
- **Fora do alcance, de propósito:** os CSVs exportados mantêm cabeçalhos e ordem
  de colunas antigos (planilha que os consome por posição não pode quebrar); as
  colunas decimais dos EDITORES de Configurações (PA, taxas) seguem com ponto —
  trocar o `step` mudaria a precisão aceita num caminho de escrita; números dentro
  de gráficos Plotly do Daily seguem no formato do Plotly.

## 2026-10 · Revisão do rascunho enxerga a família inteira (zerados do snapshot)
O painel "Por que essas quantidades?" da 4_Pedidos só mostrava os SKUs que viraram
item — e item só nasce de sugestão > 0. Quem revisava o pedido `LMN · Calção` via
1 tamanho e nenhuma pista de que os outros 9 SKUs do grupo tinham sido avaliados
e zerados. O dado sempre esteve congelado (`rodada_congelada.resultado_skus` guarda
a rede inteira); faltava a tela lê-lo.

- **Toggle "Mostrar também o que ficou fora do pedido"** dentro do expander: junta
  à tabela os SKUs do mesmo Colégio × SuperCategoria, com a coluna **Situação**
  (`No pedido` / `Coberto pelo estoque` / `Sem demanda no período`).
  `builder.memoria_do_grupo` (puro) faz o recorte com o MESMO `_normalizar_dim` do
  congelamento e devolve a memória no formato da `memoria_sugerida`.
- **Os zerados NÃO viraram item de pedido.** Continuam só no snapshot. **Por quê:**
  item zerado entraria na grade, nos totais e no caminho de emissão; o pedido é o
  que se compra, o snapshot é o que se avaliou.
- **Única leitura cacheada do schema `app` na página** (`_resultado_skus_rodada`,
  1h): o snapshot é imutável, então não há pós-escrita para o cache confundir.
  Lido só com o toggle ligado (`repositorio.obter_resultado_skus` traz só essa
  coluna, sem o `config_snapshot`).

## 2026-10 · Pedido de compra: visão em grade + inclusão manual de itens
Duas limitações da revisão do rascunho na 4_Pedidos. (1) A lista por SKU esconde
a grade: quem produz pensa em "um produto, os tamanhos lado a lado", e é nessa
forma que uma grade furada aparece. (2) O pedido era fechado na simulação — só
se ajustava quantidade; produto que o motor não sugeriu não entrava.

- **Grade é só outra visão da MESMA tabela** (`pedidos/grade.py`, puro): linhas =
  SKU pai + nome sem a variação, colunas = tamanhos, valores = `quantidade_final`.
  Editável, e a volta para o banco é por **id do item**, nunca por posição.
  Célula vazia ≠ zero: vazia é "tamanho fora do pedido", zero é item zerado.
- **Dica por célula ao passar o mouse: não dá no `st.data_editor`** (Streamlit
  1.59) — só existe `help` no CABEÇALHO da coluna; o frontend até desenha
  tooltip de célula, mas nada no Python o alimenta (conferido no código
  instalado; o Styler também não leva tooltips). O pedido era mostrar ali o
  resumo da sugestão (venda na alta, estoque na rede, demanda do período,
  sugerido). Uma tabela-espelho de indicadores abaixo da grade foi testada e
  **descartada pela diretoria**: sem o gesto do mouse ela só repete o painel
  "Por que essas quantidades?". Reabrir se o Streamlit expuser tooltip por célula.
- **Ordem dos tamanhos por REGRA, não por lista fixa** (`grade.chave_tamanho`):
  cada P desce um degrau, M é o zero, cada G sobe, X empurra para a ponta; depois
  números pelo valor; `Único` por último. **Por quê:** lista fixa quebra em
  silêncio no primeiro tamanho novo (cai no fim, fora de ordem); a regra já
  ordena um `XXXGG` que ninguém cadastrou ainda.
- **O nome sem variação corta o último bloco `Rótulo:valor`**, não só
  `Tamanho:` — o catálogo tem `Numeração:`, `Idade:` e compostos
  (`Numeração:29;COR:BRANCO`). Conferido no catálogo ativo: casa os 1.173
  produtos com pai e nenhum dos 258 sem.
- **Item manual é marcado, não disfarçado** (DDL 007): `origem = MANUAL`,
  `quantidade_sugerida = 0`, memória vazia, `adicionado_por/em`. Impostos pelo
  repositório, não confiados à tela. Na "Descrição detalhada" do Bling sai
  `Incluído manualmente por <e-mail> → N pç`. **Por quê:** o delta
  sugerido × final é a auditoria da intervenção; um item manual com sugestão
  inventada a falsificaria.
- **A trava de RASCUNHO passou a cobrir o INSERT.** O trigger era
  `before update or delete` — suficiente enquanto item só nascia no
  congelamento. Sem a mudança o banco aceitaria item novo num pedido já
  emitido, que ficaria no nosso registro sem nunca ter ido aos ERPs.
- **Item da simulação não se apaga, zera-se**; só o manual é removível (regra
  no repositório + no trigger).
- **Escopo da inclusão = mesmo Colégio × SuperCategoria do pedido**, com opção
  de escape. O título do pedido (`NEVES - CALÇAS - R08/2026`) vai para o Bling;
  liberar tudo por padrão faria o título mentir. O escape avisa na hora.
- **Catálogo VIVO, não o snapshot** (`pedidos/catalogo.py`): o caso de uso é o
  produto que a simulação não trouxe, inclusive o cadastrado depois do
  congelamento. O registro-PAI do Bling sai do catálogo (é agrupador, não peça).
- **Fica de fora (2ª etapa):** criar pedido manual para um Colégio ×
  SuperCategoria em que o motor não sugeriu nada. E continua valendo a pendência
  de on-order: o item manual não retroalimenta a rodada seguinte.

## 2026-09 · Carga de dados 11× mais rápida + invalidação cirúrgica de cache
A queixa era de "telas lentas sem feedback", com a suspeita recaindo sobre os
motores de cálculo. A medição mostrou o contrário: **117,5 s de leitura do
Supabase contra 0,02–5 s de cálculo**. O `_ler_tabela` paginava em SÉRIE (1.000
linhas por request, 166 idas e voltas só em `itens`) e o `ThreadPoolExecutor`
paralelizava entre TABELAS, então o relógio virava a corrente serial da maior
tabela. Trocado por uma **fila plana de páginas**: conta as 9 tabelas, monta a
lista completa de páginas e busca todas numa pool de 16 — **117,5 s → 10,8 s**.
Somam-se um filtro server-side em `itens` (41% das linhas tinham
`id_pedido_bling` nulo e eram baixadas para morrer no `dropna`) e a vetorização
da conversão de datas (5,8 s → 0,4 s). **Por quê:** melhorar só o feedback
trataria o sintoma quando a causa tinha correção barata e medida. Spec:
[requisitos/carregamento-e-feedback.md](requisitos/carregamento-e-feedback.md).

Dois efeitos colaterais que a mudança obrigou a resolver:

- **`st.cache_data.clear()` global virou `carregar_config.clear()`** nos 9 pontos
  de "Salvar" (8 na 5_Configuracoes + 1 na 3_Fabrica). O clear global derrubava
  junto o cache de dados de 1 h, e **cada parâmetro salvo custava uma carga fria
  na tela seguinte** — a lentidão parecia aleatória. Os dois botões "Forçar
  recarga" seguem globais, que é a intenção explícita deles.
- **`fingerprint_config()`** entrou como argumento HASHÁVEL das funções pesadas
  das páginas (`_processar`, `_processar_daily`). Elas recebem o config como
  `_config` (fora do hash, dict não é hashável) e dependiam do clear global para
  não servir resultado velho. Sem a assinatura, o clear cirúrgico faria o gestor
  salvar uma meta e não ver efeito nenhum até o TTL.

**Feedback ao usuário:** spinner com cronômetro (`show_time=True`) nomeando a
etapa, `processar_daily` cacheado por competência (7,2 s → 0,3 s ao trocar de
mês) e rodapé de frescor ("dados lidos às HH:MM" + recarregar). O loader sabe
reportar progresso página a página (`carregar_dados(_progresso=…)`), mas **não
dá para exibir isso em barra**: desenhar dentro da função cacheada faz o
`st.cache_data` reproduzir os elementos no cache hit (element replay), e
desenhar num bloco criado fora é proibido (`CacheReplayClosureError`). Restaria
carregar em thread com polling — máquina demais para 10 s. O callback fica para
chamadores fora do Streamlit.

## 2026-08 · Login com Google (OIDC nativo) + allowlist em `app.usuario`
O acesso era usuário/senha (`streamlit-authenticator`) com as **pessoas cadastradas
no `secrets.toml`**: admitir alguém exigia editar dois arquivos (local + painel do
Cloud), gerar um hash bcrypt na mão e redeploy — sem auditoria e com senhas para
guardar. Agora o login é a **conta Google** e a lista de quem entra vive na tabela
`app.usuario`, editável na aba **👥 Usuários** de Configurações. Mesmo movimento dos
parâmetros em 2026-07: o secrets volta a ser credencial de infraestrutura, não
cadastro.

- **OIDC nativo do Streamlit (`st.login`/`st.user`), não fluxo próprio.** O 1.59 já
  traz tudo (redirect, PKCE, cookie assinado); só faltava a dependência `Authlib`.
  O callback é a rota `/oauth2callback`, servida pelo servidor do Streamlit, e por
  isso **não colide** com o `/configuracoes?code&state` das integrações Bling/Olist —
  são paths diferentes e aquele bloco no topo da página segue intacto. De quebra, o
  cookie de identidade é lido no handshake do websocket em qualquer path: a sessão
  nova pós-redirect do Bling já volta logada.
- **Tabela própria, não `auth.users` (Supabase Auth/GoTrue).** O GoTrue está
  provisionado no projeto, mas com 3 contas de e-mail/senha (a de serviço da pipeline
  externa e duas nossas) — nada a reaproveitar. E adotá-lo não pagaria: o app conecta
  com a `service_key`, que ignora RLS, e autoriza em Python — o benefício do GoTrue
  (RLS por usuário) não seria usado; o schema `auth` não é exposto no PostgREST
  (exigiria a Admin API por HTTP, com mais uma chave); o fluxo PKCE dele também volta
  com `?code=`, disputando o parâmetro com o OAuth das integrações; e o GoTrue **não
  guarda perfil** — a doc do próprio Supabase manda criar uma tabela companheira.
  Ou seja, `app.usuario` existiria de todo jeito, e o resto seria custo puro.
- **Sem auto-cadastro** (chegou a ser desenhado e foi cortado): e-mail desconhecido vê
  "peça acesso ao administrador" e **nada é escrito**. Deixar uma conta Google
  qualquer inserir linha no nosso banco exigiria teto de pendentes, kill-switch e
  disciplina de limpeza — complexidade para um fluxo de convite que acontece poucas
  vezes por ano.
- **Fail-closed com break-glass.** Allowlist ilegível = ninguém entra, exceto os
  e-mails de `[acesso] admins` no secrets, que passam antes de qualquer consulta ao
  banco. Essa lista é SOBERANA — tirar alguém dela faz parte de revogar o acesso.
  Dentro de uma sessão já autorizada há fail-soft (último acesso conhecido), porque a
  `5_Configuracoes` chama `st.cache_data.clear()` em vários pontos e um piscar do
  Supabase logo depois de um "Salvar" expulsaria o próprio admin no meio da edição.
- **Cache da allowlist INTEIRA** (`ttl=300`), não uma consulta por e-mail: são poucas
  linhas, o `cache_data` é global entre sessões (1 query/5 min para o app todo) e a
  invalidação vira global — `invalidar_cache_usuarios()` ao salvar faz a revogação
  valer no rerun seguinte de qualquer sessão, sem esperar o TTL.
- **Dois bugs latentes corrigidos junto.** (1) `PAGINAS_POR_ROLE.get(role)` devolvia
  `None` para role fora do mapa — o mesmo valor que significa "todas as páginas", ou
  seja, um perfil desconhecido **liberava o app inteiro**; `paginas_do_role()` agora
  devolve tupla vazia. (2) A leitura de role a partir do secrets estava **duplicada em
  3 páginas** (`4_Pedidos`, `3_Fabrica` ×2); virou `e_admin()`/`exigir_admin()`.
- **A identidade agora é o e-mail.** A tupla passou de `(nome, username, role)` para
  `(nome, email, role)` — é o e-mail que vai para `atualizado_por`/`congelada_por`/
  `criado_por`. Auditoria melhor, mas os valores históricos ficam em outro formato.
- **RLS em `app.usuario`**, mesmo o schema `app` já sendo service_role-only (verificado:
  `anon`/`authenticated` não têm nem USAGE). É a tabela que decide quem é admin —
  `service_role` ignora RLS, então não muda nada no runtime, mas faz uma exposição
  futura acidental do schema falhar fechada.

## 2026-08 · Metas escalonadas (Prata/Ouro/Diamante) por loja × mês
A meta comercial era **um número por loja**, igual o ano inteiro, com os nomes das
lojas hardcoded na página de Configurações. Passou a ser **três níveis por loja e por
mês**, em Faturamento e PA. **Por quê:** um número só é binário (bateu/não bateu) e
não distingue Janeiro (pico) de Julho (baixa); três níveis dão à equipe um próximo
degrau sempre visível, e a competência mensal permite revisar meses fechados.

Decisões de modelo (spec completa em `requisitos/metas-escalonadas.md`):
- **Meta só por loja.** Colégio é recorte de *leitura* do realizado, nunca meta
  cadastrada — cadastrar por colégio multiplicaria o volume por ~9 sem ganho
  proporcional. Vendedor não digita meta: é **derivada por rateio** da meta da loja
  pelo peso na atribuição vendedor→loja, então a soma dos vendedores fecha a meta da
  loja por construção (dois cadastros manuais divergiriam).
- **PA entra como meta; peças e ticket ficam como indicadores sem meta.** Uma tela de
  5 métricas × 3 níveis × 12 meses por loja não se preenche na prática. PA **não é
  aditivo**: agregar é Σpeças/Σpedidos, e o PA parcial do mês já é a própria projeção.
- **Persistência em `app.parametros`, não em tabela nova.** Dimensionado antes de
  decidir: 2 lojas × 12 meses × 2 métricas × 3 níveis ≈ **144 valores/ano** (~10 KB).
  É configuração de baixa frequência de escrita, mesmo perfil de `colegios`. Uma DDL +
  porta de escrita + fakes custaria ~1,5 dia sem ganho. *(A avaliação inicial recomendou
  tabela dedicada supondo meta por colégio e por vendedor — ~10.000 valores/ano; ao
  fechar o escopo em "meta só por loja", o volume caiu 70× e a decisão inverteu.)*
- **Meta não herda entre meses; atribuição de vendedor herda.** Mês sem meta é lacuna
  sinalizada na tela (Julho herdar a meta de Janeiro seria pior que não ter meta). Já a
  atribuição vendedor→loja resolve pela competência editada mais recente **≤** a pedida,
  então revisar Março não é afetado por uma contratação de Agosto.
- **Dois regimes temporais separados na tela** (competência × período). Antes os KPIs de
  meta eram sempre do mês corrente enquanto o filtro de Período controlava o resto da
  página, sem aviso — leitura errada garantida.
- **Bullet chart com faixas em rampa neutra**, não três matizes (prata/ouro/diamante é
  escala **ordinal**, não identidade); a identidade vem do emoji 🥈🥇💎, nunca da cor
  sozinha. O gráfico de **eixo duplo** do histórico (R$ em barra + peças em linha no y2)
  foi substituído por um seletor de métrica em eixo único — duas escalas diferentes num
  gráfico distorcem a comparação.

**Pendência de dados descoberta na validação:** `pedidos.id_situacao_bling` tem **duas
codificações incompatíveis** — o histórico até fev/2026 usa códigos órfãos (`0,1,2,3,11`,
ausentes de `situacoes_vendas`) vindos da rotina de **carga em massa**, e o incremental
diário grava os códigos corretos da API v3 (`6,9,12,24,28488`). O código `1` sozinho é 95%
da base (42.514 pedidos, R$ 9,71 M) e tem perfil financeiro idêntico ao `9`/Atendido.
Efeito no Daily: a coluna "Realizado ano anterior" fica vazia e o botão *Propor* é
desabilitado, com a causa explicada na tela — vazio silencioso enganaria quem define a
meta. Investigação completa e proposta de backfill (para a equipe da pipeline) em
`requisitos/backfill-situacao-pedidos.md`. **Do lado do dashboard nada muda:**
`situacoes_venda = [9]` já é o filtro certo; incluir `1` trataria o sintoma e
contaminaria o motor de demanda, que lê a mesma chave. **RESOLVIDO em set/2026:** a
pipeline aplicou o backfill e o espelho passou a ter zero códigos órfãos (`id_situacao
_bling = 9` foi de 1.371 para 44.088 linhas), confirmando o de-para `1 → 9` que a
investigação levantara como hipótese. Nenhuma linha de código mudou no dashboard — a
coluna de referência voltou a popular e o *Propor* destravou sozinho, que era
exatamente o comportamento desenhado para a degradação.

## 2026-07 · Emissão da venda no Olist: 429 e a resolução SKU→id em camadas
A 1ª emissão de venda real quebrou com **HTTP 429** (rate limit). Causa: o mapeamento
SKU→id do Olist **varria o catálogo inteiro** (paginado 100/pág), dezenas de GETs por
pedido — e no lote, uma varredura POR pedido. O Olist v3 dá 60 req/min (plano básico):
um único pedido já estourava. O POST /pedidos exige `produto.id` (id interno do Tiny),
**não aceita SKU/código** — então o id tem de ser resolvido de algum jeito.

Testado ao vivo contra a API para decidir a estratégia:
- `?codigo=` é match **EXATO** — buscar o SKU pai retorna só o registro-pai, não os
  filhos; prefixos curtos retornam zero. (A ideia inicial de "buscar o pai e vir a
  grade" não funciona por aqui.)
- `?nome=` é parcial e traz a grade toda num GET, mas casa por **descrição** (texto não
  garantido idêntico entre Bling e Tiny) e é guloso — descartado como chave.
- `GET /produtos/{id_pai}` devolve `variacoes[]` com `{sku, id}` de todos os tamanhos —
  robusto porque chaveia por **SKU** (idêntico nos dois sistemas).

Resolução final em **3 camadas** (`emissor.resolver_ids_olist`), do mais barato ao mais
caro: **(1) cache** `app.olist_produto_cache` (DDL 005; id é imutável → SKU já visto
custa 0 chamadas); **(2) por família** (deriva o pai cortando o `-TAMANHO`, `?codigo=`
acha o pai, `/produtos/{id}` traz a grade — ~2 chamadas p/ ~7 tamanhos, e grava os
irmãos no cache); **(3) fallback exato** `?codigo=<SKU>` para o que sobrou. A derivação
do pai é ingênua de propósito (corta no último `-`): se errar, o SKU cai no fallback
exato — **nunca casa errado**. Todo GET/POST passa por `_requisitar`, que em 429 respeita
`Retry-After` e reemite. O cache é a **ponte para a fonte definitiva** (espelho do
catálogo do Tiny que o Diogo tem): popular a tabela por fora dispensa a API.

## 2026-07 · Payload de compra completo: código, unidade, pagamento e memória por item
A 1ª conferência de um pedido emitido no Bling mostrou campos vazios que a operação
preenchia à mão: **Código** (`codigoFornecedor` = nosso SKU — idêntico nos dois
sistemas), **Un** (`unidade`) e a **forma de pagamento**. Agora saem no payload:

- `unidade` vem de `unidade_padrao` no config da integração (default `PÇ`) — o
  espelho `public.produto_detalhes` **não traz** unidade do cadastro, e uma chamada
  extra ao Bling por item não se justifica para um valor que é o mesmo em tudo;
- pagamento = **parcela única**, `dataVencimento` = emissão + `prazo_pagamento_dias`
  (default 30), `formaPagamento.id` escolhido por nome num selectbox alimentado por
  `GET /formas-pagamentos`. Mora na **aba Integrações**, não na rodada congelada:
  é característica fixa do acordo com a Art Kamizetas, não decisão por rodada —
  colocá-la na rodada obrigaria a redecidir todo congelamento algo que nunca muda,
  e espalharia config de ERP para dentro do domínio de pedidos;
- `descricaoDetalhada` por item recebe a **memória de cálculo em uma linha**
  (`builder.montar_descricao_item`): `Alvo 42 = demanda 30 + segurança 12 -
  projetado 0 | final 40 | R08/2026`. Reaproveita a `memoria_sugerida` (DDL 004) que
  já era congelada e só era lida na revisão do rascunho — quem produz passa a ver o
  porquê da quantidade sem abrir o AKU-Hub. `| final X` só aparece quando divergiu
  da sugestão (sinal de intervenção manual); sem memória, campo vazio, sem placeholder.

`forma_pagamento_id` entrou como obrigatório em `validar_pre_emissao_bling` — a
falta barra o clique em vez de gerar um pedido sem vencimento. Nomes dos campos
conferidos contra o JSON de exemplo do POST `/pedidos/compras` (atenção:
`codigoFornecedor`, não `codigo`; parcela usa `observacao` no singular).

## 2026-07 · Spec (exploração) — on-order/em-trânsito na posição de estoque
Aberta a spec `requisitos/posicao-estoque-on-order.md` (🟡 EM DISCUSSÃO, não
implementar). Nasce da pergunta da diretoria: *"a rodada sugere 70 mas eu faço
65; a projeção nunca fica sabendo disso"*. O motor order-up-to abre em
`estoque − backlog` e recalcula o pedido a cada chegada — falta o termo
**em-trânsito** (comprometido e ainda não recebido), o que faz a decisão manual
do gestor evaporar e gera um viés que troca de sinal conforme o tempo. Fecha a
pendência da Cobertura Alvo (§8). Decisões de projeto ainda em aberto: fonte do
on-order (ponte própria em `app` × espelho `public` do outro time × read-back no
Tiny), a **regra de ouro da reconciliação** (baixar o on-order no instante em que
vira estoque físico, evitando contagem dupla), e o faseamento (passo 1 =
"travar rodada futura comprometida" é baixo risco e recomendado primeiro). O
Tiny/Olist é a fonte da verdade da execução (qtd/data reais deslizam na fábrica);
o nosso banco guarda a intenção; o `ref:<uuid>` costura os dois.

## 2026-07 · Guard de auth leve nas páginas (`identidade_atual`) + UI de Pedidos em 2 modos
- ~~**`auth.identidade_atual()`**: a `5_Configuracoes.py` passou a usar um guard leve
  que lê `name`/`username`/`role` do `session_state`, em vez de chamar
  `verificar_acesso()` de novo. O `app.py` já reautentica pelo cookie a cada
  execução (inclusive na sessão nova pós-redirect OAuth) ANTES de a página rodar;
  chamar `verificar_acesso()` de novo criava um 2º `CookieManager` com a mesma
  `key="init"` e estourava `StreamlitDuplicateElementKey` no retorno do OAuth.~~
  → O motivo desapareceu com a migração para o login Google (2026-08): `st.user` vem
  do cookie lido no handshake do websocket e não instancia widget nenhum. A função
  continua existindo, agora como leitura barata do `session_state`.
- **Pré-validação simétrica da emissão**: `validar_pre_emissao_bling` espelha o
  `_olist` — dá o feedback (config incompleta, nada a emitir, item sem id) ANTES
  do clique, em vez de o erro do payload sumir.
- **UI da 4_Pedidos** reorganizada: `st.segmented_control` com dois modos (editar
  UM pedido × ação em LOTE) dentro de um único `@st.fragment` (`_area_trabalho`),
  para trocar de modo sem re-ler o topo (sem cache) nem "piscar". NÃO em
  `st.tabs` — fragment-que-rerroda dentro de tabs vaza conteúdo (bug #9158/#9313
  do Streamlit). Resumo da rodada em KPIs no topo, emissões com `st.status`, e o
  log de integração ganhou coluna "Detalhe / erro" (resumo legível do jsonb).

## 2026-07 · Observações dos pedidos: título curto vai no campo "interno"
Dois ajustes no texto que os pedidos de compra levam aos ERPs (`builder.py` +
`integracoes/{bling,olist}.py`):
1. O prefixo `AKU-PC ·` saiu do título e o separador `·` virou ` - ` (fácil de
   digitar na busca do Bling). Formato agora: `COLÉGIO - SUPERCAT - Rmm/aaaa`.
2. **Inversão dos campos**: o Bling mostra a coluna "Observação interna" na
   *listagem* de compras e busca por ela; então o **título curto** passou a ir
   em `observacoesInternas` (escaneável/buscável) e o **bloco completo** em
   `observacoes` (detalhe da rodada, aberto ao entrar no pedido). Antes era o
   contrário. Espelhado no Olist para consistência. A 1ª linha do bloco repete
   o título de propósito (autocontido). Só afeta pedidos congelados a partir
   daqui — o `titulo` é persistido no congelamento.

## 2026-07 · Migrações DDL por script (Management API), não mais copiar-e-colar
As migrações do schema `app` (`docs/sql/00N_*.sql`) deixam de ser aplicadas à mão no
SQL Editor: `python scripts/migrar.py aplicar` roda as pendentes e registra num ledger
`app.schema_migrations` (idempotente). **Por que não a `service_key` que o app já tem:**
ela fala com o **PostgREST**, que faz CRUD e **não roda DDL** — não é falta de permissão,
o verbo `CREATE/ALTER TABLE` não existe nessa API. DDL exige credencial de outro plano.
Escolhida a **Management API** (`POST /v1/projects/{ref}/database/query`) com um **Personal
Access Token**, em vez de conexão Postgres direta (`psycopg`): zero dependência nova
(`httpx` já existe) e o token é literalmente uma chave de API. **Trade-off aceito:** o PAT
é de CONTA (alcança todos os projetos do dono), enquanto a senha do banco seria escopada
ao projeto — mitigado mantendo o PAT **só no ambiente de quem migra** (env
`SUPABASE_ACCESS_TOKEN`), nunca no secrets.toml. **Por que fora do runtime do app** (script,
não botão no dashboard): (1) **menor privilégio** — o processo que atende cliques não pode
carregar uma credencial capaz de `DROP TABLE`; (2) o Streamlit reexecuta o script a cada
rerun, o que exigiria guardas para não migrar em loop. O project ref (não é segredo) sai de
`SUPABASE_PROJECT_REF` ou da `[supabase].url`. Comando `marcar` faz **baseline** das
migrações já aplicadas à mão (001/002) — registra sem rodar, senão o runner tentaria
recriar objetos existentes. Migrações precisam ser transaction-safe (o runner envolve cada
uma em `begin/commit` junto do registro no ledger — atômico).

## 2026-07 · Emissão de pedidos: Bling (compra) + Olist (venda), dois momentos
A ponte Simulador → ERPs deixa de ser manual (CSV). Um pedido nosso PRONTO agora vira
**pedido de COMPRA no Bling** (conta AK Uniformes, API v3 `POST /pedidos/compras`,
fornecedor = Art Kamizetas) e, num **segundo momento explícito**, **pedido de VENDA no
Olist/Tiny** (conta Art Kamizetas — a fábrica NÃO usa Bling; `POST /pedidos`,
`numeroOrdemCompra` = nº do Bling, cliente = AK Uniformes). **Por quê dois momentos e
não um botão só:** decisão do usuário — a compra é aprovada/emitida primeiro (gera o nº
que amarra a venda) e a venda pode ser disparada depois, possivelmente por outra pessoa.
**Ordem obrigatória** Bling→Olist é natural (a amarração depende do nº do Bling).
Descartada a ideia de importação por planilha: o Bling não importa pedidos de COMPRA por
planilha, e o Olist tem API v3 boa. **Estados** (evolução dos reservados na Fase 0, DDL
`003`): RASCUNHO→PRONTO→COMPRA_EMITINDO→COMPRA_EMITIDA→VENDA_EMITINDO→EMITIDO; os
`*_EMITINDO` são locks CAS anti duplo-clique (mesmo padrão do CONGELANDO). **Falha ANTES
do POST** → rollback ao estado anterior; **falha DEPOIS** (POST ok, gravar id falhou) →
fica travado em `*_EMITINDO`, UI oferece "Destravar" + aviso de conferir no ERP (a
idempotência por `bling_id`/`olist_id` não cobre esse caso — o id não chegou a ser
gravado). **Chaves e tokens no Supabase** (`app.integracao`, NÃO secrets.toml — filesystem
do Cloud é efêmero), geridos na aba **Integrações** de Configurações; OAuth2
authorization_code com `state` anti-CSRF **persistido no banco** (a sessão do Streamlit
morre no redirect) e callback no topo da 5_Configuracoes (`?code&state`); redirect_uri =
URL do app + `/configuracoes` (`url_path` fixo). SKUs idênticos nos 2 sistemas → mapa
SKU→id Olist via `GET /produtos` (a API do Olist referencia produto por id interno, não
SKU), com pré-validação de faltantes. Módulos: `pedidos/integracoes/` (repositorio, oauth,
bling, olist — clientes com `http` injetável; payloads PUROS) + `pedidos/emissor.py`;
auditoria em `app.integracao_evento` (nunca grava tokens). **Verificação sem escrita nos
ERPs** (decisão do usuário): preview do JSON na UI + GET de contrato do Bling + CAS que
bloqueia a 2ª sessão antes do POST. **Pré-requisitos externos pendentes:** registrar o app
no portal developer do Bling e criar o aplicativo no Olist (ambos com o redirect real);
coletar os IDs de negócio. `httpx` virou dependência explícita.

## 2026-07 · Visão Geral vira o cockpit único do plano de rodadas
A edição do **calendário de rodadas** (`rodadas_datas`) saiu de Configurações →
Produção e passou para a **Visão Geral do Simulador**, ao lado das coberturas alvo;
em Configurações fica só um ponteiro read-only mostrando as datas atuais. **Por
quê:** ao adicionar a coluna editável de cobertura alvo, "o plano de rodadas" ficou
partido em duas telas (datas num lugar, coberturas noutro) — conflito de arquitetura
de informação levantado pelo usuário. O princípio decisivo foi **editar onde se vê o
efeito**: cobertura E data mudam a simulação inteira, então ambas pertencem à tela
que mostra o resultado ao vivo (tela de Configuração é para parâmetros sem feedback
imediato). Datas e coberturas agora têm **preview de sessão** e um único botão
**"Salvar plano"** (admin) que persiste `rodadas_datas` + `cobertura_override`
juntos via `config_store` (o merge trata `rodadas_datas` como lista→substitui e
`planejamento` como deep-merge por chave). `lead_time` e `período histórico` seguem
em Configurações (parâmetros do motor, não "o plano"). O calendário usa um
**`st.multiselect` de mês/ano** (pills), não uma tabela: os disparos são sempre
1º-de-mês (o motor consome em resolução de mês e o `cobertura_override` é keyed
pela ISO), então o conjunto de opções é finito e as datas ficam normalizadas ao
dia 1 — trocou a lista longa de date-pickers por uma linha de pills que cresce. Segundo ajuste no mesmo
passo: a coluna de cobertura deixou de **pré-preencher todas as rodadas com a
cobertura natural** (parecia que o usuário tinha antecipado todas) — virou DUAS
colunas: "Cobertura natural (%)" read-only + "Cobertura alvo (%)" editável e **vazia
por padrão**, preenchida só onde há antecipação deliberada. Não-admin vê tudo com
editores travados.

## 2026-07 · Cobertura Alvo por rodada (antecipação deliberada de produção)
O planejador pode "engordar" uma rodada além da sua cobertura natural: coluna
editável **Cobertura alvo (%)** na Visão Geral (% da demanda ANUAL da rede). O
motor converte o % em extensão da janela de proteção (`_data_por_demanda_acumulada`
caminha a curva de demanda da rede até acumular o alvo) e dimensiona o
`EstoqueAlvo` sobre a janela maior; a rodada SEGUINTE encolhe sozinha pela
projeção forward (order-up-to é auto-liquidante) — a produção total do horizonte
se conserva (antecipar redistribui, não infla). **Por quê:** caso real de
jul/2026 — abastecimento atrasado; a diretoria quis puxar volume da R2 (Out, 75%)
para a R1 (Jul, 11%) sem mexer nas datas das rodadas. Decisões: knob em **%** e
não em tempo (a sazonalidade torna tempo não-linear — o motor converte % → data);
piso na cobertura natural e teto em 100%; keyed por `data_disparo` ISO (estável à
renumeração das rodadas); persistido em `planejamento.cobertura_override` junto
dos demais parâmetros. Preview ao vivo na UI (tabela + curva de estoque com a
linha "sem antecipação" tracejada) antes de salvar (admin). Smoke com dados
reais: R1 11%→39% (cobre até 12/Jan/27 — entra na alta → SS sobe p/ 99%), R2
75%→47%, R3–R5 intactas, Σ produção idêntica (43.452). Spec:
[requisitos/cobertura-alvo-rodada.md](requisitos/cobertura-alvo-rodada.md).

## 2026-07 · Parâmetros migrados do config.yaml para o Supabase (app.parametros)
Executada a migração deferida (ver "v1 vai ao ar…"): tudo que a página de
Configurações edita (**Categoria B** — metas, vm, logistica, demanda, colégios,
alias, segmentos, exceções, planejamento) vive em **`app.parametros`** (JSONB, 1
linha `default`) com auditoria append-only em **`app.parametros_historico`**
(quem/quando/estado completo). **`loader.carregar_config()`** é o ponto único de
leitura de config do app (páginas E scripts): `deep_merge(config.yaml ←
Supabase)`, cache 5 min, **degradação graciosa** (Supabase fora → yaml puro +
aviso). Regra do merge: dicts mesclam chave a chave, MAS coleções que o gestor
possui por inteiro (`colegios`, `colegios_alias`, `grupo_segmento`,
`excecoes_sku`, `planejamento.cobertura_override`) **substituem o bloco** — item
apagado na UI não ressuscita do default do yaml. **Por quê:** filesystem efêmero
do Streamlit Cloud — o save no config.yaml evaporava a cada redeploy, invalidando
a camada "gestor decide". O `config.yaml` segue no git como fonte dos defaults
(Categoria A: IDs de depósito, situações, thresholds); `ruamel.yaml` saiu do
caminho de escrita (e do requirements — nenhum código a importa mais). A tabela
`planejamentos` do plano congelado **não foi criada**: `app.rodada_congelada`
(Pedidos Fase 0) já cumpre o papel de cenário salvo. Porta de acesso:
`etl/config_store.py` (mesmo padrão de gateway testável do
`pedidos/repositorio.py`). DDL: `docs/sql/002_app_parametros.sql`; seed único:
`scripts/seed_parametros.py`.

## 2026-07 · Pedidos de Compra Fase 0: congelar rodada + rascunhos no schema `app`
Primeira fase da ponte Simulador → Bling: o output do `processar_fabrica` deixa de
morrer no CSV e vira documento. **Congelar rodada** = snapshot imutável (resultado
integral por SKU + config completo + data de referência — o motor ancora em
`Timestamp.now()`, recalcular depois diverge, então sem snapshot não há conferência
pedido × cálculo). Do snapshot nascem **pedidos de compra em rascunho** agrupados por
**Colégio × Super Categoria** (1 pedido nosso ↔ 1 futuro pedido de compra no Bling),
com `quantidade_sugerida` imutável vs `quantidade_final` editável (delta = auditoria).
**Onde:** schema **`app`** novo no mesmo Supabase (gravável; DDL em
`docs/sql/001_app_pedidos.sql`) — separado do `public` porque o `public` é o espelho
read-only da pipeline externa, e quando o espelho de `pedidos_compra` do Bling chegar
(roadmap do outro time), `app.pedido_compra` (intenção) × `public.pedidos_compra`
(realidade) ficam autoexplicáveis para o sincronizador futuro. **Consistência sem
transação PostgREST:** unique parcial (1 congelamento vivo por rodada mês×ano) como
trava anti duplo-clique do Streamlit; estado `CONGELANDO`→`ABERTA` como commit lógico;
transições por compare-and-swap; trigger no banco impede editar itens fora de RASCUNHO.
**Novo pacote `pedidos/`** (domínio transacional — `etl/` segue analítico/puro):
`estados.py` (máquina de estados; EMITINDO/EMITIDO/SINCRONIZADO já reservados),
`builder.py` (puro), `repositorio.py` (ÚNICA porta de escrita do Supabase). Página
nova `4_Pedidos.py` (admin). **Observações internas do Bling padronizadas** desde já:
`titulo` (`AKU-PC · COLÉGIO · SUPERCAT · Rmm/aaaa`) persistido + bloco completo sempre
recomposto por `montar_observacoes_bling` no momento do uso (totais refletem edições;
`ref: <uuid>` = chave de reconciliação com o espelho futuro). **Fora de escopo (fases
seguintes):** OAuth2 + emissão via API v3 (app no portal developer do Bling ainda não
registrado — pré-requisito; confirmar nome exato do campo `observacoesInternas`) e
sincronizador contra o espelho.

## 2026-07 · Calendário de rodadas: fonte única (fallback mensal removido)
O **fallback mensal** (`planejamento.rodadas`, meses 1–12 que repetiam todo ano) e o
override `rodadas_meses` foram **removidos**. O calendário explícito de datas
(`rodadas_datas`) passa a ser a **fonte única**. **Por quê:** as duas metodologias
rodavam em paralelo e **divergiam na UI** — a Visão Geral do Simulador simulava por
**meses fixos** (o multiselect "cenário de rodadas" default `[7, 10]`), enquanto a
Sugestão por SKU já lia as **datas explícitas**. Ao abrir "Sugestão por SKU" a tela
piscava as rodadas por data e revertia para as fixas, além de confundir (duas telas
ofereciam configurar meses fixos, metodologia antiga). Mudanças: `_candidatas_rodadas`
/ `_sequencia_rodadas` / `simular_politica_reabastecimento` / `simular_rodadas` perderam
o caminho mensal e o parâmetro de override; multiselects de meses fixos removidos das
páginas Simulador e Configurações; chave `rodadas` retirada do `config.yaml`. Sem
`rodadas_datas` (2+ datas), a Visão Geral só avisa e a Sugestão por SKU cai na cobertura
fixa (`fabrica.cobertura_meses`) — esse fallback de cobertura **permanece** (é outro
mecanismo, não a metodologia antiga). Suíte de testes atualizada. **Perda aceita:** o
"what-if" de antecipar rodada saiu junto; se voltar, deve ser um editor de **datas**
temporário, não meses fixos.

## ~~2026-07 · v1 vai ao ar com persistência via config.yaml (migração Supabase deferida)~~
> Superada pela entrada "Parâmetros migrados do config.yaml para o Supabase" acima.
Decisão consciente: subir a v1 com as configs no `config.yaml` **mesmo sabendo que no
Streamlit Cloud a escrita não persiste no redeploy** (filesystem efêmero). A migração
pro Supabase (retenção + cenários + auditoria) fica pra uma fase seguinte, para ir ao
ar mais rápido. **As decisões da migração estão CONGELADAS em
[migracao-supabase.md](migracao-supabase.md)** (3 categorias de dado, 3 tabelas, merge
no loader, plano em fases) — o plano de implementação futuro só executa, não
re-discute. **Por quê aceitar a persistência ruim agora:** o valor de ter o simulador
(demanda ancorada na alta, crescimento híbrido, order-up-to) rodando supera o
incômodo de re-configurar após um redeploy, que é raro. Impacto operacional enquanto
não migra: se o app reiniciar, os overrides do gestor (crescimento, proporção,
segmentos, exceções) voltam ao commitado — reaplicar pela tela.

## 2026-07 · Proporção da baixa: global + override manual (não por categoria)
A proporção da baixa saiu de **por Super_categoria** para **global** (Σbaixa/Σalta da
empresa, últimos 2 ciclos ≈ 0,43) + **override manual** por SKU
(`excecoes_sku[SKU].proporcao_baixa`) e por colégio (`colegios[COL].proporcao_baixa`),
cascata SKU→colégio→global (`proporcao_baixa_efetiva`). Chave obsoleta
`demanda.proporcao_baixa_override` (por categoria) removida. **Por quê — decidido por
backtest (2023-25), não por opinião:**
1. "Olhar só a baixa" vs "olhar o ano inteiro" são a **mesma conta** (proporção =
   peso_baixa/peso_alta) — WAPE 38,9% vs 38,2%. Falsa escolha.
2. Ancorar na alta **não é mais preciso** que usar a baixa própria do SKU — empatam
   (~38%), e nos gigantes a baixa própria até ganha. A vantagem da âncora é
   **robustez** (funciona p/ SKU novo/sem histórico), não precisão.
3. Categoria é o **pior** eixo (56% vs global 26% no teste de nível); mais
   granularidade **piora** (baixa esparsa → overfit).
4. Protótipo de híbrido por credibilidade (shrinkage baixa-própria⇄global): **não
   bate o global** — teto de erro ~48%, só redistribui erro entre faixas (ajuda os
   ~17 gigantes, piora o meio). Negativo útil: não construir a máquina; o override
   manual pega os mesmos gigantes de forma transparente.
- **Ruptura na baixa** reavaliada como **branda e auto-corrige** (falta 1 tamanho no
  fim da alta, volta em 2-3 meses; o dado do ano compensa) → não justifica modelo de
  cobertura/censura. E não é mensurável com o dado atual de qualquer forma.
- **Régua de esforço:** a baixa tem teto de erro alto **e** baixa alavanca (rola das
  sobras no calendário limpo) → parar de refinar aqui. Global + override e encerra.
- Editável na tela: coluna "Proporção baixa" no editor de Colégios (pré-preenchida com
  o global) + coluna `proporcao_baixa` no CSV de exceções (por SKU).

## 2026-07 · Segmento configurável + calendário de 5 rodadas + período histórico
Refinamentos após validação local com NEV e FAC:
- **Segmento como parâmetro** (`config.grupo_segmento`, editável na tela; default no
  código): o agrupamento grupo→segmento deixou de ser fixo. **EDF (Ed. Física, ~21%
  do volume) separado de Esporte** (ESP/EQP, times) — usos distintos que estavam num
  balde só. EFM→Médio, IDF→Infantil, FDF→Fundamental, EIF/TEI/DIA em baldes próprios.
- **Calendário explícito de 5 rodadas** (`rodadas_datas`): Jul/26, Out/26 · Mar/27,
  Jun/27, Out/27 (+ Mar/28 como fecho). Resolve o teto de cobertura: a rodada do pico
  (Out) passou a cobrir **5 meses (Nov→Mar)**, não 9 — as rodadas de Mar/Jun quebram
  o intervalo. Fecha a pendência do "teto por rodada".
- **Período histórico esclarecido**: define o FORMATO do ano (distribuição da baixa +
  base dos SKUs só-de-baixa), NÃO o tamanho do pico. O peso só é usado em 1 ponto
  (`distribuicao_mensal_baixa`); o peso do pico é só exibição. Deve ser janela larga
  (12+ meses); a estreita zera ~864 SKUs só-de-baixa.
- **Matriz de crescimento pré-preenchida** com o observado (coluna Observado + Origem):
  o sistema propõe, o planejador sobrescreve; célula igual ao observado fica viva.
- **Bugfix ruamel**: `pd.Timestamp` rejeita `DoubleQuotedScalarString` (a tela usa
  ruamel) → `str()` no editor de rodadas e em `_candidatas_rodadas`.

## 2026-07 · Crescimento híbrido: observado (colégio×segmento) + manual
O `+10% cego` (`fabrica.crescimento_pct` aplicado a todo SKU, tabela de colégios
vazia) punia quem cai e subestimava quem cresce. Adicionada uma **camada observada**
(`calcular_crescimento_observado`): mede o crescimento realizado nas ALTAS
(alta-sobre-alta — sinal limpo, a baixa tem ruptura de estoque) por colégio e por
**segmento** (nível intermediário `SEGMENTO_POR_GRUPO`: EF1·EF2·EFD→Fundamental,
EME·PRE·CUR→Médio, EDF·ESP·EQP→Esporte/EdFísica…), clamp [0.5,2.0], gate de volume
≥30 (senão vira ruído tipo DRM 22×). Entra na cascata de `taxa_crescimento_efetiva`
**abaixo dos overrides manuais** (manual do planejador sempre vence) e acima do
global. Flag `demanda.crescimento_observado_ativo`. **Por quê:** o crescimento é
centrado no colégio E na série (colégios expandem turmas em séries específicas — ex:
NEV Ensino Médio +51% com o colégio flat); e o dado não sabe de expansões futuras,
então precisa do override manual. **Efeito:** não muda o total da rede (~+11%),
redistribui para o mix certo. Validado nos dados: NEV Médio 1.10→1.51, LMN 1.10→0.71,
IBR Esporte 1.10→0.66. **Casos de borda:** OVD rescindiu (âncora=0 → demanda ~0
sozinho); colégios novos (CTE/DRM/SNC) sem histórico → caem no global até input
manual; previsão por alunos-por-turma p/ recém-contratados é FUTURO. Falta: pré-preencher
a matriz da UI (`5_Configuracoes`) com o observado + dashboard (protótipo feito fora do app).

## 2026-07 · Calendário explícito de rodadas + UI honesta do período
Refinamento da metodologia a partir do questionamento da diretoria ("por que a
sugestão dá 96 se vendi 62?"). Três mudanças:
1. **Calendário explícito** (`planejamento.rodadas_datas`, lista de datas ISO de
   disparo deste ano E do próximo): substitui a suposição de que as rodadas se
   repetem igual todo ano. Permite rodada atrasada este ano e antecipada no
   próximo; a última data só fecha o intervalo da penúltima. Vazio = fallback
   nos meses fixos (`rodadas`). Editor na página de Configurações.
2. **Split da demanda do período** no motor (`DemandaPeriodoAlta`/`Baixa` +
   `MesesIntervalo` + `data_chegada_seguinte`) e **UI honesta** na Sugestão por
   SKU: o cabeçalho da coluna diz o intervalo real coberto (ex: "Nov/26→Ago/27,
   9,0 meses") e separa a parcela do pico da parcela da baixa — a comparação
   "Demanda 81 vs Vendas Alta 62" comparava 9 meses com 3.
3. **Variação da Demanda medida dos dados** (2019→2026, razão real/âncora por
   SKU com crescimento agregado removido): CV por temporada ≈ 0,42–0,72 (bem
   acima dos 0,25 configurados), caindo com volume (banda A 0,60 / B 0,74 /
   C 0,85). Erro agregado da empresa é baixo (±8%) — o caos é no mix por SKU.
   Consequência estratégica: proteger SKU a 99% contra CV~0,6 via estoque é
   antieconômico; a resposta certa é encurtar a exposição (rodada reativa no
   meio do pico) e diferenciar NS. **Decisões de valor de CV e calendário
   definitivo: pendentes da diretoria** (cenários simulados em 2026-07).

## 2026-07 · Vocabulário único alta/baixa no motor de demanda
O código falava 3 dialetos para as mesmas duas estações (pico/manutenção/inglês).
Renomeado para o idioma do negócio: `pico_total`→`demanda_alta` (coluna
`PicoTotal`→`DemandaAlta`), `maint_total`→`demanda_baixa`,
`fator_manutencao()`→`calcular_proporcao_baixa()` (chave config
`fator_manutencao_override`→`proporcao_baixa_override`),
`shape_manutencao()`→`distribuicao_mensal_baixa()`, `pico_raw`→`vendas_ultima_alta`,
`tem_pico`→`vende_na_alta`, `vendas_manut_janela`→`vendas_baixa_recentes`. Chaves
`planejamento.sazonalidade_inicio/fim`→`periodo_historico_inicio/fim` (a UI já
chamava de "Período histórico"; a chave é que não). **Por quê:** a diretoria lia
`fator_manutencao`/`shape`/`maint_total` e não entendia sem tradutor; a fórmula
central agora lê `demanda_baixa = demanda_alta × proporcao_baixa`. Sem mudança de
metodologia — só nomenclatura (mesmo espírito do rename DI/SS/S/OH). De→Para
completo no [glossário](glossario.md). Aproveitado: removida linha morta em
`fabrica.py` (`pico_total` atribuído e nunca usado). **Atenção:** config antigo com
as chaves `sazonalidade_*`/`fator_manutencao_override` é ignorado silenciosamente
(leituras usam `.get` com default) — config.yaml renomeado junto no mesmo commit.

## 2026-07 · Limpeza de parâmetros obsoletos + UI por subsistema
Auditoria da página de Configurações contra o uso real no código antes da migração
para o Supabase. **Removidos 3 parâmetros mortos** (a UI mostrava, nenhum motor lia):
`planejamento.buffer_pct` (o order-up-to tira a margem do nível de serviço, não de um
buffer %), `logistica.dias_cobertura_minima` e as colunas `dias_analise`/`sazonalidade`
das exceções de SKU (resquício pré-order-up-to; só `vm` e `correcao` são consumidos).
O formulário da Aba 1 foi **reorganizado nos 3 subsistemas** da metodologia atual —
Comercial (Daily), Reposição de Loja (VM Dinâmico + fallback) e Produção (Demanda +
Planejamento + fallback da Fábrica) — no lugar das 6 seções soltas. `fonte.nome`
corrigido de "Google Sheets" para "Supabase". **Por quê:** não faz sentido carregar
knob morto para dentro do schema novo do Supabase; a reorganização espelha os 3 motores
reais (`daily`/`vm_dinamico`/`demanda`). Passo 1 da migração config.yaml → Supabase.

## 2026-07 · Termos do motor renomeados para português
As colunas/variáveis do motor order-up-to passaram de siglas em inglês para nomes
em português: `DI`→`DemandaPeriodo`, `SS`→`EstoqueSeguranca`, `S`→`EstoqueAlvo`,
`OH`→`EstoqueProjetado`; locais `z`→`fator_servico`, `cv`→`variacao_demanda`.
**Por quê:** a diretoria não entendia as siglas ao ler as fórmulas; o padrão do
projeto é código em português. Sem mudança de metodologia — só nomenclatura. A chave
de config `cv_demanda` também foi renomeada para `variacao_demanda` (config.yaml +
leitura/escrita na página de Configurações). Ver mapeamento no [glossário](glossario.md). Onde uma sigla curta ajuda (glossário), usa-se a inicial intuitiva do nome — **FS** (Fator de Serviço), **VD** (Variação da Demanda), **DP** (Desvio-Padrão) — no lugar dos símbolos de estatística `z`/`cv`/`σ`, cujas letras não têm relação com o nome.

## 2026-07 · Documentação de processo no repo (`docs/`)
Criada esta estrutura `docs/` para registrar arquitetura, dados, regras de negócio
e metodologia versionadas junto ao código. **Por quê:** decisões e metodologia
estavam só em memória de sessão da IA e no `CLAUDE.md`; o time precisa de uma fonte
canônica humana e durável.

## 2026-07 · Abatimento de estoque explícito na Visão Geral
Cada rodada mostra `Alvo (demanda+segurança) − estoque útil = Produção`. **Por
quê:** dúvida legítima da diretoria ("o número considera o estoque existente?").
Esclarecido que **sim, mas por SKU** — estoque no tamanho errado não abate, então
dos ~10k em estoque só ~5k reduzem o pedido do pico.

## 2026-07 · Auditoria de cálculos — 3 bugs corrigidos
Revisão minuciosa do motor após números suspeitos. Corrigidos:
1. **Estoque de segurança escalava linear** com o intervalo (`z×cv×DI`). Passou a
   `z×cv×DI/√meses` (Silver-Pyke-Peterson) — sem isso a rodada de 9 meses inflava
   3× (R2 de 24k→18k).
2. **Detecção da temporada quebrava** se `janela_alta` viesse fora de ordem da UI.
   Corrigido com ordenação cronológica robusta (`_ordenar_janela_cronologica`).
3. **186 SKUs que só vendem na baixa recebiam demanda 0** (âncora só no pico).
   Corrigido com fallback por vendas de manutenção recentes.

## 2026-07 · Metodologia de PCP: order-up-to ancorado na alta
Substituído o dimensionamento por "sazonalidade-peso por mês + % manual por rodada"
pela política **order-up-to (R,S) com projeção forward**, ancorando a demanda na
última temporada de alta. Ver [metodologia-pcp.md](metodologia-pcp.md). **Por quê:**
o modelo anterior misturava conceitos (venda mensal, cobertura por tempo, % em alta)
que não se comunicavam; a diretoria queria uma tela que servisse tanto para
planejar quanto para emitir o pedido, com a mesma conta. Decisões de negócio que
fundamentaram: nível de serviço alta 99% / baixa 92%; fábrica própria (LT ~4 sem);
alta = Dez-Jan-Fev; capacidade não é gargalo; uniforme não perece.
- **Sliders de % por rodada REMOVIDOS** — o tamanho de cada rodada emerge da
  projeção, não de um % manual.
- **ESTE ANO: 2 rodadas** (`[7, 10]`), 3 no futuro.

## 2026-07 · Crescimento por (colégio × grupo) com toggle
`taxa_crescimento` deixou de ser só por colégio e passou a aceitar override por
grupo/série (matriz colégio×grupo na UI). Vale para fábrica e VM de logística, com
toggle liga/desliga em cada um. **Por quê:** alguns colégios só crescem produtos de
uma série (ex: ensino médio); o toggle permite comparar cenário com/sem crescimento.

## 2026-07 · VM Dinâmico migrado do Excel para config.yaml
Os parâmetros do VM (Visual Merchandising / reposição de loja) saíram do
`data/Parametros_VM.xlsx` (arquivo local, fora do git, ausente em deploy) para o
`config.yaml`, editáveis pela página de Configurações. **Por quê:** sem o Excel, a
Logística caía para um VM fixo de 10 unidades igual para todo SKU — o motor de
cálculo por venda já existia, só faltava a fonte dos parâmetros.

## 2026-06 · Migração Google Sheets → Supabase
A fonte de dados passou de Google Sheets (via Apps Script) para Supabase (espelho
do Bling via PostgREST). **Por quê:** confiabilidade e performance; o dashboard
substitui o fluxo Apps Script + Looker Studio.

---

## Pendências (decisões em aberto)

- **Teto de cobertura da última rodada (2 rodadas):** com 2 rodadas, o modelo faz a
  R2 (Out) cobrir ~9 meses (até a rodada do ano seguinte). A diretoria quer que ela
  cubra só "pico + gordura até fim de março". Opções: (a) usar 3 rodadas mesmo este
  ano; (b) implementar um parâmetro de horizonte máximo por rodada (deixaria
  Abr-Jul descoberto, por conta da sobra). **Não decidido / não implementado.**
- **Calibração de `variacao_demanda`** (0,25) e do fator de manutenção (~20% acima do
  real) — ajuste fino, não bug.
