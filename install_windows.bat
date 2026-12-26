@echo off
rem Instalador de Seamless Driver para Windows. Doble clic, o desde la terminal:
rem   install_windows.bat [--languages spa,eng,fra] [--skip-models]
setlocal
cd /d "%~dp0"

set "CHECK=import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)"
set "PY="
for %%V in (3.12 3.13 3.11) do if not defined PY py -%%V -c "%CHECK%" >nul 2>&1 && set "PY=py -%%V"
if not defined PY python -c "%CHECK%" >nul 2>&1 && set "PY=python"
if not defined PY goto nopython

echo Usando %PY%. La primera vez descarga unos 3 GB de modelos; puede tardar.
echo.
%PY% src\seamless_driver\installers\portable.py %*
if errorlevel 1 goto failed

echo.
echo Falta una sola cosa que este script no hace: instalar los cables de audio
echo virtuales VB-CABLE y VB-CABLE A+B desde https://vb-audio.com/Cable/
echo Instalalos como administrador y reinicia Windows.
echo.
pause
exit /b 0

:nopython
echo No se encontro Python 3.11, 3.12 ni 3.13.
echo Instalalo con este comando y vuelve a ejecutar este archivo:
echo.
echo     winget install Python.Python.3.12
echo.
pause
exit /b 1

:failed
echo.
echo La instalacion fallo. Revisa el mensaje de arriba y vuelve a ejecutar este archivo.
pause
exit /b 1
