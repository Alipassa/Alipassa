# B3 AI → MT5 | integração PAPER v1.1

> **PAPER ONLY.** Nada nesta versão envia, altera ou fecha ordem real. Os resultados são simulados e **não são
> promessa de lucro**. A liberação para dinheiro real depende dos critérios de saída da seção 8, todos medidos.

## 1. O que existe nesta versão

| Arquivo | Função |
| --- | --- |
| `b3_ai/execution.py` | Grava o sinal aprovado em `Terminal\Common\Files\B3AI_SIGNAL.txt` |
| `server.py` | Publica o sinal ao fim de cada ciclo. Se a ponte falhar, o painel continua rodando |
| `engine.py` | Avalia em tempo real a família `curto` do estudo de fluxo: delta dos 15 min anteriores ao horário de decisão, entrada só nos 2 primeiros minutos |
| `model.py` | Calibração OOS sequencial: cada bloco de teste é calibrado só com blocos OOS **anteriores**. O 1º bloco não tem calibração e não pode gerar sinal |
| `mql5/B3AI_PAPER_EXECUTOR.mq5` | EA que lê o sinal e **simula** entrada, stop, alvo e saída por tempo |
| `tests/` | Testes da calibração e da ponte |
| `tools/verificar_paper_only.py` | **Novo.** Auditoria estática do `.mq5`: reprova qualquer chamada de execução real |
| `tools/analisar_paper_trades.py` | **Novo.** Resultado **líquido** do CSV PAPER, com custos, slippage, IC 95 % e veredito |

Fluxo: `painel B3 AI → engine (família curto) → model (aprovação OOS) → execution.py → B3AI_SIGNAL.txt → EA PAPER → B3AI_PAPER_TRADES.csv → analisar_paper_trades.py`

## 2. Limite de segurança

- O EA não pode conter `OrderSend`, `OrderSendAsync`, `OrderCheck`, `MqlTradeRequest`, `CTrade`, `#include <Trade\...>`,
  `Buy`/`Sell`/`Position*`/`Order*` como chamada nem `#import` de DLL. **Verifique, não confie:**
  ```bash
  python tools/verificar_paper_only.py mql5/B3AI_PAPER_EXECUTOR.mq5
  ```
  Saída `[OK]` (código 0) é obrigatória antes de anexar o EA. O verificador ignora comentários e strings e também exige
  `input bool InpPaperOnly = true;`.
- **Rode numa conta DEMO da XP**, mesmo sendo PAPER. A camada extra é de graça.
- Deixe o **Algo Trading desligado** no MT5. Um EA PAPER não precisa dele, e se algum dia aparecer uma ordem com
  ele desligado, o problema fica evidente.
- O EA ignora as posições reais que já existam na conta. Ele não lê, não fecha e não modifica nenhuma delas.

## 3. Instalação

1. **Backup** da pasta `B3_AI` atual.
2. Copie os arquivos desta versão por cima, **sem sobrescrever** `.env`, `dados/` e `b3_ai.db`.
3. Abra o MT5 da XP (conta demo) e faça login.
4. Rode `instalar_paper_ea.bat`. Ele copia o EA para `MQL5\Experts` **da pasta de dados** do terminal
   (`%APPDATA%\MetaQuotes\Terminal\<id>\MQL5\Experts`), não da pasta de instalação, e tenta compilar no MetaEditor.
   Para conferir o caminho no MT5: *Arquivo → Abrir pasta de dados*. Se o `.bat` não achar o MetaEditor, abra o `.mq5`
   e compile com F7. A compilação tem de terminar com **0 erros**. Leia também os avisos.
5. MT5 → Navegador → Consultores Expert → botão direito → **Atualizar**.
6. Arraste `B3AI_PAPER_EXECUTOR` para um gráfico **do mesmo símbolo WIN que o B3 AI publica no sinal** (veja seção 5).
7. Inicie o painel com `rodar_painel_tempo_real_MT5.bat` e mantenha o MT5 aberto.
8. Confirme no gráfico o texto **`PAPER ONLY`**. Os negócios simulados vão para
   `%APPDATA%\MetaQuotes\Terminal\Common\Files\B3AI_PAPER_TRADES.csv`.

## 4. Parâmetros iniciais do simulador

| Parâmetro | Valor | Observação |
| --- | --- | --- |
| Stop | máx(1,2 × ATR M5; 100 pts) | arredondado ao tick do WIN (5 pts) |
| Alvo | 1,5 R | |
| Saída por tempo | 30 min | igual ao horizonte do estudo |
| Máx. operações/dia | 4 | |
| Pausa diária | −2 R | |
| Spread máximo | 20 pts | o spread normal do WIN é 1 tick (5 pts). 20 pts já indica livro ralo |

São **hipóteses iniciais**, não parâmetros otimizados. **Não ajuste os parâmetros durante a avaliação.** Se mudar
qualquer um, a contagem de pregões volta a zero, porque senão o próprio forward test vira otimização.

## 5. Checklist operacional (antes do 1º pregão em PAPER)

- [ ] `verificar_paper_only.py` aprovado e EA compilado sem erros.
- [ ] **Símbolo:** o WIN vence nos meses pares, na quarta-feira mais próxima do dia 15. Na rolagem, o sinal e o
      gráfico precisam apontar para o **mesmo** vencimento. Se o painel usa série contínua (`WIN$`/`WIN$N`) e o EA o
      contrato vigente, ou o contrário, os preços divergem e stops/alvos ficam errados.
- [ ] **Relógio:** o limite de 2 minutos para a entrada só funciona se o painel e o EA usarem o **mesmo relógio**. O
      `TimeCurrent()` do MT5 é o horário do servidor, e o horário do PC pode ser outro. Confira se o identificador/
      horário do sinal está no horário do servidor ou se o EA converte. Um sinal mais velho que 2 minutos tem de ser
      **descartado** e não executado com atraso.
- [ ] **Sinal sem duplicidade:** depois de reiniciar o MT5 ou o painel, o mesmo identificador não pode gerar uma
      segunda entrada. A persistência do último ID existe; teste reiniciando o MT5 logo depois de um sinal.
- [ ] **Leitura atômica:** o Python deve gravar em arquivo temporário e renomear (`os.replace`), para o EA nunca ler um
      sinal pela metade. O EA deve rejeitar sinal com campo faltando ou malformado.
- [ ] **Fim do pregão:** nenhuma entrada perto do fechamento, e toda posição PAPER encerrada antes do call de
      fechamento. Uma saída de 30 min aberta às 18h passaria do horário do pregão.
- [ ] **Leilão e abertura:** nada de entrada durante o leilão de abertura nem em feriado/pregão reduzido.
- [ ] **Painel parado:** se o painel cair, o EA continua cuidando da posição PAPER já aberta até o stop, o alvo ou o
      tempo, e não abre nada novo.

## 6. Testes

```bash
python tests/test_strict_calibration.py
python tests/test_execution_bridge.py
python -m unittest discover -s tests -v        # inclui os testes das ferramentas
```

O que está coberto: a calibração sequencial, a seleção em três blocos sem usar o bloco final para escolher o vencedor,
o bloqueio de sinal sem aprovação, o verificador PAPER ONLY (chamadas proibidas, comentários/strings ignorados,
arquivo UTF-16 do MetaEditor) e a análise líquida (custos, slippage, contratos, vírgula decimal, datas BR/MQL5,
veredito).

O que **não** está coberto: compilação MQL5, execução do EA no MT5, latência, comportamento na rolagem do WIN.
**Strategy Tester:** o EA lê um arquivo produzido ao vivo pelo painel. No testador esse arquivo não reflete o
histórico, então o backtest do EA não valida a estratégia. A validação histórica é o walk-forward do Python. O
forward test em PAPER confirma a execução.

A documentação antiga traz resultados da versão anterior. Eles **não** validam a nova divisão em três blocos.

## 7. Como avaliar o resultado PAPER

```bash
python tools/analisar_paper_trades.py "%APPDATA%\MetaQuotes\Terminal\Common\Files\B3AI_PAPER_TRADES.csv" ^
       --custo-rt 1.00 --slippage 5
```

- `--custo-rt`: R$ por contrato, ida e volta (corretagem + emolumentos + registro). **Tire o valor da sua nota de
  corretagem**, não de estimativa.
- `--slippage`: pontos perdidos por lado. Comece com 1 tick (5 pts). Para uma visão pessimista, rode de novo com 10.
- `--valor-ponto`: padrão 0,20 (WIN). As colunas são detectadas pelo nome. Se o CSV usar outros nomes, passe
  `--col-pontos`, `--col-data` etc.

O relatório mostra negócios, pregões, pontos brutos/líquidos, custos, acerto, profit factor, expectativa por negócio
**com IC 95 %**, R líquido, drawdown, sequência de perdas e pior pregão. O veredito só sai de INCONCLUSIVO com
**≥ 30 negócios e ≥ 20 pregões** e com o IC inteiro de um lado do zero.

## 8. Critérios para discutir dinheiro real (todos obrigatórios)

1. EA compilado sem erros e `verificar_paper_only.py` aprovado.
2. Fluxo histórico coletado do MT5, com walk-forward cronológico num período que **não** serviu para escolher a regra.
3. PAPER com **≥ 20 pregões E ≥ 30 negócios**, sem mudar parâmetros no meio. Como a regra é seletiva, 20 pregões podem
   render poucos negócios. Nesse caso, estenda o período em vez de afrouxar a regra.
4. `analisar_paper_trades.py` com custos reais e slippage ≥ 1 tick: veredito **POSITIVO**, e a expectativa líquida
   continua positiva com slippage de 2 ticks.
5. Resultado PAPER coerente com o OOS do estudo, isto é, a expectativa PAPER dentro da faixa esperada. Se o PAPER sair
   muito melhor que o OOS, desconfie de erro de simulação antes de comemorar.
6. Drawdown máximo e pior pregão compatíveis com o capital que você aceita perder.
7. Só então uma versão de execução **separada**, com 1 contrato, limites de risco no próprio EA e autorização explícita.

## 9. Observações técnicas

- O sinal vem **apenas** da família `curto`: delta dos 15 min anteriores e avaliação do movimento nos 30 min seguintes.
  É operação intraday curta, **não HFT**.
- Se nenhuma regra curta passar os critérios do estudo, o EA fica **aguardando**. Ele não cria sinal a partir de
  notícias, de alertas de 90 % ou de probabilidades não validadas.
- O CSV PAPER registra a entrada no Ask e a saída no Bid, ou o contrário, então o spread já entra. Corretagem,
  emolumentos e slippage ficam de fora e são aplicados no passo 7.
- A simulação PAPER não tem fila, rejeição de ordem nem slippage real. Trate o resultado como **teto**, não como piso.
- Notícias, agenda, alarmes, relatórios, dados do Banco Central e o painel original ficam intactos.
- O EA guarda a posição PAPER e o último ID de sinal em arquivos comuns, para sobreviver a uma reinicialização.
- Não foi possível compilar MQL5 nem testar com conta MT5 no ambiente de desenvolvimento. A compilação final depende do
  MetaEditor local.
