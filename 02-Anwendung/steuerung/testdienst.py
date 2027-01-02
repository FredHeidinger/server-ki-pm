"""Ergebnisse vom Testserver (KIPM-70, KIPM-72).

KI-PM holt sie ab, der Testserver meldet sich nie: Das Serverskript ``kipm-testergebnisse`` fragt
mit einem Schlüssel, der dort nur lesen darf, und reicht die Antwort an ``manage.py testdienst
eintragen`` weiter. Gestartet, geändert oder gelöscht wird dort nichts; gestartet wird am PC
(05-Testdienst/pc/testdienst.py). Gefragt wird für alle aktiven Projekte.

Die Antwort sind fremde Daten. Hier wird nur ihre Form geprüft: Was nicht passt, wird übergangen
und genannt, nie geraten. Texte werden gekürzt, bevor irgendetwas in ihnen sucht: Während des
Eintragens kann sonst niemand schreiben. Was ein Lauf bewirkt, regelt allein ``tests_liste.py``.
"""

import contextlib
import datetime
import json
import re
import shlex

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone

from . import tests_liste
from .dienst import DienstFehler
from .models import Projekt, Testlauf

FASSUNG = 1
GRENZE = datetime.timedelta(minutes=15)
# Weit über dem, was der Testdienst je nennt; mehr kommt nur von einem gestörten Testserver.
LAEUFE_HOECHSTENS = 100
BEFEHL_LAENGE = 4000
HINWEISE_HOECHSTENS = 100
_TEXTE = {"test": 40, "ausgang": 40, "stand": 200}
# So viele nicht eingetragene Läufe nennt der Hinweis einzeln.
_EINZELN = 3


def projekte() -> list[str]:
    """Für diese Projekte wird gefragt: jedes aktive. Ein Name, den der Testdienst nicht annimmt,
    hielte sonst die ganze Frage auf."""
    alle = Projekt.objects.filter(aktiv=True).values_list("kennung", flat=True)
    return sorted(k for k in alle if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", k))


def _offene_laeufe():
    """Läufe auf dem Testserver, die er noch kennt."""
    offen = Testlauf.objects.filter(ausgang=Testlauf.LAEUFT, dienst_fehlt_seit=None)
    return offen.exclude(laufkennung="")


def _zeit(wert) -> datetime.datetime | None:
    try:
        zeit = datetime.datetime.fromisoformat(str(wert))
    except ValueError:
        return None
    return zeit if timezone.is_aware(zeit) and 2000 < zeit.year < 2100 else None


def _text(wert, *, ende: int = 0, anfang: int = 0) -> str:
    text = wert if isinstance(wert, str) else ""
    return text[-ende:] if ende else text[:anfang]


def _zahl(wert, liste: list) -> int | None:
    """Wie viele Tests übersprungen wurden, mindestens so viele, wie genannt sind; ``None``: nicht
    bekannt."""
    return max(wert, len(liste)) if type(wert) is int and 0 <= wert < 10**6 else None


def _speicherbar(eintrag: dict) -> bool:
    """Halbe Zeichen (JSON erlaubt sie) nimmt die Datenbank nicht an."""
    try:
        json.dumps(eintrag, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return False
    return True


def _eigene_kennung(projekt: Projekt, wert) -> bool:
    muster = rf"{re.escape(projekt.kennung)}-\d{{8}}-\d{{6}}"
    return isinstance(wert, str) and re.fullmatch(muster, wert) is not None


def _meldung(projekt: Projekt, eintrag) -> dict | None:
    """Der Eintrag in der Form, die ``serverlauf_melden`` erwartet, oder ``None``."""
    if not isinstance(eintrag, dict) or not _speicherbar(eintrag):
        return None
    kennung, befehl = eintrag.get("kennung"), eintrag.get("befehl")
    rueckgabe, uebersprungen = eintrag.get("rueckgabe"), eintrag.get("uebersprungen")
    # Läufe aus der Zeit vor KIPM-72 nennen diese zwei nicht.
    hinweise = eintrag.get("hinweise") or []
    ungesichert = eintrag.get("ungesichert") or False
    beginn, ende = _zeit(eintrag.get("beginn")), _zeit(eintrag.get("ende"))
    passt = (
        _eigene_kennung(projekt, kennung)
        and all(isinstance(eintrag.get(feld), str) for feld in _TEXTE)
        and isinstance(befehl, list)
        and all(isinstance(teil, str) for teil in befehl)
        and sum(len(teil) + 3 for teil in befehl) <= BEFEHL_LAENGE  # auch ein leerer Teil zählt
        and (rueckgabe is None or type(rueckgabe) is int and abs(rueckgabe) < 2**31)
        and isinstance(uebersprungen, list)
        and isinstance(hinweise, list)
        and isinstance(ungesichert, bool)
        and beginn is not None
        and (ende is not None or eintrag.get("ende") is None)
    )
    if not passt:
        return None
    jetzt = timezone.now()  # die Uhr des Testservers kann vorgehen
    return {feld: eintrag[feld][:laenge] for feld, laenge in _TEXTE.items()} | {
        "kennung": kennung,
        "ungesichert": ungesichert,
        "hinweise": [_text(h, anfang=500) for h in hinweise[:HINWEISE_HOECHSTENS]],
        "befehl": shlex.join(befehl),
        "rueckgabe": rueckgabe,
        "beginn": min(beginn, jetzt),
        "ende": min(ende, jetzt) if ende else None,
        "grund": _text(eintrag.get("grund"), anfang=1000),
        "ausgabe": _text(eintrag.get("protokoll"), ende=tests_liste.AUSGABE_LESEN),
        "uebersprungen": [_text(u, anfang=600) for u in uebersprungen[:1000]],
        "uebersprungen_zahl": _zahl(eintrag.get("uebersprungen_zahl"), uebersprungen),
    }


def _antwort(text: str) -> dict:
    try:
        antwort = json.loads(text)
    except (ValueError, RecursionError):
        antwort = None
    if (
        not isinstance(antwort, dict)
        or antwort.get("fassung") != FASSUNG
        or not isinstance(antwort.get("laeufe"), dict)
    ):
        raise DienstFehler("Die Antwort des Testservers ist nicht lesbar; geändert wurde nichts.")
    return antwort["laeufe"]


def eintragen(text: str, *, gelesen_am: datetime.datetime | None = None) -> dict:
    """Eine Antwort des Testservers übernehmen, je Projekt in der Reihenfolge der Läufe. Zurück
    kommt, wie viele Läufe eingetragen wurden und je Projekt, welche nicht und warum."""
    eingetragen, uebergangen = 0, {}
    antwort = _antwort(text)
    # Gesucht wird in der Antwort, nicht mit ihr in der Datenbank: Ihre Namen können alles sein.
    for projekt in Projekt.objects.filter(aktiv=True):
        if projekt.kennung not in antwort:
            continue
        eintraege = antwort[projekt.kennung]
        if not isinstance(eintraege, list):
            neu, nicht = 0, ["Angaben nicht lesbar"]
        elif len(eintraege) > LAEUFE_HOECHSTENS:
            neu, nicht = 0, [f"{len(eintraege)} Läufe auf einmal, mehr als erlaubt"]
        else:
            neu, nicht = _projekt_eintragen(projekt, eintraege, gelesen_am)
        eingetragen += neu
        if nicht:
            uebergangen[projekt.kennung] = nicht
    return {"eingetragen": eingetragen, "uebergangen": uebergangen}


def _projekt_eintragen(projekt: Projekt, eintraege: list, gelesen_am) -> tuple[int, list[str]]:
    eingetragen, uebergangen, meldungen = 0, [], []
    for eintrag in eintraege:
        meldung = _meldung(projekt, eintrag)
        if meldung:
            meldungen.append(meldung)
        else:
            kennung = eintrag.get("kennung") if isinstance(eintrag, dict) else None
            name = kennung if _eigene_kennung(projekt, kennung) else "Ein Lauf"
            uebergangen.append(f"{name}: Angaben nicht lesbar")
    fertig = set(
        Testlauf.objects.filter(test__projekt=projekt)
        .exclude(laufkennung="")
        .exclude(ausgang=Testlauf.LAEUFT)
        .values_list("laufkennung", flat=True)
    )
    offen = [m for m in meldungen if m["kennung"] not in fertig]
    for meldung in offen:
        with contextlib.suppress(DienstFehler, DatabaseError):  # unten nennt es seinen Grund
            tests_liste.falsch_gemeldeten_schliessen(projekt, meldung)
    for meldung in sorted(offen, key=lambda m: (m["beginn"], m["kennung"])):
        try:  # ein Lauf hält die anderen nicht auf
            eingetragen += tests_liste.serverlauf_melden(projekt, meldung) is not None
        except DienstFehler as fehler:
            uebergangen.append(f"{meldung['kennung']}: {fehler}")
        except DatabaseError:
            uebergangen.append(f"{meldung['kennung']}: ließ sich nicht speichern")
    # Ein Lauf, dessen Eintrag nicht passt, gilt als unbekannt: So bleibt er nicht ewig offen.
    tests_liste.serverlaeufe_abgleichen(projekt, {m["kennung"] for m in meldungen}, gelesen_am)
    return eingetragen, uebergangen


def warnung(projekt: Projekt) -> str:
    """Satz für Kasten und Testliste, wenn das Projekt auf Ergebnisse wartet oder Tests auf dem
    Testserver hat und keine mehr ankommen, oder wenn sich Läufe nicht eintragen ließen; sonst
    leer. Der Stand kommt von ``kipm-testergebnisse``."""
    try:
        stand = json.loads(settings.KIPM_TESTDIENST_STAND.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stand = None
    stand = stand if isinstance(stand, dict) else {}
    return " ".join(s for s in (_nicht_abgeholt(projekt, stand), _uebergangen(projekt, stand)) if s)


def _uebergangen(projekt: Projekt, stand: dict) -> str:
    """Bleibt stehen, bis der Lauf passt (Test angelegt, Ort eingetragen) oder der Testdienst ihn
    nicht mehr kennt."""
    je_projekt = stand.get("uebergangen")
    gruende = je_projekt.get(projekt.kennung) if isinstance(je_projekt, dict) else None
    if not isinstance(gruende, list) or not gruende:
        return ""
    texte = [
        " ".join(tests_liste.ohne_schluessel(str(g)[:300]).split()).rstrip(".")
        for g in gruende[:_EINZELN]
    ]
    weitere = len(gruende) - len(texte)
    return (
        "Vom Testserver nicht eingetragen: "
        + "; ".join(texte)
        + (f"; und {weitere} weitere" if weitere else "")
        + "."
    )


def _nicht_abgeholt(projekt: Projekt, stand: dict) -> str:
    letzter = _zeit(stand.get("letzter_abruf"))
    # Den Beginn meldet niemand: Ohne diese Warnung sähe man einen fehlenden Lauf nicht.
    erwartet = letzter is not None and tests_liste.hat_servertests(projekt)
    if not erwartet and not _offene_laeufe().filter(test__projekt=projekt).exists():
        return ""
    if letzter and timezone.now() - letzter <= GRENZE:
        return ""
    seit = (
        f"seit {timezone.localtime(letzter):%d.%m.%Y %H:%M} nicht mehr" if letzter else "noch nie"
    )
    fehler = tests_liste.ohne_schluessel(str(stand.get("fehler") or "")[:2000])
    fehler = " ".join(fehler.split())[:300]
    return (
        f"Vom Testserver wurden {seit} Ergebnisse abgeholt"
        + (f" (gemeldet wurde: „{fehler}“)" if fehler else "")
        + ". Ein Lauf dort geht weiter; sein Ergebnis kommt nach, sobald die Verbindung steht."
    )
