# B3 AI — mercado brasileiro × exterior, probabilidades do mini índice

Painel local (somente leitura, **nunca envia ordens**) em Python puro, sem dependências.

```bash
python -m b3_ai painel        # abre http://127.0.0.1:8766   (Windows: scripts\rodar_b3_ai.bat)
python -m b3_ai relatorio     # grava relatorios/relatorio_AAAAMMDD_HHMM.md e .html
python -m b3_ai analise       # quadro de probabilidades no terminal
python -m b3_ai auditoria     # testa as fontes e mede os acertos fora da amostra (exemplo: docs/b3_ai_auditoria_exemplo.md)
```

![painel](b3_ai_painel.png)

## O que o painel mostra

| Bloco | Conteúdo |
| --- | --- |
| Alertas | 🚨 ALERTA quando a chance de alta ou de queda passa de 90 % (⚠️ ATENÇÃO a partir de 75 %), 🔄 sinal de reversão, 📅 evento de alto impacto hoje/amanhã. Som, notificação do navegador e Telegram (opcional) |
| Destaque | número verde grande = probabilidade de ALTA; vermelho grande = probabilidade de QUEDA, para o ativo (WIN ou WDO) e o horizonte escolhidos; faixa de preço de 80 % |
| Tendência e extremos | tendência do dia, da semana e do mês; extremo de compra/venda em 5 min (RSI, bandas, VWAP) e sinal de reversão com o acerto medido |
| Síntese para decisão | quantas frentes independentes (estatística, exterior, notícias, analistas, Focus, amplitude, técnica) apontam para cada lado |
| Opinião sobre os dados | botão que analisa tudo o que está na tela e escreve a opinião na hora, sem custo; outro botão leva os dados prontos para o Claude |
| Quadro de probabilidades | abertura (com o pregão fechado) · 5 min · 10 min · 30 min · 1 hora · fecho de hoje (com pregão aberto) · diário · semanal, com sinal, validação e acerto fora da amostra |
| Confronto exterior × Brasil | quanto os mercados internacionais implicavam para o ativo, quanto ele fez, o descolamento e a contribuição de cada fator |
| Notícias e deduções | tema, cadeia de causa e efeito, setores e ações atingidos com a variação real do dia (o mercado confirmou a notícia?) e o efeito medido no histórico do mini índice |
| Agenda | decisões de juros dos EUA (calendário oficial do Fed) e do Copom (Banco Central), payroll e eventos do `dados/agenda.json`, com o efeito histórico dos dias de Fed |
| Analistas e economistas | boletim Focus com revisões, consenso de recomendações das casas para as ações da B3, manchetes de casas de análise e notícias por empresa × reação da ação |
| Mercados internacionais | S&P, Nasdaq, DXY, Treasuries, VIX, Brent, minério, cobre, emergentes, China, Europa, ouro, bitcoin; Brasil em NY (EWZ, ADRs) |
| B3 — todas as empresas | ações, BDRs, FIIs e ETFs: amplitude, setores, maiores altas/quedas e tabela completa com busca, filtros e ordenação |
| Placar ao vivo | cada previsão é gravada antes do resultado e conferida depois contra o preço real |
| Relatório | botão "Gerar relatório" (HTML imprimível/PDF e Markdown) do mini índice e do mini dólar |

## De onde vêm os dados (todos reais, sem chave)

| Dado | Fonte |
| --- | --- |
| Todas as empresas da B3, cotações, setores, indicadores | TradingView scanner (`data/tradingview.py`) |
| Histórico diário e intraday de WIN, WDO e fatores internacionais | feed público da TradingView (`data/ws.py`, WebSocket em Python puro); reserva: Yahoo (só diário) |
| Selic, PTAX, IPCA | Banco Central — SGS (`data/bcb.py`) |
| Notícias | RSS do Google Notícias (buscas temáticas BR e exterior), InfoMoney e G1 (`data/news.py`) |
| Consenso dos economistas | boletim Focus — Banco Central, API Olinda (`data/focus.py`) |
| Agenda | calendário de reuniões do Federal Reserve e próxima reunião do Copom (`data/calendar.py`) |

Os mercados internacionais usam séries que o feed entrega **sem atraso** (índices e commodities em contratos de 24 h,
moedas, juros, VIX); o atraso de cada série é lido do próprio feed e marcado com ⏱ no painel (hoje só o minério de ferro,
10 min). WIN, WDO e ações da B3 chegam com **~15 minutos de atraso** no feed público — use o MetaTrader 5 para tempo real. As fontes da TradingView são
endpoints públicos não oficiais: podem mudar sem aviso; quando o histórico falha o motor cai para o Yahoo e avisa no painel.

## Tempo real pelo MetaTrader 5 (opcional, Windows)

O dado público tem ~15 min de atraso. Com o MetaTrader 5 da corretora aberto e logado, WIN e WDO passam a vir em tempo
real (barras e último negócio), com mais histórico intraday para os modelos:

```bash
pip install MetaTrader5
python -m b3_ai --fonte mt5 painel      # ou scripts\rodar_b3_ai_mt5.bat
```

Ibovespa e DI futuro também passam a vir do MetaTrader quando existem no terminal. Qualquer outra série do painel pode
vir de lá se a corretora tiver o símbolo: defina `MT5_<ATIVO>` no `.env` (ex.: `MT5_IRON=<símbolo do minério>`,
`MT5_ES=WSP$N`). A biblioteca do MetaTrader para Python não dá acesso às notícias do terminal; as notícias seguem dos
feeds públicos.

`MT5_PATH` aponta o `terminal64.exe` (ex.: `C:\Program Files\Mt5xp\terminal64.exe`); `MT5_WIN`/`MT5_WDO` só são
necessários se o painel não achar o símbolo sozinho (tenta `WIN$N`, `WIN$`, `WIN@`... e depois o contrato com tick mais
recente). Somente leitura: nenhuma ordem é enviada. Mercados internacionais e a tabela de ações continuam no feed público.
Se o terminal estiver fechado, o painel avisa e segue com o dado público. O ProfitChart/XPTrader (Nelogica) não é
MetaTrader e não oferece essa interface.

## Como as probabilidades são calculadas (`model.py`)

1. **Confronto (fair value)** — regressão ridge móvel (250 pregões, ponto-a-ponto) do retorno diário do alvo sobre os
   fatores internacionais do mesmo dia. Dá o "exterior implícito", o descolamento e a contribuição de cada fator.
2. **Diário e semanal** — regressão logística sobre o estado no fechamento: exterior implícito, descolamento,
   momento de 5 pregões, RSI, distância da média de 20, nível do VIX, ativo cruzado (dólar ↔ bolsa) e regime de
   volatilidade. Com a B3 fechada, o que o exterior andou depois do fechamento desloca a probabilidade.
3. **Intraday (5, 10, 30 min, 1 h)** — regressão logística em barras de 5 e 15 min: momento do ativo, S&P futuro,
   dólar, VWAP, RSI, gap de abertura e hora do pregão.
4. **Validação e calibração** — todo modelo roda em walk-forward (treina no passado, prevê o trecho seguinte) e a
   probabilidade final é `base + k · (modelo − base)`, com `k` medido nas previsões fora da amostra. **Sem poder
   preditivo comprovado, k → 0 e o número volta para ~50 %** — o painel marca "não validado" em vez de inventar convicção.

Medido em 15/11/2026 com o histórico real: o modelo diário do WIN acertou a direção em ~54 % de 825 pregões fora da
amostra; os horizontes intraday ficaram em ~47–53 % (sem vantagem comprovada com dado público atrasado em 15 min) e por
isso aparecem perto de 50/50. As barras intraday são acumuladas em `dados/b3_ai.db` a cada ciclo, então a amostra desses
modelos cresce enquanto o painel roda.

As notícias são classificadas por regras (`news_ai.py`) e mostradas **ao lado** da probabilidade — não entram no cálculo,
porque não há histórico de manchetes para validá-las fora da amostra.

## O que acerta 80 % ou mais — e o que não acerta

Medido em 16/11/2026 com o histórico do MetaTrader da XP (20 mil barras de 5 min, 1.248 pregões; `python -m b3_ai auditoria`).
O painel mostra sempre o número medido, nunca um número prometido.

| Previsão | Acerto medido | Observação |
| --- | --- | --- |
| Direção da ABERTURA com exterior forte durante a noite | mini índice 97 % (76 casos); mini dólar 92 % (72) | é o gap de abertura, não a direção do pregão |
| Direção da ABERTURA, todos os casos | mini índice 79 % (206); mini dólar 81 % (194) | estável na 2ª metade do histórico |
| Choque no exterior → pregão do mini índice | dólar disparando: queda em 93 % de 55; emergentes caindo: 84 %; VIX disparando: 81 % | relação no MESMO pregão; dispara os alertas |
| Faixa de preço de 80 % (todos os horizontes) | 79–84 % fora da amostra | serve para alvo e stop |
| Direção do próximo pregão — mini dólar | 57,0 % em 521 (61 % quando há convicção, 162 casos) | vantagem comprovada |
| Direção em 5 e 10 min — mini dólar | 52,5 % em 8.720 e 52,1 % em 8.954 | vantagem pequena, estatisticamente sólida |
| Direção do mini índice (5 min a semanal) | 44–50 % | **sem vantagem**: o painel mostra ~50/50 |
| Sinal de reversão em extremos | 50 % em 483 sinais (WIN); 48 % em 388 (WDO) | **não funciona** como gatilho; fica como descrição |

Uma medição anterior, com a série pública do mini índice (sem ajuste nas trocas de contrato), tinha dado 53,7 % para a direção
diária e 60 % para o sinal de reversão. Com o histórico maior e ajustado do MetaTrader, as duas vantagens desapareceram: eram
ruído. Por isso o alerta de reversão só dispara quando o sinal prova vantagem no histórico disponível.

Prever a DIREÇÃO do mini índice a partir de agora com 80 % de acerto não é alcançável de forma honesta. O que o painel faz é
separar o que é confiável (abertura, choques, faixas) do que é cara-ou-coroa, e avisar quando algo raro e forte acontece.

## Simulação com custos e estratégia de devolução de gap

`python -m b3_ai simulacao` transforma cada previsão em operações de 1 mini contrato, com 2 ticks de escorregamento e custo fixo.
Medido em 16/11/2026 com o histórico do MetaTrader da XP:

| Estratégia | Operações | Acerto | Ganho médio líquido | Conclusão |
| --- | ---: | ---: | ---: | --- |
| Mini índice — devolução de gap grande, sem stop (entra na abertura contra o gap, sai no fechamento) | 99 | 61,6 % | R$ 82,80 (R$ 9,56 a R$ 156,03) | ✅ lucro com evidência; pior queda R$ 1.510,80 |
| Mini índice — idem com stop de 0,5 desvio diário | 99 | 44,4 % | R$ 36,11 | não distinguível de zero |
| Mini dólar — diário com convicção | 162 | 59,3 % | R$ 45,28 (R$ −35,44 a R$ 126,01) | não distinguível de zero |
| Mini dólar — 5 min com convicção | 487 | 56,1 % | R$ −9,27 | ❌ prejuízo: o custo come a vantagem |
| Mini dólar — devolução de gap | 107 | 49,5 % | R$ −17,62 | não distinguível de zero |

Estudo de uso (`python -m b3_ai gap`, 99 operações em barras de 15 min do MetaTrader, 16/11/2026):

| O que muda na regra | Resultado |
| --- | --- |
| Momento da entrada | abertura R$ 82,80 · depois de 15 min R$ 87,50 · 30 min R$ 74,05 · 1 hora R$ 90,86 — todos com evidência: não depende do primeiro negócio |
| Saída | 1 hora R$ 0,28 · 2 horas R$ 36,91 · 4 horas R$ 87,05 · fechamento R$ 82,80 · ao devolver 50 % do gap R$ 30,97: é preciso segurar |
| Stop | sem stop R$ 82,80 · 0,5 desvio R$ 36,11 · 1 desvio R$ 60,41 · 1,5 desvio R$ 62,75: todo stop testado piorou |
| Tamanho do gap | sem padrão estável (na série pública o gap forte foi melhor; no MetaTrader, o moderado): operar todos os ≥ 0,75 desvio |
| Mini dólar | nenhuma variação funcionou |

Pior momento contra a posição: até R$ 380 em 90 % das operações ganhadoras; pior perda histórica R$ 865 por contrato.

Filtros (escolhidos na 1ª metade do histórico e conferidos na 2ª): dois contextos melhoraram o resultado nas duas metades, no
MetaTrader e na série pública de 2 anos — **abrir FORA da faixa do pregão anterior** (R$ 110,48 → R$ 201,91, 88 % de acerto na 2ª
metade) e **o pregão anterior ter fechado na mesma direção do gap** (R$ 135,42 → R$ 219,19, 88 %). Na série pública: os dois juntos
R$ 214,14 em 39 operações (79 %), só um R$ 43,94 (68 %), nenhum R$ 9,07 (43 %). Regra do sinal no painel: 🎯 só com os dois
contextos ("sinal forte"); com um, "sinal fraco" sem alerta; com nenhum, "melhor ficar de fora". Tamanho do gap, exterior,
confirmação nos primeiros 15 minutos e dia da semana não se sustentaram.

Para o sinal forte aparecer mais vezes (série pública de 2 anos, 60 min): o atual dá ~20 por ano (79 %, R$ 214 por operação).
Afrouxar as regras chega a ~32 por ano, mas as operações ACRESCENTADAS rendem quase nada sozinhas (fora da faixa a favor da
tendência: 68 %, R$ 18; ontem na direção e dentro da faixa: 65 %, R$ 37; os dois contextos com gap de 0,5 a 0,75 desvio:
43 %, R$ −131). O ganho por ano fica igual (~R$ 4.200 por contrato) com mais operações e menor acerto: o painel mantém a regra
atual. A tabela "Para o sinal forte aparecer mais vezes" de `python -m b3_ai gap` repete o teste com os dados do MetaTrader.

A devolução de gap do mini índice é a única com evidência de lucro; o painel mostra o gap do dia, dispara o alerta 🎯 ESTRATÉGIA
quando ele é grande e registra cada ocorrência como operação de papel no placar ao vivo. Ressalvas: ~14 meses de histórico,
várias estratégias testadas (uma pode passar por sorte), abertura com escorregamento maior que o simulado e, sem stop, perda
grande num dia de tendência. `python -m b3_ai extremos` testa os extremos de compra e venda com filtros (dia lateral, fora da
faixa, S2/R2), escolhendo o parâmetro na 1ª metade do histórico e medindo na 2ª.

## Calendário econômico do MetaTrader (`mql5/B3AI_Calendario.mq5`, `data/mt5_calendar.py`)

A aba "Notícias" do MetaTrader não tem acesso por programa (nem pela biblioteca Python, nem pela MQL5). O calendário econômico
tem: o robô `B3AI_Calendario` roda dentro do terminal — **somente leitura, não envia ordens** — e grava a cada 30 s o arquivo
`b3ai_calendario.csv` na pasta comum dos terminais (`Terminal\Common\Files`), com os eventos de importância moderada e alta de
EUA, Brasil, Zona do Euro e China: horário, valor esperado, anterior e, depois da divulgação, o divulgado.

Instalação: `python -m b3_ai instalar-calendario` (ou `instalar_calendario.bat`) copia o robô para a pasta de dados do terminal e
o compila com o MetaEditor; depois, no MetaTrader, Navegador → Consultor Expert → Atualizar, e arrastar `B3AI_Calendario` para
qualquer gráfico.

No painel: os eventos de alta importância entram na agenda (substituindo a data estimada do payroll); 30 minutos antes de cada um
aparece o aviso 📅 com o valor esperado; na divulgação, o aviso 📊 DADO DIVULGADO mostra divulgado × esperado e a direção típica
para o mini dólar e o mini índice (pelo impacto que o calendário atribui à moeda: USD forte → dólar ▲, índice ▼; BRL forte → dólar ▼,
índice ▲). Cada divulgação de EUA e Brasil entra no registro, para medir o que o mercado faz depois.

## Banco Central e movimentos bruscos (`bc_watch.py`)

Alerta e registro — **nunca envia ordens**. A cada 5 minutos o painel procura, em fontes públicas (Google Notícias e InfoMoney),
manchetes de intervenção do Banco Central no câmbio e classifica o tipo: venda de dólar à vista, swap cambial, leilão de linha
(dólar tende a cair), compra de dólar ou swap reverso (dólar tende a subir). Várias matérias sobre o mesmo episódio viram um único
evento por dia. Com o MetaTrader, verifica a cada segundo se o mini índice ou o mini dólar andou 4 desvios da volatilidade de 1
minuto em 1, 2 ou 3 minutos — o sinal mais rápido, que não depende de notícia. Cada evento é gravado com o preço na detecção,
quanto o ativo já tinha andado nos 5 minutos anteriores e o que fez em +1, +3, +5, +15, +30 e +60 minutos
(`python -m b3_ai leiloes` mostra o registro). Fontes públicas chegam depois dos terminais profissionais (Sisbacen, Broadcast,
Bloomberg); o registro mede esse atraso.

Exemplo de 19/11/2026: o BC vendeu US$ 1 bilhão em leilão extraordinário à vista perto do meio-dia; o dólar "chegou a zerar a alta",
mas fechou em alta de mais de 1 %, a R$ 5,93, o maior valor em 19 meses. As primeiras manchetes públicas saíram entre 12h15 e 12h35.

## Descoberta de padrões (`patterns.py`)

O painel cruza as informações duas a duas — exterior, descolamento Brasil × exterior, momento, RSI, distância da média, VIX,
dólar/bolsa, volatilidade, dia forte, sequências, dia da semana, gap de abertura, primeira hora — e procura combinações que
mudem a chance de o pregão fechar em alta. Para não confundir coincidência com padrão: a combinação precisa aparecer nos
primeiros 60 % do histórico (≥ 40 casos, ≥ 7 pontos acima ou abaixo da taxa-base) e se repetir nos 40 % finais, que a busca não
viu. Só os confirmados aparecem, com a chance medida na confirmação, marcados como "ativo agora" quando as condições valem. O
bloco informa quantas combinações foram testadas e quantas passariam por puro acaso.

Com os dados públicos (16/11/2026): 239 combinações testadas, nenhuma confirmada. Refaça com `--fonte mt5` para usar o
histórico do MetaTrader, que também habilita os padrões de dentro do pregão (gap × primeira hora → resto do dia).

## Opinião sobre os dados (sem custo)

Dois botões no painel, os dois usando só o que já está na tela:

- **Analisar agora** — o painel lê probabilidades, tendência, exterior, notícias, analistas, agenda e níveis e escreve a
  opinião na hora (`opinion.py`, regras de leitura de mercado; local, sem chave e sem serviço pago). No terminal:
  `python -m b3_ai opiniao`.
- **Levar os dados para o Claude** — copia os mesmos dados, com as instruções, e abre o claude.ai; basta colar na conversa
  para o Claude dar a opinião dele usando a sua conta. Nada é enviado automaticamente.

## Limites

Probabilidade não é garantia. Direção de curto prazo é quase um cara-ou-coroa; uma vantagem de poucos pontos
percentuais só aparece em muitas operações e some com custos mal controlados. Use o painel como apoio à decisão, junto
com gestão de risco. Não é recomendação de investimento.


## Modo operação, calculadora de risco e aviso no celular

- **Modo operação** (botão no topo do painel): mostra só o que tem vantagem medida — o gap forte (gatilho antes da abertura,
  sinal do dia com entrada, stop de proteção e resultado ao vivo, histórico e placar de papel), a previsão da abertura ou do
  fecho de hoje, a agenda de impacto alto e os avisos de Banco Central, movimento brusco, dado divulgado e alerta de 90 %.
  Os alertas do topo também ficam só com esses. A escolha fica gravada no navegador.
- **Calculadora de risco do gap forte**: com o capital, o risco máximo por operação e o limite de perda no mês, sugere o número
  de contratos (risco por contrato = stop de proteção de 2 desvios diários), mostra o ganho médio e a pior queda do histórico
  na mesma quantidade e quando pausar (limite do mês ou 3 perdas seguidas, que com ~80 % de acerto acontecem em <1 % das vezes).
- **Telegram**: `configurar_telegram.bat` (`python -m b3_ai telegram`) valida o token do robô criado no @BotFather, descobre o
  chat sozinho quando você manda uma mensagem ao robô e grava no `.env`. O painel envia 🎯 ESTRATÉGIA, 🏦 BANCO CENTRAL,
  ⚡ MOVIMENTO BRUSCO, 📊 DADO DIVULGADO e 🚨 ALERTA (restrinja com `B3AI_TELEGRAM_NIVEIS`), e em dia de pregão, entre 8h20
  (`B3AI_TELEGRAM_PREABERTURA`) e 9h, o resumo antes da abertura: previsão da abertura, gatilho do gap forte e eventos do dia.
  `testar_telegram.bat` (`python -m b3_ai --fonte mt5 telegram --resumo`) envia esse resumo na hora.


## Novidades com som

O quadro **🔔 Novidades**, no topo do painel, lista cada aviso novo (gap forte, Banco Central, movimento brusco, dado divulgado,
alerta, atenção, agenda) e cada manchete relevante nova (com o efeito provável no índice). As manchetes de InfoMoney e G1 são
checadas a cada 2 minutos; as do Google Notícias, a cada 30. Na primeira leitura o painel só memoriza o que já existia.

- **Som no Windows**: toca pelo próprio Python (`winsound`), mesmo com o navegador atrás do MetaTrader — três bipes agudos para
  os avisos importantes, dois bipes curtos para notícia (no máximo um a cada 20 s). Escolha no painel: tudo · só importantes ·
  desligado (ou `B3AI_SOM` no `.env`).
- **Aviso no canto da tela**: o botão "Ativar notificações" libera as notificações do navegador, que aparecem por cima do
  MetaTrader; o título da aba pisca com o número de novidades enquanto o painel está escondido.


## Quadro "Agora", confiança em palavras e conferência ao vivo

- **Agora** (topo do painel): a decisão em uma linha — gap forte ativo (lado, entrada, resultado), o gatilho da próxima abertura
  ou "sem sinal com vantagem: fique de fora" — mais a previsão que vale no momento (abertura com o pregão fechado, fecho de hoje
  com ele aberto), os eventos de impacto alto que ainda vão sair hoje, avisos importantes dos últimos 15 minutos e qualquer
  estratégia que esteja acertando abaixo do esperado.
- **Confiança em palavras**: cada previsão ganha um selo. CONFIANÇA FORTE = acertou ≥ 75 % fora da amostra e a probabilidade de
  agora é ≥ 65 %; MODERADA = acertou ≥ 55 % e a probabilidade é ≥ 55 %; CARA OU COROA = o resto, com os números em cinza para não
  parecer sinal (de 5 min a 1 hora, quase sempre).
- **Conferência ao vivo × teste**: o placar passa a registrar também a previsão da abertura (a última antes do pregão, conferida com
  o primeiro negócio) e a do fecho de hoje (fotos às 11h e às 14h). Para o gap forte, a abertura, o fecho de hoje e o diário, as
  últimas 20 previsões conferidas são comparadas com o acerto prometido (média da confiança de cada previsão; no gap forte, o
  acerto histórico). Com pelo menos 8 conferidas, se a chance de acertar tão pouco por azar for menor que 5 %, o painel avisa
  (⚠ ATENÇÃO, também no quadro Agora e no Telegram/novidades) para reduzir ou pausar.


## Histórico longo do gap, troca de contrato, dias parecidos e assuntos

- **Histórico longo (diário, ~7 anos)**: a devolução de gap só precisa de abertura, máxima, mínima e fechamento, então é refeita
  no histórico diário (conferido contra o de 60 min: aberturas idênticas; o fechamento diário pode ser o ajuste, ~0,1 %).
  Resultado na série pública 2019–2026, sem os dias de troca de contrato: **sinal forte 190 vezes, 55 %, R$ 29 por operação —
  não distinguível de zero**; ano a ano, 34 % em 2023 e 77 % em 2026. Os ~80 % dos últimos 14 meses são de uma fase do mercado.
  O mais robusto no longo prazo foi "abriu fora da faixa de ontem" (243 vezes, 57 %, R$ 39, ✅) e "sinal forte + fora da faixa a
  favor da tendência" (212 vezes, 58 %, R$ 45, ✅). O painel mostra as duas visões e marca o gap forte como CONFIANÇA MODERADA
  enquanto a vantagem não aparecer também no histórico longo.
- **Troca de contrato**: no dia do vencimento do mini índice (quarta mais próxima do dia 15 dos meses pares) a série contínua
  muda de contrato e a abertura sai com gap artificial (+1,4 % em média). Esse dia e o seguinte ficam fora de todos os estudos e o
  painel não dá sinal de gap neles.
- **Dias parecidos com hoje**: os 15 pregões do histórico diário com a abertura mais parecida (gap, abrir fora da faixa, pregão
  de ontem, tendência de 20 pregões, volatilidade) e o que o índice fez depois. Conferido em ~800 pregões que não viu: acerta o
  lado ~52 % — fica como CARA OU COROA, serve de contexto.
- **Assuntos**: manchetes do mesmo tema (em até 6 h) ou com as mesmas palavras principais viram uma linha só, ordenada por
  impacto (força do efeito × fontes × recência), com o resumo da última hora. As novidades com som passam a ser por assunto: a
  mesma notícia em outra fonte não toca de novo.

## Ações que puxam o mini índice

- **O que mostra**: as 25 ações que mais pesam no Ibovespa (≈70 % do índice), com a variação de cada uma e **quantos pontos
  ela está empurrando o índice** (peso aproximado × variação × índice), num mapa colorido como o do home broker. Em cima, para
  onde a cesta ponderada aponta o índice e quantas sobem e caem (e quanto peso cada lado tem).
- **Pesos**: aproximados da carteira teórica; a cesta ponderada teve correlação de 0,99 com o Ibovespa em 2025–2026. A carteira
  muda a cada 4 meses: para atualizar, crie `dados/pesos_ibov.json`, ex.: `{"VALE3": 11.2, "ITUB4": 8.1, ...}`.
- **Mini × ações** (10h15 às 17h, só com as ações em tempo real pelo MetaTrader): diferença entre a variação do mini e a que as
  ações explicam. Teste em 8 meses de 15 min (mai–dez/2026): quando o mini estava mais de 0,3 pp acima (abaixo) das ações às 10h30
  ou às 12h, seguiu para o mesmo lado até o fechamento em ~60–65 % das vezes, mas em só 20–30 casos — não comprovado. O painel grava
  esses casos (horizonte "Mini × ações"), confere no fechamento e mostra **EM OBSERVAÇÃO** até juntar casos suficientes; entra
  na conferência ao vivo × teste.
- **O que foi testado e NÃO funciona** (7 anos, diário): amplitude de ontem (quantas ações subiram) para prever o mini hoje —
  46 %; seguir a amplitude extrema — 44 %; ir contra a amplitude extrema deu 56 %, mas só por causa de 2020 (abaixo de 50 % em
  2022 e 2023). No intradiário, amplitude desde a abertura das ações e PETR4+VALE3+ITUB4 no mesmo lado ficaram em cara ou coroa.

## Mais assertivo: confluência, dias para ficar de fora e saída (testado em 21 anos)

O mini índice no TradingView tem diário desde 2005. Isso permitiu conferir em **2005–2019, um período que nenhum estudo
anterior tinha visto**, tudo o que parecia melhorar o gap forte em 2019–2026.

- **Confluência (filtros extras): nenhum se confirmou.** Tendência a favor/contra, tamanho do gap, gap de alta ou de baixa,
  volatilidade, VIX, dia da semana: o que melhorava em 2019–2026 não melhorou (ou piorou) em 2005–2019. Juntar filtros só
  ajustaria o passado. O Ibovespa à vista não serve para essa conferência: a "abertura" do índice é calculada com ações que
  ainda não negociaram.
- **Dias para ficar de fora**: payroll e volatilidade alta pareciam ruins em 2019–2026, mas em 2005–2019 foram neutros ou até
  bons — não entram. **Véspera de feriado** foi ruim nos dois períodos: 36 % de acerto em 28 casos. Nesses dias o painel não dá
  sinal de gap (e avisa na pré-abertura).
- **Saída**: sair no **alvo do gap fechado** (o fechamento de ontem) e, se não chegar, no fechamento, subiu o acerto do sinal
  forte de ~53 % para ~60 % nos dois períodos, com o mesmo ganho médio de segurar até o fim. Alvo na metade do gap sobe o acerto
  para ~70 %, mas zera o ganho — não vale. Sair em horário fixo (11h a 16h) e stops mais curtos não melhoraram. O painel passa a
  mostrar o alvo, marca quando foi atingido e confere as operações de papel com essa regra.
- **Resumo honesto dos 21 anos**: sinal forte 669 vezes, 53 % (60 % com alvo), média de R$ 14–16 por contrato — não
  distinguível de zero. Os ✅ de longo prazo são "abriu fora da faixa de ontem" e "sinal forte + fora da faixa a favor da
  tendência" (R$ 19–21 por operação). Os ~80 % recentes são de uma fase do mercado: tamanho reduzido.

## Fluxo de agressão (times & trades do MetaTrader)

Cada negócio da B3 tem um lado agressor: quem aceitou o preço da oferta (compra agressora) ou da demanda (venda agressora).
O saldo entre os dois mostra quem está empurrando o preço.

- **Estudo** (`estudo_fluxo.bat` = `python -m b3_ai --fonte mt5 fluxo --dias 150`): baixa do MetaTrader os negócios de cada
  pregão no vencimento mais negociado do dia (WINZ26, WING27...) e guarda um resumo a cada 5 min em `dados/fluxo/` (compras e
  vendas agressoras, lotes de 50+ contratos, preço). Depois testa, com custo:
  - a favor ou contra o saldo acumulado desde a abertura (olhando às 9h15, 9h30, 10h, 10h30, 11h e 12h), até o fechamento;
  - absorção (preço para um lado, agressão para o outro);
  - saldo dos lotes grandes;
  - saldo dos últimos 15 min → próximos 30 min;
  - gap forte com o fluxo até 9h30 a favor ou contra a devolução.
  Para cada variação, o limiar é escolhido na 1ª metade dos dias e conferido na 2ª. Como são dezenas de variações, o critério é
  duro: forte já na 1ª metade (t ≥ 1,5) e de novo na 2ª (t ≥ 2, acerto ≥ 55 %, pelo menos 20 operações). Em dados simulados sem
  efeito nenhum, esse critério não aprovou nada em 20 de 20 tentativas; com efeito moderado, aprovou em 16 de 20.
- Se o MetaTrader não informar o lado agressor, o lado é estimado pela regra de tick (no preço da oferta ou acima do último =
  compra), o que é menos preciso — o relatório avisa.
- O MetaTrader guarda só alguns meses de negócios. Os dias baixados ficam em `dados/fluxo/`, então rodar o estudo uma vez por mês
  faz o histórico crescer.
- **No painel** (com o MetaTrader): compradores × vendedores agressivos de hoje, saldo dos últimos 15 min, lotes grandes e o
  saldo de cada meia hora. Sem regra aprovada, fica como contexto (SEM SINAL). Com regra aprovada, o sinal aparece no quadro
  Agora, marcado EM OBSERVAÇÃO, e é gravado e conferido no fechamento (horizonte "Fluxo de agressão" na conferência ao vivo).
- **Gráfico do fluxo** (abaixo do quadro de probabilidades, no mini índice): saldo acumulado de agressão do dia (área verde acima
  de zero, vermelha abaixo), o preço do mini (linha azul, escala à direita) e o saldo de cada 5 min (barras). Preço e saldo indo
  para lados opostos = divergência (alguém absorvendo a agressão). É contexto; só vira sinal com regra aprovada no estudo.
- **Histórico de negócios no MetaTrader**: o terminal baixa os negócios antigos do servidor da corretora sob demanda, e a 1ª pedida
  pode voltar vazia ou só com parte do dia. A coleta insiste em cada dia (e tenta também pela contagem). O painel em tempo real
  **guarda o fluxo de cada dia em que fica aberto** em `dados/fluxo/`, então o histórico para o estudo cresce sozinho mesmo que o
  terminal não entregue o passado. `diagnostico_fluxo.bat` (`python -m b3_ai --fonte mt5 fluxo-diagnostico`) mostra, dia a dia,
  o que o terminal entrega: quantidade de negócios, primeiro e último horário, proporção com lado agressor e o erro, se houver.

## Keltner no gráfico e avisos × preço

- **Teste (21 anos de diário, 2 anos de 60 min, 6 meses de 15 min, 2 meses de 5 min):** o Keltner (média 20 ± 2×ATR10, também 1,5× e 2,5×) não deu vantagem como sinal. Fechou fora da banda → seguir ou ir contra: o resultado inverte entre 2005–2019 e 2019–2026. No 5 min, "fora da banda → contra até a média" acerta 68%, mas perde dinheiro na 2ª metade (ganhos pequenos, perdas grandes).
- **Candidata não confirmada:** gap forte com abertura fora da banda diária de 1,5×: 68% em 2005–2019, mas 60% em 2019–2026, contra 63% dos gaps de dentro da banda. Não entrou como regra.
- **No painel:** o Keltner aparece no gráfico (caixa "Keltner") só como referência de preço esticado e de stop. A caixa "Avisos" marca no gráfico cada aviso com direção (▲/▼), e a tabela "Avisos do painel × o que o preço fez" mostra os pontos a favor ou contra após 15, 30 e 60 min e até agora. Os avisos contam desde que o painel foi aberto.
- **Candidata Gap + Keltner (EM OBSERVAÇÃO):** com sinal forte, o painel verifica se a abertura ficou fora da banda diária de Keltner (média 20 ± 1,5×ATR10) do lado do gap. Antes da abertura, mostra o preço da banda; no dia, marca o caso, grava em "Gap + Keltner" e confere no fechamento (alvo no gap fechado), na tabela de conferência ao vivo, com 60% como referência. Não muda o sinal do gap.

## Auditoria de dezembro de 2026

Veja `docs/AUDITORIA_2026-12.md`. Resumo: os alertas de choque no exterior e a direção da abertura passaram a ser **contexto**, não entrada, porque quando aparecem o mercado já andou. O quadro Agora mostra primeiro o gap forte, depois o que está em observação e, por último, o contexto.

## Correções de 30/12/2026 (Clear)

- Terminal padrão: MetaTrader da Clear; se o caminho não existir, procura Clear e XP sozinho.
- Certificado: quando o Windows não reconhece o certificado de um site (ex.: scanner de ações), só ESSE site passa a usar os certificados do certifi; os outros continuam com os do Windows (a troca global derrubava as notícias em computadores com antivírus que inspeciona HTTPS).
- Agenda do Copom: o servidor do BC passou a responder 304 a um dos formatos de pedido; o painel tenta outros formatos da mesma série.

## ⚡ Movimento brusco: leitura do histórico e pré-aviso ao vivo

- O aviso ⚡ continua igual (4 desvios em 1–3 min, checado a cada segundo pelos negócios do MetaTrader).
- Todo dia, com o MetaTrader, o painel refaz a mesma regra nas barras de 1 min (~8 meses) e mede o que veio depois de cada ⚡ (+5, +15, +30, +60 min), por tamanho, horário e se o preço já vinha andando. Cada ⚡ novo traz no título a leitura do grupo dele: "costuma CONTINUAR (68% em 15 min, 94 casos)", "costuma VOLTAR" ou "sem padrão confirmado". Padrão só com 30+ casos, folga estatística (z = 2,5) e as duas metades do histórico concordando.
- **Pré-aviso "⚡ risco elevado"**: checado a cada segundo (preço de agora × 15 min atrás pelos negócios; volume das barras de 1 min). Só liga para uma situação que, no histórico do usuário, antecedeu ⚡ pelo menos o dobro do normal, com 30+ casos e confirmada nas duas metades. Vai para o painel e para o Telegram.
- No feed público (out–dez/2026, 5 min), quando o preço já tinha andado mais de 2 desvios em 15 min, a chance de ⚡ logo depois foi ~10x a normal (9,6% × 1%), mas a maioria desses momentos não virou ⚡ — é aviso de risco, não ordem.
- Próximo passo: o saldo do fluxo de agressão entra no estudo do pré-aviso quando houver ~30 pregões gravados em dados\fluxo.

## 📖 Livro de ofertas: gravação e teste "antecipa o movimento?"

- Com o painel MT5 aberto no pregão, o livro do contrato em negociação (WIN: WING27...; WDO: o do mês de maior volume) é lido a cada ~10 s e gravado por minuto em `dados\livro\<ATIVO>_<data>.jsonl`: desequilíbrio compra × venda nos 1, 5 e 10 primeiros níveis, a maior parede de cada lado (quantidade, quantas vezes o nível típico, distância em ticks), melhor compra e venda. Só leitura (`market_book_add`/`market_book_get`); nenhuma ordem.
- Painel: cartão "Livro de ofertas" (tela completa e Modo operação) com as barras de desequilíbrio, as paredes ≥ 3x o normal, a linha do desequilíbrio de 5 níveis minuto a minuto e quantos pregões já foram gravados.
- `estudo_livro.bat` (`python -m b3_ai --fonte mt5 livro`), com 30+ pregões: a cada fechamento de candle de 5 min, fatores do livro (desequilíbrio 1/5/10 níveis, parede mais perto) e do fluxo de agressão (saldo de 5 e 15 min, livro e fluxo concordando) contra três alvos: o próximo candle de 5 min, a próxima hora e um ⚡ nos 15 min seguintes. Regra escolhida nos 60% iniciais dos pregões (limiar e se segue ou vai contra), conferida nos 40% finais com folga estatística corrigida para o número de regras e com custo descontado.
- Só uma regra aprovada vira sinal "📖 LIVRO + FLUXO → COMPRA/VENDA" no painel e no Telegram. Sem regra aprovada, o livro é só contexto (ordens paradas podem ser canceladas a qualquer momento).
