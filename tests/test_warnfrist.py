"""Warnfrist je Prüfungstyp (Issue #56).

Jeder Prüfungstyp kann eine eigene Warnfrist haben; ohne eigenen Wert gilt die
Standard-Warnfrist. Die Frist trennt nur „nicht fällig“ von „warnung“ –
„abgelaufen“ hängt allein am Fälligkeitsdatum.
"""
import sqlite3
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from tests.xls_platzhalter import schreibe_xls, zeile
from u_checker.checker import check_examinations, warnfrist_fuer
from web.app import _analyse_faelligkeiten, app

heute = date.today()


def _in(tage: int) -> date:
    return heute + timedelta(days=tage)


@pytest.fixture
def client(tmp_path):
    app.config["TESTING"] = True
    app.config["DATA_DIR"] = tmp_path
    app.config["SECRET_KEY"] = "test-secret"
    with app.test_client() as c:
        yield c


def _status(personen, pers_nr, typ):
    for p in personen:
        if p.pers_nr == pers_nr:
            for pr in p.pruefungen:
                if pr.typ == typ:
                    return pr.status
    return None


# --- warnfrist_fuer ---

def test_warnfrist_fuer_eigener_wert_gewinnt():
    assert warnfrist_fuer("FSK", 90, {"FSK": 30}) == 30


def test_warnfrist_fuer_ohne_eigenen_wert_standard():
    assert warnfrist_fuer("G25", 90, {"FSK": 30}) == 90
    assert warnfrist_fuer("G25", 90, None) == 90


# --- check_examinations ---

def test_fsk_ausserhalb_eigener_frist_nicht_faellig(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [
        zeile("FSK", _in(50), "001"),
        zeile("G25", _in(50), "002"),
    ])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["G25", "FSK"],
                                  warn_days_je_typ={"FSK": 30})
    assert _status(personen, "001", "FSK") is None
    assert _status(personen, "002", "G25") == "warnung"


def test_fsk_innerhalb_eigener_frist_warnung(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [zeile("FSK", _in(20), "001")])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["FSK"],
                                  warn_days_je_typ={"FSK": 30})
    assert _status(personen, "001", "FSK") == "warnung"


def test_grenze_genau_auf_der_frist_ist_warnung(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [
        zeile("FSK", _in(30), "001"),
        zeile("FSK", _in(31), "002"),
    ])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["FSK"],
                                  warn_days_je_typ={"FSK": 30})
    assert _status(personen, "001", "FSK") == "warnung"
    assert _status(personen, "002", "FSK") is None


def test_ohne_eigenen_wert_gilt_standard(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [zeile("FSK", _in(50), "001")])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["FSK"])
    assert _status(personen, "001", "FSK") == "warnung"


def test_eigene_frist_kann_laenger_als_standard_sein(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [zeile("G26", _in(100), "001")])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["G26"],
                                  warn_days_je_typ={"G26": 120})
    assert _status(personen, "001", "G26") == "warnung"


def test_abgelaufen_haengt_nicht_an_der_frist(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [zeile("FSK", _in(-1), "001")])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["FSK"],
                                  warn_days_je_typ={"FSK": 1})
    assert _status(personen, "001", "FSK") == "abgelaufen"


def test_kein_mitnehmen_anderer_typen(tmp_path):
    """Bekommt eine Person wegen G25 eine Mail, wird ihre noch nicht fällige FSK nicht mitgenommen."""
    xls = schreibe_xls(tmp_path / "e.xls", [
        zeile("G25", _in(60), "001"),
        zeile("FSK", _in(50), "001"),
    ])
    personen = check_examinations(str(xls), warn_days=90, pruefungstypen=["G25", "FSK"],
                                  warn_days_je_typ={"FSK": 30})
    assert [pr.typ for pr in personen[0].pruefungen] == ["G25"]


# --- _analyse_faelligkeiten: Liste ohne E-Mail nutzt dieselbe Frist ---

def test_ohne_email_liste_nutzt_frist_je_typ(tmp_path):
    xls = schreibe_xls(tmp_path / "e.xls", [
        zeile("FSK", _in(50), "001", email=None),
        zeile("G25", _in(50), "001", email=None),
    ])
    _, ohne_email = _analyse_faelligkeiten(str(xls), 90, ["G25", "FSK"], {"FSK": 30})
    assert [pr["typ"] for pr in ohne_email[0]["pruefungen"]] == ["G25"]


# --- Einstellungsseite ---

def _settings_post(client, **extra):
    data = {"warn_days": "90", "pruefungstypen": "G25,G26,FSK", "archiv_tage": "365"}
    data.update(extra)
    return client.post("/settings", data=data, follow_redirects=True)


def _db_wert(tmp_path, key):
    with sqlite3.connect(tmp_path / "checker.db") as db:
        row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def test_settings_zeigt_feld_je_aktivem_typ(client):
    _settings_post(client)
    html = client.get("/settings").data.decode()
    for typ in ("G25", "G26", "FSK"):
        assert f'name="warn_days_typ_{typ}"' in html


def test_settings_zeigt_kein_feld_fuer_inaktiven_typ(client):
    _settings_post(client, pruefungstypen="G25")
    html = client.get("/settings").data.decode()
    assert 'name="warn_days_typ_G25"' in html
    assert 'name="warn_days_typ_FSK"' not in html


def test_settings_speichert_warnfrist_je_typ(client, tmp_path):
    response = _settings_post(client, warn_days_typ_FSK="30", warn_days_typ_G25="")
    assert "Einstellungen gespeichert" in response.data.decode()
    assert _db_wert(tmp_path, "warn_days_typ_FSK") == "30"
    assert _db_wert(tmp_path, "warn_days_typ_G25") == ""


def test_settings_zeigt_gespeicherten_wert_wieder_an(client):
    _settings_post(client, warn_days_typ_FSK="30")
    html = client.get("/settings").data.decode()
    assert 'name="warn_days_typ_FSK" value="30"' in html


@pytest.mark.parametrize("wert", ["0", "366", "abc", "-5", "3.5"])
def test_settings_lehnt_ungueltige_warnfrist_ab(client, tmp_path, wert):
    _settings_post(client)  # gültiger Ausgangszustand
    response = _settings_post(client, warn_days="45", warn_days_typ_FSK=wert)
    html = response.data.decode()
    assert "Ungültige Warnfrist für FSK" in html
    assert _db_wert(tmp_path, "warn_days_typ_FSK") is None
    assert _db_wert(tmp_path, "warn_days") == "90"  # nichts gespeichert


# --- Routen reichen die Fristen an die Analyse weiter ---

def _capture_analyse():
    captured = {}

    def fake(xls_path, warn_days, pruefungstypen, warn_days_je_typ=None):
        captured.update(warn_days=warn_days, pruefungstypen=pruefungstypen, je_typ=warn_days_je_typ)
        return [], []

    return captured, fake


def test_analyse_route_reicht_fristen_je_typ_weiter(client, tmp_path):
    _settings_post(client, warn_days_typ_FSK="30", warn_days_typ_G26="")
    (tmp_path / "latest.xls").write_bytes(b"dummy")
    captured, fake = _capture_analyse()
    with patch("web.app._analyse_faelligkeiten", side_effect=fake):
        client.post("/faelligkeiten/analyse")
    assert captured["warn_days"] == 90
    assert captured["je_typ"] == {"FSK": 30}


def test_senden_route_reicht_fristen_je_typ_weiter(client, tmp_path):
    _settings_post(client, warn_days_typ_FSK="30")
    (tmp_path / "latest.xls").write_bytes(b"dummy")
    captured, fake = _capture_analyse()
    with patch("web.app._analyse_faelligkeiten", side_effect=fake), \
         patch("web.app.send_notifications", return_value=0), \
         patch("web.app.send_summary"):
        client.post("/faelligkeiten/senden", data={"pers_nr": "001"})
    assert captured["je_typ"] == {"FSK": 30}


def test_wert_fuer_inaktiven_typ_wirkt_nicht(client, tmp_path):
    _settings_post(client, warn_days_typ_FSK="30")
    _settings_post(client, pruefungstypen="G25,G26")  # FSK entfernt, Wert bleibt gespeichert
    assert _db_wert(tmp_path, "warn_days_typ_FSK") == "30"
    (tmp_path / "latest.xls").write_bytes(b"dummy")
    captured, fake = _capture_analyse()
    with patch("web.app._analyse_faelligkeiten", side_effect=fake):
        client.post("/faelligkeiten/analyse")
    assert captured["je_typ"] == {}
