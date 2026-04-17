@echo off
title A1 Trading Scanner v3.0
echo.
echo   Installing dependencies...
pip install pandas numpy requests >nul 2>&1
echo   Done.
echo.
echo   Starting A1 Scanner Server...
echo   Dashboard will be at: http://localhost:8888
echo.
start http://localhost:8888
python scanner_server.py
pause
