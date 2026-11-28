"""Aufbau der Übersichtsmail (Issue #55): ein Block je Prüfungstyp,
darin ABGELAUFEN vor WARNUNG, jeweils alphabetisch nach Nachname, Vorname."""
from datetime import date, timedelta

from u_checker.checker import Person, Pruefung
from u_checker.mailer import _build_zusammenfassung

_BESCHREIBUNG = {
    "G25": "G25-Beispiel-Untersuchung",
    "G26": "G26-Beispiel-Untersuchung",
    "FSK": "Beispiel-Führerscheinkontrolle",
}


def _pr(typ, tage, beschreibung=None):
    datum = date.today() + timedelta(days=tage)
    return Pruefung(
        typ=typ,
        beschreibung=_BESCHREIBUNG[typ] if beschreibung is None else beschreibung,
        datum=datum,
        status="abgelaufen" if tage <= 0 else "warnung",
    )


def _person(pers_nr, vorname, nachname, *pruefungen):
    return Person(pers_nr=pers_nr, vorname=vorname, nachname=nachname,
                  email=f"{pers_nr}@example.com", pruefungen=list(pruefungen))


def _body(persons, typ_reihenfolge=None):
    msg = _build_zusammenfassung(
        persons, ["uebersicht@example.com"],
        template="{zusammenfassung}", typ_reihenfolge=typ_reihenfolge,
    )
    return msg["body"]


def _zeilen(body):
    return body.split("\n")


def test_bloecke_in_reihenfolge_der_typ_liste():
    persons = [
        _person("001", "Max", "Mustermann", _pr("FSK", 10), _pr("G25", 10), _pr("G26", 10)),
    ]
    body = _body(persons, typ_reihenfolge=["G25", "G26", "FSK"])

    pos_g25 = body.index("G25-Beispiel-Untersuchung")
    pos_g26 = body.index("G26-Beispiel-Untersuchung")
    pos_fsk = body.index("Beispiel-Führerscheinkontrolle")
    assert pos_g25 < pos_g26 < pos_fsk


def test_typ_ausserhalb_der_liste_kommt_alphabetisch_ans_ende():
    persons = [
        _person("001", "Max", "Mustermann", _pr("G26", 10), _pr("FSK", 10), _pr("G25", 10)),
    ]
    body = _body(persons, typ_reihenfolge=["G26"])

    pos_g26 = body.index("G26-Beispiel-Untersuchung")
    pos_fsk = body.index("Beispiel-Führerscheinkontrolle")
    pos_g25 = body.index("G25-Beispiel-Untersuchung")
    assert pos_g26 < pos_fsk < pos_g25


def test_ohne_typ_liste_alphabetisch_nach_kuerzel():
    persons = [_person("001", "Max", "Mustermann", _pr("G26", 10), _pr("FSK", 10))]
    body = _body(persons)
    assert body.index("Beispiel-Führerscheinkontrolle") < body.index("G26-Beispiel-Untersuchung")


def test_ueberschrift_ist_nur_die_beschreibung():
    persons = [_person("001", "Max", "Mustermann", _pr("G26", 10))]
    zeilen = _zeilen(_body(persons, ["G26"]))
    assert zeilen[0] == "G26-Beispiel-Untersuchung"


def test_ueberschrift_faellt_auf_kuerzel_zurueck_ohne_beschreibung():
    persons = [_person("001", "Max", "Mustermann", _pr("G26", 10, beschreibung=""))]
    zeilen = _zeilen(_body(persons, ["G26"]))
    assert zeilen[0] == "G26"


def test_zeile_enthaelt_keine_beschreibung_mehr():
    persons = [_person("001", "Max", "Mustermann", _pr("G25", 10))]
    zeilen = _zeilen(_body(persons, ["G25"]))
    eintrag = [z for z in zeilen if "Mustermann" in z][0]
    assert "G25-Beispiel-Untersuchung" not in eintrag
    assert eintrag.startswith("    - Mustermann, Max – ")
    assert eintrag.endswith("(in 10 Tagen)")


def test_abgelaufen_vor_warnung_innerhalb_eines_typs():
    persons = [
        _person("001", "Anna", "Aachen", _pr("G25", 10)),
        _person("002", "Zoe", "Zander", _pr("G25", -5)),
    ]
    zeilen = _zeilen(_body(persons, ["G25"]))
    assert zeilen == [
        "G25-Beispiel-Untersuchung",
        "  ABGELAUFEN:",
        f"    - Zander, Zoe – {(date.today() - timedelta(days=5)).strftime('%d.%m.%Y')}",
        "  WARNUNG:",
        f"    - Aachen, Anna – {(date.today() + timedelta(days=10)).strftime('%d.%m.%Y')} (in 10 Tagen)",
    ]


def test_alphabetisch_nach_nachname_dann_vorname():
    persons = [
        _person("001", "Paula", "Probe", _pr("G25", 30)),
        _person("002", "Max", "Mustermann", _pr("G25", 10)),
        _person("003", "Anna", "Mustermann", _pr("G25", 50)),
        _person("004", "Ben", "Beispiel", _pr("G25", 20)),
    ]
    zeilen = [z for z in _zeilen(_body(persons, ["G25"])) if z.startswith("    - ")]
    namen = [z.split(" – ")[0].removeprefix("    - ") for z in zeilen]
    assert namen == ["Beispiel, Ben", "Mustermann, Anna", "Mustermann, Max", "Probe, Paula"]


def test_sortierung_ignoriert_gross_kleinschreibung_und_umlaute():
    persons = [
        _person("001", "Paula", "Probe", _pr("G26", 10)),
        _person("002", "Olaf", "Ömuster", _pr("G26", 10)),
        _person("003", "Anna", "muster", _pr("G26", 10)),
        _person("004", "Zoe", "Zander", _pr("G26", 10)),
    ]
    zeilen = [z for z in _zeilen(_body(persons, ["G26"])) if z.startswith("    - ")]
    namen = [z.split(" – ")[0].removeprefix("    - ") for z in zeilen]
    assert namen == ["muster, Anna", "Ömuster, Olaf", "Probe, Paula", "Zander, Zoe"]


def test_leerer_teilblock_entfaellt():
    persons = [_person("001", "Max", "Mustermann", _pr("FSK", 7))]
    body = _body(persons, ["FSK"])
    assert "WARNUNG:" in body
    assert "ABGELAUFEN:" not in body


def test_typ_ohne_eintraege_erscheint_nicht():
    persons = [_person("001", "Max", "Mustermann", _pr("G25", 10))]
    body = _body(persons, ["G25", "G26", "FSK"])
    assert "G26-Beispiel-Untersuchung" not in body
    assert "Beispiel-Führerscheinkontrolle" not in body


def test_leerzeile_zwischen_bloecken():
    persons = [_person("001", "Max", "Mustermann", _pr("G25", 10), _pr("G26", 10))]
    zeilen = _zeilen(_body(persons, ["G25", "G26"]))
    idx = zeilen.index("G26-Beispiel-Untersuchung")
    assert zeilen[idx - 1] == ""


def test_person_mit_mehreren_typen_erscheint_in_jedem_block():
    persons = [_person("001", "Max", "Mustermann", _pr("G25", -1), _pr("FSK", 10))]
    body = _body(persons, ["G25", "FSK"])
    assert body.count("Mustermann, Max") == 2


def test_zaehler_im_template_ueber_alle_typen():
    persons = [
        _person("001", "Max", "Mustermann", _pr("G25", -1), _pr("FSK", 10)),
        _person("002", "Anna", "Muster", _pr("G26", -3), _pr("G25", 20)),
    ]
    msg = _build_zusammenfassung(
        persons, ["uebersicht@example.com"],
        template="{anzahl_personen}|{anzahl_abgelaufen}|{anzahl_warnung}",
        typ_reihenfolge=["G25", "G26", "FSK"],
    )
    assert msg["body"] == "2|2|2"


def test_ohne_personen_leere_zusammenfassung():
    assert _body([], ["G25"]) == ""
