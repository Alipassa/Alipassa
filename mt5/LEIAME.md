# OuroTendencia — robô de ouro para o MT5 (somente DEMO)

Segue tendência no XAUUSD em H1. Compra quando a EMA 9 cruza acima da EMA 21, vende quando cruza abaixo e só
sai quando a tendência vira ou no stop de emergência (4 × ATR 14).

## Instalar

1. No MT5, abra **Arquivo → Abrir Pasta de Dados** e entre em `MQL5/Experts`.
2. Copie `OuroTendencia.mq5` para essa pasta.
3. Abra o arquivo no **MetaEditor** (tecla F4 no MT5) e aperte **F7** para compilar. Deve terminar com 0 erros.
4. No MT5, entre em uma conta **DEMO** com saldo de US$ 25 mil ou mais (veja "Saldo mínimo").
5. Arraste o robô do Navegador para um gráfico de **XAUUSD** e ligue o **Algo Trading**.

Ele espera o **próximo cruzamento**: pode levar horas ou dias até a primeira operação. O computador e o MT5 precisam ficar ligados.

## Testar no histórico (faça antes da demo)

**Ctrl+R** → OuroTendencia · XAUUSD · H1 · 5 anos ou mais · modelo **"Cada tick baseado em ticks reais"** · depósito de US$ 25 mil.
Observe Fator de Lucro, rebaixamento máximo e número de operações. Não otimize os parâmetros até o gráfico ficar bonito:
isso ajusta o robô ao passado.

## Travas

| Trava | O que faz |
| --- | --- |
| Conta demo | não liga em conta real (o testador é liberado) |
| Só ouro | recusa símbolo sem XAU ou GOLD no nome |
| Risco | 0,5 % do saldo por operação; máximo aceito: 1 % |
| Freio | conta caiu 10 % do topo → fecha a posição do robô e para |
| Spread | não entra com spread acima de US$ 0,80 |
| Uma posição | nunca faz martingale, grid ou preço médio |

O stop limita o risco planejado, mas um salto de preço (fim de semana, notícia) pode gerar perda maior.
O freio olha a conta inteira: saque ou perda de outro robô também conta como queda. Para religar depois do freio, tecle
**F3** no MT5, apague as variáveis `OuroT_parado_...` e `OuroT_topo_...` e coloque o robô no gráfico outra vez.

## Saldo mínimo

O lote mínimo costuma ser 0,01 (1 onça). Com ATR de US$ 12 a 19, o stop de 4 ATR arrisca de US$ 48 a US$ 77, o que pede
cerca de **US$ 10 mil a US$ 15 mil** para caber em 0,5 %. Com menos, o robô ignora a entrada e avisa na aba Experts.

## O que foi medido

Futuro do ouro (GC=F, Yahoo), H1, ago/2024 a dez/2026, risco de 0,5 %, custo de US$ 0,40 por onça e swap estimado:

| Medida | Resultado |
| --- | --- |
| Operações | 577 |
| Acerto | 33 % |
| Fator de lucro | 1,30 |
| Retorno total no período | +24,1 % |
| Pior queda | 6,5 % |
| Maior sequência de perdas | 11 |
| Até set/2025 · desde out/2025 | +13,6 % · +9,1 % |

### Correção: em um período mais longo a vantagem não se confirmou

A mesma regra foi depois testada em ouro tokenizado (PAXGUSDT, Binance, sem fins de semana), que cobre anos fora do teste acima:

| Período | Operações | Fator de lucro | Retorno | Pior queda |
| --- | --- | --- | --- | --- |
| jan/2021 a jul/2024 | 985 | 0,85 | −16,9 % | 19,6 % |
| ago/2024 a nov/2026 | 640 | 1,20 | +17,6 % | 8,8 % |
| Período inteiro | 1.626 | 1,00 | −1,7 % | 20,1 % |

O lucro está concentrado na fase recente, de ouro com movimentos longos. O PAXG de 2021 a 2024 tinha preço mais ruidoso que o ouro,
o que piora o resultado; o teste de 5 anos com ticks reais da corretora é o que decide. **Não use dinheiro real.**

## Experimento em M5 (só demo)

Mais operações (cerca de 6 por dia), sem vantagem comprovada. Parâmetros: `InpTF` = M5, `InpFast` = 20, `InpSlow` = 50, `InpStopAtr` = 8,
`InpEntryMin` = 10. No XAUUSDT (dez/2025 a nov/2026), com risco de 0,5 %: +9,7 % com custo de US$ 0,30 e +4,5 % com US$ 0,50, com queda
de 19 % a 21 %. Na prática o freio de 10 % pararia o robô antes. Vinte perdas seguidas aconteceram.

## Observação sobre o primeiro teste

**Não é prova de lucro futuro.** São só 2,4 anos, e escolher a melhor entre 9 regras tem cerca de 8 % de chance de parecer tão bom
por sorte. No diário, em 26 anos, a mesma regra comprando e vendendo não deu lucro. Dados de futuro também diferem do XAUUSD da corretora.

O código foi executado em um simulador próprio, que repetiu as 577 operações e confirmou as travas. **Não foi compilado no
MetaEditor nem rodado no MT5.**
