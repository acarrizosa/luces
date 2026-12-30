"""Prepare Paraguay's district boundaries for the interactive maps in analisis.qmd.

Source: OCHA HDX, "Paraguay - Subnational Administrative Boundaries" (COD-AB),
boundaries drawn by the Instituto Nacional de Estadística (INE) for the 2022
census, 263 districts. License: CC BY-IGO.
https://data.humdata.org/dataset/cod-ab-pry

The script downloads pry_admin_boundaries.geojson.zip (77 MB) into
~/.cache/base_electoral, reads the district layer (admin 2) and simplifies it.
Neighbouring districts share their border vertices exactly, so each border is cut
into arcs that both districts use, as in TopoJSON, and every arc is simplified
once. That way the simplification opens no gaps or slivers between neighbours.

Output: distritos_paraguay.topojson (next to this script), with lon/lat
coordinates and the INE code and name of each district and department.

Usage:  python preparar_limites.py   (run once; analisis.qmd only reads the output)
"""
import json
import math
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

URL = ("https://data.humdata.org/dataset/212cd82f-bcb8-445f-8b32-aa194387f6c3/resource/"
       "9d74ce1f-40d9-488b-8e7c-b710c1997f01/download/pry_admin_boundaries.geojson.zip")
CACHE = Path.home() / ".cache" / "base_electoral"
OUT = Path(__file__).with_name("distritos_paraguay.topojson")
TOLERANCIA_M = 120  # Douglas-Peucker tolerance, in metres
GRADO_M = 111_320   # metres per degree of latitude


def descargar() -> dict:
    """District layer (admin 2) of the HDX boundaries, downloaded once into the cache."""
    CACHE.mkdir(parents=True, exist_ok=True)
    zip_path = CACHE / "pry_admin_boundaries.geojson.zip"
    if not zip_path.exists():
        print(f"Downloading {URL}")
        urllib.request.urlretrieve(URL, zip_path)
    with zipfile.ZipFile(zip_path) as z:
        return json.load(z.open("pry_admin2.geojson"))


def anillos(geom: dict) -> list[list[list]]:
    """Polygons of a geometry, each a list of rings (outer ring first)."""
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def douglas_peucker(xy: np.ndarray, tol: float) -> np.ndarray:
    """Indices of the points kept by Douglas-Peucker; the two ends are always kept."""
    keep = np.zeros(len(xy), dtype=bool)
    keep[[0, -1]] = True
    pila = [(0, len(xy) - 1)]
    while pila:
        i, j = pila.pop()
        if j <= i + 1:
            continue
        a, b = xy[i], xy[j]
        seg = b - a
        largo = math.hypot(*seg)
        p = xy[i + 1:j] - a
        if largo == 0:
            d = np.hypot(p[:, 0], p[:, 1])
        else:
            d = np.abs(seg[0] * p[:, 1] - seg[1] * p[:, 0]) / largo
        k = int(np.argmax(d))
        if d[k] > tol:
            k += i + 1
            keep[k] = True
            pila += [(i, k), (k, j)]
    return np.flatnonzero(keep)


def topologia(features: list[dict]):
    """Cut every ring into arcs at the points where its neighbours change.
    Returns the arcs (lists of [lon, lat]) and, per feature, its polygons as
    lists of rings, each ring a list of arc indices (~i = arc i reversed)."""
    clave = lambda c: (round(c[0] * 1e7), round(c[1] * 1e7))
    todos = []  # (feature, polygon, ring, coordinates without the closing point)
    for f, feat in enumerate(features):
        for p, poly in enumerate(anillos(feat["geometry"])):
            for r, ring in enumerate(poly):
                todos.append((f, p, r, ring[:-1] if ring[0] == ring[-1] else ring))

    vecinos = {}  # vertex -> rings that contain it
    for n, (*_, ring) in enumerate(todos):
        for c in ring:
            vecinos.setdefault(clave(c), set()).add(n)

    arcos, indice = [], {}
    def registrar(puntos):
        k = tuple(clave(c) for c in puntos)
        if k in indice:
            return indice[k]
        if k[::-1] in indice:
            return ~indice[k[::-1]]
        indice[k] = len(arcos)
        arcos.append(puntos)
        return indice[k]

    salida = [[] for _ in features]
    for f, p, r, ring in todos:
        sets = [frozenset(vecinos[clave(c)]) for c in ring]
        n = len(ring)
        cortes = [i for i in range(n) if sets[i] != sets[i - 1] or sets[i] != sets[(i + 1) % n]]
        if not cortes:  # ring shared with nobody else: one closed arc
            ids = [registrar(ring + ring[:1])]
        else:
            ids = []
            for a, b in zip(cortes, cortes[1:] + [cortes[0] + n]):
                ids.append(registrar([ring[i % n] for i in range(a, b + 1)]))
        while len(salida[f]) <= p:
            salida[f].append([])
        salida[f][p].append(ids)
    return arcos, salida


def simplificar(arcos: list[list], tol_m: float) -> list[list]:
    """Simplify each arc once (Douglas-Peucker in local metres, ends fixed)."""
    out = []
    for arco in arcos:
        ll = np.asarray(arco, dtype=float)
        coslat = math.cos(math.radians(ll[:, 1].mean()))
        xy = np.column_stack([ll[:, 0] * coslat * GRADO_M, ll[:, 1] * GRADO_M])
        if len(ll) > 3 and np.allclose(ll[0], ll[-1]):  # closed arc: also keep its farthest point
            far = int(np.argmax(np.hypot(*(xy - xy[0]).T)))
            idx = np.concatenate([douglas_peucker(xy[:far + 1], tol_m),
                                  far + douglas_peucker(xy[far:], tol_m)[1:]])
        else:
            idx = douglas_peucker(xy, tol_m)
        out.append([[round(x, 5), round(y, 5)] for x, y in ll[idx]])
    return out


def main():
    gj = descargar()
    feats = gj["features"]
    arcos, poligonos = topologia(feats)
    simples = simplificar(arcos, TOLERANCIA_M)
    geometrias = []
    for feat, polys in zip(feats, poligonos):
        p = feat["properties"]
        geometrias.append({
            "type": "Polygon" if len(polys) == 1 else "MultiPolygon",
            "arcs": polys[0] if len(polys) == 1 else polys,
            "properties": {"dep_ine": p["adm1_pcode"], "departamento": p["adm1_name"],
                           "dis_ine": p["adm2_pcode"], "distrito": p["adm2_name"]},
        })
    topo = {"type": "Topology",
            "arcs": simples,
            "objects": {"distritos": {"type": "GeometryCollection", "geometries": geometrias}}}
    OUT.write_text(json.dumps(topo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    n_in = sum(len(a) for a in arcos)
    n_out = sum(len(a) for a in simples)
    print(f"{len(feats)} districts, {len(arcos)} arcs, {n_in:,} -> {n_out:,} vertices. Saved: {OUT}")


if __name__ == "__main__":
    main()
