# B3AI SCALPER VWAP — robô e teste de lucratividade

> **Conclusão honesta primeiro:** nenhum scalper testado mostrou lucro **estatisticamente confiável** depois dos custos.
> O robô entregue usa a única família que mostrou vantagem antes dos custos (reversão à VWAP). Mesmo ela ficou com
> resultado líquido **indistinguível de zero** (t < 0,5). O EA vem em **PAPER**. O modo **REAL** existe a pedido do
> usuário, mas só liga com confirmação digitada, trava de lote e limite de perda diária em R$ (seção 5.1).

## 1. Arquivos

| Arquivo | O que é |
| --- | --- |
| `mql5/B3AI_SCALPER_VWAP.mq5` | EA autônomo (v1.30, filtro contra a tendência do dia ligado): calcula o sinal sozinho e roda no **Strategy Tester** com ticks reais do WIN |
| `scalper/backtest.py` | Backtester em Python com a **mesma lógica** do EA e regras anti-autoengano |
| `scalper/research.py` | Pesquisa walk-forward (escolhe no treino, mede no teste) e `--ea` (configuração congelada) |
| `dados_teste/bvsp_m1/m2/m5.csv` | Ibovespa intradiário (Yahoo): M1 19 pregões, M2 30, M5 60 (set–dez/2026) |
| `tests/test_scalper_backtest.py` | Testes do motor: entrada na abertura seguinte, stop antes do alvo, gap, custos, sem look-ahead, paridade com o EA |

## 2. Regras do backtest (para não se enganar)

- O sinal sai na barra **fechada** e a entrada é na **abertura da barra seguinte**.
- Se stop e alvo são tocados na mesma barra, conta o **stop**. Um gap que passa do stop executa no preço da abertura.
- Custo por operação: **10 pts de atrito** (spread + slippage, ida e volta = 2 ticks) **+ R$ 0,50/contrato**
  (≈ 12,5 pts). Sensibilidade testada de 0 a 15 pts.
- Máximo de 4 operações/dia, pausa em −2R, nenhuma entrada nas últimas 6 barras e zeragem no fim do pregão.
- Os parâmetros são escolhidos **só no treino** (60 % iniciais dos pregões). O teste (40 % finais) é visto uma vez.

## 3. Resultados

### 3.1 Melhor configuração do treino → teste (custo 12,5 pts)

| TF | Estratégia | Treino E/op (t) | **Teste** E/op (t) |
| --- | --- | --- | --- |
| M2 | Rompimento da abertura (ORB) | +166,8 pts (t +2,80) | **−71,6 pts** (t −0,79) |
| M5 | Reversão VWAP | +74,0 pts (t +2,12) | **−64,1 pts** (t −1,53) |
| M5 | Barra de exaustão | +78,1 pts (t +2,10) | **−76,8 pts** (t −1,60) |
| M2 | Donchian 24 | +48,1 pts (t +0,99) | +57,4 pts (t +1,08) — no M5 a mesma família perde |
| M1 | Pullback EMA | +34,0 pts (t +1,06) | +18,0 pts (t +0,43) — no M2 perde |

O que parecia o melhor no treino perdeu no teste. É a assinatura de **sobreajuste**: com 60 pregões e dezenas de
combinações, alguma sempre parece ótima no passado.

### 3.2 Robustez por família (mediana sobre TODAS as configurações)

Sem custo, a **reversão à VWAP** é positiva em 97 % (M1), 89 % (M2) e 78 % (M5) das configurações. É o único sinal
estrutural encontrado: o índice tende a voltar à VWAP no intradiário. Rompimentos (ORB e Donchian) são negativos em
quase todas as configurações. Com 10 pts de custo, a vantagem da VWAP cai para cerca de zero, e no terço mais recente
(tendência forte de queda) ela perde.

O filtro de tendência (inclinação da VWAP), testado depois, **piorou** M1 e M2 e por isso foi descartado.

### 3.3 Configuração congelada do EA (Dev 2,5 ATR · stop 1,5 ATR · alvo 1R · saída 6 barras)

`python b3_mt5_paper/scalper/research.py --ea`

| Dados | Negócios | Acerto | E/op líquida | PF | Total/contrato | DD máx | t |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M1 (19 pregões) | 69 | 55 % | +9,1 pts | 1,11 | R$ +125 | R$ 181 | +0,36 |
| M2 (30 pregões) | 107 | 50 % | −11,3 pts | 0,92 | R$ −242 | R$ 712 | −0,33 |
| M5 (60 pregões) | 152 | 49 % | +15,7 pts | 1,10 | R$ +478 | R$ 1.638 | +0,48 |

Em R a expectativa é levemente **negativa** (−0,03R): os pontos positivos vêm de poucos dias de ATR alto. Com
t < 1, **não há evidência de lucro**. O drawdown (R$ 1.638) é mais de 3× o ganho do período.

### 3.4 Limitações dos dados

- Os dados são do **Ibovespa à vista**, não do WIN. O futuro tem outro horário (abre às 9h), outro ruído e volume real.
  A VWAP aqui é TWAP, porque o índice não tem volume no Yahoo.
- 60 pregões num único regime (queda de ~188 mil para ~168 mil pontos) é pouco. Um mês diferente pode inverter tudo.
- O Yahoo só fornece 60 dias em M5 e cerca de 30 em M1. Para um teste sério é preciso o histórico do WIN da própria
  corretora (seção 4).

## 4. Como testar de verdade no MT5 (o teste que falta)

1. Copie `B3AI_SCALPER_VWAP.mq5` para `MQL5\Experts` (pasta de dados) e compile com F7: **0 erros**.
   *O fonte não pôde ser compilado no ambiente de desenvolvimento.* Se o MetaEditor apontar erro, mande a mensagem.
2. Strategy Tester (Ctrl+R):
   - Expert: `B3AI_SCALPER_VWAP` · Símbolo: `WIN$N` (ou o contínuo da XP) · Período: **M5**
   - Modelagem: **"Cada tick baseado em ticks reais"** (sem isso o resultado não vale nada para scalper)
   - Intervalo: **12 meses ou mais**
   - Parâmetro `InpModo = DEMO`, para o testador executar as ordens e gerar o relatório
   - Comissão: configure no símbolo/testador o custo real da sua nota de corretagem
3. **Não otimize.** Rode só a configuração padrão. Se quiser otimizar, use o *forward* do testador (1/3 do período
   fora da amostra) e julgue **apenas** o forward.
4. Critério mínimo para continuar: lucro líquido positivo no período inteiro **e** em cada metade, PF ≥ 1,2,
   ≥ 200 operações e drawdown < 1/3 do lucro. Se não passar, a conclusão é **não operar**.
5. Se passar: rode em conta **demo** por pelo menos 20 pregões com `InpModo = DEMO` e avalie o CSV:
   ```bash
   python tools/analisar_paper_trades.py "%APPDATA%\MetaQuotes\Terminal\Common\Files\B3AI_SCALPER_TRADES.csv" --custo-rt 1.00 --slippage 5
   ```

## 5. Proteções do EA

- **PAPER** por padrão. **DEMO** envia ordens só em conta demo ou no testador, e recusa conta real.
- **REAL** envia ordens na conta real, com as travas da seção 5.1.
- Stop e alvo **enviados com a ordem** (ficam no servidor), saída por tempo, zeragem às 16:55 e nenhuma entrada após
  16:30.
- Máximo de 4 operações/dia, pausa no −2R do dia e filtro de spread (10 pts desde a v1.37).
- Estado do dia e da posição salvo em variáveis globais: sobrevive a reinício do terminal.
- CSV em `Common\Files\B3AI_SCALPER_TRADES.csv`, no mesmo formato lido por `analisar_paper_trades.py`.
- O `verificar_paper_only.py` **reprova** este EA de propósito, porque ele contém `CTrade` para o modo DEMO. O
  verificador continua valendo para o `B3AI_PAPER_EXECUTOR`.

### 5.1 Modo REAL

| Parâmetro | Obrigatório | Efeito |
| --- | --- | --- |
| `InpModo` | `REAL` | sem isso, nenhuma ordem vai para a conta real |
| `InpConfirmacaoReal` | `EU ACEITO O RISCO` (exato) | vem vazio; qualquer outro texto impede o EA de iniciar |
| `InpLotes` ≤ `InpLotesMaxReal` | padrão: lote 1, máximo 2 (v1.36) | lote acima da trava impede o EA de iniciar |
| `InpPerdaMaxDiaBRL` | > 0 (padrão R$ 100 desde a v1.36) | perda realizada no dia ≥ limite → nenhuma entrada nova até o dia seguinte |

A trava em R$ age **antes** de cada entrada: a operação só abre se o stop dela couber no que sobra do limite do dia
(perda realizada + stop da nova ≤ limite). Também valem todas as outras travas: stop e alvo na ordem, 4
operações/dia, pausa em −2R, zeragem às 16:55 e filtro de spread. O limite conta só os pontos. Corretagem e
emolumentos ficam de fora, e um gap que passa do stop pode ultrapassar o limite em alguns reais.

#### Teste do modo REAL no backtest (1 contrato, custo 12,5 pts/op)

A primeira versão da trava só bloqueava entradas **depois** de atingido o limite. O teste mostrou que uma única
operação com stop largo (dia de ATR alto) perdia mais que o limite inteiro. Isso foi corrigido.

| Dados | Sem trava: pior dia | Trava R$ 100 (1ª versão) | **Trava R$ 100 (corrigida)** | Resultado com trava corrigida |
| --- | --- | --- | --- | --- |
| M1 (19 pregões) | −R$ 120 | −R$ 120 (falhou) | **−R$ 88** | 66 op · R$ −39 · t −0,13 |
| M2 (30 pregões) | −R$ 173 | −R$ 273 (falhou) | **−R$ 102** (gap) | 102 op · R$ −257 · t −0,52 |
| M5 (60 pregões) | −R$ 333 | −R$ 186 (falhou) | **−R$ 99** | 106 op · R$ +367 · DD R$ 638 · t +0,60 |

Valores em pontos brutos × R$ 0,20. Com custos, o pior dia fica cerca de R$ 10 pior. A trava cumpre o papel de
limitar a perda do dia, mas **não torna a estratégia lucrativa**: com ela o resultado segue estatisticamente igual a
zero (|t| < 1).

#### Teste do modo REAL no MT5 sem arriscar dinheiro (obrigatório antes da conta real)

O Strategy Tester executa **exatamente o mesmo código** do modo REAL, mas com dinheiro simulado:
1. Strategy Tester → `B3AI_SCALPER_VWAP`, `WIN$N`, M5, **"Cada tick baseado em ticks reais"**, 12 meses ou mais.
2. Parâmetros: `InpModo = REAL`, `InpConfirmacaoReal = EU ACEITO O RISCO`, `InpLotes = 1`,
   `InpPerdaMaxDiaBRL = 100`.
3. Confira no Diário do testador:
   - nenhuma ordem depois das 16:30 e nenhuma posição depois das 16:55;
   - no máximo 4 operações por dia;
   - mensagens "sinal ignorado - stop ... ultrapassa o limite" em dias de ATR alto;
   - nenhum dia com perda muito acima de R$ 100 (gaps e custos podem passar alguns reais).
4. Teste também as recusas, que devem impedir o EA de iniciar:
   - `InpConfirmacaoReal` vazio ou com outro texto;
   - `InpLotes = 3` com `InpLotesMaxReal = 2`;
   - `InpPerdaMaxDiaBRL = 0`.
5. Só depois disso, se o resultado do item 1 passar no critério da seção 4, ligue numa conta real com 1 contrato.

**Lote e trava andam juntos.** O stop em R$ é proporcional ao lote, e a trava só deixa entrar se o stop couber no
limite. Backtest M5 (60 pregões, filtro contra a tendência, custos incluídos):

| Lote | Trava | Operações | Resultado | Drawdown | Pior dia |
| --- | --- | --- | --- | --- | --- |
| 1 | R$ 100 | 86 | +R$ 183 | R$ 772 | −R$ 104 |
| 2 | R$ 100 | 24 | +R$ 203 | R$ 390 | −R$ 105 |
| 2 | R$ 200 | 86 | +R$ 365 | R$ 1.544 | −R$ 209 |

**v1.36: padrão = 1 contrato com trava de R$ 100.** Com o filtro contra a tendência, 2 contratos + R$ 200 fazem as
mesmas operações que 1 contrato + R$ 100, só que com o dobro de lote: dobram o lucro (+R$ 500 contra +R$ 250 somando
M1+M2+M5), o pior dia e o drawdown. Sem lucro comprovado, ficou o padrão de menor risco. Resultados com trava de R$ 200,
para referência:

| Dados | 1 lote | 2 lotes |
| --- | --- | --- |
| M1 (19 pregões) | 69 op · +R$ 175 · DD R$ 136 · pior dia −R$ 129 | 66 op · +R$ 290 · DD R$ 272 · pior dia −R$ 181 |
| M2 (30 pregões) | 105 op · +R$ 475 · DD R$ 511 · pior dia −R$ 180 | 103 op · −R$ 155 · DD R$ 1.109 · pior dia −R$ 223 |
| M5 (60 pregões) | 115 op · **−R$ 652** · DD R$ 1.766 · pior dia −R$ 200 | 86 op · +R$ 365 · DD R$ 1.544 · pior dia −R$ 209 |

**Achado importante (não é bug, conferido operação a operação):** no M5, todo o lucro sem trava (+R$ 754) veio de 17
operações em poucos dias de volatilidade extrema (5, 8 e 26/out), com stop médio de 917 pts (mais de R$ 180 por
contrato). Somadas, deram +R$ 1.531, e sem elas o resto do período perde. Qualquer trava em R$ bloqueia essas
operações. A de R$ 200 ainda deixa passar as de stop médio, que perderam. Por isso o resultado oscila de +R$ 754 (sem
trava) para +R$ 183 (R$ 100) e −R$ 652 (R$ 200): o "lucro" depende de 3 dias raros, o que é sinal de estratégia
**frágil**.

Com 2 contratos e trava de R$ 100, a maioria dos sinais é ignorada (o stop de 2 lotes não cabe). Para operar todos
os sinais com 2 contratos, a trava precisa ser de cerca de R$ 200, e aí o risco também dobra.

Recomendações antes de ligar:
1. Faça antes o teste da seção 4 (Strategy Tester com ticks reais do WIN). **O backtest aqui não mostrou lucro.**
2. Comece com **1 contrato** e um `InpPerdaMaxDiaBRL` que você aceite perder **todo dia** por semanas seguidas.
3. Use um `InpMagic` exclusivo e não opere manualmente o mesmo símbolo na mesma conta. A B3 é *netting*: uma ordem
   manual se mistura com a posição do robô.
4. Acompanhe o CSV com `analisar_paper_trades.py` toda semana. Se a expectativa líquida ficar negativa por 30 ou
   mais operações, desligue.

## 7. Tentativa de melhorar a lucratividade (dez/2026)

**Método.** Antes de ver qualquer número, foram declaradas hipóteses com justificativa de mercado e um critério de
aceite: a variante precisa superar a atual **no treino e no teste de cada timeframe e em cada terço do M5**. Uma média
melhor não basta, porque com 60 pregões uma média melhor aparece por acaso.

O custo passou a ser cobrado **por lado**: meio atrito (5 pts) para cada lado executado a mercado, zero para o alvo
(TP é ordem limitada no servidor) e para a entrada limitada. Isso é só uma contabilidade mais fiel ao EA e não
muda a estratégia.

`python b3_mt5_paper/scalper/research.py --variantes`

| Variante | Hipótese | Células melhores | M5 total (R$/contrato) | Decisão |
| --- | --- | --- | --- | --- |
| atual | — | — | +529 · DD 1.630 · t 0,52 | — |
| alvo_vwap | a tese é voltar à VWAP, então o alvo deve ser a VWAP | 6/9 | +544 · DD 1.740 · t 0,46 | rejeitada |
| entrada_limitada | não pagar spread na entrada (só preenche se atravessar 1 tick) | 3/9 | +492 · DD 1.552 · t 0,47 | rejeitada |
| sem_30min | a abertura é direcional | 1/9 | +529 (igual no M5) | rejeitada |
| a_favor_do_dia | reverter só a favor da tendência do dia | 4/9 | −120 · t −0,31 | rejeitada |
| contra_o_dia | *controle* da anterior: só contra a direção do dia | 7/9 | +754 · DD 1.189 · t 0,80 | rejeitada |

**Conclusão: nenhuma variante passou.** Em todas, o teste do M5 (a queda forte recente) perde de 57 a 168 pts por
operação: a reversão à VWAP sofre em mercado direcional. `contra_o_dia` ficou mais perto, mas foi um achado
**pós-hoc** (era o controle de outra hipótese) e ainda perde no teste do M5. Adotá-la agora seria sobreajuste.

O que mudou no EA (v1.20): as duas variantes mais próximas viraram **opções experimentais, desligadas por padrão**,
para serem julgadas com o histórico real do WIN:
- `InpAlvoNaVWAP = false`: alvo na VWAP do sinal.
- `InpFiltroDia = FILTRO_NENHUM`: `FILTRO_CONTRA` só opera contra a direção do dia; `FILTRO_A_FAVOR` existe para
  comparação, mas foi rejeitado.

### 7.0 EA v1.30: filtro contra a tendência ligado por padrão (decisão do usuário)

A pedido do usuário, `InpFiltroDia = FILTRO_CONTRA` passou a ser o padrão: o robô só vende acima da VWAP em dia de
alta e só compra abaixo dela em dia de baixa. Para voltar ao comportamento anterior, use `FILTRO_NENHUM`.
`research.py --ea` agora simula exatamente esse padrão.

| Dados | Sem trava | Com trava R$ 100 (modo REAL) |
| --- | --- | --- |
| M1 (19 pregões) | 69 op · +R$ 175 · DD R$ 136 · t 0,50 | 66 op · +R$ 145 · pior dia −R$ 88 |
| M2 (30 pregões) | 105 op · +R$ 81 · DD R$ 511 · t 0,11 | 103 op · −R$ 77 · pior dia −R$ 102 |
| M5 (60 pregões) | 129 op · +R$ 754 · DD R$ 1.189 · t 0,80 | 86 op · +R$ 183 · pior dia −R$ 99 |

Ressalvas que continuam valendo: a escolha foi pós-hoc (§7), o teste do M5 segue negativo (−56,7 pts/op) e t < 1 em
todos os casos. Não há evidência estatística de lucro. Valide com o histórico do WIN (§7.1) e no Strategy Tester
antes de usar conta real.

### 7.2 Segunda rodada: lucro diário (v1.37)

Base: o padrão v1.36 (filtro contra a tendência, 1 contrato, trava de R$ 100), com lucro médio por pregão de
**+R$ 7,63 (M1), −R$ 2,58 (M2) e +R$ 3,04 (M5)**. Três hipóteses de gestão de saída foram declaradas antes do teste,
com o mesmo critério (melhorar o R$/dia nas 9 células):

| Hipótese | Células melhores | R$/dia M1 · M2 · M5 | Decisão |
| --- | --- | --- | --- |
| stop no zero a zero ao atingir +0,5R | 4/9 | +12,40 · −2,03 · −1,12 | rejeitada |
| saída por tempo em 3 barras (em vez de 6) | 1/9 | −2,59 · −11,45 · −11,79 | rejeitada |
| stop de 1,0 ATR (em vez de 1,5) | 3/9 | −6,60 · +7,03 · −10,81 | rejeitada |

Sensibilidade a custo (configuração atual), em R$/dia (M1 · M2 · M5):

| Custo por operação | R$/dia |
| --- | --- |
| 0 (teto teórico) | +14,57 · +4,74 · +6,09 |
| 5 pts + R$ 0,25 | +11,10 · +1,08 · +4,57 |
| 10 pts + R$ 0,50 (padrão dos testes) | +7,63 · −2,58 · +3,04 |
| 15 pts + R$ 0,50 | +5,02 · −5,38 · +1,88 |

Conclusões:
- Mesmo com custo **zero**, esta estratégia rende de R$ 5 a R$ 15 por dia por contrato nestes dados. Ajustes de saída
  não mudam isso.
- Cortar custo é a única alavanca com justificativa independente do backtest. A v1.37 baixou `InpSpreadMaxPts` de
  20 para **10 pts** (2 ticks): o robô não entra com o livro ralo, quando o slippage é maior. O efeito não pode ser
  medido com estes dados, porque o índice à vista não tem spread. Confira no Strategy Tester com ticks reais.
- Na corretora, verifique na nota quanto você paga de corretagem e emolumentos por contrato de WIN. Cada R$ 0,50
  por operação são cerca de R$ 0,75 por dia nesta frequência.

### 7.1 O que pode de fato melhorar o resultado: anos de dados do WIN

O gargalo é o dado: 60 pregões do índice à vista, num único regime de mercado. Com o histórico do WIN no seu MT5:

1. Copie `mql5/B3AI_EXPORTAR_HISTORICO.mq5` para `MQL5\Scripts`, compile e arraste-o para um gráfico **WIN$N**.
   Use M5 e a data inicial de 2023 ou anterior. Ele não envia ordens; um teste automático confere isso.
   Se vier pouco dado: *Ferramentas → Opções → Gráficos → Máx. barras* = ilimitado, e role o gráfico para trás.
2. O arquivo sai em `%APPDATA%\MetaQuotes\Terminal\Common\Files\WINN_M5.csv`. Rode:
   ```bash
   python b3_mt5_paper/scalper/research.py --ea        --dados WINN_M5.csv --inicio 10:00 --fim 17:00
   python b3_mt5_paper/scalper/research.py --variantes --dados WINN_M5.csv --inicio 10:00 --fim 17:00
   python b3_mt5_paper/scalper/research.py             --dados WINN_M5.csv --inicio 10:00 --fim 17:00
   ```
   `--inicio/--fim` alinham a janela com o padrão do EA (a VWAP ancora às 10:00). Use o custo da sua corretora em
   `--friction/--brl`.
3. Uma variante só deve ser ligada no EA se passar no critério acima **nos anos de WIN** e, depois, no Strategy
   Tester com ticks reais. Se nada passar, a resposta honesta é que este scalper não tem vantagem e **não deve operar
   em conta real**.

## 6. Reproduzir

```bash
python -m unittest discover -s b3_mt5_paper/tests -v
python b3_mt5_paper/scalper/research.py                 # walk-forward de 5 famílias × 3 timeframes
python b3_mt5_paper/scalper/research.py --friction 5    # sensibilidade a custo
python b3_mt5_paper/scalper/research.py --ea            # configuração do EA
python b3_mt5_paper/scalper/research.py --variantes     # tentativas de melhoria × critério de aceite (§7)
```
