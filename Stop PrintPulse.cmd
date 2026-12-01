@echo off
setlocal
if not defined PRINTPULSE_HOME set "PRINTPULSE_HOME=%LOCALAPPDATA%\PrintPulseAI"
if exist "%PRINTPULSE_HOME%\" type nul > "%PRINTPULSE_HOME%\stop.request"
