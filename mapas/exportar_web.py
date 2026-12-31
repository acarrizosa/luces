"""Files of the web article, taken from the rendered report: the two interactive maps and three figures.

    python mapas/exportar_web.py [folder of the site]        (bosquejo_web by default)

Run it after rendering clima_luces.qmd. It writes in the folder articulos of the site:
- mapas/luces-datos.js: the data of the maps, the same JSON blocks of the report. As a script, and not as .json, so that
  the page also works when it is opened from the disk;
- mapas/mapa_clima.js and mapas/mapa_clima.css: copies of the ones of the report;
- img/luces-*.png: the figures of FIGURAS, and PROPIA, which the report draws in this folder without showing it.
The pictures that explain the maps, with the box “Agregar” checked and unchecked, come from mapas/ejemplos_web.py.
"""
import base64
import re
import shutil
import sys
from pathlib import Path

AQUI = Path(__file__).parent
INFORME = AQUI.parent / "clima_luces.html"
PIXELES = "pixeles-clima"
MAPAS = ("mapa-pais", "mapa-barrios")
FIGURAS = {"fig-rio": "luces-rio.png", "fig-brecha": "luces-crecida.png"}
PROPIA = "luces-tormenta.png"      # fig-temporal-departamentos with the light instead of the GDP

# In Spanish, like the rest of the code of the site
PLANTILLA = """/* Datos de los dos mapas del artículo. Los escribe mapas/exportar_web.py, del proyecto luces: no editar a mano. */
(function () {
  var datos = {
%s
  };
  // Pone cada bloque donde lo busca mapa_clima.js: los píxeles, una vez en la página; lo demás, dentro de cada mapa
  Object.keys(datos).forEach(function (id) {
    var mapa = document.getElementById(id), bloque = document.createElement("script");
    bloque.type = "application/json";
    bloque.className = mapa ? "clima-datos" : "clima-pixeles";
    bloque.textContent = datos[id];
    if (!mapa) bloque.id = id;
    (mapa || document.body).appendChild(bloque);
  });
})();
"""


def buscar(patron: str, texto: str) -> str:
    """The only match of a pattern with one group."""
    hallados = re.findall(patron, texto, re.S)
    assert len(hallados) == 1, f"{len(hallados)} matches of {patron[:80]}"
    return hallados[0]


def cadena(texto: str) -> str:
    """A JavaScript string. In single quotes, because the JSON inside is full of double ones."""
    assert "\n" not in texto and "\u2028" not in texto and "\u2029" not in texto
    return "'" + texto.replace("\\", "\\\\").replace("'", "\\'") + "'"


def main(sitio: Path) -> None:
    html = INFORME.read_text(encoding="utf-8")
    bloques = {PIXELES: buscar(rf'<script type="application/json" class="clima-pixeles" id="{PIXELES}">(.*?)</script>', html)}
    for m in MAPAS:
        bloques[m] = buscar(rf'id="{m}"><script type="application/json" class="clima-datos">(.*?)</script>', html)

    mapas, img = sitio / "articulos" / "mapas", sitio / "articulos" / "img"
    for carpeta in (mapas, img):
        carpeta.mkdir(parents=True, exist_ok=True)
    datos = mapas / "luces-datos.js"
    datos.write_text(PLANTILLA % ",\n".join(f'    "{k}": {cadena(v)}' for k, v in bloques.items()), encoding="utf-8")
    for f in ("mapa_clima.js", "mapa_clima.css"):
        shutil.copyfile(AQUI / f, mapas / f)
    for figura, archivo in FIGURAS.items():
        # the first picture after the id of the figure, before any other figure starts
        tramo = html[html.index(f'<div id="{figura}"') + 10:]
        tramo = tramo[:tramo.index('<div id="fig-')] if '<div id="fig-' in tramo else tramo
        (img / archivo).write_bytes(base64.b64decode(buscar(r'src="data:image/png;base64,([^"]+)"', tramo)))
    shutil.copyfile(AQUI / PROPIA, img / PROPIA)
    for f in (datos, *(img / a for a in (*FIGURAS.values(), PROPIA))):
        print(f"{f}  {f.stat().st_size / 1024:,.0f} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI.parent / "bosquejo_web")
