# Testar os dois robôs no MT5, com ticks reais do WIN (3 passos)

1. Copie `mql5/B3AI_SCALPER_VWAP.mq5` e `mql5/B3AI_NOISE_AREA.mq5` para `MQL5\Experts` (MT5 → *Arquivo → Abrir pasta
   de dados*). Abra cada um no MetaEditor e compile com **F7**: tem que dar **0 erros**. Se der erro, mande a mensagem.
2. **Feche o MT5** e dê dois cliques em `testar_robos_no_mt5.bat`. Ele roda o Strategy Tester duas vezes, sozinho:
   - Scalper VWAP: `WIN$N`, M5, "cada tick baseado em ticks reais", de 01/01/2023 até 08/12/2026, modo DEMO, 1 contrato.
   - Noise Area: igual, em M30.
   Cada teste pode levar de minutos a mais de uma hora (baixa os ticks na primeira vez). Se o `.bat` não achar o MT5,
   edite a linha `set "MT5=..."` com o caminho do `terminal64.exe`.
3. Abra *Arquivo → Abrir pasta de dados → reports* e me mande os relatórios `.htm`, ou pelo menos: lucro líquido,
   fator de lucro, número de negócios, drawdown máximo e o resultado de cada ano.

Configure antes, no MT5, a **comissão real** do WIN da sua corretora no símbolo do testador. Sem ela, o resultado
sai otimista.

Critério para usar com dinheiro real: lucro líquido nos dois períodos (2023–2024 e 2025–2026), fator de lucro ≥ 1,2,
≥ 200 negócios e drawdown < 1/3 do lucro. Se não passar, **não opere**.
