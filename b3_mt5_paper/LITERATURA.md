# Estratégias publicadas testadas no Ibovespa (dez/2026)

> **Resumo:** as duas estratégias intradiárias com melhor respaldo acadêmico **não deram lucro estatisticamente
> confiável** no Ibovespa nem no SPY em 2024–2026, depois dos custos. O robô `B3AI_NOISE_AREA` implementa a mais forte
> delas para que você a teste no MT5 com o histórico do WIN. Ele vem em **PAPER**.

## Método

Regras **exatamente como publicadas**, sem nenhum parâmetro escolhido olhando os nossos dados. Assim o teste é fora da
amostra de verdade, diferente das rodadas de otimização do `SCALPER.md`. O S&P 500 (SPY) entra como **controle**: se
o código reproduzisse o efeito no mercado do artigo e falhasse no Ibovespa, a falha seria do mercado, e não do código.

- Dados: Yahoo Finance. Ibovespa e SPY em barras de **1 h, ~720 pregões (jan/2024–dez/2026)** e de 30 min (60 pregões).
- Custo por operação: Ibovespa ≈ 0,83 bp (12,5 pts de WIN sobre ~150 mil); SPY 1 bp.
- Código: `scalper/literatura.py` · testes: `tests/test_literatura.py`.

## A) Momentum intradiário — Gao, Han, Li & Zhou (*Journal of Financial Economics*, 2018)

Regra: o sinal do retorno do primeiro intervalo (desde o fechamento anterior) define a posição no último intervalo.

| Mercado (1 h) | Operações | Média líquida | t | 2024 | 2025 | 2026 |
| --- | --- | --- | --- | --- | --- | --- |
| Ibovespa | 721 | −2,23 bp | **−2,83** | −6,9 % | −4,2 % | −5,1 % |
| SPY | 718 | −2,05 bp | **−2,53** | −5,8 % | −2,5 % | −6,5 % |

O efeito **se inverteu** nos dois mercados, todos os anos. A literatura liga o sinal à posição em gamma dos formadores
de mercado de opções: vendidos em gamma geram momentum, comprados geram reversão. Por isso o efeito depende do regime.
A versão invertida (reversão), testada depois de ver o resultado, rende **+0,57 bp/dia (t 0,72)** no Ibovespa, cerca de
**R$ 1,70/dia por contrato**, e zero no SPY. **Não serve.**

## B) Noise Area — Zarattini, Aziz & Barbon (2024, prêmio Quantpedia 2025)

Regra: banda = abertura × (1 ± média de 14 pregões do movimento até cada checkpoint), ajustada pelo fechamento
anterior. Rompeu a banda → entra a favor. Stop móvel em max/min(banda, VWAP). Zera no fechamento. O artigo relata 19,6 %
ao ano no SPY (2007–2024), com Sharpe de 1,33 depois dos custos.

| Mercado | Stop | Operações | Média líquida | t | ≈ R$/dia por contrato WIN |
| --- | --- | --- | --- | --- | --- |
| Ibovespa 1 h | só no checkpoint | 598 | +0,13 bp | 0,07 | +0,33 |
| Ibovespa 1 h | **no servidor (como o EA)** | 844 | +0,81 bp | 0,77 | **+2,90** |
| Ibovespa 30 min (45 pregões) | no servidor | 60 | −5,75 bp | −1,32 | −22,99 |
| SPY 1 h | no servidor | 752 | −1,29 bp | −1,26 | — |
| SPY 30 min (44 pregões) | no servidor | 77 | +3,71 bp | 0,76 | — |

Em 2024–2026 a estratégia não reproduziu o resultado do artigo nem no próprio SPY. No Ibovespa ficou perto de zero.
Ressalvas: o artigo usa dados de minuto, checkpoints de 30 min e tamanho de posição por volatilidade (até 4× de
alavancagem). Aqui são barras de 1 h, 1 contrato fixo e VWAP aproximada (o índice não tem volume no Yahoo).

## O robô `mql5/B3AI_NOISE_AREA.mq5`

- Regras do artigo: checkpoints de 30 min, área de ruído de 14 pregões, VWAP com volume real do WIN e stop móvel
  enviado ao servidor que só aperta. Zera às 17:30. **Confira o horário vigente do WIN** (muda com o horário de verão
  dos EUA) e ajuste `InpAbertura`, `InpUltimaEntrada` e `InpZeragem`.
- Proteções iguais às do scalper: PAPER por padrão; DEMO só em conta demo/testador; REAL exige
  `EU ACEITO O RISCO`, lote ≤ 2 e limite diário em R$ (R$ 100), e o risco da nova operação precisa caber no que sobra.
  Máximo de 6 operações/dia, filtro de spread de 10 pts, estado salvo e CSV para o `analisar_paper_trades.py`.
- **Não foi compilado** neste ambiente. Compile no MetaEditor e mande os erros, se houver.

### Como testar de verdade

1. Strategy Tester → `B3AI_NOISE_AREA`, `WIN$N`, gráfico M30, **"Cada tick baseado em ticks reais"**, de 2023 até hoje,
   `InpModo = DEMO`, comissão real configurada. **Não otimize.**
2. Critério para continuar: lucro líquido nos dois anos separadamente, PF ≥ 1,2, ≥ 200 operações e drawdown < 1/3
   do lucro. Se não passar, **não opere**.

## Conclusão honesta

Pesquisei e testei as estratégias intradiárias com a melhor evidência publicada. Nenhuma é "muito lucrativa" no
Ibovespa recente depois dos custos. Estratégias divulgadas como muito lucrativas raramente sobrevivem a custos reais
e a dados novos, e quando funcionam o ganho costuma ser modesto e de regime. O caminho para descobrir se existe
vantagem no WIN é testar com anos de dados do próprio WIN (Strategy Tester ou `B3AI_EXPORTAR_HISTORICO`), aceitando
que a resposta pode ser "não há".

## Fontes

- Gao, Han, Li & Zhou, "Market Intraday Momentum", *JFE* 129(2), 2018:
  [EconPapers](https://econpapers.repec.org/RePEc:eee:jfinec:v:129:y:2018:i:2:p:394-414) ·
  [Alpha Architect](https://alphaarchitect.com/2014/08/attention-prop-traders-the-first-half-hour-of-trading-predicts-the-last-half-hour/)
- Intraday momentum, gamma de formadores de mercado e reversão no fim do dia:
  [Notre Dame (intramom)](https://www3.nd.edu/~zda/intramom.pdf) · [Notre Dame (EOD)](https://www3.nd.edu/~zda/EOD.pdf) ·
  [Alpha Architect — hedging demand](https://alphaarchitect.com/hot-topic-does-gamma-hedging-actually-affect-stock-prices/)
- Zarattini, Aziz & Barbon, "Beat the Market…", SFI 24-97, 2024:
  [Universidade de St. Gallen](https://alexandria.unisg.ch/server/api/core/bitstreams/a99aba00-f967-49b3-aceb-f544dc386e0b/content) ·
  [EconPapers](https://econpapers.repec.org/RePEc:chf:rpseri:rp2497) · [CXO Advisory](https://www.cxoadvisory.com/?p=45565) ·
  [Quantpedia Awards 2025](https://fsi.unisg.ch/de/newsdetail/news/quantpedia-awards-2025-fsis-barbon-and-team-secure-4th-place-with-intraday-momentum-strategy/)
