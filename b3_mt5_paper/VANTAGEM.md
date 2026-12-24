# Caça à vantagem: horário, notícias e outros ativos (dez/2026)

`python b3_mt5_paper/scalper/vantagem.py` · testes: `tests/test_vantagem.py`

## Dados e protocolo (fixados antes de ver resultados)

- **Ibovespa em barras de 1 h:** 597 pregões (jul/2024 a dez/2026).
- **11 ativos** que refletem na B3: S&P 500 futuro, EWZ, dólar/real, VIX, WTI, Brent, Vale ADR, Petrobras ADR, Itaú ADR,
  índice dólar e juro de 10 anos dos EUA (Yahoo, barras de 1 h).
- **Notícias:** decisões do FOMC ([federalreserve.gov](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm),
  só reuniões agendadas) e do Copom (API do [BCB](https://www.bcb.gov.br)). As datas de CPI e payroll ficaram de fora
  porque o site do BLS recusa acessos automáticos.
- **Sem olhar o futuro:** o preço de outro ativo só vale depois que a barra dele **fecha**.
- **Treino** = 1ª metade, usada só para escolher a direção do sinal. **Teste** = 2ª metade, vista uma vez.
- Com cerca de 20 hipóteses ao mesmo tempo, só conta como vantagem **t ≥ 2,5 no teste com o mesmo sinal no treino**.
  Custo de 0,83 bp por operação.

## Resultados

| Fonte | Resultado no teste |
| --- | --- |
| S&P futuro, EWZ, VIX, petróleo, Vale, Petrobras, Itaú, DXY, juro EUA, o próprio Ibovespa | todos com \|t\| < 1,7: **nenhuma vantagem** |
| Modelo combinado (regressão com vários ativos) | −0,73 bp, t −1,03: **nenhuma** |
| Hora do dia (10h a 16h) | nenhuma hora com direção consistente (todas \|t\| < 1,1) |
| FOMC → dia seguinte, a favor da reação do S&P | n = 19, t −1,04: **nenhuma** |
| Copom → dia seguinte | n = 39, t −0,19: **nenhuma** |
| **Dólar/real (inverte)** | **+5,44 bp, t +4,28: passou no critério, mas é FALSO (abaixo)** |

### Por que o sinal do dólar é falso (investigado antes de aceitar)

1. **Todo o efeito está na barra das 10h** (+31,3 bp, t 7,4). Nas outras horas ele é zero ou negativo.
2. Às 10h o Ibovespa à vista **abre "velho"**: só 11 bp distante do fechamento anterior, enquanto o S&P andou 44 bp no
   mesmo intervalo. Por isso a primeira hora do índice oscila 58,6 bp, 3 vezes mais que as outras: o índice só está
   recuperando o atraso.
3. O **WIN negocia desde as 9h** e já incorporou o movimento do dólar das 9h às 10h. O dólar "prevê" a recuperação do
   índice à vista, não o WIN. **Não é operável.**
4. Também conferido: o candle de 1 h do dólar bate exatamente com os de 5 min (não há defasagem de horário), e o teste
   placebo com sinal embaralhado dá t médio −1,1, contra +5,1 do real. O efeito existe nos dados, mas é uma
   característica do índice à vista, não do mercado futuro.

### O que foi aproveitado: risco em dia de notícia

Em dia de FOMC, as duas últimas horas do Ibovespa têm **o dobro da volatilidade** (29,6 bp contra 14,4 bp por hora).
Isso não dá direção, mas aumenta o risco. Os dois EAs (Scalper v1.38 e Noise Area v1.10) ganharam o filtro
`InpFiltroFOMC` (ligado por padrão): **nenhuma entrada nova a partir das 14:30 em dia de FOMC**. As datas oficiais de
2024 a 2027 estão embutidas no código, e `InpFOMCExtras` aceita reuniões extraordinárias.

## Conclusão

Nenhuma fonte (horário, notícias ou 11 ativos relacionados) mostrou vantagem operável no WIN em barras de 1 h depois
dos custos. A única que passou no critério estatístico era um artefato do índice à vista. Isso é o esperado num mercado
líquido: o WIN reage em segundos ao S&P, ao dólar e às notícias, e uma vantagem de hora em hora seria arbitrada por
quem opera mais rápido.

**"Agressivo" não resolve isso.** Sem vantagem, aumentar lote ou risco só acelera a perda dos custos. A vantagem, se
existir, está em resolução mais fina que a do Yahoo: o fluxo do livro do WIN e do WDO em segundos, que só o MT5 da
corretora fornece. O próximo passo é testar essa relação com os ticks reais do WIN e do WDO no MT5. Os robôs já estão
prontos para o Strategy Tester (`mt5_tester/`).
