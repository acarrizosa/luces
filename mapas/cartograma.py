"""Geometry and layout for the interactive district maps in analisis.qmd.

- `Mapa` reads the district boundaries (TopoJSON written by
  0_data/geo/preparar_limites.py), projects them with an equal-area projection
  and fits them in an SVG frame.
- `Mapa.disposicion` lays out a sized version of the map: every district keeps
  its shape, is scaled about its centroid so that its area is proportional to a
  weight (votes cast, ENP, ...), and is pushed away from its neighbours so the
  shapes do not pile up (a non-contiguous cartogram, laid out like a Dorling one).
- `html_mapa` returns the HTML of one map: its data as JSON plus mapa.css and
  mapa.js, which draw it in the browser.
"""
import json
import math
from pathlib import Path

import numpy as np

AQUI = Path(__file__).parent
ANCHO = 1000   # width of the SVG frame, in SVG units
MARGEN = 12    # margin inside the frame, in SVG units
PRECISION = 10  # coordinates are sent as integers in tenths of an SVG unit


def albers(lon, lat, lat1=-20.0, lat2=-26.0, lat0=-23.4, lon0=-58.4, radio=6371.0):
    """Albers equal-area conic projection (sphere), in km. Defaults suit Paraguay."""
    f1, f2, f0 = (math.radians(v) for v in (lat1, lat2, lat0))
    n = (math.sin(f1) + math.sin(f2)) / 2
    c = math.cos(f1) ** 2 + 2 * n * math.sin(f1)
    rho0 = radio * math.sqrt(c - 2 * n * math.sin(f0)) / n
    rho = radio * np.sqrt(c - 2 * n * np.sin(np.radians(lat))) / n
    theta = n * np.radians(np.asarray(lon) - lon0)
    return rho * np.sin(theta), rho0 - rho * np.cos(theta)


def _area_centroide(xy: np.ndarray):
    """Signed area and centroid of a closed ring (shoelace formula)."""
    x, y = xy[:-1, 0], xy[:-1, 1]
    x1, y1 = xy[1:, 0], xy[1:, 1]
    cruz = x * y1 - x1 * y
    a = cruz.sum() / 2
    return a, np.array([((x + x1) * cruz).sum(), ((y + y1) * cruz).sum()]) / (6 * a)


class Mapa:
    """Projected district boundaries, in SVG units (y grows downwards)."""

    def __init__(self, ruta_topojson: Path):
        topo = json.loads(Path(ruta_topojson).read_text(encoding="utf-8"))
        geoms = topo["objects"]["distritos"]["geometries"]
        self.propiedades = [g["properties"] for g in geoms]
        # Polygons as lists of rings, each ring a list of arc indices (~i = reversed)
        self.poligonos = [[g["arcs"]] if g["type"] == "Polygon" else g["arcs"] for g in geoms]

        # Project every arc and fit the whole map in the frame
        arcos_km = []
        for arco in topo["arcs"]:
            lon, lat = np.asarray(arco, dtype=float).T
            arcos_km.append(np.column_stack(albers(lon, lat)))
        todo = np.vstack(arcos_km)
        xmin, ymin = todo.min(axis=0)
        xmax, ymax = todo.max(axis=0)
        self.km_por_unidad = (xmax - xmin) / (ANCHO - 2 * MARGEN)
        self.alto = round((ymax - ymin) / self.km_por_unidad + 2 * MARGEN)
        def a_svg(xy):
            return np.column_stack([(xy[:, 0] - xmin) / self.km_por_unidad + MARGEN,
                                    (ymax - xy[:, 1]) / self.km_por_unidad + MARGEN])
        # Rounded once here, so that the browser draws exactly these coordinates
        self.arcos = [np.round(a_svg(a) * PRECISION) / PRECISION for a in arcos_km]

        # Area (SVG units squared) and centroid of each district
        self.area = np.zeros(len(geoms))
        self.centro = np.zeros((len(geoms), 2))
        for i, polys in enumerate(self.poligonos):
            momento = np.zeros(2)
            for poly in polys:
                for k, anillo in enumerate(poly):
                    a, c = _area_centroide(self.anillo(anillo))
                    a = abs(a) * (1 if k == 0 else -1)  # holes subtract
                    self.area[i] += a
                    momento += a * c
            self.centro[i] = momento / self.area[i]
        # Distance from the centroid to the farthest vertex, at scale 1
        self.alcance = np.array([max(np.hypot(*(self.anillo(r) - self.centro[i]).T).max()
                                     for poly in polys for r in poly)
                                 for i, polys in enumerate(self.poligonos)])

    def arco(self, i: int) -> np.ndarray:
        return self.arcos[i] if i >= 0 else self.arcos[~i][::-1]

    def anillo(self, ids: list[int]) -> np.ndarray:
        partes = [self.arco(i) for i in ids]
        return np.vstack([partes[0]] + [p[1:] for p in partes[1:]])

    def lineas(self, grupo: list) -> tuple[list[int], list[list[int]]]:
        """Arcs that separate districts of different groups (e.g. departments),
        and the country's outline as closed rings of arcs."""
        usos = {}
        for i, polys in enumerate(self.poligonos):
            for poly in polys:
                for anillo in poly:
                    for a in anillo:
                        usos.setdefault(a if a >= 0 else ~a, []).append((i, a))
        internas = sorted(a for a, us in usos.items()
                          if len(us) == 2 and grupo[us[0][0]] != grupo[us[1][0]])
        # Arcs used by a single district are the country's edge. Chain them end
        # to end into closed rings (districts do not all run the same way round,
        # so each arc is reversed where needed).
        borde = [a for a, us in usos.items()  # (skipping arcs that rounding shrank to a point)
                 if len(us) == 1 and len({tuple(q) for q in self.arcos[a]}) > 1]
        extremos = {}
        for a in borde:
            for punto in (tuple(self.arcos[a][0]), tuple(self.arcos[a][-1])):
                extremos.setdefault(punto, []).append(a)
        contorno, libres = [], set(borde)
        while libres:
            a = min(libres)
            libres.remove(a)
            anillo, punto = [a], tuple(self.arcos[a][-1])
            while True:
                siguiente = [b for b in extremos[punto] if b in libres]
                if not siguiente:
                    break
                b = siguiente[0]
                libres.remove(b)
                directo = tuple(self.arcos[b][0]) == punto
                anillo.append(b if directo else ~b)
                punto = tuple(self.arcos[b][-1] if directo else self.arcos[b][0])
            contorno.append(anillo)
        return internas, contorno

    def disposicion(self, peso, fraccion=0.6, holgura=0.9, atraccion=0.05, iteraciones=300) -> np.ndarray:
        """Sized layout: for each district, the position of its centroid and its
        scale, as an array of rows [x, y, scale] in SVG units.

        Each district is scaled about its centroid so that its area is
        proportional to `peso`; together the districts cover `fraccion` of the
        map's real area. Overlaps are then resolved by treating each district
        as a circle of the same area (times `holgura`): overlapping pairs are
        pushed apart, the smaller one moving more, while a pull of strength
        `atraccion` keeps each district close to its real position. Finally the
        layout is fitted back into the frame."""
        peso = np.asarray(peso, dtype=float)
        objetivo = fraccion * self.area.sum() * peso / peso.sum()
        escala = np.sqrt(objetivo / self.area)
        radio = holgura * np.sqrt(objetivo / math.pi)
        suma_radios = radio[:, None] + radio[None, :]
        cede = objetivo[None, :] / (objetivo[:, None] + objetivo[None, :])  # share of the push i takes from j
        p = self.centro.copy()
        for _ in range(iteraciones):
            dx = p[None, :, 0] - p[:, None, 0]  # from i to j
            dy = p[None, :, 1] - p[:, None, 1]
            dist = np.hypot(dx, dy)
            np.fill_diagonal(dist, 1e12)  # a district never pushes itself
            solape = suma_radios - dist
            if (solape > 0).any():
                f = np.where(solape > 0, solape * cede / np.maximum(dist, 1e-9), 0.0)
                p[:, 0] -= 0.5 * (f * dx).sum(axis=1)
                p[:, 1] -= 0.5 * (f * dy).sum(axis=1)
            p += atraccion * (self.centro - p)
        # Fit the bounding box of the sized shapes into the frame
        ext = (escala * self.alcance)[:, None]
        lo = (p - ext).min(axis=0)
        hi = (p + ext).max(axis=0)
        g = min((ANCHO - 2 * MARGEN) / (hi[0] - lo[0]), (self.alto - 2 * MARGEN) / (hi[1] - lo[1]))
        p = np.array([ANCHO / 2, self.alto / 2]) + (p - (lo + hi) / 2) * g
        return np.column_stack([p, escala * g])

    def geometria(self, grupo: list) -> dict:
        """Geometry for the browser: arcs as delta-encoded integers, each
        district's rings as arc indices, the department lines and the country
        outline, the centroids, and a drawing order (largest district first)."""
        arcos = []
        for a in self.arcos:
            q = np.round(a * PRECISION).astype(int)
            arcos.append(np.concatenate([q[:1], np.diff(q, axis=0)]).ravel().tolist())
        internas, contorno = self.lineas(grupo)
        return {"ancho": ANCHO, "alto": self.alto, "precision": PRECISION, "arcos": arcos,
                "distritos": self.poligonos, "lineas_dep": internas, "contorno": contorno,
                "centros": np.round(self.centro, 2).tolist(),
                "orden": np.argsort(-self.area, kind="stable").tolist()}


def html_mapa(id_: str, geometria: dict, datos: dict) -> str:
    """HTML of one interactive map: its geometry and data as JSON, plus the
    stylesheet and script that draw it (both are idempotent, so several maps
    can share a page)."""
    carga = json.dumps({"geometria": geometria, **datos}, ensure_ascii=False,
                       separators=(",", ":")).replace("</", "<\\/")
    css = (AQUI / "mapa.css").read_text(encoding="utf-8")
    js = (AQUI / "mapa.js").read_text(encoding="utf-8")
    return (f'<style>{css}</style>'
            f'<div class="mapa-distritos" id="{id_}">'
            f'<script type="application/json" class="mapa-datos">{carga}</script></div>'
            f'<script>{js}</script>')
