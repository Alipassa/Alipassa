# Auditoria do B3 AI — dezembro de 2026

Feita com dados reais do TradingView: 21 anos de diário do mini índice, 2 anos de barras de 1 hora, ~1 ano de barras de 1 hora do exterior (S&P 500, VIX, dólar × real, DXY, emergentes) e a auditoria interna do sistema (walk-forward).

## O que tem vantagem medida (pode virar entrada)

| Sinal | Resultado | Situação |
|---|---|---|
| Gap forte com alvo no gap fechado | ~60% em 21 anos (~30 por ano), ganho médio pequeno | 🎯 único sinal de entrada |
| Gap que abre fora da faixa de ontem | ✅ lucro comprovado no longo prazo (~R$ 21 por operação) | entra na regra do gap forte |
| Direção do dia seguinte (WIN, diário) | 53,9% em 825 previsões | ✅ fraco, só contexto do dia |

## Em observação (o painel confere ao vivo)

- Gap + Keltner (abertura fora da banda diária): 68% em 2005–2019, 60% em 2019–2026.
- Mini × ações (diferença > 0,3 pp às 10h30 ou 12h): ~60–65% em 20 a 30 casos.
- Fluxo de agressão: falta histórico (só 2 pregões entregues pelo MetaTrader).

## O que NÃO é entrada (corrigido nesta auditoria)

1. **Alertas de choque no exterior** ("dólar disparando: em 93% dos dias o pregão foi de queda").
   O número compara o dia inteiro. Testando do **momento em que o choque aparece** (barras de 1 hora) até o fechamento:

   | Choque | Mini já tinha andado a favor | Do aviso ao fechamento |
   |---|---|---|
   | Dólar × real sobe ≥1,5σ | 100% dos casos (≈ R$ 770 por contrato) | 48% de acerto, −R$ 40 |
   | Dólar × real cai ≥1,5σ | 100% (≈ R$ 740) | 35%, −R$ 124 |
   | VIX sobe ≥1,5σ | 81% | 36%, −R$ 69 |
   | Emergentes caem ≥1,5σ | 83% | 49%, +R$ 3 |
   | S&P sobe ≥1,5σ | 85% | 54%, +R$ 3 |

   **Mudança:** viraram **🌐 CONTEXTO**: sem Telegram, sem som de aviso importante e no fim da lista. O texto diz que não é sinal de entrada.
2. **Direção da abertura** (até 96% de acerto quando o S&P anda forte à noite): o gap já abre com esse movimento no leilão de pré-abertura. **Mudança:** deixou de ser 🚨 ALERTA e de ir para o Telegram; fica como ATENÇÃO.
3. **Previsões de 5 min, 10 min, 30 min e 1 hora:** 49,9–51,3% em mais de 2.000 previsões cada, cara ou coroa. Elas continuam no quadro de probabilidades, mas o quadro **Agora — melhores oportunidades** não as mostra.
4. **Reversão nos extremos (5 min):** 50% e 46%; o painel já não gera aviso dela (só avisa se o acerto for comprovado).
5. **Keltner como sinal:** sem vantagem; "fora da banda → contra" no 5 min acerta 68% e perde dinheiro.

## Quadro "Agora — melhores oportunidades"

A ordem agora é a da auditoria:

1. 🎯 entrada com vantagem medida (gap forte);
2. 📐🌊📊 em observação;
3. 🌐 contexto.

## O que continua bom

- As **faixas de 80%** acertaram 77–82%. São a previsão mais confiável do sistema: use-as para alvo e stop.
- Todas as fontes de dados responderam.
