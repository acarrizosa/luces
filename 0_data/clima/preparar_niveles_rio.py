"""Daily levels of the Paraguay River, September-December 2026, for clima_luces.qmd.

- Asunción and Villeta: daily readings of Paraguay's weather and hydrology agency (DMH), as republished by
  the project crecidas-paraguay (https://github.com/marcioadr88/crecidas-paraguay, data CC BY-NC-SA 4.0).
  The DMH site itself refuses scripted downloads.
- Formosa (Argentina), on the other bank in front of Alberdi: daily readings of the Prefectura Naval
  Argentina, from the public API of the Instituto Nacional del Agua (https://alerta.ina.gob.ar/a5, series 57).
- The other ports: DMH readings of single days quoted by the press, typed by hand with their link in
  niveles_rio_prensa.csv.

Output: niveles_rio.csv (fecha, puerto, nivel_m, tipo, url).

Usage:  python preparar_niveles_rio.py
"""
import io
from pathlib import Path

import pandas as pd
import requests

AQUI = Path(__file__).parent
REPO = "https://raw.githubusercontent.com/marcioadr88/crecidas-paraguay/HEAD/datos/"
INA = "https://alerta.ina.gob.ar/a5/obs/puntual/series/57/observaciones"


def main():
    partes = []
    for puerto, archivo in [("Asunción", "niveles_diarios.csv"), ("Villeta", "sur/villeta_diarios.csv")]:
        r = requests.get(REPO + archivo, timeout=60)
        r.raise_for_status()
        partes.append(pd.read_csv(io.StringIO(r.text)).assign(puerto=puerto, tipo="diario", url=REPO + archivo))
    r = requests.get(INA, params={"timestart": "2026-09-01", "timeend": "2027-01-31"}, timeout=60)
    r.raise_for_status()
    ina = pd.DataFrame([{"fecha": o["timestart"][:10], "nivel_m": float(o["valor"])} for o in r.json()])
    ina = ina.groupby("fecha", as_index=False)["nivel_m"].mean()
    partes.append(ina.assign(puerto="Formosa (frente a Alberdi)", tipo="diario", url=INA))
    partes.append(pd.read_csv(AQUI / "niveles_rio_prensa.csv").assign(tipo="prensa"))
    todo = pd.concat(partes)[["fecha", "puerto", "nivel_m", "tipo", "url"]].sort_values(["puerto", "fecha"])
    assert todo["nivel_m"].between(-2, 40).all() and not todo.duplicated(["fecha", "puerto"]).any()
    todo.to_csv(AQUI / "niveles_rio.csv", index=False)
    print(todo.groupby("puerto")["fecha"].agg(["min", "max", "size"]).to_string())


if __name__ == "__main__":
    main()
