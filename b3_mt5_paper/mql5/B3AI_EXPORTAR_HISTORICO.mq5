//+------------------------------------------------------------------+
//| B3AI_EXPORTAR_HISTORICO.mq5  (Script)                             |
//| Exporta candles do símbolo do gráfico para Common\Files, no       |
//| formato lido por b3_mt5_paper/scalper/research.py --dados         |
//|   time_brt,open,high,low,close,tick_volume,real_volume            |
//| Não envia ordens. Use no WIN$N (contínuo) para ter anos de dados. |
//+------------------------------------------------------------------+
#property copyright "B3 AI"
#property version   "1.00"
#property script_show_inputs

input ENUM_TIMEFRAMES InpTF      = PERIOD_M5;
input datetime        InpDe      = D'2023.01.01 00:00';
input datetime        InpAte     = D'2030.01.01 00:00';
input string          InpArquivo = "";   // vazio = <SIMBOLO>_<TF>.csv

void OnStart()
  {
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(_Symbol, InpTF, InpDe, InpAte, r);
   if(n <= 0)
     {
      Alert("Sem candles. Role o gráfico para trás ou aumente 'Máx. barras no gráfico' (Ferramentas > Opções > Gráficos). Erro ",
            GetLastError());
      return;
     }
   string tf = StringSubstr(EnumToString(InpTF), 7);          // PERIOD_M5 -> M5
   string name = InpArquivo != "" ? InpArquivo : _Symbol + "_" + tf + ".csv";
   StringReplace(name, "$", "");
   int h = FileOpen(name, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
     {
      Alert("Não abriu ", name, " erro ", GetLastError());
      return;
     }
   FileWriteString(h, "time_brt,open,high,low,close,tick_volume,real_volume\r\n");
   for(int i = 0; i < n; i++)
     {
      MqlDateTime t;
      TimeToStruct(r[i].time, t);
      FileWriteString(h, StringFormat("%04d-%02d-%02d %02d:%02d,%.2f,%.2f,%.2f,%.2f,%I64d,%I64d\r\n",
                                      t.year, t.mon, t.day, t.hour, t.min,
                                      r[i].open, r[i].high, r[i].low, r[i].close, r[i].tick_volume, r[i].real_volume));
     }
   FileClose(h);
   Alert(StringFormat("Exportados %d candles de %s para Common\\Files\\%s (%s a %s)", n, _Symbol, name,
                      TimeToString(r[0].time), TimeToString(r[n - 1].time)));
  }
