@echo off
title Platforma Antrenament Licenta
echo ===================================================
echo Pornire Server Local... Te rog asteapta cateva secunde.
echo ===================================================

:: Deschide automat browserul implicit catre site-ul tau
start http://127.0.0.1:5000

:: Intra in folderul proiectului tau
cd C:\Users\ciubo\Desktop\LicentaWeb

:: Ruleaza aplicatia folosind versiunea ta corecta de Python
C:\Users\ciubo\AppData\Local\Microsoft\WindowsApps\python3.12.exe app.py

pause