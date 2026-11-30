"""KIPM-44 (Befund der Gegenprüfung zu KIPM-38): Werkbank-Aufträge dürfen Chats nicht als
übernehmbar erscheinen, und die Vorschau eines Aktionsvorschlags nennt die Werkbank statt eines
Chats, wenn die Freigabe den Auftrag automatisch der Werkbank zuweist."""

import pytest

from steuerung import api, auftragsaktionen, dienst, werkbank
from tests.conftest import arbeitspaket
from tests.test_auftragsaktionen import _schnitt, chat, nex90, planer, planung  # noqa: F401

pytestmark = pytest.mark.django_db

CHAT_SATZ = "Danach freigegeben: Ein Chat übernimmt ihn mit „weiter“."


def test_werkbank_auftrag_ist_fuer_chats_nicht_uebernehmbar(akteur, projekt, w_pbindung):
    a = arbeitspaket(akteur, projekt)
    werkbank.zuweisen(akteur, a, w_pbindung, freigeben=True)
    a.refresh_from_db()
    assert api._auftrag_json(a)["uebernehmbar"] is False


def test_chat_auftrag_bleibt_uebernehmbar(akteur, projekt, w_pbindung):
    """Altverträglich, darum von Anfang an grün."""
    a = arbeitspaket(akteur, projekt)
    dienst.auftrag_freigeben(akteur, a)
    a.refresh_from_db()
    assert api._auftrag_json(a)["uebernehmbar"] is True


def test_neuschnitt_vorschau_nennt_die_werkbank(akteur, nex90, planer, w_pbindung):  # noqa: F811
    werkbank.automatik_setzen(akteur, w_pbindung, an=True)
    w = auftragsaktionen.auswirkungen(_schnitt(planer, nex90))
    assert w["gueltig"], w
    assert CHAT_SATZ not in w["hinweise"]
    assert any("Werkbank" in h and "freigegeben" in h for h in w["hinweise"])


def test_neuschnitt_vorschau_ohne_automatik_nennt_den_chat(nex90, planer):  # noqa: F811
    """Altverträglich, darum von Anfang an grün."""
    w = auftragsaktionen.auswirkungen(_schnitt(planer, nex90))
    assert CHAT_SATZ in w["hinweise"]
