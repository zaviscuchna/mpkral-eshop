"""Import skladových zásob z POHODY (tisková sestava „Skladové zásoby“ uložená do PDF).

PDF se převede `pdftotext -tsv` (poppler) na slova se souřadnicemi; sloupce se
najdou podle hlavičky (Kód, Název, Text, M.j.). Velikost se čte z kódu karty
(eshop.sklad.z_kodu_pohody), produkt a barva z názvu karty — barevná část kódu
v Pohodě není jednotná, název ano.
"""
import csv
import re
import shutil
import subprocess
from collections import defaultdict

from .sklad import z_kodu_pohody

# název karty v Pohodě → id produktu v e-shopu
PRODUKTY = [
    (r"^Bunda KING", "bunda-king"),
    (r"^Kalhoty do pasu KING", "kalhoty-pas-king"),
    (r"^Kalhoty lacl KING", "kalhoty-s-laclem-king"),
    (r"^Kraťasy nad kolene KING", "kratasy-king"),
    (r"^Kombinéza .*s bílými pruhy", "kombineza-s-pruhy"),
]
# barva z názvu karty → název barvy v e-shopu (u daného produktu)
BARVY = {
    "kombineza-s-pruhy": [(r"sv\.\s?modr", "modrá s bílými pruhy"), (r"zelen", "zelená s bílými pruhy")],
    "*": [(r"modro-čern", "modro-černá"), (r"zeleno-čern", "zeleno-černá"),
          (r"černo-červen", "černo-červená"), (r"šedo-oranž", "šedo-oranžová")],
}
_CISLO = re.compile(r"-?\d[\d  ]*(,\d+)?")


def pdf_na_tsv(pdf, tsv):
    if not shutil.which("pdftotext"):
        raise RuntimeError("Na tomhle počítači chybí pdftotext (balíček poppler-utils).")
    subprocess.run(["pdftotext", "-tsv", str(pdf), str(tsv)], check=True, timeout=60)


def nacti_karty(tsv):
    """[(kód, název, ks)] ze sestavy Skladové zásoby."""
    slova = []
    with open(tsv, encoding="utf-8", newline="") as f:
        for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            if r and r[0] == "5":
                slova.append((int(r[1]), float(r[6]), float(r[7]), float(r[8]), r[11]))
    hlavicka = {t: x for _, x, _, _, t in slova if t in ("Kód", "Název", "Text", "M.j.", "Typ")}
    if not {"Kód", "Název", "Text", "M.j."} <= hlavicka.keys():
        raise ValueError("Tohle nevypadá jako sestava „Skladové zásoby“ z Pohody (chybí sloupce Kód/Název/Text/M.j.).")
    radky = defaultdict(list)
    for s, x, y, w, t in slova:
        radky[(s, round(y, 1))].append((x, w, t))
    karty = []
    for _, ws in sorted(radky.items()):
        kod = [t for x, _, t in ws if abs(x - hlavicka["Kód"]) < 1.5]
        typ = [t for x, _, t in ws if abs(x - hlavicka.get("Typ", 0)) < 1.5]
        if not kod or (typ and typ[0] != "Karta"):
            continue
        nazev = " ".join(t for x, _, t in sorted(ws) if hlavicka["Název"] - 1 < x < hlavicka["Text"] - 2)
        konec = hlavicka["M.j."]
        cisla = [t for x, w, t in ws if _CISLO.fullmatch(t) and konec - 14 < x + w < konec - 1]
        if len(cisla) != 1:
            raise ValueError(f"U karty {kod[0]} nejde jednoznačně přečíst stav zásoby ({cisla}).")
        ks = int(float(cisla[0].replace(" ", "").replace(" ", "").replace(",", ".")))
        karty.append((kod[0], nazev, ks))
    if not karty:
        raise ValueError("V sestavě nejsou žádné skladové karty.")
    return karty


def prirad(karty, varianty):
    """varianty: {(produkt_id, název barvy): varianta_id}. Vrací (přiřazené, nepřiřazené).

    přiřazené: [(varianta_id, velikost, ks, kód)], nepřiřazené: [(kód, název, ks, důvod)]
    """
    ok, nic = [], []
    for kod, nazev, ks in karty:
        vel = z_kodu_pohody(kod)
        pid = next((p for vzor, p in PRODUKTY if re.search(vzor, nazev)), None)
        if vel is None:
            nic.append((kod, nazev, ks, "kód bez velikosti"))
            continue
        if pid is None:
            nic.append((kod, nazev, ks, "produkt není v e-shopu"))
            continue
        barva = next((b for vzor, b in BARVY.get(pid, BARVY["*"]) if re.search(vzor, nazev, re.I)), None)
        vid = varianty.get((pid, barva))
        if vid is None:
            nic.append((kod, nazev, ks, "barva není v e-shopu"))
            continue
        ok.append((vid, vel, ks, kod))
    return ok, nic
