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
    "Worte gehören wörtlich in fred_sagte. Erfinde sie nie. Frei sind nur Lesen, Meldungen zum "
    "eigenen Auftrag und offene Fragen an Fred.\n"
    "2. Arbeit, Aufgaben und Issues führst du nur in KI-PM; keine parallelen Auftragsdateien im "
    "Projektordner. Was heute in diesem Chat fertig wird, machst du einfach; Offenes oder "
    "Größeres schlägst du Fred für KI-PM vor.\n"
    "3. Was in einem Projekt gilt, steht in seinem Handbuch (Grundsätze und Kapitel). Es geht "
    "der Projektbeschreibung, älteren Entscheidungen und deiner Erinnerung vor.\n"
    "4. Vor der Arbeit: kipm_uebernehmen, dann Grundsätze und Kapitel aus der Antwort lesen. "
    "Hat der Auftrag kein Kapitel, schlägst du Fred die passenden vor.\n"
    "5. Nach jeder Arbeitsrunde kipm_fortschritt: fertig, offen, nächster Schritt. Meldet die "
    "Antwort grundlage_geaendert, liest du das zuerst und sagst Fred, was nicht mehr passt.\n"
    "6. Wer einen Auftrag plant, nennt Ziel, Nicht-Ziele, Arbeitsort, Schreibumfang, "
    "Abnahmekriterien und seine Kapitel. Freigegeben wird nur auf Freds Anweisung.\n"
    "7. Ändert deine Arbeit, was gilt, schlägst du vor kipm_ergebnis die Kapiteländerung vor. "
    "Eine Entscheidung ist immer eine Änderung an einem Kapitel (kapitel, alt, neu).\n"
    "8. Kapitel bleiben kurz und enthalten nur, was jetzt gilt.\n"
    "9. Bemerkst du einen Widerspruch, sagst du es Fred und schlägst die Korrektur vor.\n"
    "10. Lehnt KI-PM etwas ab, nennt die Antwort den fehlenden Schritt. Hol ihn nach, umgeh "
    "ihn nicht."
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
