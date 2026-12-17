# MouseShare: analyse, concurrentie, nieuwe functies en roadmap

Stand van zaken: versie 1.6.0, december 2026. Gebaseerd op de code in deze repo en een onderzoek naar de concurrenten.

Op de labels kun je zien wat zeker is en wat nog een idee is:

- **[bestaat]**: zit al in MouseShare.
- **[deels]**: bestaat al, maar met beperkingen.
- **[nieuw]**: nog niet gebouwd.
- **[bewezen]**: concurrenten hebben het al gebouwd, dus het kan technisch.
- **[onderzoek]**: we weten nog niet zeker of het haalbaar is.

---

## Kort samengevat

1. **Hoe goed is de basis?** De basis is beter dan je van een eigen project verwacht. De engine staat los van de interface. Muis en toetsen gaan altijd vóór bestandsoverdracht. Er zijn 54 tests die op drie besturingssystemen draaien, en releases worden automatisch gebouwd. Op twee punten loopt MouseShare zelfs vóór op de concurrentie: het samen vergrendelen werkt slim, en beheervensters op Windows werken zonder dat je steeds toestemming moet geven.
2. **Wat moet eerst gebeuren?** Drie dingen moeten af vóórdat je publiek gaat:
   - De beveiliging moet over naar een systeem met gekoppelde apparaten.
   - De update-sleutel moet uit de app. Iedereen die de installer krijgt, kan die sleutel eruit halen en dan je hele privé-repo lezen.
   - Het programma heeft een nieuwe naam nodig, want "mouseshare" lijkt te veel op ShareMouse.
3. **Wat zijn de grootste beperkingen?** Er zijn er vier:
   - Alleen de pc kan de andere computers besturen. Je kunt bijvoorbeeld niet met het trackpad van de laptop de pc bedienen.
   - De pc heeft maar vier randen, en elke rand kan maar één computer hebben.
   - Bestanden versturen gaat niet sneller dan zo'n 30 MB/s, en je ziet geen voortgang.
   - Linux met Wayland wordt niet ondersteund.
4. **Waar kunnen we ons onderscheiden?** MouseShare kan een gratis programma worden dat op alle drie de besturingssystemen werkt, waarbij elke computer de baas kan zijn. Het verschil met de concurrentie moet zitten in drie dingen:
   - samenwerking tussen de computers: links, bestanden en een klembordgeschiedenis;
   - een programma dat zelf uitzoekt waarom iets niet werkt;
   - geen gedoe met licenties of geld.

---

## Fase 1: Analyse van MouseShare

### Hoe het nu werkt

```
        Mac (client)  ←─ links ─  PC (server, muis + toetsenbord)  ─ rechts →  Laptop (client)
                                   │
              vangt alle invoer op │ OS-hooks (Windows), event tap (Mac), X11 grab (Linux)
              rekent schermranden  │ geometry.py (meerdere monitoren)
              stuurt per gebeurtenis versleutelde JSON over TCP 24850
```

- **Sterrennetwerk.** De server vangt alle muis- en toetsenbordinvoer op. Gaat de cursor over een rand waaraan een client hangt, dan wordt de invoer onderschept. De server stuurt die dan door als absolute coördinaten (`m`), knoppen (`b`), scrollen (`s`) en toetsen (`k`). De client speelt de invoer na met SendInput, Quartz of XTest.
- **Verbinding** ([net.py](../net.py) en [link.py](../link.py)):
  - Na het wachtwoord bewijzen beide kanten elkaar dat ze het wachtwoord kennen (wederzijdse HMAC). Daarna is elk bericht versleuteld en heeft het een eigen controle tegen vervalsen en herhalen.
  - Per verbinding is er één zendthread. Muis- en toetsberichten gaan altijd vóór bestandsdelen.
  - Elke seconde gaat er een hartslag heen en weer. Na 10 seconden stilte geldt de verbinding als verbroken. De client probeert het elke 2 seconden opnieuw.
- **Vinden van de server.** De server roept zichzelf om via UDP 24852 ([discovery.py](../discovery.py)). Een client zonder ingevuld adres zoekt de server op naam.
- **Klembord.** Als de cursor van een computer weggaat, stuurt die computer zijn klembord naar de volgende. Dat werkt voor:
  - tekst, tot 4 MB;
  - afbeeldingen als PNG, tot 64 MB;
  - bestanden en mappen, tot 500 MB in totaal. Die komen in de map met ontvangen bestanden terecht.
- **Sessie** ([session.py](../session.py)):
  - Vergrendelen en ontwaken gaan naar alle computers.
  - Een vergrendeling wordt alleen doorgegeven als je hem bewust deed met een sneltoets, zoals Win+L. Dat is zo sinds 1.4.4.
  - Een UAC-venster telt niet als vergrendeling.
- **Rondom de engine:**
  - een pictogram in de taakbalk of menubalk;
  - updates via GitHub Releases;
  - automatisch opstarten;
  - een beheertaak op Windows, zodat beheervensters werken zonder steeds een prompt;
  - Nederlands en Engels;
  - de ring bij aankomst;
  - installers voor alle drie de systemen: een .exe, een .dmg en een .deb.

### Wat er al in zit

| Gebied | Functie | Status |
|---|---|---|
| Invoer | Muis, knoppen, scrollen, toetsen, mediatoetsen | [bestaat] |
| Invoer | Cmd en Ctrl omwisselen tussen Mac en Windows/Linux | [bestaat] |
| Invoer | Scrollrichting omkeren | [bestaat] |
| Invoer | Sneltoets Ctrl+Alt+Shift+L om van computer te wisselen | [bestaat], maar die toets ligt vast |
| Indeling | Tot 4 clients, één per rand, versleepbaar in het Overzicht | [deels] |
| Indeling | Meerdere monitoren per computer | [bestaat], maar niet getest op echte opstellingen |
| Cursor | Cursor verbergen op de pc, ring bij aankomst | [bestaat] |
| Klembord | Tekst, afbeeldingen, bestanden en mappen | [bestaat], wordt verstuurd zodra de cursor weggaat |
| Netwerk | Computers vinden zonder ip-adres, opnieuw verbinden | [bestaat] |
| Beveiliging | Gedeeld wachtwoord, versleuteling, bescherming tegen herhalen | [bestaat], maar zie de beperkingen |
| Sessie | Samen vergrendelen en wakker maken | [bestaat] |
| Windows | UAC en beheervensters bedienen | [bestaat] |
| Platform | Windows, macOS (Apple Silicon), Linux X11 | [bestaat] |
| Overig | Taakbalk, updates, automatisch starten, NL/EN, logboek, meldingen | [bestaat] |

### Gebruikte technologie

- Python 3 met alleen de standaardbibliotheek voor netwerk en versleuteling.
- Per besturingssysteem een eigen laag: [plat_win.py](../plat_win.py) via ctypes, [plat_mac.py](../plat_mac.py) via PyObjC en Quartz, en [plat_linux.py](../plat_linux.py) via python-xlib.
- De interface is Tkinter met het thema sv_ttk. Het taakbalkpictogram komt van pystray of een eigen Mac-versie.
- Gebouwd met PyInstaller, Inno Setup (Windows), een .dmg (Mac) en dpkg (Linux).
- GitHub Actions doet de tests en de builds en maakt een release bij elke versietag.

### Wat technisch goed is

- **Scheiding.** De engine ([mouseshare.py](../mouseshare.py)) weet niets van de interface. Alles wat per besturingssysteem verschilt, zit achter één `Platform`-laag. Daardoor kon Linux erbij zonder de rest te verbouwen.
- **Muis gaat voor.** De Link-wachtrij stuurt muis en toetsen altijd vóór bestandsdelen, dus de muis hapert niet tijdens het kopiëren van een bestand.
- **Geometrie zonder afhankelijkheden.** [geometry.py](../geometry.py) is pure rekenlogica met eigen tests. Dat is precies goed voor het lastigste stuk: randen en monitoren.
- **Slimme vergrendelregels.** Iets doorgeven wanneer de vergrendeling bewust was, is een probleem dat concurrenten niet netjes oplossen.
- **Tests.** Er zijn tests die echt verbinden, met meerdere clients, over meerdere besturingssystemen, op CI.
- **Releases.** Je tagt een versie, en de installers voor drie besturingssystemen komen vanzelf op GitHub.

### Wat beter kan, en de beperkingen

**Beveiliging. Dit heeft de hoogste prioriteit voor een publieke versie.**

1. **Wachtwoord te raden zonder online te proberen.** Iemand op hetzelfde netwerk die één verbinding opvangt, ziet de willekeurige getallen en het bewijs. Daarmee kan hij thuis wachtwoorden blijven proberen tot hij het juiste heeft. PBKDF2 met 200.000 rondes maakt dat trager, maar een kort wachtwoord valt toch te kraken. Daar komt bij dat het zout vast is (`mouseshare/v1`): elke installatie gebruikt hetzelfde zout.
2. **Geen forward secrecy.** De sleutels van een sessie zijn alleen afgeleid van het wachtwoord. Lekt het wachtwoord later uit, dan kan iemand oude opgenomen sessies ontsleutelen, en daar zitten alle getypte toetsen in.
3. **Geen echte apparaat-identiteit.** Wie het wachtwoord kent, kan zich als elke computer voordoen en krijgt dan je toetsenbord. Er is geen lijst van toegestane apparaten en geen goedkeuringsstap.
4. **Zelfgemaakte versleuteling.** Het principe is degelijk: HMAC als stroomcijfer, eerst versleutelen, dan een controle-code. Maar niemand anders heeft het nagekeken. En in puur Python is het traag, zie hieronder.
5. **Update-sleutel in de app.** [updater.py](../updater.py) bevat een GitHub-sleutel die alleen mag lezen. Iedereen met de installer kan die eruit halen en daarmee de hele privé-repo lezen. Delen met "bepaalde mensen" betekent dus in de praktijk: ze kunnen ook je broncode inzien.

**Prestaties**

- De versleuteling haalt op een Apple Silicon Mac zo'n **36 MB/s** (zelf gemeten). Daar komt nog bij dat bestanden in JSON als base64 gaan, wat ze een derde groter maakt. Op een gigabit-netwerk is dat het knelpunt.
- Voor muisbewegingen maakt het niets uit: een paar honderd kleine berichten per seconde is geen probleem.

**Functies**

- **Alleen de pc kan besturen.** Je kunt niet met het trackpad van de laptop de pc bedienen.
- **De indeling is star.** Het gaat om de randen van de pc: maximaal vier computers, één per rand. Je kunt de laptop niet naast de Mac zetten. Je kunt ook geen twee computers aan dezelfde rand hangen, bijvoorbeeld één boven de andere aan de rechterkant.
- **Bestanden worden pas verstuurd als de cursor weggaat.** Er is geen voortgangsbalk, je kunt niet slepen, je kunt een overdracht niet hervatten, en er is een grens van 500 MB.
- **Wijzigingen in monitoren tijdens een sessie** worden alleen bij het verbinden doorgegeven. Sluit je onderweg een scherm aan, dan moet je opnieuw verbinden. Dat heb ik nog niet getest.
- **De wisseltoets ligt vast.** Er zijn geen eigen sneltoetsen en geen sneltoets per computer.

**Platform en distributie**

- Linux met **Wayland** wordt niet ondersteund. De meeste nieuwe Linux-versies gebruiken standaard Wayland.
- De Mac-versie is alleen voor Apple Silicon. Er is geen versie voor Intel-Macs.
- Windows en Mac zijn niet officieel ondertekend. Op Windows geeft SmartScreen daarom een waarschuwing. Op de Mac krijg je de Gatekeeper-melding, omdat de app niet genotariseerd is.

**Code**

- [app.py](../app.py) is 1.273 regels en doet alles: de interface, de status en het starten en stoppen van de engine. Een grote nieuwe interface bouw je makkelijker na een opsplitsing.
- Het protocol heeft een versienummer (`PROTOCOL_VERSION = 1`), maar nog geen manier om te onderhandelen over welke functies beide kanten ondersteunen. Bij nieuwe functies is dat wel nodig, anders breken oudere installaties.

**Naam**

- "mouseshare" lijkt sterk op het commerciële ShareMouse. Bij een publieke release is dat een risico op merkenrechtproblemen.

### Wat makkelijk is en wat moeilijk

| Makkelijk: de basis is er al | Middel | Moeilijk |
|---|---|---|
| Eigen sneltoetsen, een sneltoets per computer, Wake-on-LAN, "vergrendel die computer", vertraging meten, voortgang van overdrachten, een diagnose-scherm, beschermen tegen per ongeluk wisselen, klembord van wachtwoordmanagers overslaan | Apparaten koppelen met nieuwe versleuteling, vrije schermindeling, snellere binaire bestandsoverdracht, profielen, een Mac-versie voor Intel én Apple Silicon, de code opsplitsen | Bestanden van scherm naar scherm slepen, elke computer kan besturen, Wayland, een Android-app, een nieuwe interface met een ander toolkit |

---

## Fase 2: De concurrenten

De gegevens komen van de officiële pagina's waar dat kon (bronnen staan onderaan). Wat met **(?)** is gemarkeerd, kon ik niet bevestigen.

| | Logitech Flow | Mouse Without Borders | Synergy 3 | Deskflow | Input Leap / Barrier | ShareMouse | Lan Mouse | Apple Universal Control | **MouseShare 1.6** |
|---|---|---|---|---|---|---|---|---|---|
| Prijs | Gratis, maar je hebt een Logitech Flow-muis nodig | Gratis (PowerToys) | $49 / $59 / $69, eenmalig | Gratis, open source | Gratis, open source | Gratis voor thuis, betaald voor Standard en Pro | Gratis, open source | Gratis | Gratis |
| Systemen | Windows en Mac | **Alleen Windows** | Windows, Mac, Linux | Windows, Mac, Linux | Windows, Mac, Linux | Windows en Mac | Windows, Mac, Linux | Alleen Mac en iPad | Windows, Mac, Linux X11 |
| Aantal computers | 3 (?) | 4 | 3, 5 of 15, afhankelijk van de versie | Onbeperkt | Onbeperkt | Hangt af van de versie | Onbeperkt | Een paar Apple-apparaten | 5 (pc + 4) |
| Klembord: tekst | Ja | Ja | Ja | Ja | Ja | Ja, met opmaak | Beperkt (?) | Ja | Ja |
| Klembord: afbeeldingen | (?) | Ja | (?) | Beperkt (?) | Beperkt | Ja | (?) | Ja | Ja |
| Bestanden | Kopiëren en plakken | Slepen en kopiëren, met beperkingen | (?) | Nee (?) | Nee | **Slepen**, met voortgangsbalk | Nee | **Slepen** | Via het klembord |
| Versleuteling | Ja | Gedeelde sleutel | TLS, alleen vanaf Plus | TLS | TLS | Ja | DTLS | Ja (iCloud) | Gedeeld wachtwoord (zie Fase 1) |
| Wayland | n.v.t. | n.v.t. | (?) | Deels, via libei en portals, met problemen | Beperkt | n.v.t. | **Goed** | n.v.t. | Nee |
| Beheervensters | (?) | Ja, als dienst | (?) | (?) | (?) | (?) | n.v.t. | n.v.t. | **Ja**, zonder steeds een prompt |
| Opvallend | Wisselen werkt zelfs zonder netwerkverbinding met de muis | Ingebouwd in PowerToys | Commerciële ondersteuning | Wordt actief onderhouden | Opvolger van Barrier | Toont ingeklapte vensters en dimt schermen die niet actief zijn | Elke computer kan de muis zijn | Wordt actief onderhouden | Samen vergrendelen, ring bij aankomst |

### Per concurrent

- **Logitech Flow**
  - Sterk: werkt zonder extra configuratie en kopieert ook bestanden.
  - Beperkt: alleen met Logitech-hardware en Logi Options+. Werkt niet als Apple Universal Control aanstaat. Firewalls en antivirus blokkeren het vaak.
  - Wat wij beter kunnen: werken met elke muis en ook op Linux.
- **Mouse Without Borders**
  - Sterk: gratis, ingebouwd in PowerToys, kan het vergrendelscherm en beheervensters bedienen als het als dienst draait.
  - Beperkt: alleen Windows, maximaal 4 pc's. Er zijn veel meldingen van verbindingen die wegvallen en van problemen tussen versies.
  - Wat wij beter kunnen: werken tussen Mac, Windows en Linux, met nette Mac-ondersteuning.
- **Synergy 3**
  - Sterk: het merk is bekend en er is support.
  - Beperkt: betaald, en versleuteling en sneltoetsen zitten pas in de duurdere versie. Gebruikers klagen vaak over de prijs en de licenties.
  - Wat wij beter kunnen: alles gratis, en versleuteling altijd aan.
- **Deskflow**, de open-source basis van Synergy
  - Sterk: gratis en wordt actief onderhouden.
  - Beperkt: geen bestandsoverdracht (?). De Wayland-ondersteuning hapert in 2026 nog: gebruikers melden dat het niet werkt op sway en op GNOME 50. De configuratie is technisch.
  - Wat wij beter kunnen: makkelijker in gebruik, met een vriendelijke interface.
- **Input Leap / Barrier**
  - Sterk: gratis.
  - Beperkt: Barrier wordt niet meer onderhouden. Input Leap heeft bekende problemen met tekens buiten het ASCII-bereik.
  - Wat wij beter kunnen: stabieler, met een modernere installatie.
- **ShareMouse**
  - Sterk: bestanden slepen met een voortgangsbalk, schermen die niet actief zijn worden gedimd, en het werkt zonder configuratie.
  - Beperkt: geen Linux. De duurdere versies kosten veel, en de gratis versie wordt als te beperkt ervaren.
  - Wat wij beter kunnen: dezelfde gemakken gratis aanbieden, plus Linux.
- **Lan Mouse**
  - Sterk: elke computer kan de muis zijn, goede Wayland-ondersteuning, DTLS-versleuteling.
  - Beperkt: weinig functies rond klembord en bestanden, en het is meer een programma voor technische gebruikers.
  - Wat wij beter kunnen: meer functies en meer gebruiksgemak.
- **Apple Universal Control**
  - Sterk: de beste ervaring die er is: niets instellen, bestanden slepen, en elk apparaat kan besturen.
  - Beperkt: alleen Apple. Volgens gebruikers is het sinds macOS Tahoe onstabiel.
  - Wat wij beter kunnen: dezelfde ervaring bieden, maar dan op alle systemen.

### Wat gebruikers het meest gebruiken en wat ze missen

Dit is een samenvatting van forums en reviews: het patroon is duidelijk, maar ik heb het niet gemeten.

- **Meest gebruikt:**
  - wisselen via de schermrand;
  - tekst kopiëren en plakken;
  - automatisch opnieuw verbinden;
  - bestanden overzetten.
- **Grootste klachten bij alle concurrenten:**
  1. De verbinding valt weg en je weet niet waarom.
  2. Firewall en toegangsrechten zijn een puzzel.
  3. Toetsenbordindelingen en speciale tekens gaan mis.
  4. Je wisselt per ongeluk van scherm.
  5. Licentiegedoe en betaalmuren.
  6. Wayland werkt niet.
  7. Beheervensters en het vergrendelscherm werken niet.

**Wat MouseShare al beter doet:**

- Punt 7 is opgelost.
- Punt 5 speelt niet, want MouseShare is gratis.
- Punt 1 is deels opgelost: de hartslag houdt de verbinding stabiel en de client verbindt automatisch opnieuw. Er is nog geen diagnose.

**Waar de kans ligt:** punt 1 (diagnose), punt 2 (een wizard), punt 3 (toetsenbordindeling) en punt 4 (beschermen tegen per ongeluk wisselen).

---

## Fase 3: Nieuwe functies

Op elke functie staat een label met de status: bestaat het al, of is het nieuw?

### Meerdere computers bedienen

1. **Vrije schermindeling** [nieuw]. Zet elke computer waar je wilt, ook naast een client: de laptop naast de Mac, of twee computers boven elkaar aan dezelfde rand. Dit vervangt "één per rand".
2. **Elke computer kan besturen** [nieuw] [bewezen door Lan Mouse en Universal Control]. Gebruik het trackpad van de laptop om de pc en de Mac te bedienen. Het apparaat dat je aanraakt, wordt de bron.
3. **Een wizard om computers toe te voegen** [nieuw]:
   - Je ziet "Nieuwe computer gevonden: MacBook".
   - Je klikt op **Koppelen**.
   - Beide schermen tonen dezelfde 6-cijferige code; je controleert of die gelijk is.
   - Je zet de computer op de goede plek in de indeling.
4. **Scherm aanwijzen** [nieuw]. Een grote "1", "2" of "3" op elk scherm, zoals Windows dat doet. Zo zie je in de indeling meteen welk scherm welk is.
5. **Monitoren aan- en afkoppelen tijdens een sessie** [nieuw]. Sluit je een monitor aan of trek je hem eruit, dan wordt de nieuwe opstelling meteen doorgegeven. Meerdere monitoren per computer werkt al [bestaat].
6. **Netwerkdashboard** [deels]. Het Overzicht toont nu de indeling. Dat wordt uitgebreid met per computer: de status, de vertraging, de versie, het besturingssysteem, het klembord, de laatste overdracht en de vergrendelstatus.
7. **Meerdere computers tegelijk typen** [nieuw]. Wat je typt, gaat naar een gekozen groep computers. Handig voor beheerders die op meerdere machines hetzelfde doen. De modus moet duidelijk zichtbaar zijn en standaard uit staan.

### Klembord en bestanden

8. **Tekst en afbeeldingen** [bestaat]. Bestanden zonder cloud [bestaat].
9. **Bestanden slepen naar een ander scherm** [nieuw] [bewezen door ShareMouse en Universal Control].
10. **Overdrachtscentrum** [nieuw]:
    - een voortgangsbalk;
    - de snelheid;
    - annuleren en opnieuw proberen;
    - hervatten na een onderbroken verbinding;
    - een geschiedenis met "open map".
11. **Snellere binaire overdracht** [nieuw]. Bestanden gaan niet meer als base64 in JSON, maar als binaire stukken met snelle versleuteling. Dat haalt de volle snelheid van het netwerk en heft de grens van 500 MB op.
12. **"Verstuur naar…" in Verkenner en Finder** [nieuw]. Klik met rechts op een bestand en kies **Verstuur naar MacBook**.
13. **Een map gesynchroniseerd houden** [nieuw] [onderzoek]. Eén map blijft op twee computers gelijk. Dit is een groot, eigen domein, want je moet conflicten afhandelen. Beter is een eenvoudige "gedeelde inbox-map".
14. **Klembord van wachtwoordmanagers niet versturen** [nieuw]. Wachtwoordmanagers markeren wat ze naar het klembord kopiëren als geheim. Op de Mac heet dat `org.nspasteboard.ConcealedType`, op Windows `ExcludeClipboardContentFromMonitorProcessing`. MouseShare kan die markering respecteren en zulke inhoud niet doorsturen.

### Automatisering

15. **Automatisch verbinden met bekende computers** [bestaat]. Computers automatisch herkennen [bestaat].
16. **Profielen** [nieuw]: bijvoorbeeld "Thuis" en "Kantoor", elk met een eigen indeling en eigen instellingen. Het profiel kan automatisch wisselen op basis van het wifinetwerk of welke computers er zijn.
17. **Eigen sneltoetsen** [nieuw]:
    - een sneltoets per computer, bijvoorbeeld Ctrl+Alt+1, 2 of 3;
    - een sneltoets om de cursor vast te zetten op één computer;
    - een sneltoets om het klembord direct te versturen.
18. **Regels** [nieuw]:
    - "verbind alleen op netwerk X";
    - "stuur geen bestanden naar de werklaptop";
    - "pauzeer als er een spel op volledig scherm draait".
19. **Beschermen tegen per ongeluk wisselen** [nieuw]. Je kiest een of meer opties:
    - een korte drempel waar je doorheen moet duwen;
    - niet wisselen terwijl een muisknop is ingedrukt, behalve als je sleept;
    - de hoeken van het scherm overslaan;
    - een toets ingedrukt moeten houden om te wisselen.

### Geavanceerd

20. **Een computer op afstand vergrendelen** [deels]. Samen vergrendelen bestaat al. Nieuw is een knop in het dashboard om **één bepaalde computer** te vergrendelen.
21. **Wake-on-LAN** [nieuw]. Maak een computer die slaapt wakker vanuit het dashboard. De server onthoudt daarvoor het MAC-adres van elke client.
22. **Verbindingskwaliteit** [nieuw]. Het dashboard toont de vertraging, het percentage verloren berichten en hoe stabiel de verbinding is, met een korte grafiek.
23. **Automatisch herstellen** [bestaat]. Wel nieuw: na het herstel netjes verdergaan waar je was, met de cursor op dezelfde plek.
24. **Nieuwe versleuteling met apparaatsleutels** [nieuw]. Zie Fase 6.
25. **Goedkeuring van apparaten** [nieuw]. Een nieuw apparaat komt pas binnen als jij dat goedkeurt. Je kunt een apparaat ook weer intrekken, en je ziet wanneer elk apparaat voor het laatst verbonden was.
26. **Relatieve muis voor spellen** [nieuw]. Spellen met een 3D-camera verwachten muisbewegingen, geen absolute posities. Een "spelmodus" stuurt daarom bewegingen door.
27. **Toetsenbordindelingen** [nieuw]. Kies of een toets als **toets** gaat of als **teken**. Dat voorkomt verkeerde tekens als de pc een Amerikaanse indeling heeft en de laptop een Nederlandse.
28. **Een Mac-versie voor Intel én Apple Silicon** [nieuw], en officieel ondertekend en genotariseerd.
29. **Wayland** [nieuw] [onderzoek]. Via de portals voor invoer opvangen en invoer nabootsen en libei. Dat werkt alleen op recente versies van GNOME en KDE.

### Unieke functies

Hiermee kan MouseShare zich onderscheiden.

30. **Diagnose met één klik**. Een "Waarom werkt het niet?"-knop die controleert:
    - de firewall (via een test op de poort);
    - of beide computers in hetzelfde netwerk zitten;
    - de toegangsrechten op de Mac;
    - de versies aan beide kanten;
    - de tijd en de vertraging.

    Daarna geeft hij een uitleg in gewone taal met een **Herstel**-knop waar dat kan. Dit is de grootste klacht bij alle concurrenten, en niemand lost het goed op.
31. **Links doorgeven tussen computers**. Kopieer een link op de pc. De Mac toont dan een melding "Openen op deze Mac?". Het kan ook met een sneltoets: "open deze link op de computer waar mijn cursor is". Dit lijkt op Handoff van Apple, maar dan tussen alle systemen.
32. **Klembordgeschiedenis voor al je computers**. Je kunt zoeken, je kunt "plak wat ik 3 kopieeracties geleden op de Mac kopieerde", en alles blijft lokaal en versleuteld. Wachtwoorden worden niet opgeslagen (zie punt 14).
33. **Sneltoetsen vertalen**. Nu wordt alleen Cmd met Ctrl omgewisseld. Dit wordt een volledige vertaling:
    - Cmd+Q wordt Alt+F4;
    - Cmd+Spatie wordt de Windows-toets;
    - Ctrl+Alt+Del en Cmd+Option+Esc horen bij elkaar;
    - Cmd+Shift+4 wordt Win+Shift+S.

    Overstappen tussen Mac en Windows wordt zo pijnloos.
34. **Klik-delen**. Houd een toets ingedrukt en sleep een bestand, tekst of afbeelding naar de schermrand. Dan gaat het naar de computer aan die rand, ook als je cursor er niet naartoe gaat.
35. **Opdrachten op afstand**. Vanuit het menu van het taakbalkpictogram kun je op een andere computer:
    - een programma openen;
    - een script uitvoeren dat je eerst hebt goedgekeurd;
    - het volume aanpassen;
    - het scherm uitzetten.

    Voor de veiligheid alleen opdrachten die je vooraf op die computer zelf hebt toegestaan.
36. **Focusmodus**. Je ziet beter op welk scherm je werkt:
    - schermen waar je niet op werkt, worden licht gedimd;
    - het actieve scherm krijgt een dun gekleurd randje.

    ShareMouse dimt ook, maar met de ring en een randje gaat het verder.
37. **Batterij en status in één oogopslag**. Het menu van het taakbalkpictogram toont de batterij van de laptop, of een computer vergrendeld is, en of een download klaar is. Zo ben je de "centrale omgeving" waar je om vroeg.
38. **Vergrendelen als je wegloopt**. Vergrendel je de pc met Win+L, dan vergrendelt alles al. Nieuw is dat de laptop ook vergrendelt als die een tijd niets ontvangen heeft, terwijl jij op de pc werkt. Dat is optioneel.
39. **Een Android-telefoon of -tablet als client** [onderzoek]. Een Android-app ontvangt de invoer via toegankelijkheid of als Bluetooth-toetsenbord. Een iPad en iPhone kunnen niet, omdat Apple geen invoer van buitenaf toelaat.
40. **Een tablet als bedieningspaneel** [onderzoek]. Een webpagina op het lokale netwerk met het dashboard, de indeling en "stuur bestand naar…". Dat werkt op elk apparaat met een browser, maar alleen na koppelen.

---

## Fase 4: Prioriteiten

De scores lopen van 1 (laag) tot 5 (hoog). Bij **haalbaarheid** betekent 5 "zeer haalbaar". Bij **tijd** en **complexiteit** betekent 5 "veel" of "zwaar". De tijd is een schatting voor ons tweeën.

### Quick wins

| # | Functie | Waarde | Haalbaar | Tijd | Complex | Onderscheidend |
|---|---|---|---|---|---|---|
| 17 | Eigen sneltoetsen en sneltoets per computer | 4 | 5 | 1 | 1 | 2 |
| 19 | Beschermen tegen per ongeluk wisselen | 4 | 5 | 1 | 2 | 3 |
| 14 | Klembord van wachtwoordmanagers overslaan | 3 | 5 | 1 | 1 | 4 |
| 21 | Wake-on-LAN | 3 | 5 | 1 | 1 | 2 |
| 20 | Eén bepaalde computer vergrendelen | 3 | 5 | 1 | 1 | 2 |
| 22 | Vertraging en kwaliteit per computer | 3 | 5 | 1 | 1 | 2 |
| 10a | Voortgangsbalk voor bestanden (zonder hervatten) | 4 | 5 | 2 | 2 | 2 |
| 4 | Scherm aanwijzen | 3 | 5 | 1 | 1 | 2 |
| 5 | Monitoren aan- en afkoppelen tijdens een sessie | 3 | 4 | 2 | 2 | 2 |
| 30a | Diagnose, eerste versie (poort, versie, rechten) | 5 | 4 | 2 | 2 | **5** |

### Pro features

| # | Functie | Waarde | Haalbaar | Tijd | Complex | Onderscheidend |
|---|---|---|---|---|---|---|
| 24 en 25 | Nieuwe versleuteling, koppelen en goedkeuren | **5** | 4 | 4 | 4 | 3 |
| 1 | Vrije schermindeling | 5 | 4 | 4 | 4 | 3 |
| 11 en 10 | Snelle binaire overdracht met hervatten | 4 | 4 | 3 | 3 | 3 |
| 6 | Nieuw dashboard | 4 | 4 | 4 | 3 | 3 |
| 3 | Wizard om computers toe te voegen | 4 | 4 | 2 | 2 | 3 |
| 16 | Profielen | 3 | 4 | 2 | 2 | 2 |
| 27 | Toetsenbordindelingen | 4 | 3 | 3 | 4 | 3 |
| 28 | Mac-versie voor Intel en Apple Silicon, ondertekend | 4 | 4 | 2 | 2 | 1 |
| 12 | "Verstuur naar…" in het contextmenu | 3 | 4 | 2 | 3 | 3 |
| 26 | Spelmodus met relatieve muis | 3 | 4 | 2 | 2 | 3 |

### Game changers

| # | Functie | Waarde | Haalbaar | Tijd | Complex | Onderscheidend |
|---|---|---|---|---|---|---|
| 2 | Elke computer kan besturen | **5** | 3 | 5 | 5 | **5** |
| 9 | Bestanden slepen naar een ander scherm | 5 | 3 | 5 | 5 | 4 |
| 31 | Links doorgeven tussen computers | 4 | 5 | 2 | 2 | **5** |
| 33 | Sneltoetsen vertalen | 4 | 4 | 3 | 3 | **5** |
| 32 | Klembordgeschiedenis voor al je computers | 4 | 4 | 3 | 3 | 4 |
| 30b | Volledige diagnose met herstelknop | 5 | 4 | 3 | 3 | **5** |
| 36 | Focusmodus | 3 | 4 | 2 | 2 | 4 |
| 35 | Opdrachten op afstand | 3 | 4 | 3 | 3 | 4 |
| 29 | Wayland | 4 | 2 | 5 | 5 | 3 |
| 39 | Android-client | 3 | 2 | 5 | 5 | 4 |

**Liever niet, of pas veel later:**

- **#13, mappen synchroniseren.** Dat is een eigen product, en Syncthing doet het al goed.
- **#7, meerdere computers tegelijk typen.** Dat is voor een kleine groep, en het risico op fouten is groot.

---

## Fase 5: De ideale interface

### Opbouw

```
┌──────────────────────────────────────────────────────────────────────────┐
│ ◉ MouseShare        ● Actief · 3 computers          [⏸ Pauze]  [⚙]       │
├────────────┬─────────────────────────────────────────────────────────────┤
│ ▣ Overzicht│  Je werkplek                                    Profiel: Thuis▾│
│ ⇄ Apparaten│  ┌────────────────────────────────────────────────────────┐ │
│ ⇪ Bestanden│  │   ┌────────┐ ┌──────────┐┌──────┐ ┌────────┐          │ │
│ ⧉ Klembord │  │   │  Mac   │ │  PC  ✦   ││ PC 2 │ │ Laptop │          │ │
│ ⌨ Sneltoets│  │   │ ● 2 ms │ │ (jij)    ││scherm│ │ ● 4 ms │          │ │
│ 🛡 Beveilig│  │   └────────┘ └──────────┘└──────┘ └────────┘          │ │
│ ⚙ Instell. │  │   sleep schermen · dubbelklik = details · [Identificeer]│ │
│            │  └────────────────────────────────────────────────────────┘ │
│            │  ┌ Mac ─────────────┐ ┌ Laptop ───────────┐ ┌ + Toevoegen ┐ │
│            │  │ macOS 15 · 1.8.0 │ │ Windows 11 · 1.8.0│ │  Nieuwe     │ │
│            │  │ ● verbonden 2 ms │ │ ● verbonden 4 ms  │ │  computer   │ │
│            │  │ 🔋 —   🔓        │ │ 🔋 64%  🔒        │ │  gevonden:  │ │
│            │  │ [Wek] [Vergrendel]│ │ [Wek] [Vergrendel]│ │  [Koppelen] │ │
│            │  └──────────────────┘ └───────────────────┘ └─────────────┘ │
│            │  Laatste activiteit: rapport.pdf → Mac (12 MB) ✓ · 14:02    │
└────────────┴─────────────────────────────────────────────────────────────┘
```

### Pagina's

- **Overzicht**
  - de indeling op ware grootte, met elke monitor apart;
  - computers kun je vrij verslepen, en ze klikken vast aan een rand;
  - een kaart per computer met status, vertraging, versie, batterij en vergrendeling, en de knoppen **Wek** en **Vergrendel**.
- **Apparaten**
  - een lijst van gekoppelde apparaten;
  - per apparaat **Koppelen**, **Intrekken** en **Naam wijzigen**;
  - per apparaat de regels: of het bestanden mag ontvangen en of het klembord mag delen.
- **Bestanden**
  - lopende en afgeronde overdrachten met voortgang, snelheid, annuleren en "open map";
  - een sleepvak om iets naar een computer te sturen.
- **Klembord**
  - de geschiedenis voor alle computers, met zoeken en vastzetten;
  - de privacy-instellingen.
- **Sneltoetsen**
  - alle sneltoetsen, die je kunt aanpassen;
  - de vertaaltabel voor Mac en Windows.
- **Beveiliging**
  - de vingerafdruk van dit apparaat;
  - de goedkeuringsmodus: "Vraag altijd" of "Alleen gekoppelde";
  - een logboek van verbindingen.
- **Instellingen**
  - algemeen, invoer, schermen, updates en taal;
  - een inklapbaar blok **Geavanceerd** met poort, diagnose en logboek.
- **Taakbalkpictogram**
  - de status;
  - een lijst van computers met snelle acties;
  - **Pauzeer delen**;
  - **Stuur klembord naar…**.

### Ontwerpregels

- **Status overal hetzelfde**: groen betekent verbonden, oranje betekent bezig, grijs betekent uit, rood betekent een probleem met een knop **Hoe op te lossen?**.
- **Bij een fout** staat er altijd een gewone zin met een vervolgstap, nooit alleen een foutcode.
- **Donker en licht** volgen het systeem. De accentkleur blijft het huidige blauw `#3b6fd4`, dezelfde kleur als de ring.

### Welke techniek voor de interface

Ik ben hier kritisch:

- **Tkinter met sv_ttk** kan de bovenstaande opbouw halen: een zijbalk, kaarten en een canvas voor de indeling. Het blijft wel beperkt:
  - geen echte animaties;
  - slepen vanuit Verkenner of Finder kan alleen via een extra bibliotheek (tkdnd);
  - op de Mac ziet het er minder strak uit.
- **PySide6 (Qt)** ziet er echt professioneel uit, kan slepen en neerzetten, ondersteunt donker en licht goed en schaalt goed op scherpe schermen. Wel wordt de installer ongeveer 60–100 MB groter. De licentie is LGPL; dat mag voor een gratis app.
- **Mijn advies:**
  1. Splits eerst [app.py](../app.py) op in een **controller**, die de status bijhoudt en de engine start en stopt, en een **weergave**.
  2. Bouw het nieuwe dashboard in de bestaande Tkinter. Dat is weinig risico, en alles wat nu werkt blijft werken.
  3. Pas als het slepen van bestanden en de klembordgeschiedenis eraan komen, beslissen we of we naar PySide6 gaan. De controller blijft dan hetzelfde.

---

## Fase 6: Hoe we het bouwen

### 1. Nieuwe versleuteling: koppelen en goedkeuren (#24 en #25)

**Te wijzigen**

- [net.py](../net.py) krijgt een nieuwe handshake met `PROTOCOL_VERSION = 2`. Versie 1 blijft een release lang werken, zodat computers die nog niet zijn bijgewerkt kunnen updaten.
- [mouseshare.py](../mouseshare.py): `_serve` controleert of het apparaat gekoppeld is.
- [app.py](../app.py): het koppelvenster komt erbij.

**Nieuw**

- `identity.py` met de sleutel van het eigen apparaat: Ed25519 of X25519, in een bestand met beperkte rechten.
- `trust.py` met de gekoppelde apparaten: naam, vingerafdruk en wanneer het apparaat voor het laatst gezien is.

**Bibliotheek**

- `cryptography` voor X25519, ChaCha20-Poly1305 en HKDF. Die bestaat kant-en-klaar voor alle drie de besturingssystemen. Op een gewone processor haalt ChaCha20-Poly1305 meer dan 1 GB/s, en dat lost ook het snelheidsprobleem op.

**Ontwerp**

Dit lijkt op Noise of TLS met vaste sleutels. We maken geen kopie van een implementatie van een concurrent.

- Elk apparaat heeft een eigen sleutelpaar.
- Bij het **koppelen** berekenen beide kanten een 6-cijferige code uit de sessie en hun sleutels. De gebruiker controleert dat die op beide schermen gelijk is, net als bij Bluetooth-koppelen. Daarna onthouden ze elkaars sleutel.
- Elke verbinding gebruikt verse sleutels. Lekt er later iets uit, dan kan niemand oude sessies alsnog ontsleutelen.
- Het wachtwoord is niet meer nodig. Daarmee is ook het probleem weg dat iemand thuis wachtwoorden kan proberen.

**Uitdagingen**

- De overgang moet goed gaan: een oude client met een nieuwe server, en andersom.
- Bescherming tegen aanvallen bij de eerste koppeling (de code-vergelijking lost dat op).
- De sleutel bewaren in de systeemsleutelhanger. Dat is optioneel, via de bibliotheek `keyring`.

**Update-sleutel**

- Zodra de repo openbaar is, is de update-sleutel niet meer nodig. Gebruik dan gewoon de openbare release-API.
- Tot die tijd: **deel de installer alleen met mensen die je de broncode ook zou geven.**

### 2. Vrije schermindeling (#1)

**Te wijzigen**

- [geometry.py](../geometry.py) werkt dan met één wereldcoördinatenstelsel waarin alle schermen van alle computers staan.
- [mouseshare.py](../mouseshare.py): `Peer.edge` wordt een positie (x, y) in die wereld. `_at_edge`, `_entry_point` en `_exit_point` worden vervangen door "in welk scherm komt dit punt terecht?".
- [app.py](../app.py): het canvas van de indeling sleept naar vrije posities en klikt vast aan randen.

**Opslag**

- `layout` wordt `{naam: [x, y]}`. De oude indeling per rand wordt bij het eerste starten automatisch omgezet.

**Uitdagingen**

- Gaten en overlap tussen schermen.
- Schermen met een verschillende schaal (DPI).
- Het blijft een sterrennetwerk: de server rekent alles uit, dus de clients hoeven niet te veranderen. Dat is een groot voordeel.

**Testen**

- De pure geometrie testen we in [selftest.py](../selftest.py) met tabellen van verwachte uitkomsten.

### 3. Snellere overdracht en het overdrachtscentrum (#10 en #11)

**Te wijzigen**

- [net.py](../net.py) krijgt binaire berichten: een type-byte, daarna JSON óf ruwe bytes.
- [link.py](../link.py): `ClipSync._file_stream` stuurt ruwe stukken. Hervatten gaat per bestand met een vast id en de positie waar het gebleven is.

**Nieuw**

- `transfer.py` met een wachtrij, voortgang, annuleren en hervatten.
- Gebeurtenissen voor de interface: `transfer_progress` en `transfer_done`.

**Prestaties**

- Muis en toetsen blijven voorrang houden: dat doet het huidige ontwerp van Link al.
- De stukken worden 1 MB.

### 4. Elke computer kan besturen (#2)

**Te wijzigen**

- Dit gaat diep in [mouseshare.py](../mouseshare.py). Elke computer krijgt zowel de server- als de clientrol.
- Er komt een "coördinator", één computer die de indeling bepaalt. Dat blijft de pc.
- Het apparaat dat lokale invoer krijgt terwijl het niet actief is, vraagt de besturing over.

**Platform**

- De clients moeten dan ook invoer opvangen. Op de Mac betekent dat extra toestemming voor "Invoercontrole". Op Linux X11 is dat de grab die er al is.

**Uitdagingen**

- Wie heeft de besturing als twee mensen tegelijk iets doen?
- Een kringloop voorkomen: nagebootste invoer mag niet opnieuw opgevangen worden. Daarvoor bestaan al markeringen: `LLMHF_INJECTED` op Windows en de bron-markering in de Mac event tap.

**Advies**

- Bouw dit pas **na** de vrije indeling en het nieuwe protocol. Die twee zijn de fundering.

### 5. Bestanden slepen naar een ander scherm (#9) [onderzoek]

**Bronkant**

- Windows: een onzichtbaar doelvenster aan de schermrand vangt het sleep-object op. Synergy deed het vroeger zo.
- Mac: `NSPasteboard(name: .drag)` lezen terwijl het slepen bezig is.
- Linux: XDND.

**Doelkant**

- Een sleepactie beginnen op een andere computer is het moeilijkste stuk:
  - Windows: `DoDragDrop` vanuit een hulpvenster onder de cursor.
  - Mac: voor een `NSDraggingSession` is een muisklik in een eigen venster nodig. Dat moet uitgezocht worden, met het hulpproces van de ring als basis.
- **Terugvaloptie:** het bestand komt in de map met ontvangen bestanden, met een melding "Klik om te openen". Dat kunnen we zeker bouwen.

### 6. Diagnose (#30)

**Nieuw**

- `diagnose.py` met losse controles:
  - de poort bereiken (TCP-verbinding naar 24850);
  - UDP-ontdekking;
  - de Windows-firewallregel (`netsh advfirewall`);
  - de toegangsrechten op de Mac (`AXIsProcessTrusted`, Input Monitoring);
  - de versies aan beide kanten;
  - het verschil in klokken;
  - Wayland in plaats van X11 op Linux.

**Herstel**

- Windows: de firewallregel toevoegen via de beheertaak die er al is.
- Mac: het juiste paneel van de Systeeminstellingen openen. Dat kan al met `open_permission_settings`.

### 7. Wayland (#29) [onderzoek]

- Dit kan via de XDG-portals `InputCapture` (vanaf GNOME 45 en KDE 6.1) en `RemoteDesktop` met libei, met python-dbus.
- Er bestaat in Python geen volwassen koppeling met libei. We moeten zelf zo'n koppeling maken of een klein hulpprogramma in Rust of C gebruiken.
- Deskflow worstelt hier in 2026 nog mee. **Niet in de eerste roadmap.** X11 blijft de ondersteunde manier.

### Beperkingen per besturingssysteem

| Functie | Windows | macOS | Linux X11 | Linux Wayland |
|---|---|---|---|---|
| Invoer opvangen en nabootsen | ✓ | ✓ (toegangsrechten) | ✓ | Alleen via portals |
| Vergrendelscherm en UAC bedienen | ✓ (beheertaak) | Nee: het vergrendelscherm van macOS weigert nagebootste invoer, behalve voor wakker maken | Hangt af van de schermbeveiliging | Nee |
| Slepen naar een ander scherm | Haalbaar | Moeilijk | Haalbaar | Onderzoek |
| Klembord van wachtwoordmanagers herkennen | ✓ | ✓ | Beperkt (geen standaard) | Beperkt |
| Wake-on-LAN | ✓ | ✓ (instelling "Wek voor netwerktoegang") | ✓ | ✓ |
| Contextmenu "Verstuur naar…" | Register | Finder-extensie of Quick Action | Bestandsbeheerder-specifiek | Idem |

### Beveiliging en prestaties

- **Alles versleuteld**, ook de bestanden en het klembord. Dat is nu al zo en blijft zo.
- **Geen cloud en geen telemetrie.** Alleen de update-controle gaat naar GitHub.
- **Beperkte rechten.** Opdrachten op afstand mogen alleen als ze lokaal zijn toegestaan. Dat geldt ook voor het delen van het klembord en het ontvangen van bestanden per apparaat.
- **Limieten blijven**: de maximale grootte van een bericht en het pad-controle tegen `../` in `_safe_rel`.
- **Prestaties.** Muis en toetsen houden een eigen wachtrij met voorrang. We meten de vertraging continu en tonen die (#22). Een korte meettest kan in CI.

---

## Fase 7: Roadmap

Elke fase eindigt met een release. Bestaande functies blijven werken. Elke fase moet slagen op de **testmatrix**:

1. De 54+ tests in CI op Windows, Mac en Linux.
2. Een handmatige test op je eigen opstelling: Mac links, pc in het midden, laptop rechts. Te controleren:
   - wisselen;
   - tekst, een afbeelding en een bestand kopiëren;
   - samen vergrendelen;
   - UAC;
   - de ring.
3. Een test met een oude en een nieuwe versie door elkaar: oude client met nieuwe server, en andersom.

### Fase A: Fundament voor een publieke release (1.7 en 2.0)

**Waarom:** zonder dit kun je niet veilig delen of publiceren.

**Wat:**

- Een nieuwe naam en een GitHub-organisatie (beslist door jou).
- [app.py](../app.py) opsplitsen in `controller.py`, `ui/` en `config.py`, zonder dat de functies veranderen.
- Een protocol dat onderhandelt welke functies beide kanten hebben: een lijst `features` in de info van de handshake.
- **Nieuwe versleuteling met koppelen en goedkeuren** (#24 en #25). Versie 1 blijft nog één release werken.
- De update-sleutel eruit, en de repo openbaar (beslist door jou).
- De Mac-versie voor Intel én Apple Silicon. Ondertekenen voor Windows en Mac als je daarvoor kiest; dat kost geld: een Apple Developer-account kost € 99 per jaar.

**Afhankelijkheden:** de naam moet vastliggen vóór het ondertekenen.

**Testen:**

- Nieuwe tests voor de handshake: koppelen, een verkeerde code, een ingetrokken apparaat, oude naar nieuwe sessies.
- De bestaande tests blijven groen.

### Fase B: Quick wins (1.8)

**Waarom:** veel waarde voor weinig werk, en een deel van de grootste klachten is meteen weg.

**Wat:**

- #17 eigen sneltoetsen en een sneltoets per computer;
- #19 beschermen tegen per ongeluk wisselen;
- #14 klembord van wachtwoordmanagers overslaan;
- #21 Wake-on-LAN;
- #20 één bepaalde computer vergrendelen;
- #22 vertraging per computer;
- #4 scherm aanwijzen;
- #5 monitoren aan- en afkoppelen tijdens een sessie;
- #30a diagnose, eerste versie.

**Bestanden:**

- [mouseshare.py](../mouseshare.py): sneltoetsen, drempel, ping en meten.
- [link.py](../link.py): het geheime klembord.
- De `plat_*.py`-bestanden: het MAC-adres, het geheime klembord en meldingen over schermwijzigingen.
- Nieuw: `wol.py` en `diagnose.py`.
- [app.py](../app.py): de interface.

**Testen:** voor elke functie unit-tests, en een live test met twee clients.

### Fase C: Pro (1.9 en 2.1)

**Waarom:** de stap naar professioneel.

**Wat:**

- #1 vrije schermindeling;
- #11 en #10 snelle overdracht met het overdrachtscentrum;
- #6 het nieuwe dashboard, zoals in Fase 5;
- #3 de wizard om computers toe te voegen;
- #16 profielen;
- #26 spelmodus;
- #12 "Verstuur naar…".

**Afhankelijkheden:**

- De vrije indeling heeft het nieuwe protocol uit Fase A nodig. De client hoeft niets te weten, maar heeft wel een vlag nodig.
- Het dashboard heeft de controller uit Fase A nodig.

**Testen:**

- Tabellen met verwachte uitkomsten voor de geometrie.
- Een meettest op CI voor de overdracht, met als doel de volle snelheid van het netwerk op een lokale verbinding.
- Hervatten na een afgebroken verbinding.

### Fase D: Game changers, deel 1 (2.2)

**Waarom:** dit maakt MouseShare onderscheidend, terwijl het risico laag blijft.

**Wat:**

- #31 links doorgeven tussen computers;
- #33 sneltoetsen vertalen;
- #32 klembordgeschiedenis voor al je computers;
- #36 focusmodus;
- #30b volledige diagnose met herstelknop;
- #27 toetsenbordindelingen.

**Afhankelijkheden:** het overdrachtscentrum (voor de geschiedenis) en de onderhandeling over functies.

**Beslismoment:** blijven we bij Tkinter of gaan we naar PySide6? Zie Fase 5.

### Fase E: Game changers, deel 2 (3.0)

**Waarom:** de "ecosysteem"-belofte.

**Wat:**

- #2 elke computer kan besturen;
- #9 bestanden slepen, met de terugvaloptie uit Fase 6;
- #35 opdrachten op afstand met toestemming.

**Onderzoek, apart en zonder vaste planning:** #29 Wayland, #39 Android, #40 het webpaneel.

**Afhankelijkheden:** de vrije indeling (Fase C), het nieuwe protocol (Fase A) en de apparaatrechten (Fase A).

**Testen:**

- Een live test op CI met drie processen die elk zowel server als client zijn.
- Handmatig op je echte opstelling: met het trackpad van de laptop de pc bedienen.

### Volgorde

```
A  Fundament ──► B  Quick wins ──► C  Pro ──► D  Onderscheid ──► E  Ecosysteem
   naam, beveiliging   sneltoetsen,     vrije indeling,  links doorgeven,   elke computer bestuurt,
   app.py splitsen     WoL, diagnose    overdracht,      sneltoetsen        slepen, opdrachten
                                        dashboard        vertalen,
                                                         klembordgeschiedenis
```

Fase B hangt bijna nergens van af. Die kan dus ook **vóór** Fase A, als je eerst snel iets merkbaars wilt.

---

## Bronnen

- Synergy-prijzen en -versies: https://symless.com/purchase/faq
- Mouse Without Borders (Microsoft Learn): https://learn.microsoft.com/windows/powertoys/mouse-without-borders
- Logitech Flow, vereisten en beperkingen: https://support.logi.com/hc/articles/5113757817879 en https://logitech.com/en-ca/software/features/flow
- ShareMouse, functies en slepen: https://www.sharemouse.com/features/ en https://sharemouse.com/doc/drag-drop en https://www.sharemouse.com/faq/
- Deskflow en Wayland: https://flathub.org/apps/org.deskflow.deskflow en https://github.com/deskflow/deskflow/discussions/7499
- Input Leap: https://github.com/input-leap/input-leap
- Lan Mouse: https://docs.rs/crate/lan-mouse/0.11.0/source/README.md
- Universal Control, stabiliteit: https://discussions.apple.com/thread/256239080 en https://developer.apple.com/forums/thread/760920
- Snelheid van de huidige versleuteling: eigen meting op 17-12-2026, met `net._keystream`, `_xor` en `_h` op blokken van 256 KB.
