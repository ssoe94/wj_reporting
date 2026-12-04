@echo off
cd /d "%~dp0"
"%~dp0python\python.exe" -I -B -m field_replacement.weigh count-run --production --data-dir "%~dp0data" --profile "%~dp0weight-count.json"
set "WJ049_EXIT=%ERRORLEVEL%"
if not "%WJ049_EXIT%"=="0" pause
exit /b %WJ049_EXIT%
