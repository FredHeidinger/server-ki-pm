"""KIPM-47 (Befund NEX-731, 01.12.2026): Die Werkbank fragt Schritte unter ihrem Schrittnamen an
(`<Plankennung>-A-<Zeit>-<Kennung>…`), meldet deren Ausgang aber mit der Plankennung. KI-PM klärte
nur gleichnamige Versuche: ein gescheiterter Übernahmeschritt blieb ungeklärt, und der nächste
Versuch nach Freds „Übernahme freigeben“ scheiterte mit VORHERIGER_VERSUCH_UNGEKLAERT, bis erst
„Weiterbauen“ alles klärte. Zwei Klicks statt einem."""

import pytest

from steuerung.models import WerkbankOperation
from tests.test_werkbank_lauf import PLAN, ereignis, plan, schritt

pytestmark = pytest.mark.django_db

#: echter Schrittname aus NEX-731 (Werkbank-Outbox, 01.12.2026 13:30)
SCHRITT = "t3-dateiregeltest-A-20261201131949-ba8eb0-t3-dateiregeltest-v1"


def test_fehler_mit_plankennung_klaert_den_versuch_unter_dem_schrittnamen(
    client, w_ausfuehrung, w_instanz
):
    plan(client, w_ausfuehrung, w_instanz, pakete=("t3-dateiregeltest",))
    kw = {"paket": SCHRITT, "phase": "uebernahme", "planfassung": PLAN}
    assert schritt(client, w_ausfuehrung, w_instanz, **kw)["erlaubt"]
    ereignis(
        client, w_ausfuehrung, w_instanz, "fehler",
        {"paket": "t3-dateiregeltest", "code": "SCHRITT_FEHLGESCHLAGEN", "text": "Klasse C"},
    )  # fmt: skip
    op = WerkbankOperation.objects.get(art="schritt", paket=SCHRITT)
    assert op.klaerung == "geklaert" and op.ausgang_art == "fehlschlag"
    zwei = schritt(client, w_ausfuehrung, w_instanz, versuch=2, **kw)
    assert zwei["erlaubt"] and zwei["grund_code"] is None


def test_erfolg_mit_plankennung_klaert_als_erfolg(client, w_ausfuehrung, w_instanz):
    plan(client, w_ausfuehrung, w_instanz, pakete=("t3-dateiregeltest",))
    kw = {"paket": SCHRITT, "phase": "uebernahme", "planfassung": PLAN}
    assert schritt(client, w_ausfuehrung, w_instanz, **kw)["erlaubt"]
    ereignis(
        client, w_ausfuehrung, w_instanz, "paket_status",
        {"paket": "t3-dateiregeltest", "zustand": "erledigt", "versuche": 1},
    )  # fmt: skip
    op = WerkbankOperation.objects.get(art="schritt", paket=SCHRITT)
    assert op.klaerung == "geklaert" and op.ausgang_art == "erfolg"


def test_kuerzere_plankennung_klaert_nicht_das_laengere_paket(client, w_ausfuehrung, w_instanz):
    plan(client, w_ausfuehrung, w_instanz, pakete=("t3", "t3-dateiregeltest"))
    kw = {"paket": SCHRITT, "phase": "uebernahme", "planfassung": PLAN}
    assert schritt(client, w_ausfuehrung, w_instanz, **kw)["erlaubt"]
    ereignis(
        client, w_ausfuehrung, w_instanz, "fehler",
        {"paket": "t3", "code": "SCHRITT_FEHLGESCHLAGEN", "text": "anderes Paket"},
    )  # fmt: skip
    assert WerkbankOperation.objects.get(art="schritt", paket=SCHRITT).klaerung == "ungeklaert"
