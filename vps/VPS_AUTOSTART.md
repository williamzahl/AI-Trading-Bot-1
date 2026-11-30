# Få MT5 til å starte av seg selv på VPS-en

Gjør dette én gang. Etterpå starter begge MT5-terminalene (FTMO og Pepperstone) igjen av seg selv, både hvis de krasjer og hvis VPS-en starter på nytt. EA-ene og innstillingene deres (InpKey osv.) huskes av MT5.

## 1. I hver MT5-terminal
1. Logg inn med **«Save password»** huket av (*File > Login to Trade Account*).
2. *Tools > Options > Expert Advisors*: «Allow algorithmic trading» PÅ. Ta AV hakene for «Disable algorithmic trading when the account has been changed» og «... when the profile has been changed».
3. Lukk MT5 én gang med *File > Exit* (ikke krysset under en krasj). Da lagres chartene med EA-en.

## 2. Windows logger inn av seg selv etter omstart
MT5 trenger en innlogget bruker.
1. Last ned **Autologon** fra Microsoft (Sysinternals): https://learn.microsoft.com/sysinternals/downloads/autologon
2. Kjør den, skriv inn Windows-passordet og trykk **Enable**.

## 3. Vakta som starter MT5 igjen
1. Last ned `mt5_vakt.ps1` og `installer_vakt.ps1` til *Downloads* på VPS-en.
2. Høyreklikk Start-knappen og velg **Terminal (Admin)** eller **Windows PowerShell (Admin)**.
3. Lim inn og trykk Enter:
   `powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\installer_vakt.ps1"`
4. Det skal stå «Ferdig» i grønt.
5. Test: lukk «Strategi 2 NYSE-OD1» (File > Exit) og vent opptil 5 minutter. Den skal starte igjen. Loggen ligger i `C:\mt5\mt5_vakt.log`.

Vakta bruker snarveiene «Strategi 1 FTMO - SMT» og «Strategi 2 NYSE-OD1» på skrivebordet. Ikke gi dem nytt navn. Får du flere strategier, legg navnene inn øverst i `C:\mt5\mt5_vakt.ps1`.

## 4. Unngå unødvendige stopp
- **Fjernskrivebord:** lukk vinduet med krysset (frakobling). Ikke velg *Logg av*/*Sign out*, for da lukkes MT5.
- **Windows Update:** *Innstillinger > Windows Update > Avanserte alternativer > Aktive timer*: sett dem til å dekke handelstiden. Omstarter skjer da utenom.
- **Strøm:** *Strømalternativer* > aldri dvale/hvilemodus.

## 5. Varsling
Hvis en EA likevel blir borte i over 5 minutter, får du 🔴 i Telegram, og 🟢 når den er tilbake. Åpne handler har alltid SL/TP liggende hos megleren, så de er beskyttet selv om MT5 er nede.
