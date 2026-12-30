# Leasing_MK – Interaktiver E-Auto-Leasing Mehrkosten-Vergleich

Web-App zum realistischen Vollkosten- und Mehrkostenvergleich zwischen einem abbezahlten Benziner (**Kia Ceed JD 1.6 GDI**) und aktuellen vollelektrischen SUVs im Privatleasing (**20.000 km/Jahr, 0 € Anzahlung**, inkl. öffentlicher Berliner Ladetarife, Vollkasko-Typklassen, Wartung, Allwetterreifen, THG-Quote und optionaler E-Auto-Förderung 2026/2027).

## Features
- **Mobil-optimiert & 1-Klick-Ansichts-Umschalter:** `Auto` / `📱 Mobil` / `🖥️ Desktop` direkt im Header, Sticky-Mehrkosten-Leiste oben und daumenfreundliche Tab-Navigation (`Modelle`, `Vergleich`, `Parameter`, `Live-Deals`) in der Mobilansicht.
- **Light & Dark Mode:** Automatische Systemerkennung plus ☀️/🌙-Umschalter im Header.
- **Live-Angebots-Suche auf Knopfdruck:**
  - Auf **Netlify** über die Serverless Function `netlify/functions/deals.mts` (`/api/deals` & `/api/refresh`) mit `@netlify/blobs`-Speicherung – funktioniert auch unterwegs auf dem Smartphone ohne lokalen Server.
  - **Lokal** über `python3 server.py` (`http://127.0.0.1:8788`).
- **Getrennte Vertrags- & Realfahrleistung:** Festes Leasing-km-Paket (`20.000 km/Jahr`) getrennt von der realen Jahresfahrleistung inkl. Auslastungs- und Kulanzprüfung.
- **Echte, geprüfte Live-Inserate:** Alle verlinkten Einzelinserate werden per HTTP-Check auf Erreichbarkeit geprüft; abgelaufene (`404`/`410`) werden entfernt und durch frische Treffer der Modellseiten ersetzt.
- **Eigenes Händlerangebot testen:** Beliebige Raten, Überführungskosten und Versicherungsangebote direkt live gegenrechnen.

## Lokale Nutzung
```bash
python3 server.py
# danach im Browser öffnen: http://127.0.0.1:8788
```

## Netlify Deployment
- Build-Befehl: `npm run build`
- Publish-Verzeichnis: `public`
- Serverless Functions: `netlify/functions` (`deals.mts`)
- Hinweis: `.netlify` ist in `.gitignore` eingetragen und wird nicht mit eingecheckt.
