@echo off
setlocal
if not defined STALKER_VOICE_PYTHON set "STALKER_VOICE_PYTHON=python"
set "PYTHONPATH=%~dp0..\..\core;%PYTHONPATH%"
"%STALKER_VOICE_PYTHON%" -m stalker_voice_core.webui %*
endlocal
