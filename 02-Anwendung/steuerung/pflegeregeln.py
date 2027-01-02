"""Pflegeregeln: der kurze Eintrag für alle Projekte, den jeder Chat von KI-PM zuerst bekommt.

KI-Programme schneiden die Anweisungen eines Servers ab (gemessen 4096 Zeichen, berichtet 2048).
Darum steht hier nur, was für jeden Chat gilt, mit fester Obergrenze; Sonderregeln stehen in der
Beschreibung des Werkzeugs, und was nicht schiefgehen darf, prüft der Dienst und nennt den
fehlenden Schritt. Fred liest und ändert den Eintrag unter „Konto & KI verbinden“, sein Assistent
(PC-Zugang) nach Freds Ja; jede Änderung ist eine neue Fassung.
"""

from django.db import transaction

from . import dienst
from .dienst import Akteur, DienstFehler, Konflikt
from .models import Pflegeregeln

# Mit Kopf und Fuß in mcp.anweisungen() höchstens 1800 Zeichen (tests/test_pflegeregeln.py).
GRENZE = 1500

# Fassung 1, solange Fred nichts geändert hat. Eine spätere Fassung in der Datenbank geht vor.
AUSLIEFERUNG = (
    "1. Frag Fred, bevor du in KI-PM etwas anlegst oder änderst, und warte auf sein Ja. Seine "
    "Worte gehören wörtlich in fred_sagte. Erfinde sie nie. Frei sind nur Lesen, offene Fragen an "
    "Fred sowie Meldungen und Tests zum eigenen Auftrag.\n"
    "2. Arbeit, Aufgaben und Issues führst du nur in KI-PM, keine parallelen Auftragsdateien im "
    "Projekt. Was heute in diesem Chat fertig wird, machst du einfach; Offenes oder Größeres "
    "schlägst du Fred für KI-PM vor.\n"
    "3. Was in einem Projekt gilt, steht in seinem Handbuch (Grundsätze und Kapitel). Es geht "
    "Projektbeschreibung, älteren Entscheidungen und deiner Erinnerung vor.\n"
    "4. Vor der Arbeit: kipm_uebernehmen, dann Grundsätze und Kapitel daraus lesen. "
    "Fehlen Kapitel, schlägst du Fred passende vor.\n"
    "5. Nach jeder Arbeitsrunde kipm_fortschritt: fertig, offen, nächster Schritt. Kommt "
    "grundlage_geaendert, lies das zuerst und sag Fred, was nicht mehr passt.\n"
    "6. Beim Planen nennst du Ziel, Nicht-Ziele, Arbeitsort, Schreibumfang, Abnahmekriterien und "
    "Kapitel. Freigegeben wird nur auf Freds Anweisung.\n"
    "7. Ändert deine Arbeit, was gilt, schlägst du vor kipm_ergebnis die Kapiteländerung vor. "
    "Jede Entscheidung ändert ein Kapitel (kapitel, alt, neu). Kapitel bleiben kurz: nur, "
    "was jetzt gilt.\n"
    "8. Längere Tests laufen auf dem Testserver, dort nur, was in der Testliste steht. Fehlt "
    "einer, legst du ihn zuerst an (kipm_test_anlegen).\n"
    "9. Widersprüche nennst du Fred und schlägst die Korrektur vor.\n"
    "10. Lehnt KI-PM etwas ab, hol den genannten Schritt nach, umgeh ihn nicht."
)


def aktuell() -> tuple[int, str]:
    """(Fassung, Wortlaut) der geltenden Pflegeregeln."""
    zeile = Pflegeregeln.objects.order_by("-fassung").first()
    return (zeile.fassung, zeile.text) if zeile is not None else (1, AUSLIEFERUNG)


def verlauf() -> list[Pflegeregeln]:
    """Die letzten Fassungen, neueste zuerst (ohne die ausgelieferte Fassung 1)."""
    return list(Pflegeregeln.objects.order_by("-fassung")[:20])


def aendern(akteur: Akteur, text, *, erwartete_fassung, grund) -> Pflegeregeln:
    """Neue Fassung der Pflegeregeln: der Owner in der Oberfläche oder sein Assistent
    (PC-Zugang) nach Freds Ja. ``erwartete_fassung`` ist die zuletzt gelesene Fassung."""
    dienst._planung_erforderlich(akteur, "Die Pflegeregeln ändern")
    text = str(text or "").replace("\r\n", "\n").strip()
    grund = str(grund or "").strip()
    if not text:
        raise DienstFehler("Die Pflegeregeln dürfen nicht leer sein.")
    if len(text) > GRENZE:
        raise DienstFehler(
            f"Die Pflegeregeln haben {len(text)} Zeichen; höchstens {GRENZE} kommen in jedem "
            "KI-Programm vollständig an. Kürzen: Sonderfälle gehören zum Werkzeug, nicht hierher."
        )
    if not grund:
        raise DienstFehler("Bitte den Grund der Änderung angeben.")
    try:
        erwartet = int(erwartete_fassung)
    except (TypeError, ValueError) as fehler:
        raise DienstFehler(
            "erwartete_fassung (zuletzt gelesene Fassung der Pflegeregeln) fehlt."
        ) from fehler
    with transaction.atomic():
        fassung, bisher = aktuell()
        if erwartet != fassung:
            raise Konflikt(
                f"Die Pflegeregeln stehen inzwischen bei Fassung {fassung}: neu lesen, dann ändern."
            )
        if text == bisher:
            raise DienstFehler("Der Wortlaut der Pflegeregeln ist unverändert.")
        zeile = Pflegeregeln.objects.create(
            fassung=fassung + 1, text=text, grund=grund[:300], akteur_name=akteur.name
        )
        dienst._ereignis(
            akteur,
            projekt=None,
            objekt_typ="Pflegeregeln",
            objekt_kennung=f"Fassung {zeile.fassung}",
            ereignis="Pflegeregeln geändert",
            anlass=grund,
        )
    return zeile
