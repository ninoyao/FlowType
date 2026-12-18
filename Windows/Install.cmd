@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0install.ps1" %*
if errorlevel 1 (
  echo Installation did not complete. Review the error above.
  pause
  exit /b 1
)
