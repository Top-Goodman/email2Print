# E2E-Ergebnis: baseline

Zeit: 2026-12-09 17:42:05

| # | Fall | Erwartet | Tatsächlich | OK | Abweichungen |
|---|---|---|---|---|---|
| s01 | Mail mit 1 PDF | 1 Bestätigung (gedruckt), 1 Ausdruck | 0 Bestätigung(en), 0 Ausdruck(e) | ❌ | 0 Bestätigung(en) statt 1; 0 Ausdruck(e) statt 1 |
| s02 | Mail mit 4 PDFs | genau 1 Sammelbestätigung, 4 Ausdrucke | 4 Bestätigung(en) [Your Print Job Confirmation: s02_doc1.pdf; Your Print Job Confirmation: s02_doc2.pdf; Your Print Job Confirmation: s02_doc3.pdf; Your Print Job Confirmation: s02_doc4.pdf], 4 Ausdruck(e) | ❌ | 4 Bestätigung(en) statt 1 |
| s03 | PDF + DOCX + JPG + .exe + .zip | 1 Bestätigung; PDF, DOCX (lesbar), JPG gedruckt; exe/zip übersprungen mit Grund | 3 Bestätigung(en) [Your Print Job Confirmation: s03_dokument.pdf; Print Job Failed; Your Print Job Confirmation: s03_foto.jpg], 1 Ausdruck(e) + 1 ohne Markierung, 1 Admin-Mail(s) | ❌ | 3 Bestätigung(en) statt 1; 2 Ausdrucke statt 3; DOCX nicht lesbar gedruckt; übersprungene Dateien nicht in der Bestätigung |
| s04 | Signaturbild inline (Content-ID) + PDF | 1 Bestätigung, nur das PDF gedruckt (Logo nicht) | 1 Bestätigung(en) [Your Print Job Confirmation: s04_rechnung.pdf], 1 Ausdruck(e) + 1 ohne Markierung | ❌ | 1 Bild-/sonstige Ausdrucke statt 0 |
| s05 | Mail ohne Anhang | Hinweis-Mail 'kein druckbarer Anhang', nichts gedruckt | 0 Bestätigung(en), 0 Ausdruck(e) | ❌ | 0 Bestätigung(en) statt 1 |
| s06 | Umlaute in Betreff (ISO-8859-1) und Dateiname (RFC 2231) | 1 Bestätigung mit korrekt dargestellten Umlauten, 1 Ausdruck | 0 Bestätigung(en), 0 Ausdruck(e) | ❌ | 0 Bestätigung(en) statt 1; 0 Ausdruck(e) statt 1; Umlaute in Bestätigung falsch/fehlend |
| s07 | Unbekannter Charset in Betreff und Dateiname | kein Absturz, 1 Bestätigung, 1 Ausdruck | 0 Bestätigung(en), 0 Ausdruck(e) | ❌ | 0 Bestätigung(en) statt 1; 0 Ausdruck(e) statt 1 |
| s08 | Nicht erlaubter Absender | nichts gedruckt, keine Mail an den Absender | 0 Bestätigung(en), 0 Ausdruck(e) | ✅ |  |
| s09 | Doppelte Zustellung (gleiche Message-ID) | kein zweiter Ausdruck | 0 Bestätigung(en), 1 Ausdruck(e) | ❌ | 1 Ausdruck(e) statt 0 |
| s10 | Drucker offline (Backend meldet offline, Queue stoppt) | keine Erfolgsmeldung; Status unbekannt/hängt nach Timeout | 1 Bestätigung(en) [Your Print Job Confirmation: s10_doc1.pdf], 0 Ausdruck(e) | ❌ | meldet Erfolg, obwohl nicht gedruckt |
| s11 | Druckauftrag abgebrochen (aborted) | Bestätigung meldet Fehler | 1 Bestätigung(en) [Your Print Job Confirmation: s11_doc1.pdf], 0 Ausdruck(e) | ❌ | meldet Erfolg, obwohl nicht gedruckt |
| s12 | Druckauftrag storniert (canceled) | Bestätigung meldet Fehler | 1 Bestätigung(en) [Your Print Job Confirmation: s12_doc1.pdf], 0 Ausdruck(e) | ❌ | meldet Erfolg, obwohl nicht gedruckt |
| s13 | Druckauftrag hängt (processing ohne Ende) | nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung | 1 Bestätigung(en) [Your Print Job Confirmation: s13_doc1.pdf], 0 Ausdruck(e) | ❌ | meldet Erfolg, obwohl nicht gedruckt |
| s14 | Queue nimmt keine Aufträge an (cupsreject) | Bestätigung meldet Fehler | 1 Bestätigung(en) [Print Job Failed], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s15 | Queue deaktiviert (cupsdisable) | nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung | 1 Bestätigung(en) [Your Print Job Confirmation: s15_doc1.pdf], 0 Ausdruck(e) | ❌ | meldet Erfolg, obwohl nicht gedruckt |

Mailbox print@ after the run: all 15 mails still in INBOX, marked read (old code).
