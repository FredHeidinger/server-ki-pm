# Schreibregeln melden 1

Vertragskennung: `kipm-werkbank-schreibregeln/1` (Feld `schema_version: 1`). Diese Fassung
veröffentlicht KI-PM (KIPM-48, Entscheidung E-421). Sie ergänzt `kipm-werkbank/2`, ohne dessen
Schemas zu ändern; `kipm-werkbank/1` bleibt unberührt. Jede Änderung an Feldern oder Regeln dieses
Dokuments erhöht die Zahl.

## Zweck

Die Werkbank weist einen Auftrag ab, dessen Schreibumfang ihre Regeln verletzt (Datei im
Repo-Stamm, Platzhalter, geschützte Ordner). Bisher geschah das erst nach dem Übernehmen. Mit dieser
Meldung kennt KI-PM die Regeln und prüft sie schon beim Freigeben eines Auftrags, der an diese
Werkbank geht. Die Werkbank bleibt Eigentümerin der Regeln und prüft nach dem Übernehmen weiter.

## Endpunkt

`POST /api/werkbank/v1/schreibregeln/`

- Anmeldung wie die übrige Werkbank-Schnittstelle (Bearer der Werkbank-Instanz); Chat-Schlüssel:
  403 `FALSCHE_ZUGANGSART`.
- Kopf `X-KIPM-Vertrag: kipm-werkbank/2`. Ohne Kopf oder mit `kipm-werkbank/1`: 426
  `VERTRAG_INKOMPATIBEL`. Andere Methoden: 405.
- Nur für eine Projektbindung dieser Instanz, deren Projekt die Werkbank erreichen darf; sonst 404
  `NICHT_GEFUNDEN`.
- Die Meldung ist der vollständige Stand, kein Unterschied. Sie ist ohne `operation_id`
  wiederholbar: Ein gleicher Stand ändert nichts und schreibt keinen Verlauf (`geaendert: false`);
  ein anderer ersetzt den alten und schreibt genau ein Ereignis „Werkbank-Schreibregeln gemeldet“.
- Die Werkbank meldet beim Start und nach jeder Regeländerung, je Projektbindung. Scheitert die
  Meldung, arbeitet sie weiter; KI-PM prüft dann mit dem zuletzt gemeldeten Stand oder gar nicht.

## Nachricht

```json
{"art": "schreibregeln", "schema_version": 1, "projektbindung_id": 9,
 "regeln": {"werkbank_version": "2026.12.1", "max_bereiche": 6, "stammdateien": false,
            "globs": false, "nur_einfache_zeichen": true,
            "verbotene_teile": [".git", ".claude", ".codex", ".ssh", ".mcp.json", ".credentials.json"],
            "verbotene_praefixe": [".env"],
            "gesperrt": [{"pfad": "ki-werkbank/", "grund": "Arbeitsdaten der Werkbank"}]}}
```

Genau diese Schlüssel, keine weiteren; sonst 400 `UNGUELTIGE_NACHRICHT`. Zeichenketten höchstens
200 Zeichen, Listen höchstens 200 Einträge.

| Feld | Typ | Bedeutung in KI-PM |
|---|---|---|
| `werkbank_version` | Text | nur Anzeige |
| `max_bereiche` | Zahl 1–100 | höchstens so viele Zeilen im Schreibumfang |
| `stammdateien` | ja/nein | `false`: eine Datei braucht einen Ordner davor (`PLAYBOOK.md` ist verboten, `docs/a.md` nicht) |
| `globs` | ja/nein | `false`: keine Platzhalter `*`, `?`, `[`, `]` |
| `nur_einfache_zeichen` | ja/nein | `true`: jeder Teil nur `A–Z a–z 0–9 _ . -`, Ordner mit `/` getrennt, kein `.` oder `..` als Teil, kein führender `/` |
| `verbotene_teile` | Liste Text | kein Pfadteil gleich einem Eintrag (Groß-/Kleinschreibung egal) |
| `verbotene_praefixe` | Liste Text | kein Pfadteil beginnt so (Groß-/Kleinschreibung egal) |
| `gesperrt` | Liste `{pfad, grund}` | `pfad` repo-relativ, Ordner mit `/` am Ende oder eine Datei; kein Schreibumfang darin; `grund` steht in der Meldung |

## Antwort

`200 {"ok": true, "projektbindung_id": 9, "geaendert": true, "gemeldet": "2026-12-03T01:00:00+00:00"}`

`gemeldet` ist der Zeitpunkt des gespeicherten Stands (bei `geaendert: false` der frühere).

## Wirkung in KI-PM

- Gespeichert an der Projektbindung (`schreibregeln`, `schreibregeln_am`).
- Freigabeprüfung (Freigeben und Übernehmen): Geht der Auftrag an eine Werkbank (bestehende
  Zuweisung oder automatische Zuweisung beim Freigeben) und hat diese Bindung Regeln gemeldet,
  muss jede Zeile des Schreibumfangs sie erfüllen. Sonst Prüfpunkt `WERKBANK_SCHREIBREGEL` mit
  Pfad und Regel; der Hinweis nennt die passenden Einträge aus dem Wissensgraph (`kipm_was_gilt`).
- Aufträge ohne Werkbank prüft KI-PM nicht nach diesen Regeln.
- `kipm_was_gilt` zeigt die gemeldeten Regeln unter `werkbank`.
