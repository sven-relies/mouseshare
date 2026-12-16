# mouseshare

Eén muis en toetsenbord voor je Mac én je Windows-pc. Beweeg de muis over de rand
van het scherm en hij gaat verder op de andere computer; het toetsenbord gaat mee.

## Installeren

**Mac**: open `mouseshare-<versie>-mac.dmg` en sleep **mouseshare** naar **Programma's**.
Bij de eerste keer Start vraagt macOS om toestemming: zet mouseshare aan bij
*Systeeminstellingen > Privacy en beveiliging > Toegankelijkheid* (en
*Invoermonitoring* als de muis aan de Mac zit). Sluit mouseshare daarna af en open
het opnieuw.

**Windows**: start `mouseshare-<versie>-windows-setup.exe` en klik door de installatie.
De installer zet mouseshare in het Startmenu en regelt de Windows Firewall.

> Omdat de apps niet bij Apple/Microsoft geregistreerd zijn, waarschuwt je computer
> de eerste keer.
> - **Mac** ("mouseshare.app niet geopend"): klik *Gereed*, ga naar *Systeeminstellingen >
>   Privacy en beveiliging*, scrol naar beneden en klik bij mouseshare op *Toch openen*.
> - **Windows** (SmartScreen): *Meer informatie* > *Toch uitvoeren*.

## Gebruiken

1. Open mouseshare op **beide** computers.
2. Op de computer **met** muis en toetsenbord: kies *"heeft de muis en het toetsenbord"*
   en waar de andere computer staat (links/rechts/boven/onder).
3. Op de andere computer: kies *"wordt bestuurd"*. Laat *Automatisch zoeken* staan:
   mouseshare vindt de computer met de muis zelf op je netwerk. (Lukt dat niet, typ
   dan het IP-adres dat de eerste computer laat zien.)
4. Vul op beide hetzelfde wachtwoord in en klik **Start**.

Vink *Automatisch starten bij inloggen* aan, dan hoef je dit nooit meer te doen.
Sluit je het venster, dan blijft mouseshare werken vanuit de **menubalk** (Mac) of het
**systeemvak** (Windows, rechtsonder bij de klok). Daar vind je ook Start/Stop en Afsluiten.
Het icoon is gekleurd als de computers verbonden zijn.

Wat het kan:
- Muis, klikken, slepen, scrollen en toetsenbord met sneltoetsen. Cmd en Ctrl worden
  omgewisseld tussen Mac en Windows (Cmd+C op de Mac = Ctrl+C op Windows)
- **Kopiëren en plakken tussen de computers**: tekst, afbeeldingen, bestanden én mappen (tot 500 MB).
  Kopieer op de ene computer, ga met de muis naar de andere en plak.
- De muis op je hoofdcomputer verdwijnt zolang je op de andere werkt
- **Tot vier computers** aan één muis, elk aan een eigen kant (sleep ze op hun plek bij *Schermindeling*)
- De computers vinden elkaar automatisch, ook als het IP-adres verandert
- Alles is versleuteld met je wachtwoord
- **Ctrl+Alt+Shift+L** springt direct naar het andere scherm en terug
- **Updates**: mouseshare meldt zelf als er een nieuwe versie is en werkt zichzelf bij
- Mediatoetsen (volume, afspelen/pauzeren, volgende) werken op de andere computer
- Samen vergrendelen en wakker worden (uit te zetten)
- Meldingen bij verbinden, verbinding kwijt en updates
  (of kies *Zoeken naar updates…* in het menu). Werk altijd beide computers bij.

## Installers bouwen

**Mac** (maakt `dist/mouseshare-<versie>-mac.dmg`):
```sh
brew install python@3.13 python-tk@3.13   # eenmalig
./build_mac.sh
```

**Windows** (maakt `dist\mouseshare-<versie>-windows-setup.exe`): installeer Python 3
van python.org (vink *Add to PATH* aan), kopieer deze map naar de pc en dubbelklik
`build_windows.bat`. Inno Setup wordt automatisch geïnstalleerd.

**Beide automatisch via GitHub**: zet deze map in een GitHub-repository en start de
workflow *build* (tabblad Actions). De installers staan daarna bij de run onder
*Artifacts*.

**Nieuwe versie uitbrengen**: pas `VERSION` aan in `app.py`, zet wat er nieuw is in
`release-notes/v<versie>.md`, en push een tag `v<versie>`. GitHub bouwt dan beide
installers en maakt de release; de apps melden hem vanzelf.

**Geheimen in GitHub** (*Settings > Secrets and variables > Actions*):
- `UPDATE_TOKEN`: een *fine-grained* GitHub-token met alleen leesrechten
  (*Contents: Read-only*) op deze repository. Zonder dit token heeft de app geen
  update-functie. Verloopt het token, maak dan een nieuw en bouw een nieuwe versie.
- `MAC_SIGN_P12` + `MAC_SIGN_PASSWORD`: een vast (zelfgemaakt) ondertekeningscertificaat,
  zodat macOS de toestemmingen onthoudt na een update. Zonder: na elke update opnieuw
  toestemming geven op de Mac.

## Bekende beperkingen
- Gebruik op beide computers dezelfde toetsenbordindeling.
- Op Windows krijgen vensters die als administrator draaien (bijv. Taakbeheer) geen
  invoer van mouseshare.
- macOS blokkeert het toetsenbord in wachtwoordvelden ("Secure Input").
- Na het opnieuw bouwen van de Mac-app moet je de toestemmingen opnieuw geven.
- De Mac-app is gebouwd voor Apple Silicon (M1 en nieuwer).
- Trackpad-gebaren (vegen, knijpen) gaan niet mee; scrollen wel.

## Voor ontwikkelaars
- `app.py`: de app met venster (dit zit in de installers)
- `mouseshare.py`: de engine, ook als opdrachtregel-tool te gebruiken
  (`python mouseshare.py server --edge right` / `client --server <ip>`)
- `plat_mac.py` / `plat_win.py`: muis en toetsenbord per besturingssysteem
- `net.py`: verbinding, wachtwoord en versleuteling
- `link.py`: verzenden met voorrang voor de muis, hartslag, klembord en bestanden
- `discovery.py`: elkaar automatisch vinden op het netwerk
- `tray.py`: icoon in de menubalk / het systeemvak
- `updater.py`: nieuwe versies zoeken, downloaden en installeren
- `session.py`: samen vergrendelen en wakker worden
- `imagefmt.py`: afbeeldingen omzetten tussen PNG en het Windows-formaat
- Tests: `python selftest.py`
