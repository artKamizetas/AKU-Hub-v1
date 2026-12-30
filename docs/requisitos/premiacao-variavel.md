# Metas e Premiação — planos de comissão e bônus por mês

**Status (30/12/2026):** entrega 1 implementada (motor, plano do mês, ajustes, fechamento; DDL 017). Entregas 2 a 5
são proposta. As respostas do Diogo e o que segue aberto estão no §11. Complementa `metas-escalonadas.md` e `cotas-vendedor.md`, que continuam valendo.

## 1. Problema e objetivo

A premiação é calculada fora do Hub, a política muda por mês (sazonalidade, testes) e o vendedor não sabe
quanto já ganhou. O Hub já tem o que alimenta a conta: vendas, metas, cotas, PA e entrada/saída da equipe.

O gestor passa a: criar planos, simular, ativar por mês × unidade × função, acompanhar e fechar o mês.
O vendedor passa a ver quanto já garantiu e o que falta para o próximo prêmio.

**Fora do escopo:** folha de pagamento, encargos, e lançamento de contas a pagar no Bling.

## 2. Princípios

1. **Meta e plano são coisas separadas.** Meta = quanto precisa vender. Plano = quanto isso paga. O único
   elo é o **nível atingido** (não meta / Prata / Ouro / Diamante). Trocar o plano não mexe na meta e vice-versa.
2. **O mês é a unidade de trabalho.** Metas, equipe, plano e fechamento do mesmo mês ficam na mesma tela.
3. **O mês ativado usa uma cópia do plano.** Editar o plano na biblioteca não altera mês já ativado.
4. **Mês fechado não se recalcula.** Valores, regras e pedidos usados ficam gravados.
5. **Todo valor se explica.** Cada R$ tem a memória: base × percentual, bônus × dias, indicador × alvo.
6. **Um motor só.** Simulação, tela do vendedor e fechamento chamam a mesma função.

## 3. Regras decididas (Diogo, 29 e 30/12/2026)

### 3.1 Política do mês

Percentuais, bônus, cargos e nomes **não ficam neste repositório, que é público**: moram no banco
(`app.premio_ativacao` e `app.premio_equipe`) e aparecem na página Premiação. Forma da política de dezembro/2026:

- Um percentual por cargo (Júnior, Pleno) × nível da meta, sobre **toda** a venda do mês, não só o excedente.
- Um bônus fixo por nível, igual para todos os cargos.
- Supervisor: percentual sobre a venda da loja, menor quando a loja não bate a Prata, mais o mesmo bônus.

### 3.2 Regras gerais

- **Vendedor:** meta individual e venda própria. **Supervisor:** meta, venda e indicadores da loja; a venda
  dele entra na loja e não paga comissão individual.
- **Bônus proporcional:** `bônus × dias de loja trabalhados ÷ dias de loja do mês`. Ex.: 8 de 24
  dias → um bônus de R$ 240 vira R$ 80. A comissão não é reduzida (já incide só sobre o que a pessoa vendeu).
- **Base:** venda atendida, líquida de desconto (o `Valor` do Daily).
- **Loja errada:** segue a chave que já existe no Daily (`daily.loja_trocada.conta_na_meta`): conta para a
  meta → conta para a premiação. "Vendedor errado" não paga a nenhum vendedor; conta para a loja.
- **Encomendas:** plano próprio, visão separada, fora da meta da loja física.
- **Janeiro/2027:** comissão + bônus em Ouro e Diamante + indicadores (grupo de produto, PA). A definir.

## 4. Conceitos

| Conceito | O que é |
|---|---|
| **Unidade de venda** | Onde a venda acontece: Natal, Mossoró, Encomendas, a loja nova. Agrupa uma ou mais lojas do Bling |
| **Função** | Vendedor ou Supervisor |
| **Cargo** | Júnior, Pleno, Sênior: os atuais Nível 1/2/3 (peso na meta), agora também escolhem a tabela de comissão |
| **Plano** | Conjunto de blocos, para uma função |
| **Ativação** | Plano × mês × unidade |
| **Apuração** | O cálculo ao vivo |
| **Fechamento** | A apuração congelada para pagamento |

**Por que "unidade de venda" e não `depositos.lojas`:** aquela lista é de lojas com estoque e alimenta
Logística, Transferências e sortimento. Pôr Encomendas ali criaria reposição para uma loja sem prateleira.
A unidade é um cadastro novo e só comercial:

```
comercial.unidades = {
  "Natal":      {lojas_bling: ["203379922"], tipo: "loja",  tem_meta: true},
  "Mossoró":    {lojas_bling: ["203575032"], tipo: "loja",  tem_meta: true},
  "Encomendas": {lojas_bling: ["203387145"], tipo: "canal", tem_meta: false},
}
```

- Loja do Bling fora de qualquer unidade (Atacado, E-commerce, pedido sem loja) não paga nada e **aparece**
  na apuração como "venda sem plano". Nada some calado.
- Venda em outra **loja física** segue o plano da loja da pessoa ("venda é venda"). Venda em **canal** segue
  o plano do canal.
- **Mudança de comportamento no Daily:** hoje a venda em Encomendas soma na meta individual do vendedor
  (`processar_daily` não filtra a loja). Passa a somar só venda de unidade `tipo: loja`.

## 5. O plano: blocos

| Bloco | Campos | Exemplo |
|---|---|---|
| `comissao` | base (venda da pessoa ou da unidade); % por cargo × nível da meta, ou % único | Dezembro; Encomendas |
| `bonus_nivel` | R$ por nível, por cargo se precisar | valor crescente de Prata a Diamante |
| `indicador` | métrica, filtro, faixas alvo → R$ | PA ≥ 3,8 → R$ 80 |
| `por_peca` | grupo de produto, R$ por peça, teto | R$ 2 por moletom |
| `campanha` | indicador ou por peça com início/fim, ou prêmio por colocação | 1ª quinzena |

Opções comuns: **só a partir do nível** (ex.: Ouro), **proporcional aos dias** (padrão ligado nos bônus
fixos), **mínimo de pedidos** (evita PA alto com 3 vendas) e **teto do plano** (opcional).

**Métricas do catálogo** (já existem no ETL ou saem dele): faturamento, PA, ticket médio, % de vendas com
conjunto (cima + baixo), % de vendas com 1 peça, peças ou R$ de um grupo (super categoria, colégio, série).
Valor por grupo exige ratear o desconto do pedido entre os itens, na proporção do valor bruto.

```json
{"funcao": "vendedor", "blocos": [
  {"tipo": "comissao", "base": "pessoa",
   "tabela": {"Júnior": {"nenhum": 1, "prata": 2, "ouro": 2, "diamante": 2},
              "Pleno":  {"nenhum": 1.5, "prata": 2.5, "ouro": 2.5, "diamante": 2.5}}},
  {"tipo": "bonus_nivel", "valores": {"prata": 40, "ouro": 80, "diamante": 120}, "proporcional": true}]}
```

**Cálculo de uma pessoa no mês**

```
para cada unidade em que ela tem venda (ou que supervisiona):
    plano    = ativação(mês, unidade, função)          # ausente → "sem plano", R$ 0 e aviso
    contexto = {venda, nível, cargo, PA, itens, fração de dias}
    linhas  += [bloco(contexto) → {rótulo, conta, valor}]
total = arredondar(Σ linhas, 2) + ajustes manuais
```

## 6. Fluxos

### 6.1 Diretoria: preparar o mês (uma vez por mês)
1. **Metas**: meta da unidade em 3 níveis e PA. Atalhos atuais (propor, copiar, replicar).
2. **Equipe**: quem está, função, cargo, entrada e saída. Herda do mês anterior. "Definir cotas" congela.
3. **Plano**: um para vendedores e um para supervisor, por unidade. Atalho "Repetir o mês anterior".
4. **Simular e publicar**: custo se a equipe ficar em cada nível e quanto o plano pagaria num mês passado.
   Publicar grava a cópia das regras e libera a visão do vendedor.

Mudar plano ou meta de um mês já publicado é permitido, pede motivo e fica no histórico.

### 6.2 Supervisor: todo dia
Daily como hoje. No card de cada vendedor da sua loja, o prêmio garantido e o do próximo nível.
Em "Meu mês", o próprio prêmio e o da equipe.

### 6.3 Vendedor: no celular, quando quiser
Abre direto em "Meu mês". Não vê o Daily nem o prêmio dos colegas.

### 6.4 Diretoria: fechar o mês (início do mês seguinte)
1. **Pendências** a resolver ou aceitar: vendas a conferir, venda sem vendedor, venda sem plano, entrada ou
   saída sem data, pessoa sem cargo.
2. **Conferir** pessoa a pessoa, com a memória. Ajuste manual exige motivo.
3. **Fechar**: congela. Folha para impressão/CSV e recibo individual.
4. **Marcar como pago.**

Reabrir exige motivo e guarda a versão anterior. Pedido cancelado ou alterado depois do fechamento não muda
o mês fechado: o Hub mostra a diferença e propõe um ajuste no mês seguinte.

```
RASCUNHO ──publicar──▶ PUBLICADO ──mês acaba──▶ EM CONFERÊNCIA ──fechar──▶ FECHADO ──▶ PAGO
                          ▲ │ alterar (motivo)                      │
                          └─┘                    reabrir (motivo) ◀─┘
```

## 7. Telas

Todos os nomes e números dos desenhos são fictícios.

### 7.1 Nova página "Metas e Premiação" (diretoria)
Recebe tudo o que hoje está em *Configurações → Comercial*, que deixa de existir lá (um endereço por
parâmetro; fica um link). Três visões:

**O mês**
```
Metas e Premiação            [ ‹ Janeiro 2027 › ]        ● Rascunho
[ O mês ]  [ Planos ]  [ Fechamento ]
┌ 1 Metas ✔ ─────┬ 2 Equipe ⚠ ────┬ 3 Plano ○ ─────┬ 4 Publicar ○ ───┐
│ Natal 100 mil  │ 1 sem cargo    │ falta escolher │ custo previsto  │
│ Mossoró 50 mil │ 10 pessoas     │                │ R$ 1 a 2 mil    │
└────────────────┴────────────────┴────────────────┴─────────────────┘
(o passo escolhido abre embaixo, um por vez)
```

**Planos** — biblioteca (nome, função, meses em que rodou, custo real) e construtor: blocos à esquerda,
frase em português e simulação à direita. "Vendedor Pleno que fizer R$ X e bater Ouro recebe R$ Y."

**Fechamento** — pendências, tabela por pessoa (comissão, bônus, indicadores, ajuste, total), memória ao abrir
a linha, Fechar.

### 7.2 Nova página "Meu mês" (vendedor e supervisor)
Celular primeiro: uma coluna, número grande, sem tabela.
```
Olá, Ana                                atualizado 11:06
JÁ GARANTIDO          R$ 100,00
🥈 Prata  ▓▓▓▓▓▓▓▓▓▓▓▓░  faltam R$ 1.000
          chegando lá: cerca de R$ 200
HOJE: 2 vendas · R$ 210 · PA 4,0
PRÓXIMOS PRÊMIOS   🥇 R$ 300   💎 R$ 400
CONQUISTAS   PA acima de 3,6 · 4 dias seguidos vendendo
Como é calculado ▸
```
Jogo: régua até o próximo prêmio, missão do dia (R$ que falta ÷ dias restantes), recorde pessoal, sequência,
comemoração ao mudar de nível. Ranking só em % da meta. O supervisor tem também a aba "Equipe".
A diretoria usa "ver como" para conferir a tela de alguém.

### 7.3 Outras telas afetadas

| Tela | Mudança |
|---|---|
| Daily | prêmio no card do vendedor (diretoria e supervisor da loja); links que apontam para Configurações; Encomendas fora da meta |
| Daily, Vendas a conferir | avisa quando o mês da venda já foi fechado |
| Configurações | sai "Comercial"; em Usuários entra "Vendedor no Bling" |
| Página Inicial | aviso à diretoria: mês sem plano, mês a fechar |
| Logística, Produção, Pedidos, Transferências | nenhuma |

## 8. Dados

**Ficam onde estão** (`app.parametros`): metas, equipe, níveis e cotas.

**Entrega 1 (DDL 017, porta única `premiacao/repositorio.py`):**

| Tabela | Conteúdo |
|---|---|
| `premio_ativacao` | regras que valem em competência × unidade × função; a versão anterior vai para `historico` por trigger |
| `premio_equipe` | por mês: cargo de cada vendedor e supervisor de cada loja |
| `premio_ajuste` | valor (+/−) com motivo obrigatório |
| `premio_fechamento` | a folha inteira numa linha (atômico): linhas com memória e pedidos, foto da configuração, avisos aceitos, versão, status |

`app.usuario.premiacao` (booleano): quem vê os valores e fecha. Mês FECHADO ou PAGO trava as outras três
tabelas por trigger; PAGO não reabre.

**Por que tabela e não `app.parametros`:** a página de Configurações grava o bloco inteiro a partir de um cache
de 5 minutos; valor que vira pagamento não pode ser desfeito por um "Salvar" de outra tela.

**Duas pessoas ao mesmo tempo:** toda gravação leva a versão do mês que a pessoa via (`fechamento.versao_do_mes`);
se alguém mexeu no meio, o repositório recusa. E o clique em "Fechar" só abre a janela se a folha recalculada for
igual à que estava na tela (`assinatura_da_folha`).

**Supervisor que troca no meio do mês:** cada um com seus dias; recebe a comissão da venda da loja nesses dias e o
bônus proporcional, pelo nível que a loja atingiu no mês. Dois na mesma loja nos mesmos dias é recusado.

**Quem já saiu** pode receber ajuste: ganha uma linha "Só ajuste" na folha.

**Cargo × nível em dezembro:** a meta foi igual para todos por decisão da diretoria. Por isso o cargo mora em
`premio_equipe` e só escolhe o percentual. A entrega 2 unifica os dois (Júnior/Pleno/Sênior passam a ser os
níveis, com peso na meta) e o override deixa de ser necessário.

**Entrega 2:** biblioteca `premio_plano` e `comercial.unidades`. **Entrega 3:** `app.usuario.vendedor_id`.

## 9. Código

```
premiacao/
  planos.py        puro: formato, validação e tabela da tela
  contexto.py      puro: o resultado de cada pessoa, a partir do processar_daily
  motor.py         puro: contexto + regras → linha da folha, com a conta
  fechamento.py    puro: pendências, foto, resumo
  folha.py         puro: impressão A4 (folha + recibos) e CSV
  repositorio.py   porta de app.premio_*
pages/7_Premiacao.py
(entregas 2 e 3: indicadores.py, simulacao.py, acesso.py, pages/8_Meu_Mes.py)
```

- `etl/metas.py` segue dono de meta, cota e nível. O motor **consome** `processar_daily`; não recalcula venda.
- `metas.dias_de_loja_no_mes` dá a fração de dias do bônus.
- **Acesso no servidor:** `acesso.recortar(apuração, usuário)` filtra antes de qualquer desenho; vendedor sem
  `vendedor_id` não vê número nenhum. Supervisor é limitado por `app.usuario.local` (vazio não libera prêmios).
- `PAGINAS_POR_ROLE["vendedor"]` passa a só "Meu mês".

**Testes obrigatórios:** dezembro inteiro como caso de referência; bordas de nível (centavo abaixo/acima);
dias parciais; dois canais na mesma pessoa; plano ausente; edição do plano sem afetar mês ativo; fechamento
imutável; vendedor não acessa outra pessoa; soma das linhas = total.

## 10. Entregas

| # | Entrega | O que destrava |
|---|---|---|
| 1 | **Feita:** motor, plano do mês, equipe, ajustes, fechamento, folha e recibos | pagar dezembro pelo Hub |
| 2 | Página "Metas e Premiação": mês em 4 passos, construtor com indicadores, simulador, unidades e plano de Encomendas | decidir e publicar janeiro |
| 3 | **Revisão dos perfis de acesso** (§10.1) | quem vê o quê antes de abrir para a equipe |
| 4 | "Meu mês", vínculo do login, prêmio no Daily | a equipe acompanhar |
| 5 | Campanhas, colocação, conquistas, diferença pós-fechamento | sazonalidade e jogo |

### 10.1 Perfis de acesso (atividade pedida pelo Diogo)

Hoje há administradores demais, e admin vê tudo, muda parâmetros, emite pedido e gerencia usuários. Ponto de partida:

| Perfil | Vê | Pode |
|---|---|---|
| Diretoria | tudo, inclusive prêmios | fechar o mês, planos, usuários |
| Gestão | tudo, menos prêmios | operar; parâmetros da própria área |
| Supervisor | Daily, Logística, Transferências, prêmios da sua loja | aprovar reposição |
| Vendedor | só "Meu mês" | nada |
| Estoque / Loja | Transferências (e Logística, no CD) | separar, receber |

A decidir com o Diogo: em qual perfil fica cada pessoa; quem emite pedido de compra; quem muda
parâmetro. Até lá, o acesso à Premiação é uma marca por pessoa (`app.usuario.premiacao`), fora do perfil.
Só quem já tem a marca (ou está no break-glass) pode dar ou tirar: admin comum não se dá acesso.

## 11. Respostas do Diogo (30/12/2026) e o que segue aberto

| Tema | Decisão |
|---|---|
| Meta do Pleno em dezembro | igual à do Júnior: vale a meta do sistema |
| Supervisor sem bater a Prata | percentual menor (valores no banco) |
| Encomendas | o supervisor também ganha |
| Supervisor que também vende | ganha como supervisor e vende com cota de vendedor, sem prêmio individual |
| Lojas com meta | AKU Natal e AKU Mossoró |
| Loja nova | interna, para formalizar o que não entra em meta, com um vendedor que não é de loja nenhuma: sem meta e sem prêmio |
| Quem fecha | a diretoria técnica |

**Aberto ❓:** percentuais de Encomendas e quando ela conta (proposta: pedido atendido); o plano de janeiro.

## 12. Riscos

- **Trabalhista:** comissão e prêmio têm tratamento diferente em férias, 13º, descanso remunerado e encargos,
  e mudar regra com frequência pede cuidado. Validar com contador ou advogado antes de publicar janeiro.
- **Comparar planos de meses diferentes** mistura plano e sazonalidade: usar o simulador no mesmo mês.
- **Dias:** a meta de quem entra no meio do mês usa dias corridos e o bônus usará dias de loja. Proposta:
  alinhar a meta a dias de loja a partir de um mês novo, sem tocar nos passados.
- **Venda registrada no vendedor errado** passa a valer dinheiro: a conferência antes do fechamento é essencial.
