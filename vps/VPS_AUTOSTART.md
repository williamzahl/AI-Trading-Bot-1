# Få MT5 til å starte av seg selv på VPS-en

Gjør dette én gang. Etterpå starter begge MT5-terminalene (FTMO og Pepperstone) igjen av seg selv, både hvis de krasjer og hvis VPS-en starter på nytt. EA-ene og innstillingene deres (InpKey osv.) huskes av MT5.

## 1. I hver MT5-terminal
1. Logg inn med **«Save password»** huket av (*File > Login to Trade Account*).
2. *Tools > Options > Expert Advisors*: «Allow algorithmic trading» PÅ. Ta AV hakene for «Disable algorithmic trading when the account has been changed» og «... when the profile has been changed».
3. Lukk MT5 én gang med *File > Exit* (ikke krysset under en krasj). Da lagres chartene med EA-en.
4. **Lagre en fast profil** så MT5 alltid åpner med US100-chartet og EA-en (ikke bare EURUSD):
   - Ha US100-chartet med EA-en åpent (og lukk EURUSD-chartet).
   - *File > Profiles > Save As...*, kall den `Bot`.
   - Høyreklikk MT5-snarveien på skrivebordet > *Egenskaper*. I *Mål* legger du til ` /profile:Bot` etter `terminal64.exe"` (med mellomrom foran). Trykk OK.
   - Vakta bruker snarveien, så MT5 starter alltid med `Bot`-profilen.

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
5. Den lister MT5-snarveiene den passer på. Alle tre terminalene skal stå der.
6. Test: lukk en MT5 (File > Exit) og vent opptil 2 minutter. Den skal starte igjen. Loggen ligger i `C:\mt5\mt5_vakt.log`.

Vakta finner selv alle snarveier på skrivebordet som peker på en MT5-terminal (terminal64.exe). Hver MT5-konto må altså ha en snarvei på skrivebordet. Nye kontoer blir med automatisk.

## 4. Unngå unødvendige stopp
- **Fjernskrivebord:** lukk vinduet med krysset (frakobling). Ikke velg *Logg av*/*Sign out*, for da lukkes MT5.
- **Windows Update:** *Innstillinger > Windows Update > Avanserte alternativer > Aktive timer*: sett dem til å dekke handelstiden. Omstarter skjer da utenom.
- **Strøm:** *Strømalternativer* > aldri dvale/hvilemodus.

## 5. Varsling
Hvis en EA blir borte i over 30 sekunder (og MT5 ikke rakk å si fra selv), får du 🔴 OFFLINE i Telegram, og 🟢 ONLINE når EA-en sender igjen. Er den fortsatt borte etter 10 minutter, kommer én påminnelse (da har MT5 ofte startet uten EA-en på chartet). Åpne handler har alltid SL/TP liggende hos megleren, så de er beskyttet selv om MT5 er nede.
