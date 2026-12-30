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

## Revisão de código (28/12/2026): 7 críticos corrigidos

| # | Problema | Correção | Teste |
|---|---|---|---|
| 1 | Fuso do MetaTrader medido com tick velho (ex.: conectar 1 h depois do fechamento → "−4 h", barras deslocadas o dia todo) | Fuso só é medido com o pregão aberto pelo relógio e negócio de até 3 min; remedido a cada ciclo; fora disso, Brasília (−3 h) | `test_1` |
| 2 | Terminal travado continuava "TEMPO REAL" | Com o pregão aberto, negócio com mais de 3 min = **⚠ DADOS PARADOS** no topo, aviso e o rótulo de tempo real some | `test_2` |
| 3 | Série pública que falhava era reaproveitada com carimbo novo e aparecia "em tempo real" | Cada série guarda a hora da última leitura boa; reaproveitada com mais de 20 min aparece como atrasada | `test_3` |
| 4 | Barra em formação entrava no modelo e no sinal (validados com barras completas) | Modelos, reversão, padrões e registro usam só barras fechadas (no feed público, descontando o atraso) | `test_4` |
| 5 | Ajuste do exterior empurrava a probabilidade até 97% (podia virar ALERTA sozinho) | Ajuste limitado a 30–70% e a linha deixa de contar como validada; 🚨 ALERTA só para previsão validada | `test_5` |
| 6 | Resultado histórico do gap incluía a sessão de hoje pela metade | Estatística só com pregões completos | `test_6` |
| 7 | Probabilidade da Abertura crua (frequência do histórico todo, teto de 97%) | Usa a 2ª metade (fora da amostra) e encolhe para 50% com poucos casos; limite 5–95% | `test_7` |
| — | Payroll e Fed 1 h errados no horário de verão dos EUA | Hora convertida de Nova York com a regra do horário de verão americano | `test_horario_de_verao_eua` |

Observação: o projeto já tinha 74 testes automatizados; agora são 83.

## Pente fino de 30/12/2026

| Achado | Correção |
|---|---|
| Quarta-feira de Cinzas (B3 abre às 13h) não era tratada: "DADOS PARADOS" falso das 9h às 13h e sinal de gap num dia em que os gaps grandes devolveram só 4 de 12 vezes (2006–2023) | Pregão começa às 13h nesse dia; sem sinal de gap; aviso no painel e no Telegram |
| "Validado" aceitava acerto > 51,5 % sem descontar que 12 horizontes são testados juntos (WDO 1 h passou com 52,3 %) | Correção de Bonferroni (z = 2,64). Na auditoria, o que passa só sozinho aparece como 🟡 indício |
| Véspera de feriado/troca de contrato: o "Agora" dizia "sem sinal", mas o quadro do gap e a candidata Keltner ainda mostravam o gatilho | Os três quadros usam o mesmo motivo e ficam sem gatilho |
| "Últimos ~14 meses: 100 %" vinha de 4 casos (e o período estava fixo no texto) | Acerto recente sempre com o número de casos; com menos de 20, "poucos casos: não conclua nada" |
| Aviso 🎯 do gap e conferência ao vivo usavam o acerto recente (podia ser 100 % em 4 casos) | Usam a regra com alvo no histórico longo: 669 sinais, 60 % (≈ R$ 14 por contrato, não distinguível de zero) |
| Na manhã da Quarta de Cinzas, "próxima abertura" apontava para quinta | Usa o horário de abertura do dia |

Conferido e correto: feriados da B3 em 2027, vencimentos do mini índice (17/02, 14/04, 16/06, 18/08, 13/10, 15/12), horários do payroll/Fed com o horário de verão dos EUA, a conferência ao vivo do gap (mesma regra do teste: alvo, sem stop) e o painel só considerar o pregão aberto quando chega barra do dia.
