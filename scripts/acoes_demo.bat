@echo off
cd /d "%~dp0"
if not exist acoes_mundo.py cd ..
chcp 65001 > nul
set "PYTHONUTF8=1"
set "PYTHONUNBUFFERED=1"
REM Opera acoes na conta DEMO (recusa conta real). MT5 aberto, logado e com Algotrading ligado.
REM Parar: feche a janela. So bloquear compras novas: crie o arquivo STOP_TRADING ao lado de acoes_mundo.py.
python acoes_mundo.py operar --enviar
pause
