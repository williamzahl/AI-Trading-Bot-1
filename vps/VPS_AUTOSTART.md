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
1. Legg `mt5_vakt.ps1` i `C:\mt5\`.
2. Åpne den i Notisblokk og sjekk at de to stiene til `terminal64.exe` stemmer. Høyreklikk MT5-snarveien og velg *Åpne filplassering* for å se den riktige stien.
3. Åpne **Oppgaveplanlegging** (Task Scheduler) og velg *Opprett oppgave*.
   - *Generelt*: navn «MT5 vakt». Velg «Kjør bare når brukeren er logget på».
   - *Utløsere*: Ny > «Ved pålogging». Huk av «Gjenta oppgaven hvert» **5 minutter**, «i løpet av» **Ubestemt**.
   - *Handlinger*: Ny > Program: `powershell.exe`, argumenter: `-ExecutionPolicy Bypass -WindowStyle Hidden -File C:\mt5\mt5_vakt.ps1`
   - *Innstillinger*: «Hvis oppgaven allerede kjører: Ikke start en ny forekomst».
4. Test: lukk den ene MT5-terminalen og vent opptil 5 minutter. Den skal komme tilbake. Loggen ligger i `C:\Users\<deg>\mt5_vakt.log`.

## 4. Unngå unødvendige stopp
- **Fjernskrivebord:** lukk vinduet med krysset (frakobling). Ikke velg *Logg av*/*Sign out*, for da lukkes MT5.
- **Windows Update:** *Innstillinger > Windows Update > Avanserte alternativer > Aktive timer*: sett dem til å dekke handelstiden. Omstarter skjer da utenom.
- **Strøm:** *Strømalternativer* > aldri dvale/hvilemodus.

## 5. Varsling
Hvis en EA likevel blir borte i over 5 minutter, får du 🔴 i Telegram, og 🟢 når den er tilbake. Åpne handler har alltid SL/TP liggende hos megleren, så de er beskyttet selv om MT5 er nede.
