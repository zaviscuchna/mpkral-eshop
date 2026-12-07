"""Skladové zásoby po barvách a velikostech.

Velikost je text, který se rovnou ukazuje zákazníkovi i v administraci:
  "52"          běžná velikost
  "52 zkr."     zkrácená (v Pohodě kód s velikostí 252)
  "52 prodl."   prodloužená (v Pohodě 652)
  "nadměr"      zakázkový nadměr, zákazník napíše své míry (v Pohodě 999)

Sklad nikdy nebrání objednávce: co není skladem, se ušije. Objednávka si jen
odebere kusy, které skladem jsou, a zapíše si kolik („ze_skladu“), aby se daly
vrátit, když se zruší.
"""
import re

from .db import ted

VELIKOSTI = [46, 48, 50, 52, 54, 56, 58, 60, 62, 64, 66]
NADMER = "nadměr"
RADY = [("", "Běžné"), (" zkr.", "Zkrácené"), (" prodl.", "Prodloužené")]
_PRIPONA_POHODY = {"0": "", "2": " zkr.", "6": " prodl."}
_VEL = re.compile(r"(\d{2})( zkr\.| prodl\.)?")


def zakladni(kategorie):
    """Velikosti, které jde objednat u každého produktu, i když nemá skladovou kartu."""
    return [str(v) for v in (VELIKOSTI[:-1] if kategorie == "Kraťasy" else VELIKOSTI)]


def je_velikost(v):
    return v == NADMER or bool(_VEL.fullmatch(v or ""))


def razeni(v):
    """Běžné, zkrácené, prodloužené, nadměr; uvnitř podle čísla."""
    if v == NADMER:
        return (9, 0)
    m = _VEL.fullmatch(v)
    if not m:
        return (8, 0)
    return ([p for p, _ in RADY].index(m.group(2) or ""), int(m.group(1)))


def z_kodu_pohody(kod):
    """'P248030011001' → '48 zkr.'; '…999…' → 'nadměr'; nesmysl → None."""
    m = re.fullmatch(r"[A-Z](\d)(\d\d)\d{6,}", kod or "")
    if not m:
        return None
    if m.group(1) + m.group(2) == "999":
        return NADMER
    pripona = _PRIPONA_POHODY.get(m.group(1))
    return None if pripona is None else m.group(2) + pripona


def nabidka(con, produkt_id, kategorie):
    """Velikosti, které produkt nabízí: základní řada + všechno, co má skladovou kartu."""
    vel = set(zakladni(kategorie))
    vel |= {r[0] for r in con.execute(
        "SELECT DISTINCT s.velikost FROM sklad s JOIN varianta v ON v.id = s.varianta_id WHERE v.produkt_id = ?",
        (produkt_id,))}
    return sorted(vel, key=razeni)


def ma_sklad(con, produkt_id):
    return con.execute("SELECT 1 FROM sklad s JOIN varianta v ON v.id = s.varianta_id WHERE v.produkt_id = ?"
                       " LIMIT 1", (produkt_id,)).fetchone() is not None


def stav(con, varianta_id):
    """{velikost: ks}; záporné stavy z Pohody zůstávají, ať je obsluha vidí."""
    return {r["velikost"]: r["ks"] for r in con.execute(
        "SELECT velikost, ks FROM sklad WHERE varianta_id = ?", (varianta_id,))}


def nastav(con, varianta_id, velikost, ks, kod=None):
    con.execute(
        "INSERT INTO sklad (varianta_id, velikost, ks, kod, upraveno) VALUES (?,?,?,?,?) "
        "ON CONFLICT(varianta_id, velikost) DO UPDATE SET ks = excluded.ks, upraveno = excluded.upraveno"
        + (", kod = excluded.kod" if kod else ""),
        (varianta_id, velikost, int(ks), kod or "", ted()))


def odeber(con, polozky):
    """Při objednávce: z každé velikosti vezme nejvýš to, co je skladem. Zapíše do položek 'ze_skladu'."""
    for p in polozky:
        vzato = {}
        for vel, ks in p["velikosti"].items():
            if vel == NADMER:
                continue
            r = con.execute("SELECT ks FROM sklad WHERE varianta_id = ? AND velikost = ?",
                            (p["varianta_db"], vel)).fetchone()
            n = min(ks, max(r["ks"], 0)) if r else 0
            if n:
                con.execute("UPDATE sklad SET ks = ks - ?, upraveno = ? WHERE varianta_id = ? AND velikost = ?",
                            (n, ted(), p["varianta_db"], vel))
                vzato[vel] = n
        p["ze_skladu"] = vzato
    return polozky


def vrat(con, polozky):
    """Zrušená objednávka: kusy, které si vzala ze skladu, se vrátí."""
    vraceno = 0
    for p in polozky:
        for vel, n in (p.get("ze_skladu") or {}).items():
            if p.get("varianta_db") and n > 0:
                cur = con.execute("UPDATE sklad SET ks = ks + ?, upraveno = ? WHERE varianta_id = ? AND velikost = ?",
                                  (n, ted(), p["varianta_db"], vel))
                vraceno += n if cur.rowcount else 0
        p["ze_skladu"] = {}
    return vraceno
