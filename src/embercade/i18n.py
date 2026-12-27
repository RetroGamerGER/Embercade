"""Central installer catalog. English message IDs, German translations, no GUI dependency."""
from __future__ import annotations
from typing import Mapping
import os

SUPPORTED_LANGUAGES = ("de", "en")
GERMAN = {
    "Another Xbox 360 save folder exists in {folder}/content. Back up both folders and check saves/xbox360 before continuing.": "Unter {folder}/content gibt es einen weiteren Xbox-360-Speicherordner. Sichere beide Ordner und prüfe saves/xbox360, bevor du fortfährst.",
    "Cannot open the shared Xbox 360 profile. Check the Xenia settings and the saves/xbox360 folder.": "Das gemeinsame Xbox-360-Profil lässt sich nicht öffnen. Prüfe die Xenia-Einstellungen und den Ordner saves/xbox360.",
    "Setup could not finish (exit {code}). Check the selected folders, permissions and free space. Completed file imports may already be present when you retry.": "Die Einrichtung konnte nicht abgeschlossen werden (Exit {code}). Prüfe die ausgewählten Ordner, Zugriffsrechte und den freien Speicherplatz. Bereits importierte Dateien können beim nächsten Versuch vorhanden sein.",
 'Pacman unavailable': 'Pacman nicht verfügbar',
 'Pacman is not available. Install host software manually or make pacman available on your Arch-based system. No packages have been installed.': 'Pacman ist nicht verfügbar. Installiere Host-Software manuell oder stelle pacman auf deinem Arch-basierten System bereit. Es wurden keine Pakete installiert.',
 'PSP and Xbox system files are optional for Embercade setup. Leave these fields empty or skip this step if you do not need these systems yet.': 'PSP- und Xbox-Systemdateien sind für die Embercade-Einrichtung optional. Lass die Felder leer oder überspringe diesen Schritt, wenn du diese Systeme noch nicht benötigst.',
 'Choose a complete system-specific folder. The general BIOS folder is not used automatically.': 'Wähle einen vollständigen Ordner für das jeweilige System. Der allgemeine BIOS-Ordner wird nicht automatisch verwendet.',
 'PSP assets (optional for setup; required for PSP games)': 'PSP-Zusatzdateien (optional für die Einrichtung; für PSP-Spiele erforderlich)',
 'Skip for now': 'Vorerst überspringen',
 'The selected PSP or Xbox folder is incomplete. Choose the matching system files, clear the field, or select Skip for now. Your existing configuration and files are preserved.': 'Der ausgewählte PSP- oder Xbox-Ordner ist unvollständig. Wähle die passenden Systemdateien, leere das Feld oder wähle Vorerst überspringen. Deine bestehende Konfiguration und Dateien bleiben erhalten.',

 'Unsupported distribution': 'Nicht unterstützte Distribution',
 'Detected system: {distribution}. Automatic host-software installation requires an Arch-based distribution and pacman. No packages have been installed.': 'Erkanntes System: {distribution}. Die automatische Host-Software-Installation benötigt eine Arch-basierte Distribution und pacman. Es wurden keine Pakete installiert.',
 'Installer supports Arch-based Linux distributions.': 'Der Installer unterstützt Arch-basierte Linux-Distributionen.',
 "RetroArch shader collection": "RetroArch-Shader-Sammlung",
 "Library video playback": "Videowiedergabe der Spielebibliothek",
 'Opening the host installation…': 'Host-Installation wird geöffnet…',
 'Checking installed software and available packages…': 'Installierte Software und verfügbare Pakete werden geprüft…',
 'Please review and confirm the installation in the terminal.': 'Bitte prüfe und bestätige die Installation im Terminal.',
 'Installing host software: downloads, package checks and completion hooks…': 'Host-Software wird installiert: Downloads, Paketprüfungen und abschließende Systemschritte…',
 'Building additional host software. This can take several minutes; follow the terminal output.': 'Zusätzliche Host-Software wird gebaut. Das kann mehrere Minuten dauern; beachte die Terminalausgabe.',
 'Elapsed: {minutes}:{seconds}': 'Vergangen: {minutes}:{seconds}',

 "Location unavailable": "Speicherort nicht verfügbar",
 "Choose an available local folder or file. Mount network shares before selecting them. Your previous selection is unchanged.": "Wähle einen verfügbaren lokalen Ordner oder eine Datei. Binde Netzwerkfreigaben vor der Auswahl ein. Deine vorherige Auswahl bleibt unverändert.",
 "Xbox language and region are stored in Embercade's own EEPROM. Changing the original file later does not replace it. Change these settings in Xemu's dashboard.": "Xbox-Sprache und -Region sind in Embercades eigener EEPROM gespeichert. Eine spätere Änderung der Originaldatei ersetzt sie nicht. Ändere diese Einstellungen im Dashboard von Xemu.",
 "Graphical setup is unavailable. Check GTK3/PyGObject and your desktop session.": "Grafische Einrichtung nicht verfügbar. Prüfe GTK3/PyGObject und deine Desktop-Sitzung.",
 "Wayland decorations": "Wayland-Bezels",
 "Standalone decoration drawing": "Darstellung der Standalone-Bezels",
 "Display size detection": "Bildschirmgrößenerkennung",'Action unavailable': 'Aktion nicht möglich',
 'Add Embercade to Steam?': 'Embercade zu Steam hinzufügen?',
 'Add Steam later': 'Steam später hinzufügen',
 'Add to Steam (optional)': 'Optional zu Steam hinzufügen',
 'Additional system files': 'Zusätzliche Systemdateien',
 'Already configured: {path}': 'Bereits eingerichtet: {path}',
 'AppImage FUSE 2 runtime': 'AppImage-FUSE-2-Laufzeit',
 'Automatic installation is unavailable on this distribution.': 'Automatische Installation ist auf '
                                                                'dieser Distribution nicht '
                                                                'verfügbar.',
 'Available': 'Verfügbar',
 'BIOS folder': 'BIOS-Ordner',
 'BIOS: {path}': 'BIOS: {path}',
 'Back': 'Zurück',
 'Begin setup': 'Einrichtung beginnen',
 'Bubblewrap isolation': 'Bubblewrap-Isolation',
 'Cancel': 'Abbrechen',
 'Change settings': 'Einstellungen ändern',
 'Check again': 'Erneut prüfen',
 'Check and set up': 'Prüfen und einrichten',
 'Check complete': 'Prüfung abgeschlossen',
 'Check existing setup': 'Vorhandene Einrichtung prüfen',
 'Check shadPS4 file': 'shadPS4-Datei prüfen',
 'Check that the selected PSP or Xbox folder contains all the files listed on this page. Your existing files are preserved.': 'Prüfe, '
                                                                                                                              'ob '
                                                                                                                              'der '
                                                                                                                              'gewählte '
                                                                                                                              'PSP- '
                                                                                                                              'oder '
                                                                                                                              'Xbox-Ordner '
                                                                                                                              'alle '
                                                                                                                              'auf '
                                                                                                                              'dieser '
                                                                                                                              'Seite '
                                                                                                                              'genannten '
                                                                                                                              'Dateien '
                                                                                                                              'enthält. '
                                                                                                                              'Deine '
                                                                                                                              'vorhandenen '
                                                                                                                              'Dateien '
                                                                                                                              'bleiben '
                                                                                                                              'erhalten.',
 'Choose another readable folder.': 'Wähle einen anderen lesbaren Ordner.',
 'Choose file': 'Datei auswählen',
 'Choose folder': 'Ordner auswählen',
 'Choose readable games and BIOS folders. Optional source folders must exist and contain the required files listed on the previous pages.': 'Wähle '
                                                                                                                                            'lesbare '
                                                                                                                                            'Spiele- '
                                                                                                                                            'und '
                                                                                                                                            'BIOS-Ordner. '
                                                                                                                                            'Optionale '
                                                                                                                                            'Quellordner '
                                                                                                                                            'müssen '
                                                                                                                                            'vorhanden '
                                                                                                                                            'sein '
                                                                                                                                            'und '
                                                                                                                                            'die '
                                                                                                                                            'auf '
                                                                                                                                            'den '
                                                                                                                                            'vorherigen '
                                                                                                                                            'Seiten '
                                                                                                                                            'genannten '
                                                                                                                                            'Dateien '
                                                                                                                                            'enthalten.',
 'Choose your existing folders. Embercade only reads them; nothing is copied.': 'Wähle die '
                                                                                'bestehenden '
                                                                                'Ordner. Embercade '
                                                                                'liest sie nur; '
                                                                                'nichts wird '
                                                                                'kopiert.',
 'Choose your language before setup. You can change it at any time.': 'Wähle vor der Einrichtung '
                                                                      'deine Sprache. Du kannst '
                                                                      'sie jederzeit ändern.',
 'Close Steam completely and try again. Your other entries are preserved.': 'Beende Steam '
                                                                            'vollständig und '
                                                                            'versuche es erneut. '
                                                                            'Deine anderen '
                                                                            'Einträge bleiben '
                                                                            'erhalten.',
 'Complete': 'Abschluss',
 'Configured; authentication not tested': 'Eingerichtet; Anmeldung nicht geprüft',
 'Continue': 'Weiter',
 'Controller': 'Controller',
 'Controller: ↑/↓ select  ·  A confirm  ·  B back  ·  X use folder': 'Controller: ↑/↓ auswählen  '
                                                                     '·  A bestätigen  ·  B '
                                                                     'zurück  ·  X Ordner '
                                                                     'übernehmen',
 'Could not open terminal': 'Terminal konnte nicht geöffnet werden',
 'Created on first start': 'Wird beim ersten Start erzeugt',
 'Current: {shortcut}': 'Aktuell: {shortcut}',
 'Embercade opens a terminal so you can review and confirm the packages. It closes after success. On failure, the output stays visible until you press Enter.': 'Embercade '
                                                                                                                                                                'öffnet '
                                                                                                                                                                'ein '
                                                                                                                                                                'Terminal, '
                                                                                                                                                                'in '
                                                                                                                                                                'dem '
                                                                                                                                                                'du '
                                                                                                                                                                'die '
                                                                                                                                                                'Pakete '
                                                                                                                                                                'prüfst '
                                                                                                                                                                'und '
                                                                                                                                                                'bestätigst. '
                                                                                                                                                                'Bei '
                                                                                                                                                                'Erfolg '
                                                                                                                                                                'schließt '
                                                                                                                                                                'es '
                                                                                                                                                                'sich. '
                                                                                                                                                                'Bei '
                                                                                                                                                                'Fehlern '
                                                                                                                                                                'bleibt '
                                                                                                                                                                'die '
                                                                                                                                                                'Ausgabe '
                                                                                                                                                                'sichtbar, '
                                                                                                                                                                'bis '
                                                                                                                                                                'du '
                                                                                                                                                                'Enter '
                                                                                                                                                                'drückst.',
 'Existing Embercade settings need attention': 'Vorhandene Embercade-Einstellungen brauchen Hilfe',
 'Finish': 'Fertig',
 'Firmware is still missing. Install it in RPCS3 and try the check again.': 'Die Firmware fehlt '
                                                                            'weiterhin. '
                                                                            'Installiere sie in '
                                                                            'RPCS3 und prüfe '
                                                                            'erneut.',
 'Folder is unreadable': 'Ordner nicht lesbar',
 'Found; select in setup': 'Gefunden; in der Einrichtung auswählen',
 'Games folder': 'Spieleordner',
 'Games: {path}': 'Spiele: {path}',
 'Guide + Start  ·  Desktop': 'Guide + Start  ·  Desktop',
 'Host components: {available}/{total} available': 'Host-Komponenten: {available}/{total} '
                                                   'verfügbar',
 'Host installation completed.': 'Host-Installation abgeschlossen.',
 'Host installation completed. Dependencies have been checked again.': 'Host-Installation '
                                                                       'abgeschlossen. Die '
                                                                       'Abhängigkeiten wurden '
                                                                       'erneut geprüft.',
 'Host installation ended without a result. The terminal may have been closed. Dependencies will be checked again.': 'Host-Installation '
                                                                                                                     'ohne '
                                                                                                                     'Ergebnis '
                                                                                                                     'beendet. '
                                                                                                                     'Das '
                                                                                                                     'Terminal '
                                                                                                                     'wurde '
                                                                                                                     'möglicherweise '
                                                                                                                     'geschlossen. '
                                                                                                                     'Die '
                                                                                                                     'Abhängigkeiten '
                                                                                                                     'werden '
                                                                                                                     'erneut '
                                                                                                                     'geprüft.',
 'Host installation failed (exit {code}). The terminal keeps the diagnostic output. You can retry the installation.': 'Host-Installation '
                                                                                                                      'fehlgeschlagen '
                                                                                                                      '(Exit '
                                                                                                                      '{code}). '
                                                                                                                      'Das '
                                                                                                                      'Terminal '
                                                                                                                      'erhält '
                                                                                                                      'die '
                                                                                                                      'Diagnoseausgabe. '
                                                                                                                      'Du '
                                                                                                                      'kannst '
                                                                                                                      'die '
                                                                                                                      'Installation '
                                                                                                                      'erneut '
                                                                                                                      'versuchen.',
 'Host installation was cancelled.': 'Host-Installation wurde abgebrochen.',
 'Host installation was cancelled. Dependencies have been checked again; you can retry.': 'Host-Installation '
                                                                                          'wurde '
                                                                                          'abgebrochen. '
                                                                                          'Die '
                                                                                          'Abhängigkeiten '
                                                                                          'wurden '
                                                                                          'erneut '
                                                                                          'geprüft; '
                                                                                          'du '
                                                                                          'kannst '
                                                                                          'es '
                                                                                          'erneut '
                                                                                          'versuchen.',
 'Host package installation': 'Host-Paketinstallation',
 'Host package installation failed or was cancelled (exit {code}). Review the package-manager output above before retrying.': 'Host-Paketinstallation '
                                                                                                                              'fehlgeschlagen '
                                                                                                                              'oder '
                                                                                                                              'abgebrochen '
                                                                                                                              '(Exit '
                                                                                                                              '{code}). '
                                                                                                                              'Prüfe '
                                                                                                                              'vor '
                                                                                                                              'dem '
                                                                                                                              'nächsten '
                                                                                                                              'Versuch '
                                                                                                                              'die '
                                                                                                                              'Paketmanager-Ausgabe '
                                                                                                                              'oben.',
 'Host software': 'Host-Software',
 'Host status could not be checked. Please try again.': 'Der Host-Status konnte nicht geprüft '
                                                        'werden. Bitte versuche es erneut.',
 'How would you like to exit a game?': 'Wie möchtest du ein Spiel verlassen?',
 'If you already have shadPS4, select your AppImage. Embercade imports its own copy and preserves your source.': 'Wenn '
                                                                                                                 'du '
                                                                                                                 'shadPS4 '
                                                                                                                 'bereits '
                                                                                                                 'besitzt, '
                                                                                                                 'wähle '
                                                                                                                 'deine '
                                                                                                                 'AppImage. '
                                                                                                                 'Embercade '
                                                                                                                 'übernimmt '
                                                                                                                 'eine '
                                                                                                                 'eigene '
                                                                                                                 'Kopie; '
                                                                                                                 'deine '
                                                                                                                 'Quelle '
                                                                                                                 'bleibt '
                                                                                                                 'unverändert.',
 'Import another folder of RetroArch cores (optional)': 'Weiteren Ordner mit RetroArch-Cores '
                                                        'übernehmen (optional)',
 'Import another folder of emulator AppImages (optional)': 'Weiteren Ordner mit Emulator-AppImages '
                                                           'übernehmen (optional)',
 'In RPCS3, choose File → Install Firmware and select your own PS3UPDAT.PUP. Close RPCS3 when finished. Existing firmware and saves are preserved.': 'Wähle '
                                                                                                                                                     'in '
                                                                                                                                                     'RPCS3 '
                                                                                                                                                     'File '
                                                                                                                                                     '→ '
                                                                                                                                                     'Install '
                                                                                                                                                     'Firmware '
                                                                                                                                                     'und '
                                                                                                                                                     'deine '
                                                                                                                                                     'eigene '
                                                                                                                                                     'PS3UPDAT.PUP. '
                                                                                                                                                     'Schließe '
                                                                                                                                                     'RPCS3 '
                                                                                                                                                     'danach. '
                                                                                                                                                     'Vorhandene '
                                                                                                                                                     'Firmware '
                                                                                                                                                     'und '
                                                                                                                                                     'Spielstände '
                                                                                                                                                     'bleiben '
                                                                                                                                                     'erhalten.',
 'Inspection could not verify the provider': 'Der Provider konnte nicht bestätigt werden',
 'Install PS3 firmware (optional)': 'PS3-Firmware installieren (optional)',
 'Install available repository packages? [y/N] ': 'Verfügbare Repository-Pakete installieren? '
                                                  '[j/N] ',
 'Install missing host software?': 'Fehlende Host-Software installieren?',
 'Install optional host software': 'Host-Software optional installieren',
 'Install selected community packages? [y/N] ': 'Ausgewählte Community-Pakete installieren? [j/N] ',
 'Installable repository packages: {packages}': 'Installierbare Repository-Pakete: {packages}',
 'Invalid or unreadable': 'Ungültig oder nicht lesbar',
 'Language': 'Sprache',
 'Setup language': 'Sprache der Einrichtung',
 'Choose the installer language. The library language stays unchanged.':
     'Wähle die Sprache für die Einrichtung. Die Sprache der Spielebibliothek bleibt unverändert.',
 'Desktop and Steam': 'Desktop und Steam',
 'Open the installed application or AppImage to create shortcuts.':
     'Öffne die installierte Anwendung oder die AppImage, um Verknüpfungen zu erstellen.',
 'Select the shortcuts to create or refresh. Unselected shortcuts stay unchanged.':
     'Wähle die Verknüpfungen aus, die du erstellen oder aktualisieren möchtest. Alle anderen bleiben unverändert.',
 'Close Steam completely before changing its shortcut.':
     'Beende Steam vollständig, bevor du die Steam-Verknüpfung änderst.',
 "Download the official PS3 firmware or choose your PUP file for Embercade's RPCS3 profile.":
     'Lade die offizielle PS3-Firmware herunter oder wähle deine PUP-Datei für Embercades RPCS3-Profil aus.',
 'Language could not be saved. Check that your settings file is writable. Your existing setup is preserved.': 'Die '
                                                                                                              'Sprache '
                                                                                                              'konnte '
                                                                                                              'nicht '
                                                                                                              'gespeichert '
                                                                                                              'werden. '
                                                                                                              'Prüfe, '
                                                                                                              'ob '
                                                                                                              'deine '
                                                                                                              'Einstellungsdatei '
                                                                                                              'beschreibbar '
                                                                                                              'ist. '
                                                                                                              'Deine '
                                                                                                              'vorhandene '
                                                                                                              'Einrichtung '
                                                                                                              'bleibt '
                                                                                                              'erhalten.',
 'Later': 'Später',
 'Libretro cores: {available}/{total} available': 'Libretro-Cores: {available}/{total} verfügbar',
 'Missing': 'Fehlt',
 'More emulator files': 'Weitere Emulator-Dateien',
 'No': 'Nein',
 'No changes made.': 'Keine Änderungen vorgenommen.',
 'No community packages installed.': 'Keine Community-Pakete installiert.',
 'No further information is available.': 'Keine weiteren Angaben verfügbar.',
 'No packages to install.': 'Keine Pakete zu installieren.',
 'No repository packages installed.': 'Keine Repository-Pakete installiert.',
 'Not configured': 'Nicht eingerichtet',
 'Nothing is downloaded. You can skip this and use the rest of Embercade.': 'Kein Download. Ohne '
                                                                            'Auswahl bleibt die '
                                                                            'übrige Einrichtung '
                                                                            'vollständig nutzbar.',
 'OK': 'OK',
 'Open a desktop terminal and run: embercade bootstrap': 'Öffne auf dem Desktop ein Terminal und '
                                                         'starte: embercade bootstrap',
 'Open the isolated RPCS3 firmware installer?': 'Isolierten RPCS3-Firmware-Installer öffnen?',
 'Optional community packages: {packages}': 'Optionale Community-Pakete: {packages}',
 'PS3 firmware: {status}': 'PS3-Firmware: {status}',
 'PS3, Xbox and PSP firmware and additional files were included in the check.': 'Systemsoftware '
                                                                                'und Zusatzdateien '
                                                                                'für PS3, Xbox und '
                                                                                'PSP wurden '
                                                                                'mitgeprüft.',
 'PSP assets (required for PSP games)': 'PSP-Zusatzdateien (für PSP-Spiele erforderlich)',
 'PSP assets: {path}': 'PSP-Zusatzdateien: {path}',
 'PSP games require the complete official PPSSPP assets folder with ppge_atlas.zim, lang/ and flash0/. PSP games cannot start reliably without it.': 'PSP-Spiele '
                                                                                                                                                     'brauchen '
                                                                                                                                                     'den '
                                                                                                                                                     'vollständigen '
                                                                                                                                                     'offiziellen '
                                                                                                                                                     'PPSSPP-assets-Ordner '
                                                                                                                                                     'mit '
                                                                                                                                                     'ppge_atlas.zim, '
                                                                                                                                                     'lang/ '
                                                                                                                                                     'und '
                                                                                                                                                     'flash0/. '
                                                                                                                                                     'Ohne '
                                                                                                                                                     'ihn '
                                                                                                                                                     'können '
                                                                                                                                                     'PSP-Spiele '
                                                                                                                                                     'nicht '
                                                                                                                                                     'zuverlässig '
                                                                                                                                                     'starten.',
 'PlayStation 4 (optional)': 'PlayStation 4 (optional)',
 'Please check your folders': 'Bitte Ordner prüfen',
 'Prefer development/git packages? [y/N] ': 'Entwicklungs-/Git-Pakete bevorzugen? [j/N] ',
 'Press Enter to close this terminal.': 'Drücke Enter, um dieses Terminal zu schließen.',
 'Previously imported files stay in Embercade. You do not need to select their original folders again.': 'Bereits '
                                                                                                         'übernommene '
                                                                                                         'Dateien '
                                                                                                         'bleiben '
                                                                                                         'in '
                                                                                                         'Embercade. '
                                                                                                         'Die '
                                                                                                         'ursprünglichen '
                                                                                                         'Quellordner '
                                                                                                         'musst '
                                                                                                         'du '
                                                                                                         'nicht '
                                                                                                         'erneut '
                                                                                                         'wählen.',
 'Python runtime': 'Python-Laufzeit',
 'RetroArch cores already imported: {count}': 'RetroArch-Cores bereits übernommen: {count}',
 'Runtime dependencies missing': 'Laufzeit-Abhängigkeiten fehlen',
 'Save and check setup': 'Einrichtung speichern und prüfen',
 'Save language and continue': 'Sprache speichern und weiter',
 'Select + Start  ·  Steam / handheld': 'Select + Start  ·  Steam / Handheld',
 'Select+Start exit bridge': 'Select+Start-Exit-Verbindung',
 'Setup': 'Einrichtung',
 'Setup  ·  {page}': 'Einrichtung  ·  {page}',
 'Setup has been checked. Embercade is ready to start.': 'Die Einrichtung ist geprüft. Embercade '
                                                         'ist startbereit.',
 'Setup needs attention': 'Einrichtung braucht Hilfe',
 'Show Embercade where your files are. Embercade will take care of the rest.': 'Zeig Embercade, wo '
                                                                               'deine Sachen '
                                                                               'liegen. Embercade '
                                                                               'erledigt den Rest.',
 'Show missing host software': 'Fehlende Host-Software anzeigen',
 'Start Embercade': 'Embercade starten',
 'Steam must be fully closed. Your other games and entries will be preserved.': 'Steam muss dafür '
                                                                                'vollständig '
                                                                                'beendet sein. '
                                                                                'Andere Spiele und '
                                                                                'Einträge bleiben '
                                                                                'erhalten.',
 'Steam shortcut saved.': 'Steam-Verknüpfung gespeichert.',
 'System files missing': 'Systemdateien fehlen',
 'Terminal required': 'Terminal erforderlich',
 'The Xenia AppImage has already been imported and configured.': 'Xenia-AppImage bereits '
                                                                 'übernommen und eingerichtet.',
 'The check also examines firmware, emulators, controllers and additional system files.': 'Beim '
                                                                                          'Prüfen '
                                                                                          'werden '
                                                                                          'auch '
                                                                                          'Firmware, '
                                                                                          'Emulatoren, '
                                                                                          'Controller '
                                                                                          'und '
                                                                                          'zusätzliche '
                                                                                          'Systemdateien '
                                                                                          'kontrolliert.',
 'The selected AppImage could not be verified as shadPS4. Choose a readable, supported shadPS4 AppImage.': 'Die '
                                                                                                           'gewählte '
                                                                                                           'AppImage '
                                                                                                           'konnte '
                                                                                                           'nicht '
                                                                                                           'als '
                                                                                                           'shadPS4 '
                                                                                                           'bestätigt '
                                                                                                           'werden. '
                                                                                                           'Wähle '
                                                                                                           'eine '
                                                                                                           'lesbare, '
                                                                                                           'unterstützte '
                                                                                                           'shadPS4-AppImage.',
 'This step could not be completed (exit {code}). Check your folders, file permissions and available disk space, then try again. Your existing setup is preserved.': 'Dieser '
                                                                                                                                                                     'Schritt '
                                                                                                                                                                     'konnte '
                                                                                                                                                                     'nicht '
                                                                                                                                                                     'abgeschlossen '
                                                                                                                                                                     'werden '
                                                                                                                                                                     '(Exit '
                                                                                                                                                                     '{code}). '
                                                                                                                                                                     'Prüfe '
                                                                                                                                                                     'Ordner, '
                                                                                                                                                                     'Dateirechte '
                                                                                                                                                                     'und '
                                                                                                                                                                     'freien '
                                                                                                                                                                     'Speicher '
                                                                                                                                                                     'und '
                                                                                                                                                                     'versuche '
                                                                                                                                                                     'es '
                                                                                                                                                                     'erneut. '
                                                                                                                                                                     'Deine '
                                                                                                                                                                     'vorhandene '
                                                                                                                                                                     'Einrichtung '
                                                                                                                                                                     'bleibt '
                                                                                                                                                                     'erhalten.',
 'Unavailable packages: {packages}': 'Nicht verfügbare Pakete: {packages}',
 'Use selected AppImage': 'Ausgewählte AppImage wählen',
 'Use this folder': 'Diesen Ordner wählen',
 'Welcome': 'Willkommen',
 'Working… Please wait.': 'Wird ausgeführt… Bitte warten.',
 'Xbox EEPROM: {status}': 'Xbox-EEPROM: {status}',
 'Xbox HDD: {status}': 'Xbox-Festplatte: {status}',
 'Xbox firmware: {status}': 'Xbox-Firmware: {status}',
 'Xbox system files (if not set up yet)': 'Xbox-Systemdateien (falls noch nicht eingerichtet)',
 'Xemu requires Complex_4627.bin, mcpx_1.0.bin and xbox_hdd.qcow2. Embercade creates working copies. Xemu generates its EEPROM on first start; an existing Embercade EEPROM is preserved.': 'Xemu '
                                                                                                                                                                                            'braucht '
                                                                                                                                                                                            'Complex_4627.bin, '
                                                                                                                                                                                            'mcpx_1.0.bin '
                                                                                                                                                                                            'und '
                                                                                                                                                                                            'xbox_hdd.qcow2. '
                                                                                                                                                                                            'Embercade '
                                                                                                                                                                                            'legt '
                                                                                                                                                                                            'eigene '
                                                                                                                                                                                            'Arbeitskopien '
                                                                                                                                                                                            'an. '
                                                                                                                                                                                            'Die '
                                                                                                                                                                                            'EEPROM '
                                                                                                                                                                                            'erzeugt '
                                                                                                                                                                                            'Xemu '
                                                                                                                                                                                            'beim '
                                                                                                                                                                                            'ersten '
                                                                                                                                                                                            'Start '
                                                                                                                                                                                            'selbst; '
                                                                                                                                                                                            'eine '
                                                                                                                                                                                            'vorhandene '
                                                                                                                                                                                            'Embercade-EEPROM '
                                                                                                                                                                                            'bleibt '
                                                                                                                                                                                            'erhalten.',
 'Xemu system files are already prepared. You do not need to select their source folder again.': 'Xemu-Systemdateien '
                                                                                                 'bereits '
                                                                                                 'vorbereitet. '
                                                                                                 'Der '
                                                                                                 'Quellordner '
                                                                                                 'muss '
                                                                                                 'nicht '
                                                                                                 'erneut '
                                                                                                 'gewählt '
                                                                                                 'werden.',
 'Xemu system files: {path}': 'Xemu-Systemdateien: {path}',
 'Xenia process scope': 'Xenia-Prozessgruppe',
 'Yes': 'Ja',
 'Your basic configuration is saved. Some components still need attention.': 'Die '
                                                                             'Grundkonfiguration '
                                                                             'ist gespeichert. '
                                                                             'Einige optionale '
                                                                             'Komponenten brauchen '
                                                                             'noch Aufmerksamkeit.',
 'Your existing setup was found. You can check it now or change its settings.': 'Deine vorhandene '
                                                                                'Einrichtung wurde '
                                                                                'erkannt. Du '
                                                                                'kannst sie direkt '
                                                                                'prüfen oder '
                                                                                'bewusst ändern.',
 'Your games and system files': 'Deine Spiele und Systemdateien',
 'Your games, BIOS files and source files will be preserved.': 'Deine Spiele, BIOS-Dateien und '
                                                               'Quelldateien werden nicht '
                                                               'verändert.',
 'Your settings file could not be read. It has not been changed. Please check it or use terminal setup.': 'Deine '
                                                                                                          'Einstellungsdatei '
                                                                                                          'konnte '
                                                                                                          'nicht '
                                                                                                          'gelesen '
                                                                                                          'werden. '
                                                                                                          'Sie '
                                                                                                          'wurde '
                                                                                                          'nicht '
                                                                                                          'geändert. '
                                                                                                          'Bitte '
                                                                                                          'prüfe '
                                                                                                          'sie '
                                                                                                          'oder '
                                                                                                          'verwende '
                                                                                                          'die '
                                                                                                          'Terminal-Einrichtung.',
 'not selected': 'nicht ausgewählt',
 'not selected yet': 'noch nicht gewählt',
 'shadPS4 AppImage (optional)': 'shadPS4-AppImage (optional)',
 'shadPS4: {path}': 'shadPS4: {path}'}


# Final installer pages share the same catalog and formatting contract.
GERMAN.update({'A local AppImage copy keeps your launcher working when the original drive is disconnected. Existing classic installations keep their verified launcher.': 'Eine '
                                                                                                                                                            'lokale '
                                                                                                                                                            'AppImage-Kopie '
                                                                                                                                                            'funktioniert '
                                                                                                                                                            'auch '
                                                                                                                                                            'ohne '
                                                                                                                                                            'das '
                                                                                                                                                            'ursprüngliche '
                                                                                                                                                            'Laufwerk. '
                                                                                                                                                            'Vorhandene '
                                                                                                                                                            'klassische '
                                                                                                                                                            'Installationen '
                                                                                                                                                            'behalten '
                                                                                                                                                            'ihren '
                                                                                                                                                            'geprüften '
                                                                                                                                                            'Starter.',
 'A valid EEPROM is required. Embercade saves a backup and preserves the HDD key and console identity.': 'Eine '
                                                                                                         'gültige '
                                                                                                         'EEPROM '
                                                                                                         'ist '
                                                                                                         'erforderlich. '
                                                                                                         'Embercade '
                                                                                                         'legt '
                                                                                                         'eine '
                                                                                                         'Sicherung '
                                                                                                         'an '
                                                                                                         'und '
                                                                                                         'erhält '
                                                                                                         'Festplattenschlüssel '
                                                                                                         'und '
                                                                                                         'Konsolenidentität.',
 'Add to Steam with Embercade artwork': 'Mit Embercade-Artwork zu Steam hinzufügen',
 'Application menu · Games (recommended)': 'Anwendungsmenü · Spiele (empfohlen)',
 'Check the Desktop folder and free space. Existing files changed outside Embercade are preserved. Adjust your choices and retry, or turn off menu and desktop integration to continue.': 'Prüfe '
                                                                                                                                                                                          'den '
                                                                                                                                                                                          'Desktop-Ordner '
                                                                                                                                                                                          'und '
                                                                                                                                                                                          'den '
                                                                                                                                                                                          'freien '
                                                                                                                                                                                          'Speicherplatz. '
                                                                                                                                                                                          'Außerhalb '
                                                                                                                                                                                          'von '
                                                                                                                                                                                          'Embercade '
                                                                                                                                                                                          'geänderte '
                                                                                                                                                                                          'Dateien '
                                                                                                                                                                                          'bleiben '
                                                                                                                                                                                          'erhalten. '
                                                                                                                                                                                          'Passe '
                                                                                                                                                                                          'die '
                                                                                                                                                                                          'Auswahl '
                                                                                                                                                                                          'an '
                                                                                                                                                                                          'und '
                                                                                                                                                                                          'versuche '
                                                                                                                                                                                          'es '
                                                                                                                                                                                          'erneut, '
                                                                                                                                                                                          'oder '
                                                                                                                                                                                          'deaktiviere '
                                                                                                                                                                                          'Menü '
                                                                                                                                                                                          'und '
                                                                                                                                                                                          'Desktop-Verknüpfung, '
                                                                                                                                                                                          'um '
                                                                                                                                                                                          'fortzufahren.',
 'Check your connection and PUP file, close RPCS3 and try again. Existing firmware is never replaced. If automatic download fails, select the official PUP downloaded in your browser.': 'Prüfe '
                                                                                                                                                                                         'Verbindung '
                                                                                                                                                                                         'und '
                                                                                                                                                                                         'PUP-Datei, '
                                                                                                                                                                                         'schließe '
                                                                                                                                                                                         'RPCS3 '
                                                                                                                                                                                         'und '
                                                                                                                                                                                         'versuche '
                                                                                                                                                                                         'es '
                                                                                                                                                                                         'erneut. '
                                                                                                                                                                                         'Vorhandene '
                                                                                                                                                                                         'Firmware '
                                                                                                                                                                                         'wird '
                                                                                                                                                                                         'nicht '
                                                                                                                                                                                         'ersetzt. '
                                                                                                                                                                                         'Falls '
                                                                                                                                                                                         'der '
                                                                                                                                                                                         'automatische '
                                                                                                                                                                                         'Download '
                                                                                                                                                                                         'scheitert, '
                                                                                                                                                                                         'wähle '
                                                                                                                                                                                         'die '
                                                                                                                                                                                         'im '
                                                                                                                                                                                         'Browser '
                                                                                                                                                                                         'heruntergeladene '
                                                                                                                                                                                         'offizielle '
                                                                                                                                                                                         'PUP-Datei.',
 'Choose a default EEPROM, import your own, or edit console settings. Existing console identity and HDD keys are preserved.': 'Erzeuge '
                                                                                                                              'eine '
                                                                                                                              'Standard-EEPROM, '
                                                                                                                              'importiere '
                                                                                                                              'deine '
                                                                                                                              'eigene '
                                                                                                                              'Datei '
                                                                                                                              'oder '
                                                                                                                              'bearbeite '
                                                                                                                              'die '
                                                                                                                              'Konsoleneinstellungen. '
                                                                                                                              'Vorhandene '
                                                                                                                              'Konsolenidentität '
                                                                                                                              'und '
                                                                                                                              'Festplattenschlüssel '
                                                                                                                              'bleiben '
                                                                                                                              'erhalten.',
 'Close Xemu and check the selected file. Editing requires an authenticated 256-byte EEPROM with valid checksums. Create a default EEPROM or import a valid file, then retry. Existing data is preserved.': 'Schließe '
                                                                                                                                                                                                            'Xemu '
                                                                                                                                                                                                            'und '
                                                                                                                                                                                                            'prüfe '
                                                                                                                                                                                                            'die '
                                                                                                                                                                                                            'ausgewählte '
                                                                                                                                                                                                            'Datei. '
                                                                                                                                                                                                            'Die '
                                                                                                                                                                                                            'Bearbeitung '
                                                                                                                                                                                                            'benötigt '
                                                                                                                                                                                                            'eine '
                                                                                                                                                                                                            'authentifizierte '
                                                                                                                                                                                                            'EEPROM '
                                                                                                                                                                                                            'mit '
                                                                                                                                                                                                            '256 '
                                                                                                                                                                                                            'Byte '
                                                                                                                                                                                                            'und '
                                                                                                                                                                                                            'gültigen '
                                                                                                                                                                                                            'Prüfsummen. '
                                                                                                                                                                                                            'Erzeuge '
                                                                                                                                                                                                            'eine '
                                                                                                                                                                                                            'Standard-EEPROM '
                                                                                                                                                                                                            'oder '
                                                                                                                                                                                                            'importiere '
                                                                                                                                                                                                            'eine '
                                                                                                                                                                                                            'gültige '
                                                                                                                                                                                                            'Datei '
                                                                                                                                                                                                            'und '
                                                                                                                                                                                                            'versuche '
                                                                                                                                                                                                            'es '
                                                                                                                                                                                                            'erneut. '
                                                                                                                                                                                                            'Vorhandene '
                                                                                                                                                                                                            'Daten '
                                                                                                                                                                                                            'bleiben '
                                                                                                                                                                                                            'erhalten.',
 'Components for your current collection appear first. Other emulators are optional.': 'Komponenten für '
                                                                                       'deine aktuelle '
                                                                                       'Sammlung stehen '
                                                                                       'zuerst. Andere '
                                                                                       'Emulatoren sind '
                                                                                       'optional.',
 'Console language': 'Konsolensprache',
 'Console settings: language {language}, region {region}, video {video}': 'Konsoleneinstellungen: Sprache '
                                                                          '{language}, Region {region}, '
                                                                          'Video {video}',
 'Create default EEPROM with Xemu': 'Standard-EEPROM mit Xemu erzeugen',
 'Desktop integration': 'Desktop-Integration',
 'Desktop integration is available from the installed application or AppImage. You can continue setup here.': 'Die '
                                                                                                              'Desktop-Integration '
                                                                                                              'steht '
                                                                                                              'in '
                                                                                                              'der '
                                                                                                              'installierten '
                                                                                                              'Anwendung '
                                                                                                              'oder '
                                                                                                              'im '
                                                                                                              'AppImage '
                                                                                                              'bereit. '
                                                                                                              'Du '
                                                                                                              'kannst '
                                                                                                              'die '
                                                                                                              'Einrichtung '
                                                                                                              'hier '
                                                                                                              'fortsetzen.',
 'Desktop integration needs attention': 'Desktop-Integration prüfen',
 'Desktop shortcut': 'Desktop-Verknüpfung',
 "Download PS3UPDAT.PUP from the official PlayStation support page and install it with RPCS3? Firmware is subject to Sony's terms. Embercade does not distribute it. Existing firmware is preserved.": 'PS3UPDAT.PUP '
                                                                                                                                                                                                       'von '
                                                                                                                                                                                                       'der '
                                                                                                                                                                                                       'offiziellen '
                                                                                                                                                                                                       'PlayStation-Supportseite '
                                                                                                                                                                                                       'herunterladen '
                                                                                                                                                                                                       'und '
                                                                                                                                                                                                       'mit '
                                                                                                                                                                                                       'RPCS3 '
                                                                                                                                                                                                       'installieren? '
                                                                                                                                                                                                       'Es '
                                                                                                                                                                                                       'gelten '
                                                                                                                                                                                                       'die '
                                                                                                                                                                                                       'Bedingungen '
                                                                                                                                                                                                       'von '
                                                                                                                                                                                                       'Sony. '
                                                                                                                                                                                                       'Embercade '
                                                                                                                                                                                                       'liefert '
                                                                                                                                                                                                       'keine '
                                                                                                                                                                                                       'Firmware '
                                                                                                                                                                                                       'mit. '
                                                                                                                                                                                                       'Vorhandene '
                                                                                                                                                                                                       'Firmware '
                                                                                                                                                                                                       'bleibt '
                                                                                                                                                                                                       'erhalten.',
 'Download and install official firmware': 'Offizielle Firmware laden und installieren',
 'Download official PS3 firmware?': 'Offizielle PS3-Firmware herunterladen?',
 'Embercade uses its own Xbox EEPROM. Your normal Xemu profile stays separate. Close Xemu before changing these settings.': 'Embercade '
                                                                                                                            'verwendet '
                                                                                                                            'eine '
                                                                                                                            'eigene '
                                                                                                                            'Xbox-EEPROM. '
                                                                                                                            'Dein '
                                                                                                                            'normales '
                                                                                                                            'Xemu-Profil '
                                                                                                                            'bleibt '
                                                                                                                            'getrennt. '
                                                                                                                            'Schließe '
                                                                                                                            'Xemu '
                                                                                                                            'vor '
                                                                                                                            'Änderungen '
                                                                                                                            'an '
                                                                                                                            'diesen '
                                                                                                                            'Einstellungen.',
 'English': 'Englisch',
 'Error': 'Fehler',
 'Europe': 'Europa',
 'Existing firmware is preserved. Close RPCS3 when its installation has finished to return here.': 'Vorhandene '
                                                                                                   'Firmware '
                                                                                                   'bleibt '
                                                                                                   'erhalten. '
                                                                                                   'Schließe '
                                                                                                   'RPCS3 '
                                                                                                   'nach der '
                                                                                                   'Installation, '
                                                                                                   'um '
                                                                                                   'hierher '
                                                                                                   'zurückzukehren.',
 'Game region': 'Spielregion',
 'Games and BIOS': 'Spiele und BIOS',
 'German': 'Deutsch',
 'Import EEPROM': 'EEPROM importieren',
 'Import EEPROM?': 'EEPROM importieren?',
 'Import existing installed firmware': 'Vorhandene installierte Firmware importieren',
 "Install official PS3 firmware in Embercade's isolated RPCS3 profile. You can also select your own PUP or skip this step.": 'Installiere '
                                                                                                                             'offizielle '
                                                                                                                             'PS3-Firmware '
                                                                                                                             'im '
                                                                                                                             'isolierten '
                                                                                                                             'RPCS3-Profil '
                                                                                                                             'von '
                                                                                                                             'Embercade. '
                                                                                                                             'Du '
                                                                                                                             'kannst '
                                                                                                                             'auch '
                                                                                                                             'eine '
                                                                                                                             'eigene '
                                                                                                                             'PUP-Datei '
                                                                                                                             'auswählen '
                                                                                                                             'oder '
                                                                                                                             'diesen '
                                                                                                                             'Schritt '
                                                                                                                             'überspringen.',
 'Install selected firmware': 'Ausgewählte Firmware installieren',
 'Install selected firmware?': 'Ausgewählte Firmware installieren?',
 'Japan': 'Japan',
 'Keep Embercade easy to find in Games, on your desktop or in Steam.': 'Finde Embercade bequem unter Spiele, '
                                                                       'auf deinem Desktop oder in Steam.',
 'Keep a stable local AppImage copy': 'Dauerhafte lokale AppImage-Kopie anlegen',
 'Keep current': 'Beibehalten',
 'NTSC-J': 'NTSC-J',
 'NTSC-M': 'NTSC-M',
 'North America': 'Nordamerika',
 'Optional': 'Optional',
 'Other': 'Andere',
 'PAL': 'PAL',
 "PS3 firmware is installed in Embercade's isolated profile.": 'PS3-Firmware ist im isolierten '
                                                               'Embercade-Profil installiert.',
 'PS3 setup needs attention': 'PS3-Einrichtung prüfen',
 'PS3UPDAT.PUP file': 'PS3UPDAT.PUP-Datei',
 'PlayStation 3': 'PlayStation 3',
 'PlayStation 3 firmware': 'PlayStation-3-Firmware',
 'RPCS3 will validate and install this PUP in a temporary Embercade profile. Only a successful installation is copied to your isolated profile. Existing firmware is preserved.': 'RPCS3 '
                                                                                                                                                                                  'prüft '
                                                                                                                                                                                  'und '
                                                                                                                                                                                  'installiert '
                                                                                                                                                                                  'diese '
                                                                                                                                                                                  'PUP '
                                                                                                                                                                                  'in '
                                                                                                                                                                                  'einem '
                                                                                                                                                                                  'temporären '
                                                                                                                                                                                  'Embercade-Profil. '
                                                                                                                                                                                  'Erst '
                                                                                                                                                                                  'eine '
                                                                                                                                                                                  'erfolgreiche '
                                                                                                                                                                                  'Installation '
                                                                                                                                                                                  'wird '
                                                                                                                                                                                  'in '
                                                                                                                                                                                  'dein '
                                                                                                                                                                                  'isoliertes '
                                                                                                                                                                                  'Profil '
                                                                                                                                                                                  'übernommen. '
                                                                                                                                                                                  'Vorhandene '
                                                                                                                                                                                  'Firmware '
                                                                                                                                                                                  'bleibt '
                                                                                                                                                                                  'erhalten.',
 'Ready': 'Bereit',
 'Refresh checks': 'Prüfung aktualisieren',
 'Save console settings': 'Konsoleneinstellungen speichern',
 'Save console settings?': 'Konsoleneinstellungen speichern?',
 'Select a valid 256-byte EEPROM file first.': 'Wähle zuerst eine gültige EEPROM-Datei mit 256 Byte.',
 'Select your PS3UPDAT.PUP file first.': 'Wähle zuerst deine PS3UPDAT.PUP-Datei.',
 'Setup required': 'Einrichtung erforderlich',
 'Show details': 'Details anzeigen',
 'System checks': 'Systemprüfung',
 'Use this file': 'Diese Datei verwenden',
 'Video standard': 'Videostandard',
 'Xbox': 'Xbox',
 'Xbox EEPROM validated and saved. Any replaced EEPROM has a backup beside it.': 'Xbox-EEPROM geprüft und '
                                                                                 'gespeichert. Jede ersetzte '
                                                                                 'EEPROM wurde im selben '
                                                                                 'Ordner gesichert.',
 'Xbox console settings': 'Xbox-Konsoleneinstellungen',
 'Xbox setup needs attention': 'Xbox-Einrichtung prüfen',
 'Your EEPROM file (optional)': 'Deine EEPROM-Datei (optional)',
 'Your existing Embercade EEPROM will be backed up before replacement. The selected source file stays unchanged.': 'Deine '
                                                                                                                   'vorhandene '
                                                                                                                   'Embercade-EEPROM '
                                                                                                                   'wird '
                                                                                                                   'vor '
                                                                                                                   'dem '
                                                                                                                   'Ersetzen '
                                                                                                                   'gesichert. '
                                                                                                                   'Die '
                                                                                                                   'ausgewählte '
                                                                                                                   'Quelldatei '
                                                                                                                   'bleibt '
                                                                                                                   'unverändert.',
 'Your setup checks passed. Start Embercade to check each game and its BIOS requirements.': 'Die '
                                                                                            'Einrichtungsprüfungen '
                                                                                            'sind bestanden. '
                                                                                            'Starte '
                                                                                            'Embercade, um '
                                                                                            'jedes Spiel und '
                                                                                            'seine '
                                                                                            'BIOS-Anforderungen '
                                                                                            'zu prüfen.',
 '{component}: {status}': '{component}: {status}'})
GERMAN.update({
    "Application runtime": "Anwendungs-Laufzeit",
    "ELF inspection": "Laufzeit- und ABI-Prüfung",
    "BIOS verification": "BIOS-Prüfung",
    "PSP assets": "PSP-Systemdateien",
    "Xbox language and region are stored in Embercade's own EEPROM. You can import or edit it on the Xbox page.": "Xbox-Sprache und Region liegen in Embercades eigener EEPROM. Du kannst sie im Xbox-Schritt importieren oder bearbeiten.",
})

GERMAN.update({
'Choose a default EEPROM, import your own, or edit console settings. Settings edits preserve console identity and HDD keys.': 'Erzeuge eine Standard-EEPROM, importiere deine eigene Datei oder bearbeite die Konsoleneinstellungen. Bei Einstellungsänderungen bleiben Konsolenidentität und Festplattenschlüssel erhalten.',
'Import replaces the whole EEPROM, including its console identity and HDD key. Your existing EEPROM is backed up; the HDD image and selected source file stay unchanged.': 'Ein Import ersetzt die gesamte EEPROM einschließlich Konsolenidentität und Festplattenschlüssel. Deine vorhandene EEPROM wird gesichert; das Festplattenabbild und die ausgewählte Quelldatei bleiben unverändert.',
})

GERMAN.update({
    'Adjust the controller driver?':
        'Controller-Treiber anpassen?',
    'Adjusting the driver and reconnecting controllers…':
        'Treiber wird angepasst und Controller werden neu verbunden…',
    'Administrator authentication is unavailable or failed. Try another hotkey or retry in your desktop session.':
        'Die Administrator-Bestätigung ist nicht verfügbar oder fehlgeschlagen. Wähle einen anderen Hotkey oder versuche es in deiner Desktop-Sitzung erneut.',
    'Administrator authentication was cancelled. No driver change was requested.':
        'Die Administrator-Bestätigung wurde abgebrochen. Es wurde keine Treiberänderung angefordert.',
    'Your existing system settings are preserved. Choose another hotkey or check the driver settings.':
        'Deine vorhandenen Systemeinstellungen bleiben erhalten. Wähle einen anderen Hotkey oder prüfe die Treibereinstellungen.',
    'Another driver adjustment is running. Wait for it to finish, then refresh the check.':
        'Eine andere Treiberanpassung läuft bereits. Warte auf deren Abschluss und aktualisiere danach die Prüfung.',
    'Back/Select + Start':
        'Back/Select + Start',
    'Press Hotkey + Start to exit a game. Change the hotkey in the library under Controller & Bluetooth Settings → Hotkeys.':
        'Mit Hotkey + Start beendest du ein Spiel. Ändere die Belegung in der Bibliothek unter Controller & Bluetooth Einstellungen → Hotkeys.',
    'Combination detected. Release all buttons to finish.':
        'Kombination erkannt. Lass zum Abschluss alle Tasten los.',
    'Controller test':
        'Controller-Test',
    'Controller: {name}':
        'Controller: {name}',
    'Enable Guide + Start compatibility…':
        'Kompatibilität für Guide + Start herstellen…',
    'Exit combination unavailable':
        'Tastenkombination nicht verfügbar',
    'This controller needs two different buttons for Hotkey and Start. Check the controller settings in the library.':
        'Dieser Controller benötigt zwei verschiedene Tasten für Hotkey und Start. Prüfe die Controller-Einstellungen in der Bibliothek.',
    'Paddle {number}':
        'Paddle {number}',
    'Button {number}':
        'Taste {number}',
    'No profile yet. This only tests the buttons. Set your hotkey in the library.':
        'Noch kein Profil vorhanden. Hier prüfst du nur die Tasten. Den Hotkey wählst du in der Bibliothek.',
    'Exit combination detected and released.':
        'Exit-Kombination erkannt und alle Tasten losgelassen.',
    'Exit combination not detected':
        'Exit-Kombination nicht erkannt',
    'Guide + Start':
        'Guide + Start',
    'Hold {shortcut} together for a moment.':
        'Halte {shortcut} einen Moment gleichzeitig gedrückt.',
    'Keep holding both buttons…':
        'Halte beide Tasten noch kurz gedrückt…',
    'No controller connected. Switch it on to continue.':
        'Kein Controller verbunden. Schalte ihn ein, um fortzufahren.',
    'No sustained combination was detected within 30 seconds. Reconnect the controller or check the hotkey in the controller settings.':
        'Innerhalb von 30 Sekunden wurde keine gehaltene Tastenkombination erkannt. Verbinde den Controller neu oder prüfe den Hotkey in den Controller-Einstellungen.',
    'Possible hotkey conflict: xpadneo can intercept the Guide button.':
        'Möglicher Hotkey-Konflikt: xpadneo kann die Guide-Taste abfangen.',
    'Refresh controller check':
        'Controller-Prüfung aktualisieren',
    'Release all controller buttons to begin.':
        'Lass zum Start alle Controller-Tasten los.',
    "Restore the xpadneo setting saved before Embercade's adjustment? All affected connected controllers will briefly disconnect first, then reconnect. Guide-based special functions may return and Guide + Start may stop working. Administrator authentication is required. Close running games first.":
        'Die vor Embercades Anpassung gespeicherte xpadneo-Einstellung wiederherstellen? Alle betroffenen verbundenen Controller werden zuerst kurz getrennt und danach neu verbunden. Guide-Sonderfunktionen können wieder aktiv werden und Guide + Start kann dadurch ausfallen. Eine Administrator-Bestätigung ist nötig. Schließe vorher laufende Spiele.',
    'Test exit combination':
        'Exit-Kombination testen',
    'The affected controllers could not all be safely identified or disconnected. The driver was not changed. Reconnect them and retry, or choose another hotkey.':
        'Nicht alle betroffenen Controller konnten sicher erkannt oder getrennt werden. Der Treiber wurde nicht geändert. Verbinde sie neu und versuche es erneut oder wähle einen anderen Hotkey.',
    'The driver adjustment did not finish reliably. Refresh the check, switch affected controllers off and on, and retry.':
        'Die Treiberanpassung konnte nicht zuverlässig abgeschlossen werden. Aktualisiere die Prüfung, schalte betroffene Controller aus und wieder ein und versuche es erneut.',
    'The driver adjustment is active. Controllers were safely reconnected. Test the exit combination now.':
        'Die Treiberanpassung ist aktiv. Die Controller wurden sicher neu verbunden. Teste jetzt die Exit-Kombination.',
    'The driver setting changed, but a controller has not reconnected. Switch affected controllers off and on, refresh the check and run the live test. Do not assume the exit shortcut works yet.':
        'Die Treibereinstellung wurde geändert, aber ein Controller ist noch nicht wieder verbunden. Schalte betroffene Controller aus und wieder ein, aktualisiere die Prüfung und starte den Live-Test. Die Exit-Kombination ist noch nicht bestätigt.',
    'The exit combination has not been tested in this session.':
        'Die Exit-Kombination wurde in dieser Sitzung noch nicht getestet.',
    'The previous driver setting was restored. Test your selected exit combination again.':
        'Die vorherige Treibereinstellung wurde wiederhergestellt. Teste deine gewählte Exit-Kombination erneut.',
    'The required driver or Bluetooth service is unavailable. Refresh the check after connecting your controller, or choose another hotkey.':
        'Der benötigte Treiber oder Bluetooth-Dienst ist nicht verfügbar. Verbinde deinen Controller und aktualisiere die Prüfung oder wähle einen anderen Hotkey.',
    'The test checks the controller shown in the dialog. Then test exiting a real game from Player 1.':
        'Der Test prüft den im Dialog angezeigten Controller. Teste danach als Spieler 1 das Beenden eines echten Spiels.',
    'The xpadneo Guide special mode is disabled.':
        'Der xpadneo-Sondermodus für Guide ist deaktiviert.',
    "This changes a system-wide xpadneo setting for all controllers using that driver. Guide-based mouse and profile switching will be disabled. All affected connected controllers will briefly disconnect before the change, clearing virtual mouse buttons, and then reconnect. Close running games first. Administrator authentication is required. You can undo Embercade's change here. Continue?":
        'Dies ändert eine systemweite xpadneo-Einstellung für alle Controller mit diesem Treiber. Maus- und Profilumschaltung über Guide werden deaktiviert. Alle betroffenen verbundenen Controller werden vor der Änderung kurz getrennt, damit virtuelle Maustasten freigegeben werden, und danach neu verbunden. Schließe vorher laufende Spiele. Die Änderung benötigt eine Administrator-Bestätigung und kann hier rückgängig gemacht werden. Fortfahren?',
    "Undo Embercade's driver adjustment…":
        'Embercades Treiberanpassung rückgängig machen…',
    'If Guide does not work, choose another hotkey in the controller settings.':
        'Falls Guide nicht funktioniert, wähle in den Controller-Einstellungen einen anderen Hotkey.',
    '{name} · Bluetooth · xpadneo':
        '{name} · Bluetooth · xpadneo',
})

GERMAN.update({
    "Existing system settings are preserved. Only changes recorded by this installer can be undone here.":
        "Vorhandene Systemeinstellungen bleiben erhalten. Hier können nur Änderungen dieses Installers rückgängig gemacht werden.",
    'Automatic driver adjustment is unavailable.':
        'Die automatische Treiberanpassung ist nicht verfügbar.',
})

GERMAN.update({
    "A previous driver adjustment is incomplete. Undo it before trying again.":
        "Eine vorherige Treiberanpassung ist unvollständig. Mache sie rückgängig, bevor du es erneut versuchst.",
    "A controller has not reconnected. Switch affected controllers off and on, refresh the driver check and run the live test. Do not assume the driver adjustment or exit shortcut is ready yet.":
        "Ein Controller ist noch nicht wieder verbunden. Schalte betroffene Controller aus und wieder ein, aktualisiere die Treiberprüfung und starte den Live-Test. Treiberanpassung und Exit-Kombination sind noch nicht als bereit bestätigt.",
})

GERMAN.update({
    "Set up update starter": "Update-Starter einrichten",
    "Set up update starter?": "Update-Starter einrichten?",
    "Switch Steam shortcut": "Steam-Verknüpfung umstellen",
    "Switch Steam shortcut?": "Steam-Verknüpfung umstellen?",
    "Set this up once so Embercade can install updates on your chosen schedule.":
        "Einmal einrichten, damit Embercade Updates nach deinem Zeitplan installieren kann.",
    "For manual setup, select the options below and choose Continue.":
        "Für die manuelle Einrichtung wähle unten deine Optionen und dann „Weiter“.",
    "Previous target\n{old}\n\nUpdate starter\n{launcher}":
        "Bisheriges Ziel\n{old}\n\nUpdate-Starter\n{launcher}",
    "Use the update starter for Embercade {version} in the Games menu and existing desktop shortcuts? "
    "Embercade will back up the previous installation and keep your update schedule.":
        "Im Spielemenü und für bestehende Desktop-Verknüpfungen den Update-Starter für Embercade {version} verwenden? "
        "Embercade sichert die bisherige Installation. Dein Update-Zeitplan bleibt erhalten.",
    "You can decide separately whether to switch the Steam shortcut.":
        "Ob du auch die Steam-Verknüpfung umstellen möchtest, entscheidest du im nächsten Schritt.",
    "Point the existing Embercade shortcut in Steam at the update starter? "
    "Your Steam AppID and artwork will stay the same.":
        "Die vorhandene Embercade-Verknüpfung in Steam auf den Update-Starter umstellen? "
        "Deine Steam-AppID und dein Artwork bleiben erhalten.",
    "Steam is running. Close it completely before switching the Steam shortcut. You can do this later.":
        "Steam läuft. Beende Steam vollständig, bevor du die Verknüpfung umstellst. Das geht auch später.",
    "Steam still uses the previous shortcut. You can switch it now or later in Setup.":
        "Steam verwendet noch die bisherige Verknüpfung. Du kannst sie jetzt oder später im Assistenten umstellen.",
    "Embercade could not switch the Steam shortcut. Close Steam completely and try again.":
        "Embercade konnte die Steam-Verknüpfung nicht umstellen. Beende Steam vollständig und versuche es erneut.",
    "No matching Steam shortcut was found. Check the target in Steam.":
        "Keine passende Steam-Verknüpfung gefunden. Prüfe das Ziel in Steam.",
    "The update starter is set up for Embercade {version}.":
        "Der Update-Starter für Embercade {version} ist eingerichtet.",
    "Start Embercade with the update starter\n{launcher}":
        "Embercade über den Update-Starter starten\n{launcher}",
    "Steam now uses the update starter. Your AppID and artwork are unchanged.":
        "Steam verwendet jetzt den Update-Starter. Deine AppID und dein Artwork sind unverändert.",
    "Steam shortcut backup\n{path}": "Sicherung der Steam-Verknüpfungen\n{path}",
    "Embercade could not verify your previous installation. Check the Games menu shortcut and the original installation files before trying again.":
        "Embercade konnte die bisherige Installation nicht verifizieren. Prüfe die Verknüpfung im Spielemenü und die ursprünglichen Installationsdateien.",
    "Open the official Embercade AppImage from GitHub to set up the update starter.":
        "Öffne die offizielle Embercade-AppImage von GitHub, um den Update-Starter einzurichten.",
})

GERMAN.update({
    "Update local AppImage": "Lokale AppImage aktualisieren",
    "Use this AppImage to install Embercade {version} for the Games menu. Steam shortcuts and update preferences stay unchanged.":
        "Installiere Embercade {version} aus dieser AppImage für das Spielemenü. Steam-Verknüpfungen und Update-Einstellungen bleiben unverändert.",
    "A newer version of Embercade is already installed. Open it from the Games menu or choose a newer AppImage.":
        "Eine neuere Version von Embercade ist bereits installiert. Öffne sie über das Spielemenü oder wähle eine neuere AppImage.",
    "Close Embercade and all running games. Then open the new AppImage and try again.":
        "Beende Embercade und alle laufenden Spiele. Öffne danach die neue AppImage und versuche es erneut.",
    "Embercade could not verify the previous AppImage. Check which file the Games menu opens before trying again.":
        "Embercade konnte die bisherige AppImage nicht verifizieren. Prüfe vor dem nächsten Versuch, welche Datei das Spielemenü öffnet.",
    "This installation needs the update starter. Download the official Embercade AppImage from GitHub and try again.":
        "Diese Installation benötigt den Update-Starter. Lade die offizielle Embercade-AppImage von GitHub herunter und versuche es erneut.",
    "Check the selected folders, file permissions and free space. Files changed outside Embercade are protected.":
        "Prüfe die gewählten Ordner, die Dateirechte und den freien Speicherplatz. Außerhalb von Embercade geänderte Dateien bleiben geschützt.",
    "The installation result could not be confirmed. Check the installed version before trying again.":
        "Das Ergebnis der Installation konnte nicht bestätigt werden. Prüfe die installierte Version vor einem erneuten Versuch.",
    "Classic installation preserved": "Klassische Installation beibehalten",
    "Replace the previous AppImage?": "Bisherige AppImage ersetzen?",
    "Replace this file with Embercade {version}?\n{path}\n\nBefore replacing the file, Embercade will save a backup.":
        "Diese Datei durch Embercade {version} ersetzen?\n{path}\n\nVor dem Austausch sichert Embercade die bisherige Datei.",
    "Updated to Embercade {version}.": "Embercade wurde auf Version {version} aktualisiert.",
    "Installed Embercade {version}.": "Embercade {version} wurde installiert.",
    "Embercade {version} is already installed here.": "Embercade {version} ist hier bereits installiert.",
    "The classic installation is protected. The AppImage was not installed.":
        "Die klassische Installation ist geschützt. Die AppImage wurde nicht installiert.",
    "Backup folder\n{path}": "Sicherungsordner\n{path}",
    "Steam still points to a different file. Close Steam completely and update the shortcut in Desktop integration.":
        "Steam verweist noch auf eine andere Datei. Beende Steam vollständig und aktualisiere die Verknüpfung unter „Desktop-Integration“.",
    "The Embercade shortcut is unclear. Review the entries and their targets in Steam.":
        "Die Embercade-Verknüpfung ist nicht eindeutig. Prüfe die Einträge und ihre Ziele in Steam.",
    "Embercade could not read the Steam shortcuts. Check the target in Steam.":
        "Embercade konnte die Steam-Verknüpfungen nicht lesen. Prüfe das Ziel in Steam.",
})

GERMAN.update({
    "Software Updates": "Software-Updates",
    "How should Embercade handle new stable releases from GitHub?":
        "Wie soll Embercade mit neuen stabilen Versionen auf GitHub umgehen?",
    "Notify me only": "Nur benachrichtigen",
    "Check daily. I decide when to download and install.":
        "Täglich prüfen. Ich entscheide, wann ich Updates herunterlade und installiere.",
    "Download automatically": "Automatisch herunterladen",
    "Check daily and download in the background. Ask before installing.":
        "Täglich prüfen und im Hintergrund herunterladen. Vor der Installation nachfragen.",
    "Install automatically on exit": "Beim Beenden automatisch installieren",
    "Check daily and download in the background. Install when I close Embercade.":
        "Täglich prüfen und im Hintergrund herunterladen. Beim Beenden von Embercade installieren.",
    "Manual": "Manuell",
    "Only contact GitHub when I check for updates.":
        "Ich starte die Suche nach Updates auf GitHub selbst.",
    "Keep my custom settings": "Eigene Einstellungen beibehalten",
    "Use the schedule I chose in Embercade.":
        "Meine Auswahl aus den Embercade-Einstellungen übernehmen.",
    "Automatic updates require a managed local copy of the official AppImage. Other installations can only check for updates.":
        "Automatische Updates erfordern eine verwaltete lokale Kopie der offiziellen AppImage. Andere Installationen können nur nach Updates suchen.",
    "Change this anytime under Updates & Downloads → Embercade.":
        "Du kannst deine Auswahl jederzeit unter „Updates & Downloads → Embercade“ ändern.",
    "Could not save your update settings. Check the folder permissions and try again.":
        "Die Update-Einstellungen konnten nicht gespeichert werden. Prüfe die Ordnerrechte und versuche es erneut.",
})


GERMAN.update({
    "↑/↓ Select · A Open · ← Parent · X Use · Y Hidden files · B Cancel":
        "↑/↓ Auswahl · A Öffnen · ← Überordner · X Übernehmen · Y Versteckte Dateien · B Abbrechen",
    "Save and return": "Speichern und zurück",
    "↑/↓ Select  ·  A Change selection  ·  B Back": "↑/↓ Auswählen  ·  A Auswahl ändern  ·  B Zurück",
    "↑/↓ Select  ·  A Confirm  ·  B Back": "↑/↓ Auswählen  ·  A Bestätigen  ·  B Zurück",
    "Emulator programs": "Emulator-Programme",
    "Choose installed programs": "Installierte Programme auswählen",
    "Install missing software": "Fehlende Software installieren",
    "RetroArch cores": "RetroArch-Kerne",
    "RetroArch cores folder": "Ordner mit RetroArch-Kernen",
    "Xbox 360 · Xenia Edge": "Xbox 360 · Xenia Edge",
    "Xbox 360 · Xenia Canary": "Xbox 360 · Xenia Canary",
    "Xenia Canary AppImage": "Xenia-Canary-AppImage",
    "Backup failed. Check the backup folder and free space.":
        "Sicherung fehlgeschlagen. Prüfe den Sicherungsordner und den freien Speicherplatz.",
    "Xbox 360 and PlayStation 4 (optional)": "Xbox 360 und PlayStation 4 (optional)",
    "Xenia Edge AppImage folder (optional)": "Ordner mit der Xenia-Edge-AppImage (optional)",
    "Xenia Canary AppImage (optional)": "Xenia-Canary-AppImage (optional)",
    "Xenia Canary: {path}": "Xenia Canary: {path}",
    "Choose your own AppImages or skip these fields. Embercade keeps your originals.":
        "Wähle deine AppImages aus oder überspringe diese Felder. Deine Originaldateien bleiben erhalten.",
    "Edge and Canary share Xbox 360 saves. Change your choice in the Xbox 360 settings or for a single game.":
        "Edge und Canary nutzen dieselben Xbox-360-Spielstände. Du kannst den Emulator für die Xbox 360 oder für ein einzelnes Spiel ändern.",
    "Check Xenia Canary file": "Xenia-Canary-Datei prüfen",
    "Select the Linux AppImage for Xenia Canary or clear the field to skip it.":
        "Wähle die Linux-AppImage von Xenia Canary oder leere das Feld, um diesen Schritt zu überspringen.",
    "Use this emulator file?": "Diese Emulator-Datei verwenden?",
    "Only continue if you trust this file. If it replaces a managed copy, you can restore the old version in Updates & Downloads.":
        "Fahre nur fort, wenn du der Datei vertraust. Eine ersetzte Kopie kannst du unter „Updates & Downloads“ wiederherstellen.",
    "Select a trusted AppImage. Embercade keeps a backup when you replace the installed copy.":
        "Wähle eine vertrauenswürdige AppImage. Beim Austausch sichert Embercade die bisherige Version.",
    "You can also select the official Linux SDL ZIP file.": "Du kannst auch die offizielle Linux-SDL-ZIP-Datei auswählen.",
    "Close the game, library and emulator settings before updating.":
        "Schließe vor dem Update das Spiel, die Bibliothek und die Emulator-Einstellungen.",
    "Xenia Edge AppImage": "Xenia-Edge-AppImage",
    "shadPS4 AppImage": "shadPS4-AppImage",
    "PSP system files": "PSP-Systemdateien",
    "PPSSPP assets folder": "Ordner mit PPSSPP-Assets",
    "Xbox system files": "Xbox-Systemdateien",
    "Choose trusted programs already installed on this device. Reset a selection to use automatic detection.":
        "Wähle vertrauenswürdige Programme auf diesem Gerät. Mit „Automatisch“ setzt du die Auswahl zurück.",
    "Automatic": "Automatisch",
    "Automatic · {path}": "Automatisch · {path}",
    "Select the folder containing your trusted *_libretro.so files. Existing cores are kept.":
        "Wähle den Ordner mit deinen vertrauenswürdigen *_libretro.so-Dateien. Vorhandene Kerne bleiben erhalten.",
    "Select a trusted AppImage. Embercade verifies the file format and saves its own copy. Existing copies are kept.":
        "Wähle eine vertrauenswürdige AppImage. Embercade prüft das Dateiformat und speichert eine eigene Kopie. Bestehende Kopien bleiben erhalten.",
    "Apply these settings?": "Einstellungen übernehmen?",
    "Embercade will use the selected programs to start games. Only continue if you trust these files.":
        "Embercade nutzt die gewählten Programme für den Spielstart. Fahre nur fort, wenn du diesen Dateien vertraust.",
    "Copy missing Xbox files into Embercade? Existing working files and your sources will be kept.":
        "Fehlende Xbox-Dateien in Embercade kopieren? Bestehende Arbeitskopien und deine Quelldateien bleiben erhalten.",
    "Check the selected files, folder permissions and available space. Completed imports can be reused.":
        "Prüfe die ausgewählten Dateien, die Ordnerrechte und den freien Speicherplatz. Bereits importierte Dateien kannst du weiterverwenden.",
    "Imported {new} · Already present {present} · Skipped {skipped}":
        "Importiert {new} · Bereits vorhanden {present} · Übersprungen {skipped}",
    "Create the missing EEPROM in Embercade's Xbox profile? Existing files are kept.":
        "Fehlendes EEPROM im Xbox-Profil von Embercade erstellen? Vorhandene Dateien bleiben erhalten.",
    "Settings changed while this page was open. Reopen it and try again.":
        "Die Einstellungen haben sich zwischenzeitlich geändert. Öffne diese Seite erneut und versuche es noch einmal.",
    "Select an existing file or folder first.": "Wähle zuerst eine vorhandene Datei oder einen Ordner.",
    "A saved folder is unavailable. Reconnect your drive or choose another folder, then save.":
        "Ein gespeicherter Ordner ist nicht verfügbar. Verbinde das Laufwerk erneut oder wähle einen anderen Ordner und speichere die Auswahl.",
    "A launch setting overrides this folder. Change that setting first.":
        "Eine Starteinstellung gibt diesen Ordner vor. Ändere zuerst diese Einstellung.",
    "Choose a readable, executable program with an absolute path.":
        "Wähle ein lesbares und ausführbares Programm mit vollständigem Pfad.",
    "An explicit executable takes priority. The current program has been kept.":
        "Ein fest vorgegebenes Programm hat Vorrang. Das aktuelle Programm bleibt ausgewählt.",
    "Select the emulator's AppImage file.": "Wähle die AppImage-Datei des Emulators.",
    "Another AppImage is already stored. Embercade kept it and did not replace any files.":
        "Eine andere AppImage ist bereits gespeichert. Embercade hat sie beibehalten und keine Dateien ersetzt.",
    "Embercade could not verify this AppImage. Select the matching emulator file.":
        "Embercade konnte die AppImage nicht bestätigen. Wähle die passende Emulator-Datei.",
    "No matching RetroArch cores could be imported. Existing files were kept.":
        "Es konnten keine passenden RetroArch-Kerne importiert werden. Vorhandene Dateien bleiben erhalten.",
    "Choose readable folders outside Embercade's writable directories.":
        "Wähle lesbare Ordner außerhalb der Verzeichnisse, in denen Embercade Daten speichert.",
})


GERMAN.update({
    "Backups": "Datensicherung",
    "Saves and settings": "Spielstände und Einstellungen",
    "Emulator settings": "Emulator-Einstellungen",
    "Saved games": "Spielstände",
    "Game backup": "Spielsicherung",
    "Back up this game": "Spielstand sichern",
    "Last changed · {date} · {size}": "Zuletzt geändert · {date} · {size}",
    "No matching save yet.": "Noch kein passender Spielstand vorhanden.",
    "No backups for this game yet.": "Noch keine Sicherungen für dieses Spiel.",
    "Some backups could not be read. Check your backup drive.":
        "Einige Sicherungen sind nicht lesbar. Prüfe das Sicherungslaufwerk.",
    "This save cannot be matched safely. Check for duplicate game names or use Backups.":
        "Der Spielstand lässt sich nicht eindeutig zuordnen. Prüfe doppelte Spielnamen oder öffne die Datensicherung.",
    "Restore this game's save?": "Diesen Spielstand wiederherstellen?",
    "Only this game's matching save files will be replaced. Embercade will back up the current files first.":
        "Nur die passenden Spielstände dieses Spiels werden ersetzt. Embercade sichert vorher die aktuellen Dateien.",
    "Manual backup": "Manuelle Sicherung",
    "Scheduled": "Zeitgesteuert",
    "Before core updates": "Vor Core-Updates",
    "Daily": "Täglich",
    "Weekly": "Wöchentlich",
    "Automatic save backups · {schedule}": "Spielstände automatisch sichern · {schedule}",
    "Daily and weekly backups run on normal exit when due. Only changed saves are copied.":
        "Tägliche und wöchentliche Sicherungen erfolgen beim regulären Beenden. Nur geänderte Spielstände werden kopiert.",
    "Scheduled backup failed. Check the drive and free space. Embercade will retry on exit.":
        "Geplante Sicherung fehlgeschlagen. Prüfe Laufwerk und freien Speicher. Beim Beenden versucht es Embercade erneut.",
    "Use a trusted folder outside your game and BIOS folders. Backups are unencrypted. To move automatic backups, copy the entire folder.":
        "Wähle einen vertrauenswürdigen Ordner außerhalb deiner Spiele- und BIOS-Ordner. Sicherungen sind unverschlüsselt. Kopiere beim Umzug automatischer Sicherungen den gesamten Ordner.",
    "Before switching": "Vor dem Wechsel",
    "Before update": "Vor dem Update",
    "Before restore": "Vor der Wiederherstellung",
    "Backup preferences could not be read. Check the options and save them again.":
        "Die Sicherungseinstellungen sind nicht lesbar. Prüfe die Optionen und speichere sie erneut.",
    "Choose what to back up.": "Was möchtest du sichern?",
    "Saves include both Xenia versions. Emulator settings include game choices. ROMs, BIOS folders and Embercade account files are excluded.":
        "Beide Xenia-Versionen nutzen dieselben Spielstände. Die Einstellungen enthalten auch die Emulatorwahl pro Spiel. ROMs, BIOS-Ordner und Embercade-Kontodateien bleiben außen vor.",
    "The backup folder is unavailable. Reconnect the drive or change the folder in Backup options.":
        "Sicherungsordner nicht erreichbar. Verbinde das Laufwerk erneut oder ändere den Ordner unter Sicherungsoptionen.",
    "Choose a backup to restore.": "Welche Sicherung möchtest du wiederherstellen?",
    "All backups": "Alle Sicherungen",
    "←  Filter  ·  {reason}  →": "←  Filter  ·  {reason}  →",
    "Before selective restore": "Vor der Teilwiederherstellung",
    "Choose a system, folder or save.": "System, Ordner oder Spielstand auswählen",
    "Restore entire backup": "Ganze Sicherung wiederherstellen",
    "Restore folder · {count} files": "Ordner wiederherstellen · {count} Dateien",
    "{name}  ·  {count} files  ·  {size}  ›": "{name}  ·  {count} Dateien  ·  {size}  ›",
    "Restore selected saves?": "Ausgewählte Spielstände wiederherstellen?",
    "Selected files · {count} · {size}": "Ausgewählte Dateien · {count} · {size}",
    "A memory card file may contain saves for several games.":
        "Eine Speicherkartendatei kann Spielstände mehrerer Spiele enthalten.",
    "No backups in this folder yet.": "In diesem Ordner gibt es noch keine Sicherungen.",
    "Latest backup · {info}": "Letzte Sicherung · {info}",
    "Create backup": "Sicherung erstellen",
    "Restore backup": "Sicherung wiederherstellen",
    "Backup options": "Sicherungsoptionen",
    "Before emulator updates · {status}": "Sicherung vor Emulator-Updates · {status}",
    "Enabled": "Ein",
    "Disabled": "Aus",
    "Backup folder · {folder}": "Sicherungsordner · {folder}",
    "Back up saves and settings before emulator updates": "Spielstände und Einstellungen vor Emulator-Updates sichern",
    "Keep {count} backups per type": "{count} Sicherungen pro Art behalten",
    "Storage location": "Speicherort",
    "Default Embercade folder": "Standardordner von Embercade",
    "Use default folder": "Standardordner verwenden",
    "Nothing to back up": "Nichts zu sichern",
    "This selection contains no eligible files yet.": "Für diese Auswahl gibt es noch keine Dateien.",
    "Backup verified": "Sicherung erstellt und geprüft",
    "Restore this backup?": "Diese Sicherung wiederherstellen?",
    "Embercade will first back up the current files, then replace matching files. Other files stay in place. Only restore trusted backups.":
        "Embercade sichert zuerst den aktuellen Stand. Danach werden gleichnamige Dateien ersetzt. Andere Dateien bleiben erhalten. Stelle nur vertrauenswürdige Sicherungen wieder her.",
    "Backup restored": "Sicherung wiederhergestellt",
    "Previous files saved · {info}": "Vorheriger Stand gesichert · {info}",
    "No previous files needed a safety copy.": "Es waren keine vorhandenen Dateien zu sichern.",
    "Backup action unavailable": "Datensicherung nicht möglich",
    "Close other games and settings. Check the backup folder, file permissions, available space and backup integrity.":
        "Schließe andere Spiele und Einstellungen. Prüfe den Sicherungsordner, die Dateirechte, den freien Speicherplatz und die Sicherungsdatei.",
})


GERMAN.update({
    "Install emulators": "Emulatoren installieren",
    "AppImage inspection": "AppImage-Prüfung",
    "Install the required system tools and libraries, then retry in Change Setup.":
        "Prüfe in „Host-Software“ die AppImage-Prüfung und die Systembibliotheken. Versuche es danach unter „Einrichtung ändern“ erneut.",
    "Xenia Edge: {path}": "Xenia Edge: {path}",
    "Download and install": "Herunterladen und installieren",
    "Check the GitHub version and download size before confirming.": "Vor dem Bestätigen siehst du die Version auf GitHub und die Downloadgröße.",
    "Download emulator AppImages": "Emulator-AppImages herunterladen",
    "Select GitHub downloads or use your own files. Review versions and sizes before installing.":
        "Wähle Downloads von GitHub oder eigene Dateien. Vor dem Download siehst du Versionen und Größen.",
    "Select a GitHub download or use your own file. You can also install later in Updates & Downloads.":
        "Wähle einen Download von GitHub oder eine eigene Datei. Unter „Updates & Downloads“ kannst du Emulatoren später installieren.",
    "Existing programs are kept. Manage them in Change Setup or Updates & Downloads.":
        "Vorhandene Programme bleiben erhalten. Du findest sie unter „Einrichtung ändern“ und „Updates & Downloads“.",
    "Already installed": "Bereits installiert",
    "Check in Change Setup": "Unter „Einrichtung ändern“ prüfen",
    "Own file": "Eigene Datei",
    "Use GitHub": "Zu GitHub wechseln",
    "Recommended": "Empfohlen",
    "Use own file": "Eigene Datei wählen",
    "Edge and Canary share your Xbox 360 profiles and saves.": "Edge und Canary nutzen dieselben Xbox 360-Profile und Spielstände.",
    "Install selected emulators": "Ausgewählte Emulatoren installieren",
    "Download RetroArch cores": "RetroArch-Cores herunterladen",
    "Check your games for missing cores. You can also include systems without games.":
        "Prüfe, welche Cores für deine Spiele fehlen. Du kannst auch Systeme ohne Spiele einbeziehen.",
    "Check missing cores on Libretro": "Fehlende Cores bei Libretro suchen",
    "Checking Libretro cores…": "Libretro-Cores werden geprüft…",
    "No missing cores suitable for download were found. Existing files and overrides are kept.":
        "Keine fehlenden Cores für den Download gefunden. Vorhandene Dateien und eigene Einstellungen bleiben erhalten.",
    "Libretro Nightlies are test builds. Select the missing cores to install. Existing files are kept.":
        "Libretro-Nightlys sind Testversionen. Wähle die fehlenden Cores aus. Vorhandene Dateien bleiben erhalten.",
    "Install missing cores": "Fehlende Cores installieren",
    "Include systems without games": "Systeme ohne Spiele einbeziehen",
    "No download available": "Kein Download verfügbar",
    "Download and install the selected Libretro test builds? ({count})":
        "Ausgewählte Libretro-Testversionen herunterladen und installieren? ({count})",
    "Installing and checking cores…": "Cores werden installiert und geprüft…",
    "More unsuccessful downloads · {count}": "Weitere fehlgeschlagene Downloads · {count}",
    "Installed and checked · {count}": "Installiert und geprüft · {count}",
    "Checking GitHub versions…": "Versionen auf GitHub abrufen…",
    "Total from GitHub · {size}": "Download von GitHub insgesamt · {size}",
    "Only install files you trust. Your originals are kept.": "Installiere nur Dateien, denen du vertraust. Deine Originaldateien bleiben erhalten.",
    "Install these emulators?": "Auswahl installieren?",
    "Check folder permissions and available disk space.": "Prüfe die Ordnerrechte und den freien Speicherplatz.",
    "Downloading and verifying…": "Herunterladen und prüfen…",
    "Installed": "Installiert",
    "Installed. Choose Canary in the Xbox 360 system options before playing.":
        "Installiert. Wähle vor dem Spielen in den Systemoptionen der Xbox 360 Canary aus.",
    "Check the file, permissions and free space.": "Prüfe die Datei, die Zugriffsrechte und den freien Speicherplatz.",
    "Installation complete": "Installation abgeschlossen",
    "Cancelling…": "Vorgang wird abgebrochen…",
    "GitHub is limiting requests. Try again later or use your own file.": "GitHub begrenzt gerade die Anfragen. Versuche es später erneut oder wähle eine eigene Datei.",
    "GitHub is unavailable. Check your connection, use your own file or try again later.": "GitHub ist nicht erreichbar. Prüfe deine Verbindung, wähle eine eigene Datei oder versuche es später erneut.",
    "The release or download could not be verified. No emulator was installed.": "Die Version oder die Datei konnte nicht geprüft werden. Es wurde kein Emulator installiert.",
    "Download unavailable": "Download nicht möglich"
})


GERMAN.update({
    "Where are your games?": "Wo sind deine Spiele?",
    "Home network": "Heimnetzwerk",
    "On this device or a USB drive": "Auf diesem Gerät oder einem USB-Laufwerk",
    "Choose a collection": "Spielesammlung auswählen",
    "Your setup": "Deine Einrichtung",
    "Copy missing Xbox files · {size}": "Fehlende Xbox-Dateien kopieren · {size}",
    "Application runtime": "Embercade-Laufzeitumgebung",
    "BIOS verification": "BIOS-Prüfung",
    "Customize": "Anpassen",
    "Setup details": "Details zur Einrichtung",
    "Other systems": "Weitere Systeme",
    "Games": "Spiele",
    "Add games later": "Spiele später hinzufügen",
    "Add games later in {path}": "Spiele kannst du später in {path} hinzufügen.",
    "All required checks passed.": "Alle erforderlichen Prüfungen bestanden.",
    "Cancelled": "Abgebrochen",
    "Check available downloads": "Verfügbare Downloads prüfen",
    "Check your Internet connection and try again.": "Prüfe deine Internetverbindung und versuche es erneut.",
    "Check your folders and reconnect the drive if needed. You can try again or choose another folder.": "Prüfe die Ordner und verbinde das Laufwerk bei Bedarf erneut. Du kannst es noch einmal versuchen oder einen anderen Ordner auswählen.",
    "Checking downloads…": "Downloads werden geprüft…",
    "Checking your collection…": "Deine Sammlung wird geprüft…",
    "Choose another folder": "Anderen Ordner auswählen",
    "Choose another program folder": "Weiteren Ordner mit Emulatoren oder Cores auswählen",
    "Choose one folder. Embercade will find your games and the programs they need.": "Wähle einen Ordner aus. Embercade sucht darin nach Spielen und den passenden Programmen.",
    "Choose the folder containing your systems, for example snes and megadrive.": "Wähle den Ordner aus, der deine Systemordner enthält, zum Beispiel snes und megadrive.",
    "Close the emulator and try again.": "Schließe den Emulator und versuche es erneut.",
    "Continue without downloads": "Ohne Downloads fortfahren",
    "Copy missing Xbox files and keep existing saves.": "Fehlende Xbox-Dateien kopieren und Spielstände behalten",
    "Copy {name} · {size} · {file}": "{name} kopieren · {size} · {file}",
    "Could not verify or install this item. Try again later.": "Prüfung oder Installation fehlgeschlagen. Versuche es später erneut.",
    "Details": "Details",
    "Download missing emulators and cores": "Fehlende Emulatoren und Cores herunterladen",
    "Downloads · {items}": "Downloads · {items}",
    "Find games and set up": "Spiele suchen und einrichten",
    "Free up space and try again.": "Gib Speicherplatz frei und versuche es erneut.",
    "Import cores for updates (recommended)": "Cores für Updates übernehmen (empfohlen)",
    "Import for updates · {count} cores · {size}": "Für Updates übernehmen · {count} Cores · {size}",
    "Install Embercade locally and add it to the Games menu.": "Embercade lokal installieren und ins Spielemenü aufnehmen",
    "Install required system software": "Benötigte Systemsoftware installieren",
    "Install with system approval · {packages}": "Mit Systemfreigabe installieren · {packages}",
    "Installed · {count}": "Installiert · {count}",
    "Libretro cores · {count}": "Libretro-Cores · {count}",
    "Libretro provides test builds. Their size is unknown until download.": "Libretro bietet Testversionen an. Die Größe ist erst beim Download bekannt.",
    "Looking for games and programs…": "Spiele und Programme werden gesucht…",
    "Manual setup": "Manuell einrichten",
    "Multiple local versions found. Choose one in manual setup.": "Mehrere Versionen gefunden. Wähle eine davon in der manuellen Einrichtung aus.",
    "Needs attention · {items}": "Noch offen · {items}",
    "No supported games found here. Choose a different folder or add games later.": "Hier wurden keine unterstützten Spiele gefunden. Wähle einen anderen Ordner oder füge Spiele später hinzu.",
    "On my home network (NAS)": "Im Heimnetzwerk (NAS)",
    "Only import programs you trust. See the sources under Details.": "Übernimm nur Programme, denen du vertraust. Unter „Details“ findest du die Quellen.",
    "Only part of this folder could be checked. Choose a more specific folder.": "Nur ein Teil des Ordners konnte geprüft werden. Wähle bei Bedarf einen Unterordner.",
    "Reconnect your drive or network folder, then try again.": "Verbinde dein Laufwerk oder den Netzwerkordner und versuche es erneut.",
    "Review choices": "Auswahl prüfen",
    "Set up and start": "Einrichten und starten",
    "Setting up Embercade…": "Embercade wird eingerichtet…",
    "Settings changed. Check your selection again.": "Die Einstellungen haben sich geändert. Prüfe deine Auswahl erneut.",
    "Some items need attention. You can set them up later.": "Einige Dinge fehlen noch. Du kannst sie später einrichten.",
    "Some programs are unavailable. See Details or continue with the rest.": "Einige Programme sind nicht verfügbar. Öffne „Details“ oder fahre mit den übrigen fort.",
    "Systems found · {count}   {systems}": "Gefundene Systeme · {count}   {systems}",
    "Try again": "Erneut versuchen",
    "Turn off to keep using external cores already found by RetroArch. Originals are preserved.": "Deaktivieren, um bereits erkannte externe Cores weiter zu verwenden. Die Originale bleiben erhalten.",
    "Use local emulator files": "Vorhandene Emulatoren verwenden",
    "Use the detected PSP system files.": "Gefundene PSP-Systemdateien verwenden",
    "Your games stay where they are. You can change every setting later.": "Deine Spiele bleiben an ihrem Speicherort. Du kannst alle Einstellungen später ändern.",
    "System software": "Systemsoftware",
    "Your system will install these packages and their dependencies after authorization.\n{packages}": "Nach deiner Freigabe installiert dein System diese Pakete und die dafür benötigte Software.\n{packages}"
})


def system_language(environment: Mapping[str, str] | None = None) -> str:
    env = os.environ if environment is None else environment
    locale = next((env[key] for key in ("LC_ALL", "LC_MESSAGES", "LANG") if env.get(key)), "en")
    return "de" if locale.split("_", 1)[0].split("-", 1)[0].lower() == "de" else "en"


class Translator:
    def __init__(self, language: str):
        if language not in SUPPORTED_LANGUAGES:
            raise ValueError("Unsupported installer language")
        self.language = language

    def __call__(self, message: str, **fields) -> str:
        text = GERMAN.get(message, message) if self.language == "de" else message
        return text.format(**fields) if fields else text


_NETWORK_DE = {
    "Opening the folder… Sign in if your computer asks.":
        "Ordner wird geöffnet… Melde dich an, wenn dein Computer danach fragt.",
    "You may need to reconnect this folder after signing in again.":
        "Nach der nächsten Anmeldung musst du diesen Ordner eventuell neu verbinden.",
    "Folder with your collection": "Ordner mit deiner Sammlung",
    "Enter a name such as NAS or NAS/Games. Leave out your username and password.":
        "Gib einen Namen wie NAS oder NAS/Spiele ein. Lass Benutzername und Passwort weg.",
    "Server or server/folder": "Server oder Server/Ordner",
    "Connect": "Verbinden",
    "Choose a shared folder on {server}.": "Wähle einen freigegebenen Ordner auf {server}.",
    "Folder · {name}": "Ordner · {name}",
    "Already connected": "Bereits verbunden",
    "Looking for network storage…": "Netzwerkspeicher werden gesucht…",
    "Connect only to a server you know.": "Verbinde dich nur mit einem Server, den du kennst.",
    "Server · {name}": "Server · {name}",
    "No server found. Check your home network or enter a name.":
        "Kein Server gefunden. Prüfe dein Heimnetz oder gib einen Namen ein.",
    "Enter a server name": "Servernamen eingeben",
    "Choose a connected folder": "Verbundenen Ordner auswählen",
    "Search again": "Erneut suchen",
    "Check the name. For example, enter NAS/Games.": "Prüfe den Namen. Gib zum Beispiel NAS/Spiele ein.",
    "Cannot open the folder. Try NAS/Games or connect it in your file manager first.":
        "Ordner nicht erreichbar. Probiere NAS/Spiele oder verbinde den Ordner zuerst im Dateimanager.",
}
GERMAN.update(_NETWORK_DE)
