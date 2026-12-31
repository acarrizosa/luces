"""Pictures of the section of the web article that explains the interactive maps: one place with the box "Agregar" checked
and unchecked. The maps themselves draw them, in a browser without a window (Brave, Chromium or Chrome).

    python mapas/ejemplos_web.py [folder of the site]        (bosquejo_web by default)

Run it after mapas/exportar_web.py when the maps change their look, or the data of PERIODO change. The captions of the
article quote the light lost and the flooded area of each place: read them again too.
"""
import base64
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websocket
from PIL import Image

PERIODO = "16–18 dic"                              # the short name of the period, as in the data of the maps
EJEMPLOS = {"caraguatay": ("mapa-pais", ["Caraguatay"]),
            "barrios": ("mapa-barrios", ["Banco San Miguel", "Tablada Nueva"])}
VISTAS = {"agregado": True, "detalle": False}      # state of the box "Agregar"
ANCHO = 390                                        # width in the article, in CSS pixels
ESCALAS = {"": 2.5, "-1x": 1}                      # image pixels in each of them, by the end of the file name: sharp screens and the rest
NAVEGADORES = (["brave-browser"], ["chromium"], ["chromium-browser"], ["google-chrome"], ["flatpak", "run", "com.brave.Browser"])
OPCIONES = ["--headless=new", "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            "--disable-background-networking", "--disable-component-update", "--disable-sync", "--password-store=basic",
            "--use-mock-keychain", "--hide-scrollbars", "--allow-file-access-from-files"]

PAGINA = """<!DOCTYPE html>
<html lang="es" data-theme="light"><head><meta charset="utf-8"><base href="%(base)s/">
<link rel="stylesheet" href="../assets/site.css">
<link rel="stylesheet" href="mapas/mapa_clima.css">
<link rel="stylesheet" href="mapas/articulo.css">
<style>
  body { margin: 0; }
  .mapa-clima { width: %(ancho)dpx; }
  .mapa-clima > :not(.clima-marco), .clima-zoom, .clima-tooltip { display: none !important; }
  .mapa-clima .clima-marco { max-width: none !important; }
  .mapa-clima .clima-marco, .mapa-clima .clima-marco > canvas, .mapa-clima .clima-svg { border-radius: 0; }
</style></head><body>
<div id="mapa-pais" hidden></div><div id="mapa-barrios" hidden></div>
<script src="mapas/luces-datos.js"></script>
<script>
  const espera = ms => new Promise(r => setTimeout(r, ms));
  const vistas = %(vistas)s.map(v => {
    const raiz = document.createElement("div");
    raiz.className = "mapa-clima";
    raiz.setAttribute("data-dano", "");
    raiz.appendChild(document.querySelector("#" + v.mapa + " script").cloneNode(true));
    document.body.appendChild(raiz);
    return Object.assign(v, { raiz });
  });
  async function preparar({ raiz, lugares, agregar }) {
    const uno = s => raiz.querySelector(s), datos = JSON.parse(uno("script").textContent);
    while (!uno(".clima-svg") || uno(".clima-aviso")) await espera(50);
    const periodo = uno("select"), casilla = uno(".clima-agregar input");
    periodo.value = datos.periodos.findIndex(p => p.corto === "%(periodo)s");
    periodo.dispatchEvent(new Event("change"));
    if (casilla.checked !== agregar) casilla.click();
    await espera(500);
    // The box of the places, to the middle of the frame: one turn of the wheel around the point that takes it there
    const formas = lugares.map(n => raiz.querySelectorAll(".clima-unidad")[datos.nombres.indexOf(n)]), cajas = formas.map(f => f.getBBox());
    const x0 = Math.min(...cajas.map(c => c.x)), x1 = Math.max(...cajas.map(c => c.x + c.width));
    const y0 = Math.min(...cajas.map(c => c.y)), y1 = Math.max(...cajas.map(c => c.y + c.height));
    const marco = uno(".clima-marco"), r = marco.getBoundingClientRect(), [, , W, H] = uno(".clima-svg").getAttribute("viewBox").split(" ").map(Number);
    const k = 0.84 * Math.min(W / (x1 - x0), H / (y1 - y0)), quieto = (a, b, L) => (k * (a + b) / 2 - L / 2) / (k - 1) * r.width / W;
    marco.dispatchEvent(new WheelEvent("wheel", { ctrlKey: true, cancelable: true, deltaY: -Math.log(k) / 0.0025,
      clientX: r.left + quieto(x0, x1, W), clientY: r.top + quieto(y0, y1, H) }));
    await espera(1000);
    const borde = uno(".clima-resalte");
    borde.setAttribute("d", formas.map(f => f.getAttribute("d")).join(""));
    borde.setAttribute("visibility", "visible");
    return [r.left + scrollX, r.top + scrollY, r.width, Math.floor(r.height)];
  }
</script>
<script src="mapas/mapa_clima.js"></script>
</body></html>
"""


def navegador() -> list[str]:
    """The command of the first browser of the list that is installed."""
    for orden in NAVEGADORES:
        if shutil.which(orden[0]) and (orden[0] != "flatpak" or not subprocess.run(["flatpak", "info", orden[-1]], capture_output=True).returncode):
            return orden
    raise SystemExit("No Chromium browser was found: the pictures were not changed.")


class Canal:
    """The debugging channel of a page, or of the whole browser."""
    def __init__(self, url: str):
        self.ws, self.n = websocket.create_connection(url, timeout=60, suppress_origin=True), 0

    def pedir(self, metodo: str, **datos) -> dict:
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": metodo, "params": datos}))
        while (r := json.loads(self.ws.recv())).get("id") != self.n:
            pass
        assert "error" not in r, r["error"]
        return r["result"]

    def esperar(self, evento: str) -> None:
        while json.loads(self.ws.recv()).get("method") != evento:
            pass


def fotos(pagina: Path, cuantas: int, perfil: Path) -> list[tuple[int, str, Image.Image]]:
    """The pictures of each map of the page, one for each of ESCALAS."""
    proceso = subprocess.Popen([*navegador(), *OPCIONES, f"--user-data-dir={perfil}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    puerto = perfil / "DevToolsActivePort"         # the browser writes there the port it chose
    for _ in range(100):
        if puerto.exists() and puerto.read_text().count("\n"):
            break
        time.sleep(0.2)
    lee = lambda que: json.load(urllib.request.urlopen(f"http://127.0.0.1:{puerto.read_text().split()[0]}/json/{que}", timeout=20))
    todo = Canal(lee("version")["webSocketDebuggerUrl"])
    try:
        hoja = Canal(next(p for p in lee("list") if p["type"] == "page")["webSocketDebuggerUrl"])
        hoja.pedir("Page.enable")
        salida = []
        for final, escala in ESCALAS.items():
            hoja.pedir("Emulation.setDeviceMetricsOverride", width=ANCHO, height=1000, deviceScaleFactor=escala, mobile=False)
            hoja.pedir("Page.navigate", url=pagina.as_uri())
            hoja.esperar("Page.loadEventFired")
            for i in range(cuantas):
                r = hoja.pedir("Runtime.evaluate", expression=f"preparar(vistas[{i}])", awaitPromise=True, returnByValue=True)
                assert "exceptionDetails" not in r, r
                x, y, ancho, alto = r["result"]["value"]
                foto = hoja.pedir("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip=dict(x=x, y=y, width=ancho, height=alto, scale=1))
                salida.append((i, final, Image.open(io.BytesIO(base64.b64decode(foto["data"]))).convert("RGB")))
        return salida
    finally:
        todo.pedir("Browser.close")
        proceso.wait(20)


def main(sitio: Path) -> None:
    articulos = (sitio / "articulos").resolve()
    vistas = {f"luces-{nombre}-{vista}": {"mapa": mapa, "lugares": lugares, "agregar": agregar}
              for nombre, (mapa, lugares) in EJEMPLOS.items() for vista, agregar in VISTAS.items()}
    with tempfile.TemporaryDirectory(prefix="luces-", ignore_cleanup_errors=True) as carpeta:
        pagina = Path(carpeta) / "ejemplos.html"
        pagina.write_text(PAGINA % {"base": articulos.as_uri(), "ancho": ANCHO, "periodo": PERIODO,
                                    "vistas": json.dumps(list(vistas.values()), ensure_ascii=False)}, encoding="utf-8")
        for i, final, foto in fotos(pagina, len(vistas), Path(carpeta) / "perfil"):
            destino = articulos / "img" / f"{list(vistas)[i]}{final}.png"
            assert len(foto.getcolors(foto.width * foto.height)) > 20, f"{destino.name}: the map was not drawn"
            foto.quantize(256, dither=Image.Dither.NONE).save(destino, optimize=True)
            print(f"{destino}  {foto.width} x {foto.height}  {destino.stat().st_size / 1024:,.0f} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent.parent / "bosquejo_web")
