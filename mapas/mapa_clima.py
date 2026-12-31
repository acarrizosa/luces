"""Interactive maps by period of clima_luces.qmd: night lights, flooded ground and change of the light.

The two maps (Paraguay by district, Gran Asunción by neighborhood) draw the same pixels, so these go in the page once:
- `html_pixeles` returns that block: the lit pixels, with their light and its change in each period, and the flood maps;
- `html_mapa` returns one map: the boundaries and values of its units as JSON, plus mapa_clima.css and mapa_clima.js,
  which draw it in the browser (both can be repeated in a page).
The arrays travel as gzip in base64, and the browser unpacks them.

Map units: one light pixel (15 arc-seconds) of longitude, from the first column of the grid of distritos_15s.npz.
Rows are stretched by `aspecto`, so that a kilometre measures the same in both directions.
"""
import base64
import gzip
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import ndimage

AQUI = Path(__file__).parent
RES = 240              # light pixels per degree
PRECISION = 100        # coordinates are sent as integers, in hundredths of a pixel (about 4 m)
LUZ = (0.5, 200)       # range of the colour scale of the lights, nW·cm⁻²·sr⁻¹
NIVELES = 63           # steps of that scale


def empaquetar(a: np.ndarray) -> str:
    """The bytes of an array, as gzip in base64."""
    return base64.b64encode(gzip.compress(np.ascontiguousarray(a).tobytes(), 9, mtime=0)).decode("ascii")


# ---------------------------------------------------------------- pixels
def codigo_luz(x: np.ndarray) -> np.ndarray:
    """Light as a step of the colour scale, from 1 to NIVELES, in logarithms; 0 where it was not seen (NaN)."""
    a, b = np.log(LUZ)
    paso = np.clip((np.log(np.maximum(x, 1e-6)) - a) / (b - a), 0, 1)
    return np.where(np.isfinite(x), 1 + np.round((NIVELES - 1) * np.nan_to_num(paso)), 0).astype(np.uint8)


def codigo_cambio(cambio: np.ndarray, margen: np.ndarray, evaluado: np.ndarray) -> np.ndarray:
    """Change of the light, given as a difference of logarithms: 0 = not evaluated, 1 = not seen, 2 = within its margin
    of error, and 103 + the change in % (from 3 to 203) for the rest."""
    pct = np.clip(np.round(100 * (np.exp(np.nan_to_num(cambio)) - 1)), -100, 100)
    return np.select([~evaluado, ~np.isfinite(cambio), np.abs(np.nan_to_num(cambio)) <= margen], [0, 1, 2],
                     103 + pct).astype(np.uint8)


def html_pixeles(id_: str, forma: tuple, fila, columna, normal, luz, cambio, inundado, nubes, agua) -> str:
    """The pixels of the page. `fila`, `columna` and `normal` have one value per lit pixel, sorted by row and column;
    `luz` and `cambio` are the codes above [period, pixel]. `inundado` [period, row, column] and `agua` (usual rivers and
    lakes) are masks at twice the resolution of the lights, and `nubes` [period, row, column], the ground without a
    value (clouds, in most cases), a mask at half of it."""
    posicion = np.asarray(fila, dtype=np.int64) * forma[1] + columna
    assert (np.diff(posicion) > 0).all(), "the pixels must be sorted by row and column"
    datos = {"filas": forma[0], "columnas": forma[1], "luz_min": LUZ[0], "luz_max": LUZ[1], "niveles": NIVELES,
             "posicion": empaquetar(np.diff(posicion, prepend=0).astype("<i4")), "normal": empaquetar(codigo_luz(normal)),
             "luz": empaquetar(luz), "cambio": empaquetar(cambio), "agua": empaquetar(np.packbits(agua, axis=1)),
             "inundado": [empaquetar(np.packbits(m, axis=1)) for m in inundado],
             "nubes": [empaquetar(np.packbits(m, axis=1)) for m in nubes]}
    return f'<script type="application/json" class="clima-pixeles" id="{id_}">{json.dumps(datos)}</script>'


# ---------------------------------------------------------------- boundaries
def geometria(ruta: Path, objeto: str, grupo: list, origen: tuple, aspecto: float) -> dict:
    """Boundaries of a TopoJSON for the browser: arcs as delta-encoded integers, the rings of each unit as arc indices
    (~i = arc i reversed), and which arcs separate units, separate groups of units or are the outer edge. `origen` is
    the first (column, row) of the light grid."""
    topo = json.loads(Path(ruta).read_text(encoding="utf-8"))
    geoms = topo["objects"][objeto]["geometries"]
    poligonos = [[g["arcs"]] if g["type"] == "Polygon" else g["arcs"] for g in geoms]
    usos = defaultdict(set)
    for i, polys in enumerate(poligonos):
        for a in (a for poly in polys for anillo in poly for a in anillo):
            usos[a if a >= 0 else ~a].add(i)
    lineas = {"unidad": [], "grupo": [], "borde": []}
    for a, quienes in sorted(usos.items()):
        lineas["borde" if len(quienes) == 1 else "grupo" if len({grupo[i] for i in quienes}) > 1 else "unidad"].append(a)
    arcos = []
    for arco in topo["arcs"]:
        lon, lat = np.asarray(arco, dtype=float).T
        x, y = (lon + 180) * RES - origen[0], ((90 - lat) * RES - origen[1]) * aspecto
        q = np.round(np.column_stack([x, y]) * PRECISION).astype(int)
        arcos.append(np.concatenate([q[:1], np.diff(q, axis=0)]).ravel().tolist())
    return {"precision": PRECISION, "arcos": arcos, "poligonos": poligonos, "lineas": lineas}


def puntos_interiores(ids: np.ndarray, n: int, mascara: np.ndarray | None = None) -> np.ndarray:
    """For each region 1..n of a grid, the (row, column) of its point farthest from its edge, to place its name. With
    `mascara`, a point for a symbol of the cells of the region in that mask: near their centre, away from the edge."""
    salida = np.full((n, 2), np.nan)
    for k, caja in enumerate(ndimage.find_objects(ids, max_label=n)):
        if caja is None:
            continue
        region = ids[caja] == k + 1
        d = ndimage.distance_transform_edt(np.pad(region, 1))[1:-1, 1:-1]
        i, j = np.unravel_index(d.argmax(), d.shape)
        if mascara is not None and (region & mascara[caja]).any():
            f, c = np.nonzero(region & mascara[caja])
            f, c = (x[d[f, c] >= d[f, c].max() / 2] for x in (f, c))
            m = np.hypot(f - f.mean(), c - c.mean()).argmin()
            i, j = f[m], c[m]
        salida[k] = caja[0].start + i + 0.5, caja[1].start + j + 0.5
    return salida


# ---------------------------------------------------------------- one map
def redondo(x, d: int = 0):
    """A number or an array as nested lists, rounded to d decimals and with None where there is no value."""
    if np.ndim(x):
        return [redondo(v, d) for v in x]
    return None if np.isnan(x) else round(float(x), d) + 0.0 if d else int(round(float(x)))


def html_mapa(id_: str, datos: dict) -> str:
    """HTML of one map: its data as JSON, with the stylesheet and the script that draw it."""
    carga = json.dumps(datos, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    css, js = ((AQUI / f"mapa_clima.{x}").read_text(encoding="utf-8") for x in ("css", "js"))
    return (f'<style>{css}</style><div class="mapa-clima" id="{id_}">'
            f'<script type="application/json" class="clima-datos">{carga}</script>'
            f'<noscript>Este mapa necesita JavaScript.</noscript></div><script>{js}</script>')
