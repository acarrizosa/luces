"""NASA daily flood maps over Paraguay, December 2026, for clima_luces.qmd.

Source: NASA LANCE, VCDWD_L3_NRT, VIIRS global flood product (NOAA-20 and NOAA-21), 7.5 arc-second grid
(about 230 m; the detail of the sensor is 375 m). The layer Flood_3Day_250m combines the daytime passes of
three days, which removes most cloud shadows. Its codes are 0 = no water, 1 = normal surface water,
2 = recurring flood (land that floods most years), 3 = unusual flood, 255 = no value: cloud, or high ground,
which the product does not evaluate because it cannot flood (about a fifth of Paraguay, half of Asunción).
https://www.earthdata.nasa.gov/data/instruments/viirs/near-real-time-data/nrt-global-flood-products

LAADS keeps these files from 17 December 2026. Earlier days come from the same product in GIBS, the map server
behind NASA Worldview (layer VIIRS_Combined_Flood_3-Day), which is public. GIBS serves it as an image on a slightly
different grid, one colour per code: on 20 and 28 December 2026, when both sources exist, 97-98 % of the flood
pixels fall in the same place and the flooded area differs by less than 0.3 %.

Until 16 December the product leaves much of the urban ground without a value, also on clear days: on 9-15 December it
evaluated 12 % of the brightest low ground of Asunción and Central and 91 % of the unlit one; from the 17th on, both are
near 100 %. The source is not the reason, because on 17-25 December both leave the same ground without a value. No notice
of a change by NASA was found.

Output, next to this script, on the window of distritos_15s.npz at twice its resolution (each light pixel holds
2 x 2 flood pixels). In each window a pixel takes the highest code seen on any day (unusual flood > recurring >
normal water > dry):
- inundacion_2026_12.npz: the windows of VENTANAS, only from LAADS, for the figures and the estimates;
- inundacion_periodos.npz: those of PERIODOS, for the interactive maps, only inside Paraguay (0 outside). `periodos`
  has the name, first and last day of each one, and `sin_valor` marks the pixels without a value on any day of any
  period: the high ground. A 255 anywhere else means that clouds hid the pixel for the whole period.

It needs the NASA Earthdata token of 0_data/luces/preparar_luces.py.

Usage:  python preparar_inundacion.py
"""
import io
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import h5py
import numpy as np
import requests
from PIL import Image

AQUI = Path(__file__).parent
sys.path.insert(0, str(AQUI.parent / "luces"))
from preparar_luces import CACHE, LAADS, TESELAS, token  # noqa: E402

PRODUCTO = "VCDWD_L3_NRT"
CAPA = "Flood_3Day_250m"
LADO = 4800   # pixels per tile side
VENTANAS = {"d17_22": (date(2026, 12, 17), date(2026, 12, 22)),
            "d23_29": (date(2026, 12, 23), date(2026, 12, 29))}
# Those of the interactive maps of clima_luces.qmd: before the windstorm of 8 December, the blackout that it left, the
# flood with most of the light back, and the flood since then
PERIODOS = {"nov16_dic08": (date(2026, 11, 16), date(2026, 12, 8)), "dic09_15": (date(2026, 12, 9), date(2026, 12, 15)),
            "dic16_18": (date(2026, 12, 16), date(2026, 12, 18)), "dic19_29": (date(2026, 12, 19), date(2026, 12, 29))}
PRIMER_LAADS = date(2026, 12, 17)
GIBS = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"
CAPA_GIBS = "VIIRS_Combined_Flood_3-Day"
# https://gibs.earthdata.nasa.gov/colormaps/v1.3/MODIS_Flood.xml (dry ground is transparent)
COLORES = {(0, 0, 0): 0, (0, 0, 1): 0, (50, 210, 245): 1, (255, 255, 0): 2, (250, 30, 36): 3, (175, 175, 175): 255}
TROZO = 1011  # side of the pieces asked to GIBS, in pixels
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


def dia_de_gibs(dia: date, r0: int, c0: int, forma: tuple) -> tuple[date, str]:
    """One day's map from the GIBS images, cut to the window and saved in the cache like those of LAADS."""
    destino = DIARIOS / f"{dia}.npz"
    if destino.exists():
        return dia, "ya estaba"

    def trozo(a0, b0):
        a1, b1 = min(a0 + TROZO, forma[0]), min(b0 + TROZO, forma[1])
        caja = (-180 + (c0 + b0) / 480, 90 - (r0 + a1) / 480, -180 + (c0 + b1) / 480, 90 - (r0 + a0) / 480)
        r = pedir(f"{GIBS}?SERVICE=WMS&REQUEST=GetMap&VERSION=1.1.1&LAYERS={CAPA_GIBS}&STYLES=&SRS=EPSG:4326"
                  f"&BBOX={','.join(map(repr, caja))}&WIDTH={b1 - b0}&HEIGHT={a1 - a0}&FORMAT=image/png"
                  f"&TRANSPARENT=TRUE&TIME={dia}")
        r.raise_for_status()
        color = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA"))[..., :3]
        m = np.full(color.shape[:2], 254, dtype=np.uint8)
        for c, codigo in COLORES.items():
            m[(color == c).all(-1)] = codigo
        assert (m != 254).all(), f"{dia}: a colour that is not in the key"
        return a0, a1, b0, b1, m

    mapa = np.empty(forma, dtype=np.uint8)
    with ThreadPoolExecutor(6) as ex:
        for a0, a1, b0, b1, m in ex.map(lambda q: trozo(*q), [(a, b) for a in range(0, forma[0], TROZO)
                                                              for b in range(0, forma[1], TROZO)]):
            mapa[a0:a1, b0:b1] = m
    DIARIOS.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(destino, mapa=mapa, archivos=np.array([f"GIBS {CAPA_GIBS} {dia}"]))
    return dia, "nuevo"


def componer(dias: list[date], forma: tuple) -> np.ndarray:
    """The highest code seen on those days by each pixel; 255 if none of them has a value."""
    comp = np.full(forma, 255, dtype=np.uint8)
    for d in dias:
        if not (DIARIOS / f"{d}.npz").exists():
            print(f"{d}: missing")
            continue
        with np.load(DIARIOS / f"{d}.npz") as f:
            m = f["mapa"]
        comp = np.where(m == 255, comp, np.where(comp == 255, m, np.maximum(comp, m)))
    return comp


def por_periodo(dentro: np.ndarray, r0: int, c0: int):
    """The maps of PERIODOS, from GIBS until LAADS starts."""
    dias = {k: [a + timedelta(n) for n in range((b - a).days + 1)] for k, (a, b) in PERIODOS.items()}
    with ThreadPoolExecutor(3) as ex:
        for dia, r in ex.map(lambda d: dia_de_gibs(d, r0, c0, dentro.shape),
                             [d for v in dias.values() for d in v if d < PRIMER_LAADS]):
            print(dia, r)
    with ThreadPoolExecutor(len(dias)) as ex:
        mapas = dict(zip(dias, ex.map(lambda v: componer(v, dentro.shape), dias.values())))
    sin_valor = np.all([m == 255 for m in mapas.values()], axis=0) & dentro
    for k, m in mapas.items():
        evaluado = dentro & ~sin_valor
        print(f"{k}: seen {(m[evaluado] != 255).mean():.0%} of the ground that can flood; flooded "
              f"{np.isin(m[dentro], (2, 3)).mean():.2%} of Paraguay")
    destino = AQUI / "inundacion_periodos.npz"
    np.savez_compressed(destino, periodos=np.array([(k, str(a), str(b)) for k, (a, b) in PERIODOS.items()]),
                        sin_valor=np.packbits(sin_valor), r0=r0, c0=c0, **{k: np.where(dentro, m, 0) for k, m in mapas.items()})
    print(f"high ground, never evaluated: {sin_valor.sum() / dentro.sum():.1%}. {destino.name}: {destino.stat().st_size / 1e6:.1f} MB")


def main():
    z = np.load(AQUI.parent / "luces" / "distritos_15s.npz")
    r0, c0, forma = 2 * int(z["r0"]), 2 * int(z["c0"]), tuple(2 * n for n in z["ids"].shape)
    dentro = np.repeat(np.repeat(z["ids"] > 0, 2, 0), 2, 1)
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
        print(f"{nombre}: with a value {(comp[dentro] != 255).mean():.1%} of Paraguay; unusual flood "
              f"{(comp[dentro] == 3).mean():.1%}, recurring {(comp[dentro] == 2).mean():.1%}, "
              f"normal water {(comp[dentro] == 1).mean():.1%}")
    np.savez_compressed(AQUI / "inundacion_2026_12.npz", archivos=np.array(archivos), r0=r0, c0=c0, **salida)
    por_periodo(dentro, r0, c0)


if __name__ == "__main__":
    main()
