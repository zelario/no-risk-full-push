@echo off
if exist "%~dp0python\pythonw.exe" (
    start "" /D "%~dp0" "%~dp0python\pythonw.exe" "%~dp0src\desktop.pyw"
) else (
    start "" /D "%~dp0" pythonw "%~dp0src\desktop.pyw"
)
