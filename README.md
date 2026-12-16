# Conrad Kategorisierer

**Desktop-Anwendung zur automatischen Zuordnung von 7-stelligen Conrad EFEU-Kategorien für Conrad.de Produktchecklisten und Artikelstammdaten.**

<img width="1312" height="900" alt="Conrad Kategorisierer Screenshot" src="https://github.com/user-attachments/assets/7ffcbec8-0849-4747-9fa8-035441bed83e" />

---

## Funktionsumfang

| Funktion | Beschreibung |
|---|---|
| **Excel-Import** | Öffnet `.xlsx`-Vorlagen (`Produktcheckliste` / `Artikelstammdaten`) per Drag-and-Drop oder Dateiauswahl und erkennt Header-, Pflichtfeld- und Musterzeilen automatisch |
| **Deterministische Keyword-Regeln** | Schnelle Zuordnung über präzise Produkt- und Zubehörregeln (Werkzeug/KFZ, Smartphones & Zubehör, Haushalt, Küche, Körperpflege, Plotter, PC-Hardware & Gaming) |
| **Conrad-Kategorie-XML (`categories.xml`)** | Unterstützt STEP-PIM- und BMEcat-XML-Dateien (per Dateiauswahl in der UI oder automatisch im Projekt-/Config-Ordner) mit BM25- & deutscher Komposita-Suche; nutzt andernfalls den integrierten Referenz-Katalog |
| **Gemini AI (optional)** | Batch-Klassifizierung (20 Produkte pro Anfrage) mit `gemini-3.8-flash` (Fallback auf `gemini-3.5-flash-lite` / `gemini-3.1-flash-lite`), striktem JSON-Schema und `truststore`/`certifi`-SSL-Unterstützung |
| **Browser-Suche (optional)** | Playwright-Suche auf Conrad.de über Comet oder Google Chrome mit optionalem Gemini-AI-Fallback |
| **Verlustfreies OpenXML-Schreiben** | Chirurgisches ZIP/XML-Patching schreibt direkt in die Zielzellen, ohne Logos, Kommentare, versteckte Blätter oder `Auswahllisten`-Datenvalidierungen zu beschädigen |
| **Parent-Zuordnung & Wiederaufnahme** | Schreibt 7-stellige EFEU-IDs mit führenden Nullen; bereits gefüllte Zeilen werden übersprungen, bisherige `Manuell pflegen`-Zeilen werden erneut geprüft |
| **Live-Fortschritt & Design** | Echtzeit-Ergebnistabelle, Statistik-Karten sowie umschaltbares helles und dunkles Design |

---

## Installation

### Voraussetzungen

- Python 3.11 oder neuer
- pip

### Abhängigkeiten installieren

```bash
pip install -r requirements.txt
```

Optional für den Browser-Modus:

```bash
playwright install chromium
```

### Anwendung starten

```bash
python conrad_app.py
```

---

## Conrad `categories.xml` einbinden (optional)

Für eine strikte Zuordnung gegen Ihren vollständigen Conrad-Katalog können Sie eine `categories.xml` (STEP PIM oder BMEcat) einbinden:

- Direkt in der Sidebar über **„categories.xml wählen“** auswählen, **oder**
- Die Datei unter einem dieser Pfade ablegen:
  - `./categories.xml` (Projekt-Stammverzeichnis)
  - `./assets/categories.xml`
  - `~/.config/ConradKategorisierer/categories.xml`

---

## Verteilung (Standalone)

Fertige Binaries werden automatisch über GitHub Actions erstellt:

| Plattform | Artifact |
|---|---|
| **Windows 10 / 11** | `ConradKategorisierer.exe` (`ConradKategorisierer-Windows`) |
| **macOS (Intel x86_64)** | `ConradKategorisierer-macOS-Intel.zip` |

Die Builds werden bei jedem Push auf `main` oder `master` (sowie manuell via `workflow_dispatch`) ausgeführt und stehen als GitHub Actions Artifacts zum Download bereit.

---

## Projektstruktur

```text
Conrad-Kategorisierer/
├── conrad_app.py                      # Einstiegspunkt (PySide6)
├── requirements.txt                   # Python-Abhängigkeiten
├── assets/
│   ├── app_icon.icns
│   ├── app_icon.ico
│   ├── app_icon.png
│   └── conrad_logo.png
├── ui/
│   ├── __init__.py
│   ├── main_window.py                 # Hauptfenster, Worker-Threads & Einstellungen
│   └── theme.py                       # Design-System (Hell / Dunkel)
├── categorizer/
│   ├── __init__.py
│   ├── category_index.py              # XML-Taxonomy-Loader & BM25-Kandidatensuche
│   ├── excel_processor.py             # Vorlagen-Analyse & verlustfreier OpenXML-Writer
│   ├── gemini_classifier.py           # Gemini-API-Client mit Schema & Modell-Fallback
│   ├── lookup.py                      # Lokaler Cache & Keyword-Regeln
│   ├── browser_scraper.py             # Playwright-Suche (Comet / Chrome)
│   └── settings.py                    # Persistente JSON-Einstellungen & Modell-Migration
└── .github/
    └── workflows/
        └── build.yml                  # CI/CD Build-Pipeline (Windows & macOS)
```

---

## Bedienung

1. Anwendung starten (`python conrad_app.py`)
2. Optional in der Sidebar: Gemini API-Schlüssel eintragen und **„Gemini AI aktivieren“**, **„Browser-Suche (Chrome/Comet)“** oder eine eigene **`categories.xml`** wählen
3. Excel-Datei (`.xlsx`) per Drag-and-Drop in das Fenster ziehen **oder** auf den Upload-Bereich klicken
4. Auf **„Verarbeitung starten“** klicken
5. Fortschritt und zugeordnete EFEU-Kategorien werden live angezeigt
6. Nach Abschluss: **„Ergebnis öffnen“** oder **„Ordner öffnen“** verwenden (`*_categorized.xlsx` neben der Quelldatei)

---

## Lizenz

Dieses Projekt ist unter der MIT-Lizenz lizenziert.
