"""Prepare the neighborhoods of Gran Asunción for the interactive map in clima_luces.qmd.

Source: the same file as preparar_limites.py, OCHA HDX "Paraguay - Subnational Administrative Boundaries"
(COD-AB), layer admin 3: the barrios and localidades drawn by the Instituto Nacional de Estadística (INE) for
the 2022 census. License: CC BY-IGO. https://data.humdata.org/dataset/cod-ab-pry

It keeps every neighborhood of Asunción and Central, and those of the opposite bank of the Paraguay River (Nanawa,
José Falcón, Nueva Asunción and Villa Hayes) that fall inside VENTANA, the frame of Gran Asunción in the report.

The layer writes the names without Spanish accents ("Santisima Trinidad") and spoils the Roman numerals ("Santa
Rosa Ii"). TILDES and `nombre` put them back; the other Guarani names stay as INE writes them.

Output, next to this script:
- barrios_gran_asuncion.topojson: boundaries, simplified like the districts' but with a finer tolerance;
- barrios_gran_asuncion.npz: `ids`, the neighborhood (1, 2, ... in the order of the topojson, 0 = none) of each cell
  of a grid ten times finer than that of the lights (1.5 arc-seconds, about 45 m), to share out the light pixels and
  the flood cells that several neighborhoods have in common. `r0` and `c0` are its first row and column.

Usage:  python preparar_barrios.py   (run once, after preparar_limites.py)
"""
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np

from preparar_limites import CACHE, anillos, simplificar, topologia

AQUI = Path(__file__).parent
sys.path.insert(0, str(AQUI.parent / "luces"))
from preparar_luces import RES, tramos  # noqa: E402

VENTANA = (-57.76, -57.21, -25.61, -25.13)      # lon min, lon max, lat min, lat max: GRAN_ASUNCION in the report
METRO = {"PY00", "PY11"}                        # Asunción and Central, whole
ENFRENTE = {"PY1504", "PY1505", "PY1506", "PY1511"}   # opposite bank: only what falls inside VENTANA
TOLERANCIA_M = 20
FINO = 10                                       # grid cells per light pixel side
TILDES = {
    "Agronomo": "Agrónomo", "Agustin": "Agustín", "America": "América", "Anahi": "Anahí", "Antono-": "Antonio -",
    "Asuncion": "Asunción", "Boqueron": "Boquerón", "Botanico": "Botánico", "Caacupe": "Caacupé",
    "Caaguazu": "Caaguazú", "Capellania": "Capellanía", "Colon": "Colón", "Com": "Com.", "Compañia": "Compañía",
    "Cora": "Corá", "Corazon": "Corazón", "Corumba": "Corumbá", "Cristobal": "Cristóbal", "Diaz": "Díaz",
    "Encarnacion": "Encarnación", "Espiritu": "Espíritu", "Fatima": "Fátima", "Felix": "Félix", "Ferrea": "Férrea",
    "Fraccion": "Fracción", "Gonzalez": "González", "Hipodromo": "Hipódromo", "Indig": "Indíg.", "Ita": "Itá",
    "Itaugua": "Itauguá", "Jesus": "Jesús", "Jose": "José", "Kilometro": "Kilómetro", "Lerida": "Lérida",
    "Linch": "Lynch", "Lopez": "López", "Lucia": "Lucía", "Manora": "Manorá", "Maria": "María", "Marin": "Marín",
    "Martin": "Martín", "Mburucuya": "Mburucuyá", "Mistica": "Mística", "Nicolas": "Nicolás", "Peñon": "Peñón",
    "Polvorin": "Polvorín", "Ramon": "Ramón", "Rincon": "Rincón", "Rodriguez": "Rodríguez", "Santisima": "Santísima",
    "Tacumbu": "Tacumbú", "Tomas": "Tomás", "Via": "Vía", "Ypane": "Ypané", "Zarate": "Zárate"}


def nombre(s: str) -> str:
    """INE's name of a neighborhood with its accents, Roman numerals and spaces put right."""
    s = " ".join(TILDES.get(p, p) for p in s.split())
    return re.sub(r"\bI[iI]+\b", lambda m: m[0].upper(), s)


def barrios() -> list[dict]:
    """The neighborhoods to keep, as features."""
    with zipfile.ZipFile(CACHE / "pry_admin_boundaries.geojson.zip") as z:
        todos = json.load(z.open("pry_admin3.geojson"))["features"]

    def en_ventana(f) -> bool:
        xy = np.vstack([np.asarray(r)[:, :2] for poly in anillos(f["geometry"]) for r in poly])
        (x0, y0), (x1, y1) = xy.min(0), xy.max(0)
        return x1 > VENTANA[0] and x0 < VENTANA[1] and y1 > VENTANA[2] and y0 < VENTANA[3]

    return [f for f in todos if f["properties"]["adm1_pcode"] in METRO
            or (f["properties"]["adm2_pcode"] in ENFRENTE and en_ventana(f))]


def grilla(feats: list[dict]) -> dict:
    """The neighborhood of each cell of the fine grid. The first cell starts on a light pixel."""
    res = RES * FINO
    xy = np.vstack([np.asarray(r)[:, :2] for f in feats for poly in anillos(f["geometry"]) for r in poly])
    r0, c0 = (int(np.floor(v * RES)) * FINO for v in (90 - xy[:, 1].max(), xy[:, 0].min() + 180))
    r1, c1 = (int(np.ceil(v * RES)) * FINO for v in (90 - xy[:, 1].min(), xy[:, 0].max() + 180))
    ids, choques = np.zeros((r1 - r0, c1 - c0), dtype=np.uint16), 0
    for k, f in enumerate(feats, start=1):
        contornos = [np.column_stack([(np.asarray(r)[:, 0] + 180) * res - c0, (90 - np.asarray(r)[:, 1]) * res - r0])
                     for poly in anillos(f["geometry"]) for r in poly]
        for i, j0, j1 in tramos(contornos, *ids.shape):
            fila = ids[i, j0:j1]
            choques += int((fila != 0).sum())
            fila[fila == 0] = k
    print(f"grid {ids.shape[0]} x {ids.shape[1]}, {choques} cells claimed twice, "
          f"smallest neighborhood {np.bincount(ids.ravel())[1:].min()} cells")
    return {"ids": ids, "r0": r0, "c0": c0}


def main():
    feats = barrios()
    arcos, poligonos = topologia(feats)
    simples = simplificar(arcos, TOLERANCIA_M)
    geometrias = []
    for f, polys in zip(feats, poligonos):
        p = f["properties"]
        geometrias.append({
            "type": "Polygon" if len(polys) == 1 else "MultiPolygon",
            "arcs": polys[0] if len(polys) == 1 else polys,
            "properties": {"dep_ine": p["adm1_pcode"], "departamento": p["adm1_name"], "dis_ine": p["adm2_pcode"],
                           "distrito": p["adm2_name"], "bar_ine": p["adm3_pcode"], "barrio": nombre(p["adm3_name"])}})
    topo = {"type": "Topology", "arcs": simples,
            "objects": {"barrios": {"type": "GeometryCollection", "geometries": geometrias}}}
    destino = AQUI / "barrios_gran_asuncion.topojson"
    destino.write_text(json.dumps(topo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    g = grilla(feats)
    np.savez_compressed(AQUI / "barrios_gran_asuncion.npz", pcode=np.array([f["properties"]["adm3_pcode"] for f in feats]),
                        area_km2=np.array([f["properties"]["area_sqkm"] for f in feats]), **g)
    print(f"{len(feats)} neighborhoods, {len(arcos)} arcs, {sum(map(len, arcos)):,} -> {sum(map(len, simples)):,} vertices, "
          f"{destino.stat().st_size / 1e3:.0f} kB and {(AQUI / 'barrios_gran_asuncion.npz').stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
