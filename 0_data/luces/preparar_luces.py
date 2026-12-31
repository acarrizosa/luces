"""Prepare NASA Black Marble monthly and annual nighttime lights for clima_luces.qmd.

Source: NASA Black Marble, VIIRS on Suomi-NPP, collection 2 (Román et al., 2018), from NASA's LAADS
DAAC archive:
- VNP46A3: monthly composites of nighttime radiance, corrected for moonlight and the atmosphere;
- VNP46A4: annual composites of the same, used to tell stable lights from passing ones.
Both come in 10° x 10° tiles of 2400 x 2400 pixels on a 15 arc-second latitude/longitude grid;
Paraguay falls on four tiles (h11v10, h12v10, h11v11, h12v11).

The script
1. rasterizes the 263 INE districts (OCHA HDX COD-AB boundaries at full resolution, cached by
   0_data/geo/preparar_limites.py) on that grid, in a window around Paraguay: each pixel goes to the
   district that contains its centre;
2. downloads, once, into ~/.cache/base_electoral/luces, the tiles of every composite in COMPUESTOS;
3. mosaics the four tiles of each composite into the same window and keeps, for the near-nadir and
   the all-angle snow-free composites, the radiance and its quality flag.

Output, next to this script: distritos_15s.npz and one vnp46_<period>.npz per composite.

The downloads need a NASA Earthdata Login token (free, https://urs.earthdata.nasa.gov): the
environment variable EARTHDATA_TOKEN or the file ~/.config/earthdata/token.

Usage:  python preparar_luces.py   (run once; clima_luces.qmd only reads the output)
"""
import json
import os
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import requests

AQUI = Path(__file__).parent
CACHE = Path.home() / ".cache" / "base_electoral"
LIMITES_ZIP = CACHE / "pry_admin_boundaries.geojson.zip"  # written by 0_data/geo/preparar_limites.py
DESCARGAS = CACHE / "luces"
TOKEN = Path.home() / ".config" / "earthdata" / "token"
LAADS = "https://ladsweb.modaps.eosdis.nasa.gov/archive/allData/5200"  # collection 2 (version 002)

RES = 240     # pixels per degree: 15 arc-seconds
TESELA = 2400  # pixels per tile side (10 degrees)
MARGEN = 4    # pixels added around Paraguay's bounding box
TESELAS = [(11, 10), (12, 10), (11, 11), (12, 11)]  # (h, v)
# (product, first day of the period, label). The monthly composites are the four moments of the
# report; the annual ones mark the stable lights (2025 for September 2026: 2026 is not out yet).
COMPUESTOS = [
    ("VNP46A3", date(2021, 9, 1), "2021-09"),
    ("VNP46A3", date(2021, 11, 1), "2021-11"),
    ("VNP46A3", date(2024, 4, 1), "2024-04"),
    ("VNP46A3", date(2026, 9, 1), "2026-09"),
    ("VNP46A4", date(2021, 1, 1), "2021"),
    ("VNP46A4", date(2024, 1, 1), "2024"),
    ("VNP46A4", date(2025, 1, 1), "2025"),
]
GRUPO = "HDFEOS/GRIDS/VIIRS_Grid_DNB_2d/Data Fields"
CAPAS = {"nn": "NearNadir_Composite_Snow_Free", "aa": "AllAngle_Composite_Snow_Free"}
RELLENO_RAD = -999.9  # fill value of the radiance layers in collection 2, if the file does not say


def atributo(ds, nombre: str, defecto: float) -> float:
    """A numeric attribute of an HDF5 dataset (stored as a scalar or a one-element array)."""
    v = ds.attrs.get(nombre)
    return defecto if v is None else float(np.asarray(v).ravel()[0])


# ---------------------------------------------------------------- districts on the grid
def distritos() -> dict:
    """The INE districts as features, with the window (global row and column of its first pixel
    and its size) that holds Paraguay plus MARGEN pixels."""
    gj = json.load(zipfile.ZipFile(LIMITES_ZIP).open("pry_admin2.geojson"))
    feats = gj["features"]
    xy = np.vstack([np.asarray(r)[:, :2] for f in feats for poly in poligonos(f["geometry"]) for r in poly])
    r0 = int(np.floor((90 - xy[:, 1].max()) * RES)) - MARGEN
    r1 = int(np.floor((90 - xy[:, 1].min()) * RES)) + MARGEN
    c0 = int(np.floor((xy[:, 0].min() + 180) * RES)) - MARGEN
    c1 = int(np.floor((xy[:, 0].max() + 180) * RES)) + MARGEN
    return {"feats": feats, "r0": r0, "c0": c0, "filas": r1 - r0 + 1, "cols": c1 - c0 + 1}


def poligonos(geom: dict) -> list:
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def tramos(anillos: list, filas: int, cols: int) -> list[tuple[int, int, int]]:
    """Pixels whose centre lies inside a polygon (even-odd rule, so holes work), as runs
    (row, first column, column after the last). `anillos` are rings in pixel coordinates:
    x = column, y = row, with pixel (i, j) centred at (j + 0.5, i + 0.5)."""
    filas_x = []  # (row, x where an edge crosses that row's centre line)
    for a in anillos:
        x0, y0, x1, y1 = a[:-1, 0], a[:-1, 1], a[1:, 0], a[1:, 1]
        ymin, ymax = np.minimum(y0, y1), np.maximum(y0, y1)
        # an edge crosses the centre line of row i when ymin <= i + 0.5 < ymax (half-open, so a
        # vertex on the line counts once)
        i_ini = np.ceil(ymin - 0.5).astype(int)
        i_fin = np.ceil(ymax - 0.5).astype(int)  # exclusive
        n = np.maximum(i_fin - i_ini, 0)
        if n.sum() == 0:
            continue
        e = np.repeat(np.arange(len(x0)), n)
        i = np.repeat(i_ini, n) + (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n))
        yc = i + 0.5
        x = x0[e] + (yc - y0[e]) * (x1[e] - x0[e]) / (y1[e] - y0[e])
        filas_x.append(np.column_stack([i, x]))
    if not filas_x:
        return []
    p = np.vstack(filas_x)
    p = p[np.lexsort((p[:, 1], p[:, 0]))]
    salida = []
    for k in range(0, len(p) - 1, 2):  # crossings pair up within each row
        (i, xa), (i2, xb) = p[k], p[k + 1]
        assert i == i2, "odd number of crossings on a row"
        j0, j1 = int(np.ceil(xa - 0.5)), int(np.ceil(xb - 0.5))
        if 0 <= i < filas and j1 > j0:
            salida.append((int(i), max(j0, 0), min(j1, cols)))
    return salida


def rasterizar() -> dict:
    """Each window pixel's district (1..263, 0 = outside Paraguay), with the districts' codes
    and names in that order."""
    d = distritos()
    filas, cols = d["filas"], d["cols"]
    ids = np.zeros((filas, cols), dtype=np.uint16)
    choques = 0
    for k, f in enumerate(d["feats"], start=1):
        anillos = [np.column_stack([(np.asarray(r)[:, 0] + 180) * RES - d["c0"],
                                    (90 - np.asarray(r)[:, 1]) * RES - d["r0"]])
                   for poly in poligonos(f["geometry"]) for r in poly]
        for i, j0, j1 in tramos(anillos, filas, cols):
            fila = ids[i, j0:j1]
            choques += int((fila != 0).sum())
            fila[fila == 0] = k
    props = [f["properties"] for f in d["feats"]]
    n = np.bincount(ids.ravel(), minlength=len(props) + 1)[1:]
    print(f"Districts: {len(props)}, window {filas} x {cols} pixels, {int((ids > 0).sum()):,} pixels inside, "
          f"{choques} pixels claimed twice, smallest district {n.min()} pixels")
    return {"ids": ids, "r0": d["r0"], "c0": d["c0"],
            "pcode": np.array([p["adm2_pcode"] for p in props]),
            "distrito": np.array([p["adm2_name"] for p in props]),
            "dep_pcode": np.array([p["adm1_pcode"] for p in props]),
            "departamento": np.array([p["adm1_name"] for p in props]),
            "area_km2": np.array([p["area_sqkm"] for p in props])}


# ---------------------------------------------------------------- downloads
def token() -> str:
    t = os.environ.get("EARTHDATA_TOKEN") or (TOKEN.read_text().strip() if TOKEN.exists() else "")
    if not t:
        sys.exit(f"No NASA Earthdata token: set EARTHDATA_TOKEN or save it in {TOKEN} "
                 "(free account at https://urs.earthdata.nasa.gov, then 'Generate Token').")
    return t


def archivos(producto: str, dia: date) -> list[dict]:
    """LAADS listing of one composite's Paraguay tiles: name, size and download link."""
    url = f"{LAADS}/{producto}/{dia.year}/{dia.timetuple().tm_yday:03d}.json"
    contenido = requests.get(url, timeout=120).json()["content"]
    elegidos = [c for c in contenido if any(f".h{h:02d}v{v:02d}." in c["name"] for h, v in TESELAS)]
    if len(elegidos) != len(TESELAS):
        sys.exit(f"{url}: expected {len(TESELAS)} tiles, found {[c['name'] for c in elegidos]}")
    return elegidos


def descargar(archivo: dict, tok: str) -> Path:
    """Download one tile into DESCARGAS (skipped if it is there with the listed size)."""
    destino = DESCARGAS / archivo["name"]
    if destino.exists() and destino.stat().st_size == archivo["size"]:
        return destino
    DESCARGAS.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(".part")
    for intento in range(3):
        try:
            with requests.get(archivo["downloadsLink"], headers={"Authorization": f"Bearer {tok}"},
                              stream=True, timeout=300) as r:
                r.raise_for_status()
                if "html" in r.headers.get("Content-Type", ""):
                    sys.exit("LAADS answered with a web page instead of the file: the Earthdata token "
                             "is missing, wrong or expired.")
                with parcial.open("wb") as f:
                    for trozo in r.iter_content(1 << 20):
                        f.write(trozo)
            if parcial.stat().st_size == archivo["size"]:
                parcial.rename(destino)
                print(f"  downloaded {archivo['name']} ({archivo['size'] / 1e6:.0f} MB)")
                return destino
            print(f"  {archivo['name']}: size mismatch, retrying")
        except requests.RequestException as e:
            print(f"  {archivo['name']}: {e}, retrying")
        time.sleep(5 * (intento + 1))
    sys.exit(f"Could not download {archivo['name']}")


# ---------------------------------------------------------------- mosaics
def mosaico(rutas: list[Path], r0: int, c0: int, filas: int, cols: int) -> dict:
    """The layers in CAPAS from one composite's tiles, cut to the window: radiance (nW/cm²/sr,
    NaN = no value) and quality flag (0 good, 1 poor, 2 gap filled, 255 fill)."""
    import h5py

    sal = {}
    for k in CAPAS:
        sal[f"{k}_rad"] = np.full((filas, cols), np.nan, dtype=np.float32)
        sal[f"{k}_q"] = np.full((filas, cols), 255, dtype=np.uint8)
    for ruta in rutas:
        h, v = int(ruta.name.split(".")[2][1:3]), int(ruta.name.split(".")[2][4:6])
        # overlap of the tile with the window, in global pixel indices
        gr0, gc0 = v * TESELA, h * TESELA
        a0, a1 = max(r0, gr0), min(r0 + filas, gr0 + TESELA)
        b0, b1 = max(c0, gc0), min(c0 + cols, gc0 + TESELA)
        if a0 >= a1 or b0 >= b1:
            continue
        with h5py.File(ruta, "r") as f:
            g = f[GRUPO]
            lat, lon = g["lat"][...], g["lon"][...]
            # the grid must be the one assumed here: 2400 pixels every 1/240 degree from the tile's
            # corner. The file's lat/lon give each pixel's upper-left corner, not its centre.
            assert len(lat) == len(lon) == TESELA, (ruta.name, len(lat), len(lon))
            assert abs(lat[0] - (90 - gr0 / RES)) < 1e-6, (ruta.name, lat[0])
            assert abs(lon[0] - (-180 + gc0 / RES)) < 1e-6, (ruta.name, lon[0])
            assert np.allclose(np.diff(lat), -1 / RES) and np.allclose(np.diff(lon), 1 / RES), ruta.name
            ventana = (slice(a0 - r0, a1 - r0), slice(b0 - c0, b1 - c0))
            tesela = (slice(a0 - gr0, a1 - gr0), slice(b0 - gc0, b1 - gc0))
            for k, capa in CAPAS.items():
                ds = g[capa]
                crudo = ds[tesela].astype(np.float64)
                relleno = atributo(ds, "_FillValue", RELLENO_RAD)
                desplazamiento = atributo(ds, "add_offset", atributo(ds, "offset", 0.0))
                rad = crudo * atributo(ds, "scale_factor", 1.0) + desplazamiento
                rad[np.isclose(crudo, relleno) | (rad < 0)] = np.nan
                sal[f"{k}_rad"][ventana] = rad.astype(np.float32)
                sal[f"{k}_q"][ventana] = g[f"{capa}_Quality"][tesela]
    return sal


def main():
    salida = AQUI / "distritos_15s.npz"
    d = rasterizar()
    np.savez_compressed(salida, **d)
    print(f"Saved {salida}")
    filas, cols = d["ids"].shape
    tok = token()
    for producto, dia, etiqueta in COMPUESTOS:
        print(f"{producto} {etiqueta}:")
        lista = archivos(producto, dia)
        rutas = [descargar(a, tok) for a in lista]
        capas = mosaico(rutas, d["r0"], d["c0"], filas, cols)
        destino = AQUI / f"vnp46_{etiqueta}.npz"
        lista = sorted(lista, key=lambda a: a["name"])
        np.savez_compressed(destino, producto=producto, periodo=etiqueta, inicio=dia.isoformat(),
                            archivos=np.array([a["name"] for a in lista]),
                            enlaces=np.array([a["downloadsLink"] for a in lista]),
                            bytes=np.array([a["size"] for a in lista], dtype=np.int64),
                            r0=d["r0"], c0=d["c0"], **capas)
        valido = np.isfinite(capas["nn_rad"]) & (d["ids"] > 0)
        print(f"  saved {destino.name}: {valido.mean() / (d['ids'] > 0).mean():.1%} of Paraguay's pixels "
              f"with a near-nadir value")


if __name__ == "__main__":
    main()
