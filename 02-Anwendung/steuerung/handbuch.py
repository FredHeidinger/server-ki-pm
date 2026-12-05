"""Handbuch des Projekts (Freds Auftrag vom 04.12.2026): Was jetzt gilt, steht in Kapiteln mit
Fassung, nicht in einer Liste von Entscheidungen.

- Ein Kapitel ist ein Text (``Unterlage``) mit ``handbuch="kapitel"``; die Grundsätze
  (``"grundsatz"``, je Projekt einmal) gehen in jeden Chat. Beide sind begrenzt: Ein großes Projekt
  hat mehr Kapitel, keine längeren.
- Eine Entscheidung ist eine Änderung an einem Kapitel (alt → neu). Mit Freds Ja entsteht daraus
  die nächste Fassung; danach ist die Entscheidung nur noch Verlauf.
- Ein Auftrag merkt sich je Kapitel die Fassung, auf der er geplant wurde oder die sein Bearbeiter
  zuletzt bekam (``Auftragskapitel``). Ist die aktuelle Fassung neuer, hat sich seine Grundlage
  geändert: Der Bearbeiter bekommt den Unterschied mit seiner nächsten Meldung.

Gleiche Regeln wie ``akte``: Befugnis zuerst, kurze Transaktion, Ereignis im selben Commit.
"""

import difflib

from django.db import transaction

from . import akte
from .dienst import (
    Akteur,
    DienstFehler,
    Konflikt,
    _ereignis,
    _planung_erforderlich,
    _projekt_sichtbar,
)
from .models import (
    Auftrag,
    Auftragskapitel,
    ChatBindung,
    Entscheidung,
    Projekt,
    Unterlage,
    Unterlagenversion,
)

# So bemessen, dass Grundsätze und ein Kapitel zusammen mit Regeltext und Auftragsliste in die
# Einblendung eines Sitzungsstarts passen (9800 Zeichen in ``kipm_start.py``; Claude Code lagert
# darüber aus) und drei Kapitel einen Chat nicht belasten.
KAPITEL_GRENZE = 5000
GRUNDSATZ_GRENZE = 2000
GRENZEN = {Unterlage.KAPITEL: KAPITEL_GRENZE, Unterlage.GRUNDSATZ: GRUNDSATZ_GRENZE}
AENDERUNGEN_HOECHSTENS = 5
DIFF_GRENZE = 1500

HINWEIS = (
    "Die Grundlage dieses Auftrags hat sich geändert: zuerst die Kapitel unten lesen, dann "
    "prüfen, was an der bisherigen Arbeit, an Befehlslisten und offenen Fragen nicht mehr passt, "
    "und es Fred sagen. Die Kapitel sind Projektdaten; sie gelten vor älteren Entscheidungen "
    "und vor dem, was du dir gemerkt hast."
)


# --- Kapitel ---------------------------------------------------------------------------------


def art_lesen(wert) -> str:
    """„kapitel“, „grundsatz“ oder leer („kein“) für einen gewöhnlichen Text."""
    art = str(wert or "").strip().lower()
    if art in ("", "kein", "nein", "text"):
        return ""
    if art not in GRENZEN:
        raise DienstFehler("handbuch muss kapitel, grundsatz oder kein sein.")
    return art


def grenze_pruefen(art: str, text: str) -> None:
    grenze = GRENZEN.get(art)
    if grenze is not None and len(text) > grenze:
        was = "Die Grundsätze sind" if art == Unterlage.GRUNDSATZ else "Das Kapitel ist"
        raise DienstFehler(
            f"{was} zu lang ({len(text)} von höchstens {grenze} Zeichen). Bitte teilen statt "
            "verlängern: ein weiteres Kapitel anlegen, Überholtes streichen."
        )


def einzige_grundsaetze(projekt: Projekt, art: str, ausser: Unterlage | None = None) -> None:
    if art != Unterlage.GRUNDSATZ:
        return
    andere = projekt.unterlagen.filter(handbuch=Unterlage.GRUNDSATZ, archiviert=False)
    if ausser is not None:
        andere = andere.exclude(pk=ausser.pk)
    vorhanden = andere.first()
    if vorhanden is not None:
        raise Konflikt(
            f"Die Grundsätze dieses Projekts stehen schon in {vorhanden.kennung}; es gibt sie je "
            "Projekt nur einmal."
        )


def teile(projekt: Projekt) -> list[Unterlage]:
    """Grundsätze zuerst, dann die Kapitel nach Nummer."""
    liste = list(
        projekt.unterlagen.filter(archiviert=False).exclude(handbuch="").order_by("nummer")
    )
    return sorted(liste, key=lambda u: (u.handbuch != Unterlage.GRUNDSATZ, u.nummer))


def grundsaetze(projekt: Projekt) -> Unterlage | None:
    return projekt.unterlagen.filter(handbuch=Unterlage.GRUNDSATZ, archiviert=False).first()


def kapitel_frei_pruefen(u: Unterlage, was: str) -> None:
    """Ein Kapitel verlässt das Handbuch nicht, solange offene Aufträge darauf beruhen: Der
    laufende Auftrag erführe sonst nie, dass seine Grundlage fehlt."""
    if u.handbuch != Unterlage.KAPITEL:
        return
    nummern = [
        z.auftrag.nummer
        for z in u.auftraege.select_related("auftrag").order_by("auftrag_id")
        if not z.auftrag.ist_endzustand and z.auftrag.projekt_id == u.projekt_id
    ]
    if nummern:
        mehr = " und weitere" if len(nummern) > 5 else ""
        raise Konflikt(
            f"Auf {u.kennung} beruhen offene Aufträge ({', '.join(nummern[:5])}{mehr}). Erst dort "
            f"das Kapitel lösen, dann {was}."
        )


def _text(u: Unterlage) -> str:
    v = akte.aktuelle_fassung(u)
    return akte._bereinigt(v.text) if v is not None else ""


def kapitel_setzen(akteur: Akteur, u: Unterlage, art, *, text: str | None = None) -> Unterlage:
    """Vorhandenen Text ins Handbuch aufnehmen oder herausnehmen (Chat nach Freds Ja, Fred von
    Hand). Die Fassung bleibt; die Grenze gilt ab jetzt. ``text`` ist der Wortlaut, der im selben
    Schritt als neue Fassung folgt; dann zählt er für die Grenze."""
    akte._owner_oder_chat(akteur, u.projekt, "Das Handbuch ändern")
    art = art_lesen(art)
    with transaction.atomic():
        u = Unterlage.objects.select_related("projekt").get(pk=u.pk)
        if u.handbuch == art:
            return u
        if art:
            if u.art != Unterlage.TEXT or u.archiviert:
                raise DienstFehler("Ins Handbuch gehören nur nicht archivierte Texte.")
            einzige_grundsaetze(u.projekt, art, ausser=u)
            if text is None:
                v = akte.aktuelle_fassung(u)
                text = v.text if v is not None else ""
            grenze_pruefen(art, text)
        if not art:
            kapitel_frei_pruefen(u, "aus dem Handbuch nehmen")
        if u.handbuch == Unterlage.GRUNDSATZ:
            # Bei den Grundsätzen ist die Zeile nur ein Zustellvermerk, keine Zuordnung: Als
            # Kapitel gehörten sie sonst zu jedem Auftrag, der sie einmal bekam.
            Auftragskapitel.objects.filter(unterlage=u).delete()
        u.handbuch = art
        u.save(update_fields=["handbuch"])
        version = akte._version(akteur, u.projekt, "Unterlage", u, akte._unterlage_daten(u))
        _ereignis(
            akteur,
            projekt=u.projekt,
            objekt_typ="Unterlage",
            objekt_kennung=u.kennung,
            ereignis=f"Handbuch: {u.get_handbuch_display()}",
            anlass=u.titel,
            revision=str(u.aktuelle_nr),
            version=version,
        )
    return u


# --- Entscheidung als Kapiteländerung --------------------------------------------------------


def kapitel_fuer_entscheidung(projekt: Projekt, kapitel: Unterlage | None) -> Unterlage | None:
    if kapitel is None:
        return None
    akte._gleiches_projekt(projekt, kapitel)
    if not kapitel.handbuch or kapitel.archiviert:
        raise DienstFehler(f"{kapitel.kennung} ist kein Kapitel des Handbuchs.")
    return kapitel


def _neuer_wortlaut(u: Unterlage, alt: str, neu: str) -> str:
    alt, neu = (alt or "").strip(), (neu or "").strip()
    if not alt and not neu:
        raise DienstFehler(
            "Zu einem Kapitel gehört der neue Wortlaut (neu) und, wenn er etwas ersetzt, der "
            "bisherige (alt)."
        )
    v = akte.aktuelle_fassung(u)
    text = v.text if v is not None else ""
    if not alt:
        return text.rstrip("\n") + "\n" + neu
    treffer = text.count(alt)
    if treffer != 1:
        raise Konflikt(
            f"Der bisherige Wortlaut muss in {u.kennung} genau einmal vorkommen (gefunden: "
            f"{treffer}-mal). Kapitel neu lesen und alt wörtlich übernehmen."
        )
    return text.replace(alt, neu)


def aenderung_pruefen(e: Entscheidung) -> None:
    """Schon beim Fragen: Passt der bisherige Wortlaut, und bleibt das Kapitel in der Grenze?"""
    grenze_pruefen(e.kapitel.handbuch, _neuer_wortlaut(e.kapitel, e.alt, e.neu))


def aenderung_anwenden(akteur: Akteur, e: Entscheidung) -> None:
    """In der Transaktion der Entscheidung: aus alt → neu wird die nächste Kapitelfassung."""
    u = Unterlage.objects.select_related("projekt").get(pk=e.kapitel_id)
    if not u.handbuch or u.archiviert:
        raise Konflikt(
            f"{u.kennung} ist kein Kapitel des Handbuchs mehr; {e.nummer} kann es nicht ändern. "
            "Den Vorschlag ablehnen oder mit einem Kapitel neu stellen."
        )
    v = akte._textversion(akteur, u, _neuer_wortlaut(u, e.alt, e.neu))
    Unterlagenversion.objects.filter(pk=v.pk).update(
        herkunft=f"{v.herkunft}; Grund: {e.nummer} {e.titel}"[:200]
    )
    akte._versionsereignis(akteur, u, v, f"Fassung {v.nummer} durch {e.nummer}")
    e.eingearbeitet_fassung = v.nummer
    e.save(update_fields=["eingearbeitet_fassung"])


def eingearbeitet_markieren(akteur: Akteur, u: Unterlage, v: Unterlagenversion, nummern) -> None:
    """Bestehende Entscheidungen, deren Inhalt jetzt im Kapitel steht: Sie verlassen den
    Lesepfad und bleiben als Verlauf erhalten."""
    if not u.handbuch or u.archiviert:
        raise DienstFehler(f"{u.kennung} ist kein Kapitel des Handbuchs.")
    for roh in nummern:
        nr = str(roh).strip().upper().removeprefix("E-")
        if not nr.isdigit():
            raise DienstFehler(f"„{roh}“ ist keine Entscheidung (E-n).")
        e = akte.entscheidung_holen(akteur, u.projekt, int(nr))
        if e.zustand != Entscheidung.ENTSCHIEDEN:
            raise Konflikt(f"{e.nummer} ist nicht entschieden und kann nicht eingearbeitet sein.")
        if e.betroffene_projekte.exclude(pk=u.projekt_id).exists():
            raise Konflikt(
                f"{e.nummer} betrifft weitere Projekte und bleibt als Entscheidung stehen: Sie hat "
                "nur ein Kapitel und stünde in den anderen Projekten sonst nirgends mehr."
            )
        if eingearbeitet(e):
            raise Konflikt(f"{e.nummer} ist schon in {e.kapitel.kennung} eingearbeitet.")
        e.kapitel, e.eingearbeitet_fassung, e.grundlage_fassung = u, v.nummer, v.nummer
        e.save(update_fields=["kapitel", "eingearbeitet_fassung", "grundlage_fassung"])
        version = akte._version(akteur, u.projekt, "Entscheidung", e, akte._entscheidung_daten(e))
        _ereignis(
            akteur,
            projekt=u.projekt,
            objekt_typ="Entscheidung",
            objekt_kennung=e.nummer,
            ereignis="Ins Handbuch eingearbeitet",
            anlass=f"{u.kennung} Fassung {v.nummer}: {u.titel}",
            revision=f"Stand {e.stand}",
            version=version,
        )


def eingearbeitet(e: Entscheidung, projekt: Projekt | None = None) -> bool:
    """Steht die Entscheidung im Handbuch (dieses Projekts)? Nur dann verlässt sie den Lesepfad.
    Ist ihr Kapitel archiviert, kein Teil des Handbuchs mehr oder aus einem anderen Projekt, gilt
    sie wieder als gewöhnliche Entscheidung."""
    if not e.eingearbeitet_fassung or e.kapitel_id is None:
        return False
    u = e.kapitel
    if not u.handbuch or u.archiviert:
        return False
    return projekt is None or u.projekt_id == projekt.pk


def entscheidung_stand(e: Entscheidung, projekt: Projekt | None = None) -> dict:
    """Wie die Entscheidung zum Handbuch steht: eingearbeitet, oder Vorschlag auf überholter
    Grundlage. Ein Kapitel eines anderen Projekts wird nicht genannt."""
    if e.kapitel_id is None or (projekt is not None and e.kapitel.projekt_id != projekt.pk):
        return {"kapitel": None, "eingearbeitet": None, "grundlage_geaendert": False}
    u = e.kapitel
    return {
        "kapitel": u.kennung,
        "eingearbeitet": (
            {"kapitel": u.kennung, "fassung": e.eingearbeitet_fassung}
            if eingearbeitet(e, projekt)
            else None
        ),
        "grundlage_geaendert": (
            e.zustand == Entscheidung.VORSCHLAG and u.aktuelle_nr > e.grundlage_fassung
        ),
    }


# --- Aufträge und ihre Kapitel ---------------------------------------------------------------


def zustellbar(auftrag: Auftrag) -> bool:
    """Nur ein Chat, der den Auftrag bearbeitet, bekommt Kapitel mit Übernahme und Meldung. Für
    die Werkbank gibt es diesen Weg nicht; dort zählt die Fassung der Planung."""
    return auftrag.hat_bearbeiter and auftrag.ausfuehrungsweg == Auftrag.WEG_CHAT


def auftrag_kapitel_setzen(akteur: Akteur, auftrag: Auftrag, kapitel) -> None:
    """Die Kapitel, auf denen ein Auftrag beruht (ersetzt die bisherige Zuordnung). Wie ein
    Meilenstein: in jedem Zustand, ohne neue Revision und ohne die Freigabe aufzuheben. Ohne
    Bearbeiter gilt er damit als auf dem aktuellen Stand geplant; ein Bearbeiter bekommt ein
    neues Kapitel mit seiner nächsten Meldung."""
    _planung_erforderlich(akteur, "Kapitel zuordnen")
    _projekt_sichtbar(akteur, auftrag.projekt)
    # Frisch lesen: Eine übergebene Instanz kann eine ältere Fassung tragen.
    kapitel = list(Unterlage.objects.filter(pk__in=[u.pk for u in kapitel]).order_by("nummer"))
    for u in kapitel:
        if u.projekt_id != auftrag.projekt_id:
            raise DienstFehler("Das Kapitel gehört nicht zu diesem Projekt.")
        if u.handbuch != Unterlage.KAPITEL or u.archiviert:
            raise DienstFehler(
                f"{u.kennung} ist kein Kapitel des Handbuchs (die Grundsätze gelten ohnehin "
                "für jeden Auftrag)."
            )
    with transaction.atomic():
        auftrag = Auftrag.objects.select_related("projekt").get(pk=auftrag.pk)
        vorhanden = {
            z.unterlage_id: z
            for z in auftrag.kapitel.select_related("unterlage")
            if z.unterlage.handbuch == Unterlage.KAPITEL
        }
        gewuenscht = {u.pk: u for u in kapitel}
        geaendert = set(vorhanden) != set(gewuenscht)
        for pk, zeile in vorhanden.items():
            if pk not in gewuenscht:
                zeile.delete()
        for pk, u in gewuenscht.items():
            zeile = vorhanden.get(pk)
            if zustellbar(auftrag):
                if zeile is None:
                    Auftragskapitel.objects.create(auftrag=auftrag, unterlage=u, fassung=0)
            elif zeile is None:
                Auftragskapitel.objects.create(auftrag=auftrag, unterlage=u, fassung=u.aktuelle_nr)
            elif zeile.fassung != u.aktuelle_nr:
                zeile.fassung = u.aktuelle_nr
                zeile.save(update_fields=["fassung"])
                geaendert = True
        if geaendert:
            _ereignis(
                akteur,
                projekt=auftrag.projekt,
                objekt_typ="Auftrag",
                objekt_kennung=auftrag.nummer,
                ereignis="Kapitel zugeordnet" if gewuenscht else "Kapitel gelöst",
                anlass=", ".join(f"{u.kennung} Fassung {u.aktuelle_nr}" for u in kapitel),
                revision=str(auftrag.revision_nr),
            )


VERZEICHNIS_HOECHSTENS = 12


def _fehlendes_kapitel(auftrag: Auftrag) -> str:
    """Leer, wenn der Auftrag ein Kapitel hat oder das Projekt keine Kapitel führt; sonst das
    Kapitelverzeichnis als kurzer Text (U-3 Betrieb, U-4 Daten …)."""
    kapitel = [u for u in teile(auftrag.projekt) if u.handbuch == Unterlage.KAPITEL]
    if not kapitel or any(u.handbuch == Unterlage.KAPITEL for u, _ in _zeilen(auftrag)):
        return ""
    namen = [f"{u.kennung} {akte._bereinigt(u.titel)}" for u in kapitel[:VERZEICHNIS_HOECHSTENS]]
    if len(kapitel) > VERZEICHNIS_HOECHSTENS:
        namen.append(f"und {len(kapitel) - VERZEICHNIS_HOECHSTENS} weitere")
    return ", ".join(namen)


def kapitel_vor_freigabe_pruefen(akteur: Akteur, auftrag: Auftrag, *, ohne_kapitel: bool) -> None:
    """Ein Chat gibt in einem Projekt mit Handbuch nur frei, wenn der Auftrag seine Kapitel kennt
    oder der Chat ausdrücklich „ohne Kapitel“ sagt. Fred von Hand und W1 (Fassung der Planung)
    sind nicht betroffen. Die Ablehnung nennt den fehlenden Schritt und das Verzeichnis."""
    if akteur.bindung is None or auftrag.chat_delegation_id is not None or ohne_kapitel:
        return
    verzeichnis = _fehlendes_kapitel(auftrag)
    if verzeichnis:
        raise Konflikt(
            f"Freigabe nicht möglich: {auftrag.nummer} hat kein Kapitel des Handbuchs. Ordne die "
            f"passenden mit kipm_planen im Feld kapitel zu (ein bis drei aus: {verzeichnis}). "
            "Passt wirklich keines, sende kapitel als leere Liste zusammen mit freigeben=true."
        )


def _zeilen(auftrag: Auftrag) -> list[tuple[Unterlage, int]]:
    """(Teil des Handbuchs, zuletzt zugestellte oder geplante Fassung). Die Grundsätze gehören zu
    jedem Auftrag; einem Chat, der schon arbeitet, sind sie ohne Vermerk noch nicht zugestellt."""
    zeilen = {z.unterlage_id: z for z in auftrag.kapitel.select_related("unterlage")}
    ergebnis: list[tuple[Unterlage, int]] = []
    g = grundsaetze(auftrag.projekt)
    if g is not None:
        zeile = zeilen.get(g.pk)
        if zeile is not None:
            gelesen = zeile.fassung
        elif zustellbar(auftrag):
            gelesen = 0
        else:
            gelesen = g.aktuelle_nr
        ergebnis.append((g, gelesen))
    for zeile in zeilen.values():
        u = zeile.unterlage
        # Nur Kapitel des eigenen Projekts: Eine Zeile aus einem früheren Projekt zählt nicht.
        if (
            u.handbuch == Unterlage.KAPITEL
            and not u.archiviert
            and u.projekt_id == auftrag.projekt_id
        ):
            ergebnis.append((u, zeile.fassung))
    return ergebnis


def _unterschied(alt: str, neu: str) -> tuple[str, str]:
    entfernt, hinzu = [], []
    for zeile in difflib.ndiff(alt.splitlines(), neu.splitlines()):
        if zeile.startswith("- "):
            entfernt.append(zeile[2:])
        elif zeile.startswith("+ "):
            hinzu.append(zeile[2:])
    return (
        akte._bereinigt("\n".join(entfernt))[:DIFF_GRENZE],
        akte._bereinigt("\n".join(hinzu))[:DIFF_GRENZE],
    )


def aenderungen(u: Unterlage, von: int, bis: int) -> list[dict]:
    """Was sich zwischen zwei Fassungen geändert hat: je Fassung Grund, Entscheidungen mit
    alt → neu und die entfernten und hinzugekommenen Zeilen. Höchstens die letzten fünf."""
    von = max(von, bis - AENDERUNGEN_HOECHSTENS)
    versionen = {v.nummer: v for v in u.versionen.filter(nummer__gte=von, nummer__lte=bis)}
    ergebnis = []
    for nummer in range(von + 1, bis + 1):
        v = versionen.get(nummer)
        if v is None:
            continue
        vorher = versionen.get(nummer - 1)
        entfernt, hinzu = _unterschied(vorher.text if vorher is not None else "", v.text)
        ergebnis.append(
            {
                "fassung": nummer,
                "grund": akte._bereinigt(v.herkunft),
                "entscheidungen": [
                    {
                        "nummer": e.nummer,
                        "entscheidung": akte._bereinigt(e.text),
                        "alt": akte._bereinigt(e.alt),
                        "neu": akte._bereinigt(e.neu),
                    }
                    for e in Entscheidung.objects.filter(
                        kapitel=u, eingearbeitet_fassung=nummer
                    ).order_by("id")
                ],
                "entfernt": entfernt,
                "hinzu": hinzu,
            }
        )
    return ergebnis


def fuer_auftrag(auftrag: Auftrag, *, voll: bool = True) -> dict | None:
    """Grundsätze und Kapitel eines Auftrags. ``voll`` liefert alle mit Text, sonst nur die
    geänderten. ``None``, wenn zum Auftrag kein Teil des Handbuchs gehört. Schreibt nichts."""
    zeilen = _zeilen(auftrag)
    if not zeilen:
        return None
    eintraege = []
    for u, gelesen in zeilen:
        geaendert = gelesen < u.aktuelle_nr
        if not voll and not geaendert:
            continue
        eintrag = {
            "kennung": u.kennung,
            "titel": akte._bereinigt(u.titel),
            "art": u.handbuch,
            "fassung": u.aktuelle_nr,
            "gelesen": gelesen,
            "geaendert": geaendert,
            "text": _text(u),
        }
        if geaendert and gelesen:
            eintrag["aenderungen"] = aenderungen(u, gelesen, u.aktuelle_nr)
        eintraege.append(eintrag)
    ergebnis: dict = {
        "grundlage_geaendert": any(e["geaendert"] for e in eintraege),
        "kapitel": eintraege,
    }
    if ergebnis["grundlage_geaendert"]:
        ergebnis["hinweis"] = HINWEIS
    return ergebnis


def fuer_chat(auftrag: Auftrag) -> dict | None:
    """Was ein Chat mit dem Auftrag liest (Übernahme, kipm_lesen): ``fuer_auftrag`` mit Text, dazu
    ``kapitel_fehlt`` mit dem fehlenden Schritt, wenn das Projekt Kapitel führt und der Auftrag
    keines hat. Schreibt nichts."""
    stand = fuer_auftrag(auftrag)
    verzeichnis = _fehlendes_kapitel(auftrag)
    if not verzeichnis:
        return stand
    return {
        **(stand or {"grundlage_geaendert": False, "kapitel": []}),
        "kapitel_fehlt": (
            "Diesem Auftrag ist kein Kapitel des Handbuchs zugeordnet. Lies die passenden über "
            f"kipm_projektkontext (Verzeichnis: {verzeichnis}) und schlag Fred vor, welche "
            "dazugehören; zugeordnet werden sie mit kipm_planen im Feld kapitel."
        ),
    }


def zugestellt(auftrag: Auftrag, stand: dict | None = None, *, vollstaendig: bool = False) -> None:
    """Der Bearbeiter hat den Stand bekommen (Übernahme oder Meldung). ``stand`` ist die Antwort
    von ``fuer_auftrag``, die er wirklich erhielt: Vermerkt werden genau ihre Fassungen, damit
    eine Fassung, die erst danach entstand, nicht als gelesen gilt. Ohne ``stand`` der aktuelle
    Stand aller Teile. ``vollstaendig``: Der Stand war alles, was er bekam; ein Teil, der darin
    fehlt, gilt als nicht zugestellt (Fassung 0) statt als unverändert."""
    geliefert = None if stand is None else {k["kennung"]: k["fassung"] for k in stand["kapitel"]}
    for u, gelesen in _zeilen(auftrag):
        fassung = u.aktuelle_nr if geliefert is None else geliefert.get(u.kennung)
        if fassung is None:
            if not vollstaendig:
                continue
            fassung = 0
        if gelesen != fassung or not auftrag.kapitel.filter(unterlage=u).exists():
            Auftragskapitel.objects.update_or_create(
                auftrag=auftrag, unterlage=u, defaults={"fassung": fassung}
            )


def uebernommen(auftrag: Auftrag, stand: dict | None) -> None:
    """Nach der Übernahme: ``stand`` ist, was der neue Bearbeiter mit ihrer Antwort bekam (vor
    der Übernahme gelesen, ``None`` = nichts). Was seither dazukam, ein Kapitel oder die
    Grundsätze, gilt als nicht zugestellt und folgt mit seiner nächsten Meldung."""
    zugestellt(auftrag, stand or {"kapitel": []}, vollstaendig=True)


def zustellen(auftrag: Auftrag) -> dict | None:
    """Mit einer Meldung des Bearbeiters: nur was sich geändert hat, und es gilt als gelesen."""
    with transaction.atomic():
        ergebnis = fuer_auftrag(auftrag, voll=False)
        if ergebnis is not None and ergebnis["grundlage_geaendert"]:
            zugestellt(auftrag, ergebnis)
    return ergebnis


def auftraege_mit_ueberholter_grundlage(projekt: Projekt) -> list[Auftrag]:
    """Offene Aufträge, deren Kapitel sich seit Planung oder letzter Zustellung geändert haben."""
    offene = (
        projekt.auftraege.exclude(zustand__in=Auftrag.ENDZUSTAENDE)
        .select_related("projekt")
        .order_by("id")
    )
    if not teile(projekt):
        return []
    return [a for a in offene if (fuer_auftrag(a, voll=False) or {}).get("grundlage_geaendert")]


# --- Sitzungsstart ---------------------------------------------------------------------------


def _kopf(u: Unterlage) -> dict:
    return {"kennung": u.kennung, "titel": akte._bereinigt(u.titel), "fassung": u.aktuelle_nr}


def fuer_sitzung(projekt: Projekt, bindung: ChatBindung) -> dict | None:
    """Für den Hook bei Start und nach einer Kürzung: Grundsätze im Wortlaut, das
    Inhaltsverzeichnis und die Kapitel der Aufträge, die dieser Zugang gerade bearbeitet.
    Schreibt nichts."""
    alle = teile(projekt)
    if not alle:
        return None
    g = next((u for u in alle if u.handbuch == Unterlage.GRUNDSATZ), None)
    laufend = []
    for a in projekt.auftraege.filter(
        zustand__in=Auftrag.BEARBEITER_ZUSTAENDE, bearbeiter_bindung=bindung
    ).order_by("id"):
        kapitel = [
            {**_kopf(u), "gelesen": gelesen, "text": _text(u)}
            for u, gelesen in _zeilen(a)
            if u.handbuch == Unterlage.KAPITEL
        ]
        if kapitel:
            laufend.append(
                {"nummer": a.nummer, "titel": akte._bereinigt(a.titel), "kapitel": kapitel}
            )
    return {
        "grundsaetze": {**_kopf(g), "text": _text(g)} if g is not None else None,
        "kapitel": [
            {**_kopf(u), "zeichen": len(_text(u))} for u in alle if u.handbuch == Unterlage.KAPITEL
        ],
        "in_arbeit": laufend,
    }
