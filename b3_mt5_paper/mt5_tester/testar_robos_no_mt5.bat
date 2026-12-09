@echo off
REM Roda o Strategy Tester do MT5 nos dois robos, com ticks reais do WIN, de 2023 ate hoje.
REM Antes: compile os .mq5 no MetaEditor (F7), FECHE o MT5 e rode este arquivo.
setlocal
set "MT5="
for /d %%D in ("%ProgramFiles%\*MetaTrader*" "%ProgramFiles%\XP*" "%ProgramFiles%\*MT5*") do if exist "%%~D\terminal64.exe" set "MT5=%%~D\terminal64.exe"
if not defined MT5 (
  echo Nao achei o terminal64.exe. Edite este arquivo e coloque o caminho em: set "MT5=C:\...\terminal64.exe"
  pause
  exit /b 1
)
echo Usando: %MT5%
echo [1/2] Scalper VWAP (M5) - pode levar varios minutos...
"%MT5%" /config:"%~dp0scalper_vwap.ini"
echo [2/2] Noise Area (M30) - pode levar varios minutos...
"%MT5%" /config:"%~dp0noise_area.ini"
echo.
echo Pronto. No MT5: Arquivo ^> Abrir pasta de dados ^> pasta reports. Abra os relatorios .htm
echo e me mande (ou os numeros: lucro liquido, fator de lucro, n. de negocios, drawdown).
pause
