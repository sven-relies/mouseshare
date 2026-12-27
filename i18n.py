"""Translations. The Dutch text in the code is the key; T() looks it up.

    T("Gestopt")  -> "Gestopt" in Dutch, "Stopped" in English

The language is chosen once at startup (set_language): "nl", "en" or
"auto" (the system language: Dutch if it is Dutch, otherwise English).
selftest checks that every T("...") in the code has an English translation.
"""

import os
import subprocess
import sys

_lang = "nl"


def T(text):
    if _lang == "nl":
        return text
    return EN.get(text, text)


def language():
    return _lang


def set_language(lang="auto"):
    global _lang
    if lang not in ("nl", "en"):
        lang = "nl" if system_language().startswith("nl") else "en"
    _lang = lang


def system_language():
    try:
        if sys.platform == "darwin":
            from Foundation import NSLocale
            langs = NSLocale.preferredLanguages()
            return str(langs[0]).lower() if langs else "en"
        if sys.platform == "win32":
            import ctypes
            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "nl" if lcid & 0x3FF == 0x13 else "en"  # LANG_DUTCH
    except Exception:
        pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = os.environ.get(var)
        if value:
            return value.lower()
    try:
        out = subprocess.run(["locale"], capture_output=True, text=True, timeout=2).stdout
        return "nl" if "nl_" in out else "en"
    except (OSError, subprocess.SubprocessError):
        return "en"


EN = {
    # --- window
    "Gestopt": "Stopped",
    "Gestopt.": "Stopped.",
    "Overzicht": "Overview",
    "Instellingen": "Settings",
    "Logboek": "Log",
    "Over": "About",
    "Start": "Start",
    "Stop": "Stop",
    "Eén muis en toetsenbord voor al je computers": "One mouse and keyboard for all your computers",
    "Verbonden": "Connected",
    "%d verbonden": "%d connected",
    "Wacht...": "Waiting...",
    "Zoekt...": "Searching...",
    "verbonden": "connected",
    "offline": "offline",
    "Deze computer": "This computer",
    "Schermindeling": "Screen layout",
    "Sleep een computer naar de kant waar hij echt staat. Er kunnen tot vier computers tegelijk "
    "verbonden zijn; ze vinden deze computer vanzelf.":
        "Drag a computer to the side where it really is. Up to four computers can be connected "
        "at once; they find this computer by themselves.",
    "Bestuurd vanaf": "Controlled from",
    "Zoekt op het netwerk...": "Searching the network...",
    "Kies in Instellingen welke computer de muis heeft als er meer dan één is.":
        "If there is more than one, choose in Settings which computer has the mouse.",
    "Beweeg de muis over de rand van dat scherm om hier te komen.":
        "Move the mouse over the edge of that screen to come here.",
    "Kopiëren en plakken werkt tussen alle computers: tekst, afbeeldingen en bestanden (%s).\n"
    "Ctrl+Alt+Shift+L springt langs alle schermen en terug.":
        "Copy and paste works between all computers: text, images and files (%s).\n"
        "Ctrl+Alt+Shift+L jumps through all screens and back.",
    "Nog niets gevonden. Staat mouseshare aan op de computer met de muis?":
        "Nothing found yet. Is mouseshare running on the computer with the mouse?",
    "Automatisch zoeken werkt niet: %s": "Searching automatically does not work: %s",
    "Gevonden: %s": "Found: %s",
    # --- settings
    "heeft de muis en het toetsenbord": "has the mouse and keyboard",
    "wordt bestuurd vanaf een andere computer": "is controlled from another computer",
    "Een nieuwe computer komt:": "A new computer goes:",
    "rechts": "right",
    "links": "left",
    "boven": "top",
    "onder": "bottom",
    "Naam en IP-adres:": "Name and IP address:",
    "Computer met de muis:": "Computer with the mouse:",
    "Automatisch zoeken": "Search automatically",
    "Wachtwoord": "Password",
    "opgeslagen; leeg laten = zo houden": "saved; leave empty to keep it",
    "minstens 8 tekens, hetzelfde op alle computers": "at least 8 characters, the same on all computers",
    "Muis en toetsenbord": "Mouse and keyboard",
    "Cmd en Ctrl omwisselen tussen Mac en Windows/Linux": "Swap Cmd and Ctrl between Mac and Windows/Linux",
    "Scrollrichting omdraaien op de andere computers": "Reverse the scroll direction on the other computers",
    "Muis op deze computer verbergen als je op een andere werkt":
        "Hide the mouse on this computer while you work on another",
    "Algemeen": "General",
    "Muis laten oplichten als hij op een ander scherm aankomt": "Highlight the mouse when it arrives on another screen",
    "Samen vergrendelen en wakker worden": "Lock and wake together",
    "Meldingen tonen (verbonden, verbinding kwijt, updates)":
        "Show notifications (connected, connection lost, updates)",
    "Automatisch starten bij inloggen": "Start automatically when you log in",
    "Ook vensters met beheerrechten bedienen (Taakbeheer, installaties)":
        "Also control windows with administrator rights (Task Manager, installers)",
    "mouseshare draait nu met beheerrechten.": "mouseshare is running with administrator rights.",
    "Werkt na een herstart van mouseshare.": "Takes effect after restarting mouseshare.",
    "Windows vraagt één keer om toestemming.": "Windows asks for permission once.",
    "Dat lukte niet. Details staan in het logbestand.": "That did not work. The log file has the details.",
    "Klaar. mouseshare moet daarvoor opnieuw starten.\n\nNu opnieuw starten?":
        "Done. mouseshare needs to restart for this.\n\nRestart now?",
    "Taal:": "Language:",
    "Automatisch": "Automatic",
    "De nieuwe taal is te zien na een herstart van mouseshare.\n\nNu opnieuw starten?":
        "The new language shows after restarting mouseshare.\n\nRestart now?",
    "Automatisch starten instellen lukte niet:\n%s": "Could not set up starting automatically:\n%s",
    # --- log & about
    "Logbestand openen": "Open log file",
    "Ontvangen bestanden": "Received files",
    "Deel één muis en toetsenbord tussen Mac, Windows en Linux. Gratis en open source; alles gaat "
    "versleuteld en alleen over je eigen netwerk.":
        "Share one mouse and keyboard between Mac, Windows and Linux. Free and open source; "
        "everything is encrypted and stays on your own network.",
    "Updates": "Updates",
    "Automatisch op updates controleren": "Check for updates automatically",
    "Nu controleren": "Check now",
    "Licentie: MIT. Gebruik op eigen risico.": "License: MIT. Use at your own risk.",
    # --- dialogs
    "Welkom bij mouseshare!\n\nZitten de muis en het toetsenbord die je wilt delen aan DEZE computer?\n\n"
    "Ja = deze computer deelt zijn muis en toetsenbord.\nNee = deze computer wordt bestuurd vanaf een andere.":
        "Welcome to mouseshare!\n\nAre the mouse and keyboard you want to share connected to THIS computer?\n\n"
        "Yes = this computer shares its mouse and keyboard.\nNo = this computer is controlled from another one.",
    "Kies nu een wachtwoord en druk op Start.\n\nGebruik op de andere computers hetzelfde wachtwoord. "
    "De computers vinden elkaar vanzelf op het netwerk.":
        "Now choose a password and press Start.\n\nUse the same password on the other computers. "
        "The computers find each other on the network by themselves.",
    "macOS moet mouseshare eerst toestemming geven voor:\n%s\n\nEr opent nu Systeeminstellingen > Privacy en "
    "beveiliging. Zet daar het schakelaartje bij mouseshare aan (staat mouseshare er niet tussen? Klik dan op + "
    "en kies mouseshare in de map Programma's).\n\nStaat het al aan maar werkt het toch niet? Zet het uit en weer aan.":
        "macOS first needs to give mouseshare permission for:\n%s\n\nSystem Settings > Privacy & Security opens "
        "now. Turn on the switch next to mouseshare there (mouseshare not in the list? Click + and choose "
        "mouseshare in the Applications folder).\n\nAlready on, but it still does not work? Turn it off and on again.",
    "Toegankelijkheid": "Accessibility",
    "Invoermonitoring": "Input Monitoring",
    "Heb je het aangezet? macOS laat het pas werken na een herstart van mouseshare.\n\nNu opnieuw starten?":
        "Did you turn it on? macOS only lets it work after mouseshare restarts.\n\nRestart now?",
    "Kies een wachtwoord van minstens 8 tekens.": "Choose a password of at least 8 characters.",
    "Vul een wachtwoord in (hetzelfde op alle computers).": "Enter a password (the same on all computers).",
    "mouseshare draait al. Kijk in de menubalk of het systeemvak.":
        "mouseshare is already running. Look in the menu bar or the system tray.",
    # --- updates
    "Zoekt naar updates...": "Checking for updates...",
    "Controleren op updates mislukt.": "Checking for updates failed.",
    "Controleren op updates mislukt: %s.": "Checking for updates failed: %s.",
    "Je hebt de nieuwste versie (%s).": "You have the latest version (%s).",
    "Nieuwe versie %s beschikbaar.": "New version %s available.",
    "Er is een nieuwe versie: %s (je hebt %s).\n\n%s\n\nNu bijwerken? mouseshare start daarna vanzelf "
    "opnieuw.\n\n(Nee = deze versie overslaan, Annuleren = later)":
        "There is a new version: %s (you have %s).\n\n%s\n\nUpdate now? mouseshare restarts by itself "
        "afterwards.\n\n(No = skip this version, Cancel = later)",
    "Update downloaden...": "Downloading update...",
    "Update downloaden... %d%%": "Downloading update... %d%%",
    "Update installeren...": "Installing update...",
    "Update mislukt.": "Update failed.",
    "Update downloaden mislukt: %s.": "Downloading the update failed: %s.",
    "Bijwerken mislukt: %s.": "Updating failed: %s.",
    "de update-sleutel is verlopen of ongeldig (GitHub %d)": "the update key has expired or is invalid (GitHub %d)",
    "GitHub gaf fout %d": "GitHub returned error %d",
    "geen verbinding met GitHub (%s)": "no connection to GitHub (%s)",
    "download mislukt (GitHub %d)": "download failed (GitHub %d)",
    "download afgebroken (%s)": "download interrupted (%s)",
    "download onvolledig": "download incomplete",
    "installatie niet gestart (%s)": "installation did not start (%s)",
    "kan de geïnstalleerde app niet vinden": "cannot find the installed app",
    "geen schrijfrechten in %s": "no permission to write in %s",
    # --- notifications & tray
    "Verbonden met %s.": "Connected to %s.",
    "Verbinding met %s kwijt. mouseshare probeert het opnieuw.":
        "Lost the connection to %s. mouseshare keeps trying.",
    "Venster tonen…": "Show window…",
    "Venster tonen": "Show window",
    "Zoeken naar updates…": "Check for updates…",
    "mouseshare afsluiten": "Quit mouseshare",
    # --- engine
    "Zoekt %s...": "Searching for %s...",
    "de computer met de muis": "the computer with the mouse",
    "Actief op %s. Wacht op de andere computers...": "Active on %s. Waiting for the other computers...",
    "Poort %d is al in gebruik (draait mouseshare al?).": "Port %d is already in use (is mouseshare already running?).",
    "Verbinding van %s geweigerd: %s": "Connection from %s refused: %s",
    "%s geweigerd: er zijn al vier computers verbonden.": "%s refused: four computers are already connected.",
    "Verbonden met %s (%s, %s)%s.": "Connected to %s (%s, %s)%s.",
    ", Cmd en Ctrl omgewisseld": ", Cmd and Ctrl swapped",
    "%s is vergrendeld (niet doorgegeven: je typte er niet op).":
        "%s is locked (not passed on: you were not typing on it).",
    "Verbinding met %s verbroken. Wacht tot die terug is...": "Connection to %s lost. Waiting for it to return...",
    "Meerdere computers met mouseshare gevonden: kies er een in de instellingen.":
        "Found several computers running mouseshare: choose one in the settings.",
    "Zoekt %s op het netwerk... (staat mouseshare daar aan?)":
        "Searching the network for %s... (is mouseshare running there?)",
    "Verbonden met %s (%s). Beweeg de muis over de rand van dat scherm.":
        "Connected to %s (%s). Move the mouse over the edge of that screen.",
    "Inloggen bij %s mislukt: %s.": "Signing in to %s failed: %s.",
    "Zoekt %s... (staat mouseshare daar aan?)": "Searching for %s... (is mouseshare running there?)",
    "Een andere computer is vergrendeld: deze ook.": "Another computer was locked: this one too.",
    "Gekopieerde bestanden zijn te groot (%d MB, max %d MB): niet meegestuurd.":
        "The copied files are too large (%d MB, max %d MB): not sent.",
    "Bestanden ontvangen (%d MB)...": "Receiving files (%d MB)...",
    "Afbeelding gekopieerd: plak met %s.": "Image copied: paste with %s.",
    "%d %s gekopieerd: plak met %s.": "%d %s copied: paste with %s.",
    "bestand/map": "file/folder",
    "bestanden/mappen": "files/folders",
    "Kan toetsenbord/muis niet uitlezen. Geef mouseshare toegang via\nSysteeminstellingen > Privacy en "
    "beveiliging > Toegankelijkheid én Invoermonitoring,\nen start mouseshare daarna opnieuw.":
        "Cannot read the keyboard/mouse. Give mouseshare access in\nSystem Settings > Privacy & Security > "
        "Accessibility and Input Monitoring,\nthen restart mouseshare.",
    "Kan muis en toetsenbord niet uitlezen (Windows-fout %d).": "Cannot read the mouse and keyboard (Windows error %d).",
    "mouseshare werkt op Linux alleen in een X11-sessie. Kies bij het inloggen voor \"Ubuntu on Xorg\" "
    "(of een andere X11-sessie).":
        "On Linux, mouseshare only works in an X11 session. At the login screen, choose \"Ubuntu on Xorg\" "
        "(or another X11 session).",
    "Geen X11-scherm gevonden (DISPLAY is leeg).": "No X11 display found (DISPLAY is empty).",
    "De X-server mist de XTEST-uitbreiding; mouseshare kan de muis niet bewegen.":
        "The X server lacks the XTEST extension; mouseshare cannot move the mouse.",
    # sign-in errors (net.py); also sent between computers
    "ongeldig bericht": "invalid message",
    "ongeldig bericht (verkeerd wachtwoord of geknoei)": "invalid message (wrong password or tampering)",
    "client gebruikte een verkeerd wachtwoord": "the other computer used a wrong password",
    "dit is geen mouseshare-server": "this is not a mouseshare computer",
    "andere versie van mouseshare op de server": "a different version of mouseshare runs on the other computer",
    "server kent het wachtwoord niet": "the other computer does not know the password",
    'Druk op Start.\n\nDe computers vinden elkaar vanzelf op het netwerk. De eerste keer toont de andere computer een koppelcode van 6 cijfers: typ die in op de computer met de muis. Alleen gekoppelde computers krijgen toegang.': 'Press Start.\n\nThe computers find each other on the network by themselves. The first time, the other computer shows a 6-digit pairing code: type it on the computer with the mouse. Only paired computers get access.',
    'Apparaten': 'Devices',
    'besturen': 'control',
    'klembord': 'clipboard',
    'bestanden': 'files',
    'vergrendelen': 'lock',
    '%s blokkeren? Deze computer kan dan niet meer verbinden of koppelen.': 'Block %s? This computer can then no longer connect or pair.',
    '%s verwijderen? Om weer te verbinden moet je opnieuw koppelen.': 'Remove %s? To connect again you have to pair again.',
    'Met een nieuwe server koppelen? Bij de volgende verbinding verschijnt een code die je op die server intypt.': 'Pair with a new server? On the next connection a code appears that you type on that server.',
    'Koppelverzoek': 'Pairing request',
    'Koppelcode': 'Pairing code',
    'Computer': 'Computer',
    'Soort': 'Kind',
    'Systeem': 'System',
    'Laatst gezien': 'Last seen',
    'Rechten': 'Permissions',
    'Verwijderen': 'Remove',
    'Blokkeren': 'Block',
    'Deblokkeren': 'Unblock',
    'Met een nieuwe server koppelen': 'Pair with a new server',
    'server (bestuurt mij)': 'server (controls me)',
    'client': 'client',
    'nu verbonden': 'connected now',
    'niets': 'nothing',
    'mag deze computer besturen': 'may control this computer',
    'samen vergrendelen': 'lock together',
    'Druk eerst op Start.': 'Press Start first.',
    'klembord delen': 'share clipboard',
    'bestanden sturen': 'send files',
    'Typ de 6 cijfers van de code.': 'Type the 6 digits of the code.',
    'Alleen gekoppelde computers krijgen toegang. Verbindingen zijn versleuteld met TLS 1.3.': 'Only paired computers get access. Connections are encrypted with TLS 1.3.',
    'Alles verbreken': 'Disconnect all',
    'Beveiligingsmeldingen': 'Security events',
    'geblokkeerd': 'blocked',
    'Een computer wil koppelen': 'A computer wants to pair',
    'Typ de code van 6 cijfers die op die computer staat:': 'Type the 6-digit code shown on that computer:',
    'Deze computer mag:': 'This computer may:',
    'Muis en toetsenbord gaan altijd mee. Ken je deze computer niet? Weiger dan.': "Mouse and keyboard are always shared. Don't recognise this computer? Then refuse.",
    'Weigeren': 'Refuse',
    'Koppelen': 'Pair',
    'Deel deze code met niemand anders.': 'Do not share this code with anyone else.',
    'Vingerafdruk van deze computer: %s': 'Fingerprint of this computer: %s',
    'Naam: %s\nSysteem: %s\nAdres: %s\nVingerafdruk: %s': 'Name: %s\nSystem: %s\nAddress: %s\nFingerprint: %s',
    'Typ deze code in op %s:': 'Type this code on %s:',
    'Vingerafdruk van die computer: %s': 'Fingerprint of that computer: %s',
    'Gekoppeld.': 'Paired.',
    'Bestanden geweigerd: te groot of ongeldig.': 'Files refused: too large or invalid.',
    'Overdracht gestopt: %s': 'Transfer stopped: %s',
    'Verbinding verbroken: rechten gewijzigd of apparaat verwijderd.': 'Disconnected: permissions changed or device removed.',
    'verbinding mislukt (%s)': 'connection failed (%s)',
    'Verbinding met %s verbroken: rechten gewijzigd of apparaat verwijderd.': 'Disconnected from %s: permissions changed or device removed.',
    'Gekoppeld: %s': 'Paired: %s',
    'Verwijderd: %s': 'Removed: %s',
    'Geblokkeerd: %s': 'Blocked: %s',
    'Onbekende computer geweigerd: %s (%s)': 'Unknown computer refused: %s (%s)',
    'Koppelverzoek van %s (%s)': 'Pairing request from %s (%s)',
    'Koppelen geweigerd: %s': 'Pairing refused: %s',
    'Koppelen mislukt (verkeerde code): %s (%s)': 'Pairing failed (wrong code): %s (%s)',
    'Oud wachtwoord verwijderd: koppel de computers opnieuw met een code': 'Old password removed: pair the computers again with a code',
    'Alle verbindingen verbroken': 'All connections closed',
    'oude versie van mouseshare: werk die computer bij': 'old version of mouseshare: update that computer',
    'de server heeft een oude versie van mouseshare: werk die bij': 'the server runs an old version of mouseshare: update it',
    'onbekende computer: koppel hem eerst': 'unknown computer: pair it first',
    'deze computer is geblokkeerd': 'this computer is blocked',
    'deze server is geblokkeerd': 'this server is blocked',
    'koppelen geweigerd': 'pairing refused',
    'verkeerde code': 'wrong code',
    'koppelen mislukt: de code klopt niet': 'pairing failed: wrong code',
    'koppelen kan nu niet: probeer het zo opnieuw': 'pairing is not possible right now: try again shortly',
    'onbekende server (andere sleutel dan de gekoppelde): koppel opnieuw als dit klopt': 'unknown server (a different key than the paired one): pair again if this is expected',
    'ongeldige handtekening': 'invalid signature',
    'ongeldig bericht': 'invalid message',
    'te veel verbindingen tegelijk': 'too many connections at once',
    'Poort %d is bezet (misschien een vastgelopen mouseshare): nu poort %d.': 'Port %d is taken (maybe a stuck mouseshare): now using port %d.',
    'Venster van %s hier getoond. Klikken en typen erin gaat naar %s.': 'Window of %s shown here. Clicking and typing in it goes to %s.',
    'Geef mouseshare toestemming voor Schermopname om vensters naar %s te slepen (Systeeminstellingen > Privacy en beveiliging).': 'Allow mouseshare Screen Recording to drag windows to %s (System Settings > Privacy & Security).',
    'Venster op %s getoond.': 'Window shown on %s.',
    '%d %s naar %s gesleept.': '%d %s dragged to %s.',
    '%d %s neergezet in %s.': '%d %s placed in %s.',
    'Venster op %s getoond. Klikken en typen erin gaat naar het echte venster hier.': 'Window shown on %s. Clicking and typing in it goes to the real window here.',
    'Bestanden zijn te groot (%d MB, max %d MB): niet meegestuurd.': 'Files are too large (%d MB, max %d MB): not sent.',
    'Bestanden en vensters naar een andere computer slepen (vanaf Windows)': 'Drag files and windows to another computer (from Windows)',
}
