@echo off
REM Copy the map code to the CIRCUITPY drive (D:)
copy /Y src\stations.json d:
copy /Y src\safemode.py d:
copy /Y src\code.py d:
