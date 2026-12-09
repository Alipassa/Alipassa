# B3AI SCALPER VWAP — robô e teste de lucratividade

> **Conclusão honesta primeiro:** nenhum scalper testado mostrou lucro **estatisticamente confiável** depois dos custos.
> O robô entregue usa a única família que mostrou vantagem antes dos custos (reversão à VWAP). Mesmo ela ficou com
> resultado líquido **indistinguível de zero** (t < 0,5). Por isso o EA vem em **PAPER** e só envia ordens em conta
> **DEMO** ou no Strategy Tester. Em conta real ele se recusa a iniciar.

## 1. Arquivos

| Arquivo | O que é |
| --- | --- |
| `mql5/B3AI_SCALPER_VWAP.mq5` | EA autônomo: calcula o sinal sozinho e roda no **Strategy Tester** com ticks reais do WIN |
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

- **PAPER** por padrão. **DEMO** envia ordens só em conta demo ou no testador, e conta **real** bloqueia a inicialização.
- Stop e alvo **enviados com a ordem** (ficam no servidor), saída por tempo, zeragem às 16:55 e nenhuma entrada após
  16:30.
- Máximo de 4 operações/dia, pausa no −2R do dia e filtro de spread (20 pts).
- Estado do dia e da posição salvo em variáveis globais: sobrevive a reinício do terminal.
- CSV em `Common\Files\B3AI_SCALPER_TRADES.csv`, no mesmo formato lido por `analisar_paper_trades.py`.
- O `verificar_paper_only.py` **reprova** este EA de propósito, porque ele contém `CTrade` para o modo DEMO. O
  verificador continua valendo para o `B3AI_PAPER_EXECUTOR`.

## 6. Reproduzir

```bash
python -m unittest discover -s b3_mt5_paper/tests -v
python b3_mt5_paper/scalper/research.py                 # walk-forward de 5 famílias × 3 timeframes
python b3_mt5_paper/scalper/research.py --friction 5    # sensibilidade a custo
python b3_mt5_paper/scalper/research.py --ea            # configuração do EA
```
