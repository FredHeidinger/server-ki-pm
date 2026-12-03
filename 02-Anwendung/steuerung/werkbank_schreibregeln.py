"""Schreibregeln der Werkbank (KIPM-48, E-421; Vertrag ``vertrag/kipm-werkbank-schreibregeln-1``).

Die Werkbank meldet je Projektbindung den vollständigen Regelstand; KI-PM speichert ihn und prüft
damit den Schreibumfang eines Auftrags, der an diese Werkbank geht, schon beim Freigeben. Die
Bedeutung jedes Felds steht hier fest; die Werkbank liefert nur die Werte.
"""

import json
import re

from django.db import transaction
from django.utils import timezone

from . import dienst, werkbank
from .models import Auftrag, WerkbankInstanz, WerkbankProjektbindung, WerkbankZuweisung

SCHEMA_VERSION = 1
CODE = "WERKBANK_SCHREIBREGEL"
_HUELLE = {"art", "schema_version", "projektbindung_id", "regeln"}
_FELDER = {
    "werkbank_version": str,
    "max_bereiche": int,
    "stammdateien": bool,
    "globs": bool,
    "nur_einfache_zeichen": bool,
    "verbotene_teile": list,
    "verbotene_praefixe": list,
    "gesperrt": list,
}
_TEXT_MAX = 200
_LISTE_MAX = 200
_TEIL = re.compile(r"[A-Za-z0-9_.-]+")
_PLATZHALTER = set("*?[]")
_HANDLUNG = "Meldung nach Vertrag kipm-werkbank-schreibregeln/1 korrigieren."


def _ungueltig(text: str) -> werkbank.WerkbankFehler:
    return werkbank.WerkbankFehler(400, "UNGUELTIGE_NACHRICHT", text, _HANDLUNG)


def _text(wert, feld: str) -> str:
    if not isinstance(wert, str) or not wert.strip() or len(wert) > _TEXT_MAX:
        raise _ungueltig(f"{feld} muss ein Text mit 1 bis {_TEXT_MAX} Zeichen sein.")
    return wert


def _relativ(pfad: str) -> bool:
    teile = pfad.rstrip("/").split("/")
    return (
        not pfad.startswith("/")
        and ":" not in pfad
        and "\\" not in pfad
        and all(t and t not in (".", "..") for t in teile)
    )


def regeln_pruefen(regeln) -> dict:
    """Die Regeln einer Meldung, genau nach Vertrag; sonst ``WerkbankFehler`` 400."""
    if not isinstance(regeln, dict) or set(regeln) != set(_FELDER):
        raise _ungueltig("regeln braucht genau die Felder " + ", ".join(sorted(_FELDER)) + ".")
    for feld, typ in _FELDER.items():
        wert = regeln[feld]
        if type(wert) is not typ:
            raise _ungueltig(f"{feld} hat den falschen Typ.")
    _text(regeln["werkbank_version"], "werkbank_version")
    if not 1 <= regeln["max_bereiche"] <= 100:
        raise _ungueltig("max_bereiche muss zwischen 1 und 100 liegen.")
    for feld in ("verbotene_teile", "verbotene_praefixe", "gesperrt"):
        if len(regeln[feld]) > _LISTE_MAX:
            raise _ungueltig(f"{feld} hat mehr als {_LISTE_MAX} Einträge.")
    for feld in ("verbotene_teile", "verbotene_praefixe"):
        for wert in regeln[feld]:
            _text(wert, feld)
    for eintrag in regeln["gesperrt"]:
        if not isinstance(eintrag, dict) or set(eintrag) != {"pfad", "grund"}:
            raise _ungueltig("Jeder Eintrag in gesperrt hat genau pfad und grund.")
        if not _relativ(_text(eintrag["pfad"], "gesperrt.pfad")):
            raise _ungueltig("gesperrt.pfad muss repo-relativ sein.")
        _text(eintrag["grund"], "gesperrt.grund")
    return regeln


def _bindung(instanz: WerkbankInstanz, roh) -> WerkbankProjektbindung:
    if type(roh) is not int:
        raise _ungueltig("projektbindung_id muss eine Zahl sein.")
    pb = (
        WerkbankProjektbindung.objects.filter(pk=roh, instanz=instanz)
        .select_related("projekt")
        .first()
    )
    if pb is None or not werkbank.projekt_erlaubt(instanz, pb.projekt):
        raise werkbank.WerkbankFehler(
            404,
            "NICHT_GEFUNDEN",
            "Diese Projektbindung gibt es für diese Werkbank nicht.",
            "Eine Projektbindung aus dem Abgleich dieser Werkbank verwenden.",
        )
    return pb


def melden(instanz: WerkbankInstanz, roh: bytes) -> dict:
    """Vollständigen Regelstand speichern; ein gleicher Stand ändert nichts."""
    if len(roh) > werkbank.MAX_NACHRICHT_BYTES:
        raise _ungueltig("Die Nachricht ist zu groß.")
    try:
        nachricht = json.loads(roh)
    except (ValueError, UnicodeDecodeError) as fehler:
        raise _ungueltig("Die Nachricht ist kein JSON.") from fehler
    if not isinstance(nachricht, dict) or set(nachricht) != _HUELLE:
        raise _ungueltig("Die Nachricht braucht genau " + ", ".join(sorted(_HUELLE)) + ".")
    if nachricht["art"] != "schreibregeln" or nachricht["schema_version"] != SCHEMA_VERSION:
        raise _ungueltig("art muss schreibregeln und schema_version 1 sein.")
    regeln = regeln_pruefen(nachricht["regeln"])
    with transaction.atomic():
        pb = _bindung(instanz, nachricht["projektbindung_id"])
        pb = WerkbankProjektbindung.objects.select_for_update().get(pk=pb.pk)
        geaendert = pb.schreibregeln != regeln
        if geaendert:
            pb.schreibregeln = regeln
            pb.schreibregeln_am = timezone.now()
            pb.save(update_fields=["schreibregeln", "schreibregeln_am"])
            dienst._ereignis(
                dienst.Akteur(None, None, f"Werkbank {instanz.name}", False),
                projekt=pb.projekt,
                objekt_typ="Werkbank-Projektbindung",
                objekt_kennung=str(pb.pk),
                ereignis="Werkbank-Schreibregeln gemeldet",
                anlass=f"Werkbank {regeln['werkbank_version']}",
            )
    return {
        "ok": True,
        "projektbindung_id": pb.pk,
        "geaendert": geaendert,
        "gemeldet": pb.schreibregeln_am.isoformat(timespec="seconds"),
    }


# --- Prüfung des Schreibumfangs -------------------------------------------------------------


def _verstoss(pfad: str, regeln: dict) -> str | None:
    if not regeln["globs"] and _PLATZHALTER & set(pfad):
        return "keine Platzhalter (*, ?, [ ]): Ordner mit / am Ende oder einzelne Dateien nennen"
    teile = pfad.rstrip("/").split("/")
    if regeln["nur_einfache_zeichen"] and (
        pfad.startswith("/") or not all(_TEIL.fullmatch(t) and t not in (".", "..") for t in teile)
    ):
        return "nur einfache Zeichen (A–Z, a–z, 0–9, _ . -) in repo-relativen Pfaden"
    for t in teile:
        klein = t.casefold()
        if klein in {v.casefold() for v in regeln["verbotene_teile"]}:
            return f"geschützter Teil „{t}“"
        for praefix in regeln["verbotene_praefixe"]:
            if klein.startswith(praefix.casefold()):
                return f"geschützter Teil „{praefix}…“"
    if not regeln["stammdateien"] and not pfad.endswith("/") and len(teile) < 2:
        return (
            "keine Datei im Repo-Stamm: einen Ordner davor nennen oder den Auftrag im Chat machen"
        )
    vergleich = pfad.casefold()
    for g in regeln["gesperrt"]:
        gesperrt = g["pfad"].casefold()
        if (
            vergleich == gesperrt
            or (gesperrt.endswith("/") and vergleich.startswith(gesperrt))
            or (vergleich.endswith("/") and gesperrt.startswith(vergleich))
        ):
            return f"gesperrter Bereich {g['pfad']}: {g['grund']}"
    return None


def verstoesse(pfade: list[str], regeln: dict) -> list[tuple[str, str]]:
    """Je verletzender Zeile (Pfad, Regel); die Höchstzahl als Eintrag mit leerem Pfad."""
    gefunden = [(p, v) for p in pfade if (v := _verstoss(p, regeln)) is not None]
    if len(pfade) > regeln["max_bereiche"]:
        gefunden.append(("", f"höchstens {regeln['max_bereiche']} Zeilen im Schreibumfang"))
    return gefunden


def ziel_bindung(auftrag: Auftrag) -> WerkbankProjektbindung | None:
    """Die Werkbank, an die der Auftrag geht: bestehende Zuweisung, sonst die Automatik."""
    z = (
        WerkbankZuweisung.objects.filter(auftrag_id=auftrag.pk)
        .select_related("projektbindung")
        .first()
    )
    if z is not None:
        return z.projektbindung
    return werkbank.automatik_ziel(auftrag)


def pruefpunkt(auftrag: Auftrag, rev) -> "dienst.Pruefpunkt | None":
    """Prüfpunkt nur, wenn der Auftrag an eine Werkbank mit gemeldeten Regeln geht."""
    if auftrag.pk is None or not rev.muster:
        return None
    pb = ziel_bindung(auftrag)
    regeln = pb.schreibregeln if pb is not None else None
    if not regeln:
        return None
    gefunden = verstoesse(rev.muster, regeln)
    if not gefunden:
        return dienst.Pruefpunkt(True, "Schreibumfang passt zu den Regeln der Werkbank", code=CODE)
    text = "Schreibumfang verletzt die Regeln der Werkbank: " + "; ".join(
        f"„{p}“: {v}" if p else v for p, v in gefunden
    )
    return dienst.Pruefpunkt(False, text, _hinweis(auftrag, rev, gefunden), code=CODE)


def _hinweis(auftrag: Auftrag, rev, gefunden) -> str:
    from . import wissensgraph

    ort = rev.arbeitsort
    kennungen = wissensgraph.kennungen_fuer(
        auftrag.projekt, arbeitsort=ort, pfade=[p for p, _ in gefunden if p], anlass="zuschnitt"
    )
    teile = []
    if kennungen:
        teile.append("Es gelten " + ", ".join(kennungen) + ".")
    if ort is not None:
        teile.append(
            f"Vor dem Neuschneiden kipm_was_gilt mit arbeitsort={ort.kennung} und "
            "anlass=zuschnitt lesen."
        )
    return " ".join(teile)
