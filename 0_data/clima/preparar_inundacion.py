"""NASA daily flood maps over Paraguay, December 2026, for clima_luces.qmd.

Source: NASA LANCE, VCDWD_L3_NRT, VIIRS global flood product (NOAA-20 and NOAA-21), 7.5 arc-second grid
(about 230 m; the detail of the sensor is 375 m). The layer Flood_3Day_250m combines the daytime passes of
three days, which removes most cloud shadows. Its codes are 0 = no water, 1 = normal surface water,
2 = recurring flood (land that floods most years), 3 = unusual flood, 255 = no value: cloud, or high ground,
which the product does not evaluate because it cannot flood (about a fifth of Paraguay, half of Asunción).
https://www.earthdata.nasa.gov/data/instruments/viirs/near-real-time-data/nrt-global-flood-products

LAADS keeps these files from 17 December 2026, so the maps start with the passes of 15-17 December. Earlier
days are only on LANCE's near-real-time server, which needs a separate permission.

Output, next to this script: inundacion_2026_12.npz, with one map per window on the window of
distritos_15s.npz at twice its resolution (each light pixel holds 2 x 2 flood pixels). In each window a
pixel takes the highest code seen on any day (unusual flood > recurring > normal water > dry).

It needs the NASA Earthdata token of 0_data/luces/preparar_luces.py.

Usage:  python preparar_inundacion.py
"""
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import h5py
import numpy as np
import requests

AQUI = Path(__file__).parent
sys.path.insert(0, str(AQUI.parent / "luces"))
from preparar_luces import CACHE, LAADS, TESELAS, token  # noqa: E402

PRODUCTO = "VCDWD_L3_NRT"
CAPA = "Flood_3Day_250m"
LADO = 4800   # pixels per tile side
VENTANAS = {"d17_22": (date(2026, 12, 17), date(2026, 12, 22)),
            "d23_29": (date(2026, 12, 23), date(2026, 12, 29))}
DIARIOS = CACHE / "inundacion"


def pedir(url: str, cabeceras: dict | None = None) -> requests.Response:
    """GET with retries: the archive drops connections when it is busy."""
    for intento in range(5):
        try:
            r = requests.get(url, headers=cabeceras, timeout=120)
            if r.status_code < 500:
                return r
        except requests.RequestException:
            if intento == 4:
                raise
        time.sleep(3 * (intento + 1))
    return r


def dia_a_ventana(dia: date, r0: int, c0: int, forma: tuple, tok: str) -> tuple[date, str]:
    """One day's map cut to the window, saved in the cache."""
    destino = DIARIOS / f"{dia}.npz"
    if destino.exists():
        return dia, "ya estaba"
    r = pedir(f"{LAADS}/{PRODUCTO}/{dia.year}/{dia.timetuple().tm_yday:03d}.json")
    lista = [c for c in r.json()["content"] if any(f".h{h:02d}v{v:02d}." in c["name"] for h, v in TESELAS)] if r.ok else []
    if len(lista) != len(TESELAS):
        return dia, f"sin publicar ({len(lista)} teselas)"
    mapa = np.full(forma, 255, dtype=np.uint8)
    for a in lista:
        h, v = int(a["name"].split(".")[2][1:3]), int(a["name"].split(".")[2][4:6])
        a0, a1 = max(r0, v * LADO), min(r0 + forma[0], (v + 1) * LADO)
        b0, b1 = max(c0, h * LADO), min(c0 + forma[1], (h + 1) * LADO)
        r = pedir(a["downloadsLink"], {"Authorization": f"Bearer {tok}"})
        if not r.ok or len(r.content) != a["size"]:
            return dia, f"ERROR {r.status_code} {a['name']}"
        with tempfile.NamedTemporaryFile(suffix=".h5") as t:
            t.write(r.content)
            t.flush()
            with h5py.File(t.name, "r") as f:
                ds = f["HDFEOS/GRIDS/Flood_Composite/Data Fields"][CAPA]
                assert ds.shape == (LADO, LADO), a["name"]
                mapa[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = ds[a0 - v * LADO:a1 - v * LADO, b0 - h * LADO:b1 - h * LADO]
    DIARIOS.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(destino, mapa=mapa, archivos=np.array([a["name"] for a in lista]))
    return dia, "nuevo"


def main():
    z = np.load(AQUI.parent / "luces" / "distritos_15s.npz")
    r0, c0, forma = 2 * int(z["r0"]), 2 * int(z["c0"]), tuple(2 * n for n in z["ids"].shape)
    tok = token()
    ini, fin = min(v[0] for v in VENTANAS.values()), max(v[1] for v in VENTANAS.values())
    dias = [ini + timedelta(k) for k in range((fin - ini).days + 1)]
    with ThreadPoolExecutor(3) as ex:
        for dia, r in ex.map(lambda d: dia_a_ventana(d, r0, c0, forma, tok), dias):
            print(dia, r)
    salida, archivos = {}, []
    for nombre, (a, b) in VENTANAS.items():
        comp, dias_vistos = np.full(forma, 255, dtype=np.uint8), np.zeros(forma, dtype=np.uint8)
        for d in dias:
            if not a <= d <= b or not (DIARIOS / f"{d}.npz").exists():
                continue
            with np.load(DIARIOS / f"{d}.npz") as f:
                m, arch = f["mapa"], f["archivos"]
            visto = m != 255
            comp = np.where(visto, np.where(comp == 255, m, np.maximum(comp, m)), comp)
            dias_vistos += visto
            archivos += arch.tolist()
        salida[nombre], salida[f"dias_{nombre}"] = comp, dias_vistos
        dentro = np.repeat(np.repeat(z["ids"] > 0, 2, 0), 2, 1)
        print(f"{nombre}: with a value {(comp[dentro] != 255).mean():.1%} of Paraguay; unusual flood "
              f"{(comp[dentro] == 3).mean():.1%}, recurring {(comp[dentro] == 2).mean():.1%}, "
              f"normal water {(comp[dentro] == 1).mean():.1%}")
    np.savez_compressed(AQUI / "inundacion_2026_12.npz", archivos=np.array(archivos), r0=r0, c0=c0, **salida)


if __name__ == "__main__":
    main()
