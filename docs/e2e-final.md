# E2E-Ergebnis: final

Zeit: 2026-12-09 17:53:50

| # | Fall | Erwartet | Tatsächlich | OK | Abweichungen |
|---|---|---|---|---|---|
| s01 | Mail mit 1 PDF | 1 Bestätigung (gedruckt), 1 Ausdruck | 1 Bestätigung(en) [printed=1; failed=0; skipped=0; unknown=0], 1 Ausdruck(e) | ✅ |  |
| s02 | Mail mit 4 PDFs | genau 1 Sammelbestätigung, 4 Ausdrucke | 1 Bestätigung(en) [printed=4; failed=0; skipped=0; unknown=0], 4 Ausdruck(e) | ✅ |  |
| s03 | PDF + DOCX + JPG + .exe + .zip | 1 Bestätigung; PDF, DOCX (lesbar), JPG gedruckt; exe/zip übersprungen mit Grund | 1 Bestätigung(en) [printed=3; failed=0; skipped=2; unknown=0], 3 Ausdruck(e) | ✅ |  |
| s04 | Signaturbild inline (Content-ID) + PDF | 1 Bestätigung, nur das PDF gedruckt (Logo nicht) | 1 Bestätigung(en) [printed=1; failed=0; skipped=1; unknown=0], 1 Ausdruck(e) | ✅ |  |
| s05 | Mail ohne Anhang | Hinweis-Mail 'kein druckbarer Anhang', nichts gedruckt | 1 Bestätigung(en) [printed=0; failed=0; skipped=0; unknown=0], 0 Ausdruck(e) | ✅ |  |
| s06 | Umlaute in Betreff (ISO-8859-1) und Dateiname (RFC 2231) | 1 Bestätigung mit korrekt dargestellten Umlauten, 1 Ausdruck | 1 Bestätigung(en) [printed=1; failed=0; skipped=0; unknown=0], 1 Ausdruck(e) | ✅ |  |
| s07 | Unbekannter Charset in Betreff und Dateiname | kein Absturz, 1 Bestätigung, 1 Ausdruck | 1 Bestätigung(en) [printed=1; failed=0; skipped=0; unknown=0], 1 Ausdruck(e) | ✅ |  |
| s08 | Nicht erlaubter Absender | nichts gedruckt, keine Mail an den Absender | 0 Bestätigung(en), 0 Ausdruck(e) | ✅ |  |
| s09 | Doppelte Zustellung (gleiche Message-ID) | kein zweiter Ausdruck | 1 Bestätigung(en) [printed=1; failed=0; skipped=0; unknown=0], 0 Ausdruck(e) | ✅ |  |
| s10 | Drucker offline (Backend meldet offline, Queue stoppt) | keine Erfolgsmeldung; Status unbekannt/hängt nach Timeout | 1 Bestätigung(en) [printed=0; failed=0; skipped=0; unknown=1], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s11 | Druckauftrag abgebrochen (aborted) | Bestätigung meldet Fehler | 1 Bestätigung(en) [printed=0; failed=1; skipped=0; unknown=0], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s12 | Druckauftrag storniert (canceled) | Bestätigung meldet Fehler | 1 Bestätigung(en) [printed=0; failed=1; skipped=0; unknown=0], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s13 | Druckauftrag hängt (processing ohne Ende) | nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung | 1 Bestätigung(en) [printed=0; failed=0; skipped=0; unknown=1], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s14 | Queue nimmt keine Aufträge an (cupsreject) | Bestätigung meldet Fehler | 1 Bestätigung(en) [printed=0; failed=1; skipped=0; unknown=0], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |
| s15 | Queue deaktiviert (cupsdisable) | nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung | 1 Bestätigung(en) [printed=0; failed=0; skipped=0; unknown=1], 0 Ausdruck(e), 1 Admin-Mail(s) | ✅ |  |

Mailbox print@ after the run: INBOX empty, 14 in Printed, 1 in Failed.
