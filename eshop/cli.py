"""Příkazy pro správu z terminálu:

  flask --app eshop publikovat
  flask --app eshop pridat-uzivatele mamka "Jméno Příjmení" --adresa https://…   → odkaz pro nastavení hesla
  flask --app eshop zaloha /cesta/soubor.db
  flask --app eshop sklad-z-pohody zasoby.pdf|zasoby.tsv [--naostro]  → bez --naostro jen náhled
"""
import re
import secrets
import sqlite3
from datetime import datetime, timedelta

import click

from .db import db, ted, zapis_audit
from .katalog import publikovat
from . import pohoda, sklad


def registruj(app):
    @app.cli.command("publikovat")
    def publikovat_cmd():
        ok, zprava = publikovat()
        click.echo(zprava if ok else "CHYBA: " + zprava)
        raise SystemExit(0 if ok else 1)

    @app.cli.command("pridat-uzivatele")
    @click.argument("login")
    @click.argument("jmeno")
    @click.option("--role", type=click.Choice(["obsluha", "spravce"]), default="obsluha")
    @click.option("--adresa", required=True, help="Veřejná adresa webu, např. https://mpkral.cz")
    def pridat(login, jmeno, role, adresa):
        login = login.strip().lower()
        u = db().execute("SELECT id FROM uzivatel WHERE login = ?", (login,)).fetchone()
        uid = u["id"] if u else db().execute("INSERT INTO uzivatel (login, jmeno, role, vytvoren) VALUES (?,?,?,?)",
                                             (login, jmeno, role, ted())).lastrowid
        token = secrets.token_urlsafe(32)
        plati = (datetime.now() + timedelta(days=3)).isoformat(timespec="seconds")
        db().execute("UPDATE uzivatel SET nastavovaci_token = ?, token_plati_do = ? WHERE id = ?", (token, plati, uid))
        zapis_audit("terminál", "odkaz pro nastavení hesla", f"{login} ({role})")
        db().commit()
        click.echo(f"{adresa.rstrip('/')}/admin/nastavit-heslo/{token}")
        click.echo(f"(platí 3 dny, do {plati})")

    @app.cli.command("zaloha")
    @click.argument("cil")
    def zaloha(cil):
        """Konzistentní kopie databáze i za běhu (sqlite backup API)."""
        dst = sqlite3.connect(cil)
        db().backup(dst)
        dst.close()
        click.echo(cil)

    @app.cli.command("sklad-z-pohody")
    @click.argument("soubor", type=click.Path(exists=True, dir_okay=False))
    @click.option("--naostro", is_flag=True, help="Zapsat do databáze a přestavět web. Bez toho jen náhled.")
    def sklad_z_pohody(soubor, naostro):
        """Stavy z Pohody přepíšou sklad v e-shopu (jen karty, které jdou přiřadit)."""
        import tempfile
        from collections import Counter, defaultdict
        tsv = soubor
        if soubor.lower().endswith(".pdf"):
            tsv = tempfile.mkstemp(suffix=".tsv")[1]
            pohoda.pdf_na_tsv(soubor, tsv)
        karty = pohoda.nacti_karty(tsv)
        varianty = {(r["produkt_id"], r["nazev"]): r["id"] for r in db().execute(
            "SELECT id, produkt_id, nazev FROM varianta")}
        ok, nic = pohoda.prirad(karty, varianty)
        souhrn = defaultdict(int)
        for vid, vel, ks, kod in ok:
            souhrn[(vid, vel)] += ks
        dvakrat = [k for k, n in Counter((vid, vel) for vid, vel, _, _ in ok).items() if n > 1]
        jmena = {r["id"]: f"{r['produkt_id']} · {r['nazev']}" for r in db().execute("SELECT id, produkt_id, nazev FROM varianta")}
        click.echo(f"Karet v sestavě: {len(karty)}, přiřazeno {len(ok)}, nepřiřazeno {len(nic)}.")
        po_barvach = defaultdict(lambda: [0, 0])
        for (vid, vel), ks in souhrn.items():
            po_barvach[vid][0] += 1
            po_barvach[vid][1] += max(ks, 0)
        for vid, (n, ks) in sorted(po_barvach.items(), key=lambda x: jmena[x[0]]):
            click.echo(f"  {jmena[vid]:45} {n:3} velikostí  {ks:5} ks skladem")
        zaporne = [(jmena[vid], vel, ks) for (vid, vel), ks in souhrn.items() if ks < 0]
        if zaporne:
            click.echo("V mínusu (na webu se ukáže 0 ks): " + "; ".join(f"{j} {v}: {k}" for j, v, k in zaporne))
        if dvakrat:
            click.echo("POZOR, víc karet na stejnou velikost (sečteno): " + ", ".join(f"{jmena[v]} {x}" for v, x in dvakrat))
        if nic:
            duvody = defaultdict(lambda: [0, 0, set()])
            for kod, nazev, ks, duvod in nic:
                d = duvody[(duvod, re.sub(r"[.\s-]*(NADMĚR|nadměr|Nadměr).*$", "", nazev).strip())]
                d[0] += 1
                d[1] += max(ks, 0)
            click.echo("Nepřiřazeno:")
            for (duvod, nazev), (n, ks, _) in sorted(duvody.items()):
                click.echo(f"  {nazev:45} {n:3} karet {ks:5} ks  ({duvod})")
        if not naostro:
            click.echo("Jen náhled. Zapsat: přidejte --naostro.")
            return
        for (vid, vel), ks in souhrn.items():
            kod = next(k for v, x, _, k in ok if v == vid and x == vel)
            sklad.nastav(db(), vid, vel, ks, kod=kod)
        zapis_audit("terminál", "sklad z Pohody", f"{len(souhrn)} velikostí, {sum(max(k, 0) for k in souhrn.values())} ks")
        db().commit()
        ok_pub, zprava = publikovat()
        click.echo("Zapsáno. " + (zprava if ok_pub else "CHYBA publikace: " + zprava))
