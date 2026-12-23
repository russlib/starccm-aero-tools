@echo off
title Run viewer
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% start.py %*
if errorlevel 1 pause
