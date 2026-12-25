@echo off
cd /d "%~dp0"
if not exist acoes_mundo.py cd ..
chcp 65001 > nul
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
REM Baixa o historico das acoes da Pepperstone e testa a regra com esses precos. Nao envia ordens.
python -m pip install --quiet MetaTrader5
python acoes_mundo.py simbolos
python acoes_mundo.py baixar
python acoes_mundo.py backtest --csv-dir dados/acoes_mt5
pause
