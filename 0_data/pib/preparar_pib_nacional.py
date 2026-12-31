"""National GDP of Paraguay for clima_luces.qmd, from the IMF World Economic Outlook (WEO).

The WEO takes Paraguay's historical national accounts from the Banco Central del Paraguay
(base year 2014) and adds IMF projections after the latest actual year. The script asks the
IMF's public SDMX API for three series and writes them, one row per year, to
pib_nacional_fmi_weo.csv (next to this script):

- NGDP:   GDP at current prices, guaraníes
- NGDPD:  GDP at current prices, US dollars
- NGDP_R: GDP at constant prices, guaraníes of 2014

Usage:  python preparar_pib_nacional.py   (run once; clima_luces.qmd only reads the output)
"""
import csv
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

API = "https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/PRY.{}.A?startPeriod=2019&endPeriod=2027&detail=full"
OUT = Path(__file__).with_name("pib_nacional_fmi_weo.csv")
SERIES = {"NGDP": "pib_corriente_millones_gs", "NGDPD": "pib_corriente_millones_usd",
          "NGDP_R": "pib_constante_millones_gs_2014"}


def serie(indicador: str) -> tuple[dict, dict]:
    """Values by year (in millions) and the attributes of one WEO series for Paraguay."""
    with urllib.request.urlopen(API.format(indicador), timeout=120) as r:
        raiz = ET.fromstring(r.read())
    atributos = {}
    for e in raiz.iter():
        if e.get("COUNTRY") == "PRY" or e.get("UPDATE_DATE"):
            atributos.update(e.attrib)
    valores = {int(e.get("TIME_PERIOD")): float(e.get("OBS_VALUE")) / 1e6
               for e in raiz.iter() if e.get("TIME_PERIOD") and e.get("OBS_VALUE")}
    return valores, atributos


def main():
    datos, attrs = {}, {}
    for indicador, columna in SERIES.items():
        valores, attrs[indicador] = serie(indicador)
        for anio, v in valores.items():
            datos.setdefault(anio, {})[columna] = round(v, 1)
    ultimo_real = int(attrs["NGDP"]["LATEST_ACTUAL_ANNUAL_DATA"])
    publicado = attrs["NGDP"].get("PUBLICATION_DATE", "")[:10]
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["anio", *SERIES.values(), "tipo_cambio_implicito_gs_usd", "dato", "fuente"])
        for anio in sorted(datos):
            d = datos[anio]
            tc = d["pib_corriente_millones_gs"] / d["pib_corriente_millones_usd"]
            w.writerow([anio, *(d[c] for c in SERIES.values()), round(tc, 1),
                        "observado (BCP)" if anio <= ultimo_real else "proyección del FMI",
                        f"FMI, World Economic Outlook, publicado el {publicado}"])
    print(f"Saved {OUT} (latest actual year: {ultimo_real}, WEO published {publicado})")


if __name__ == "__main__":
    main()
