"""Download NASA Black Marble DAILY nighttime lights over Paraguay, for clima_luces.qmd (step 1 of 2).

Source: NASA Black Marble, collection 2 (Román et al., 2018), from NASA's LAADS DAAC archive:
- VJ146A2: daily radiance from VIIRS on NOAA-20, corrected for moonlight, atmosphere and surface;
- VJ246A2: the same from NOAA-21.
Suomi-NPP, the satellite of the monthly and annual composites (VNP46, preparar_luces.py), stopped on
2 November 2026, so it cannot follow the storms of October-December 2026.

Two layers are read:
- `DNB_BRDF-Corrected_NTL`, the radiance. It has a value only where NASA is confident that the sky was clear;
- `QF_Cloud_Mask`, for its bits 4-5: how good the cloud mask itself is. Where it is not "high", thin cloud
  goes undetected and dims the light, by half on some nights.
The product also has a gap-filled layer, which must NOT be used here: under clouds it repeats the last clear
night, so the night after a storm would look as if nothing had happened.

The files store each layer in strips of 100 rows, so the script asks the server only for the part of each
file with the strips over Paraguay (HTTP ranges), in few requests. LAADS starts to refuse the token (error
401) when it gets too many requests at once: keep HILOS low and do not run several copies. If it refuses,
the script stops; wait a few minutes and run it again.

Output, one small file per satellite and night in ~/.cache/base_electoral/luces_diarias (not in the
repository), written by `extraer`:
- rad:    radiance x 100 of every stable-lit pixel (65535 = cloud or no data);
- alta:   whether the cloud mask of each of those pixels is of high quality, as packed bits;
- claro:  the clear-sky mask of the whole window, as packed bits;
- fondo:  median radiance of the unlit ground in cells of 20 x 20 pixels, and fondo_n, its pixel count.
Nights already extracted are skipped, so running it again only adds the new ones. After it, run
preparar_luces_eventos.py.

It needs the same NASA Earthdata token as preparar_luces.py.

Usage:  python preparar_luces_diarias.py                       (every night of the three seasons)
        python preparar_luces_diarias.py VJ146A2 2026-09-01 2026-10-15      (one satellite and range)
"""
import io
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import h5py
import numpy as np
import requests
from scipy import ndimage

from preparar_luces import AQUI, CACHE, LAADS, TESELA, TESELAS, token

DIARIAS = CACHE / "luces_diarias"
PRODUCTOS = {"VJ146A2": "NOAA-20", "VJ246A2": "NOAA-21"}
# The season of the storms and the same dates of the two years before, which give the normal season. 2024
# starts on 16 October: before that its nights are 10-25 % darker, which fits the smoke of that year's fires.
TEMPORADAS = {2024: (date(2024, 10, 16), date(2024, 12, 31)),
              2025: (date(2025, 9, 1), date(2025, 12, 31)),
              2026: (date(2026, 9, 1), date(2026, 12, 31))}
CAPA = "DNB_BRDF-Corrected_NTL"
CAPA_NUBES = "QF_Cloud_Mask"
SIN_DATO = 65535
CELDA = 20       # side of the background cells, in pixels
LEJOS = 4        # unlit ground: at least this many pixels away from any lit pixel
HILOS = 5        # simultaneous connections
KB = 1024
HUECO = 1200 * KB  # strips closer than this go in one request


class Rechazo(Exception):
    """The server refuses the token: expired, or too many requests."""


# ---------------------------------------------------------------- the pixels to keep
def pixeles() -> dict:
    """Stable-lit pixels of Paraguay (lit in both annual composites, 2024 and 2025) and unlit ground."""
    z = np.load(AQUI / "distritos_15s.npz")
    a24, a25 = (np.nan_to_num(np.load(AQUI / f"vnp46_{a}.npz")["aa_rad"]) for a in (2024, 2025))
    ii, jj = np.nonzero((z["ids"] > 0) & (a24 > 0) & (a25 > 0))
    alguna_luz = (a24 > 0) | (a25 > 0)
    oscuro = ~ndimage.binary_dilation(alguna_luz, iterations=LEJOS)
    return {"r0": int(z["r0"]), "c0": int(z["c0"]), "forma": z["ids"].shape, "ii": ii, "jj": jj,
            "dis": z["ids"][ii, jj], "a24": a24[ii, jj], "a25": a25[ii, jj], "oscuro": oscuro}


# ---------------------------------------------------------------- reading a file by pieces
class Remoto(io.RawIOBase):
    """A file on the server that h5py can read, downloading only the byte ranges it needs."""

    def __init__(self, url: str, tam: int, sesion: requests.Session):
        self.url, self.tam, self.sesion = url, tam, sesion
        self.pos, self.trozos, self.bajado = 0, [], 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, o, desde=0):
        self.pos = (0, self.pos, self.tam)[desde] + o
        return self.pos

    def traer(self, a: int, b: int):
        """Download the bytes [a, b)."""
        a, b = max(a, 0), min(b, self.tam)
        for intento in range(4):
            try:
                r = self.sesion.get(self.url, headers={"Range": f"bytes={a}-{b - 1}"}, timeout=120)
                if r.status_code in (401, 403, 429):
                    raise Rechazo(f"LAADS answered {r.status_code}")
                r.raise_for_status()
                if r.status_code != 206 or len(r.content) != b - a:
                    raise requests.RequestException(f"range not honoured ({r.status_code}, {len(r.content)})")
                self.trozos.append((a, b, r.content))
                self.bajado += b - a
                return
            except requests.RequestException:
                if intento == 3:
                    raise
                time.sleep(2 * (intento + 1))

    def leer(self, a: int, b: int) -> bytes:
        for x, y, datos in self.trozos:
            if x <= a and b <= y:
                return datos[a - x:b - x]
        self.traer(a - 16 * KB, max(b, a + 48 * KB))
        return self.leer(a, b)

    def readinto(self, buf):
        a, b = self.pos, min(self.pos + len(buf), self.tam)
        if a >= b:
            return 0
        buf[:b - a] = self.leer(a, b)
        self.pos = b
        return b - a


def leer_filas(archivo: dict, f0: int, f1: int, sesion: requests.Session) -> tuple[np.ndarray, np.ndarray, int]:
    """Rows [f0, f1) of one tile: radiance (NaN = no clear observation), whether the cloud mask is of high
    quality, and the bytes read."""
    rem = Remoto(archivo["downloadsLink"], archivo["size"], sesion)
    rem.traer(0, 192 * KB)                       # the index of the file
    with h5py.File(rem, "r") as h:
        campos = next(iter(h["HDFEOS/GRIDS"].values()))["Data Fields"]
        tiras = []
        for capa in (CAPA, CAPA_NUBES):
            ds = campos[capa]
            assert ds.shape == (TESELA, TESELA), (archivo["name"], capa, ds.shape)
            infos = (ds.id.get_chunk_info(k) for k in range(ds.id.get_num_chunks()))
            tiras += [(c.byte_offset, c.byte_offset + c.size) for c in infos
                      if c.chunk_offset[0] < f1 and c.chunk_offset[0] + ds.chunks[0] > f0]
        unidas = []                              # neighbouring strips go in one request
        for a, b in sorted(tiras):
            if unidas and a - unidas[-1][1] < HUECO:
                unidas[-1][1] = max(b, unidas[-1][1])
            else:
                unidas.append([a, b])
        for a, b in unidas:
            rem.traer(a, b)
        x = campos[CAPA][f0:f1].astype(np.float32)
        escala = float(np.ravel(campos[CAPA].attrs.get("scale_factor", 1.0))[0])
        alta = (campos[CAPA_NUBES][f0:f1] >> 4) & 3 == 3
    x[x < 0] = np.nan                            # fill value -999.9
    return x * escala, alta, rem.bajado


# ---------------------------------------------------------------- one night
def listar(producto: str, dia: date) -> list[dict]:
    """The day's tiles over Paraguay in the public LAADS listing (empty if not published)."""
    url = f"{LAADS}/{producto}/{dia.year}/{dia.timetuple().tm_yday:03d}.json"
    for intento in range(4):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 404:
                return []
            r.raise_for_status()
            return [c for c in r.json()["content"] if any(f".h{h:02d}v{v:02d}." in c["name"] for h, v in TESELAS)]
        except (requests.RequestException, ValueError):
            if intento == 3:
                raise
            time.sleep(2 * (intento + 1))


def extraer(producto: str, dia: date, px: dict, sesion: requests.Session) -> str:
    destino = DIARIAS / producto / f"{dia}.npz"
    if destino.exists():
        return "ya estaba"
    lista = listar(producto, dia)
    if not lista:
        return "sin publicar"
    filas, cols = px["forma"]
    r0, c0 = px["r0"], px["c0"]
    rad = np.full((filas, cols), np.nan, dtype=np.float32)
    alta = np.zeros((filas, cols), dtype=bool)
    bajado = 0
    for a in lista:
        h, v = int(a["name"].split(".")[2][1:3]), int(a["name"].split(".")[2][4:6])
        a0, a1 = max(r0, v * TESELA), min(r0 + filas, (v + 1) * TESELA)
        b0, b1 = max(c0, h * TESELA), min(c0 + cols, (h + 1) * TESELA)
        x, q, n = leer_filas(a, a0 - v * TESELA, a1 - v * TESELA, sesion)
        ventana = (slice(a0 - r0, a1 - r0), slice(b0 - c0, b1 - c0))
        rad[ventana], alta[ventana] = (m[:, b0 - h * TESELA:b1 - h * TESELA] for m in (x, q))
        bajado += n
    claro = np.isfinite(rad)

    luz = rad[px["ii"], px["jj"]]
    luz = np.where(np.isfinite(luz), np.clip(np.round(luz * 100), 0, SIN_DATO - 1), SIN_DATO).astype(np.uint16)

    nf, nc = -(-filas // CELDA), -(-cols // CELDA)
    usar = claro & px["oscuro"]
    i, j = np.nonzero(usar)
    celda = (i // CELDA) * nc + j // CELDA
    orden = np.lexsort((rad[i, j], celda))
    celda, valores = celda[orden], rad[i, j][orden]
    n = np.bincount(celda, minlength=nf * nc)
    ini = np.concatenate([[0], np.cumsum(n)[:-1]])
    fondo = np.full(nf * nc, np.nan, dtype=np.float32)
    con = n >= 20
    fondo[con] = valores[ini[con] + n[con] // 2]

    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(".parcial.npz")
    np.savez_compressed(parcial, rad=luz, alta=np.packbits(alta[px["ii"], px["jj"]]), claro=np.packbits(claro), fondo=fondo.reshape(nf, nc).astype(np.float16),
                        fondo_n=n.reshape(nf, nc).astype(np.uint16), archivos=np.array([a["name"] for a in lista]),
                        bajado=bajado)
    parcial.rename(destino)
    return "nueva"


def main():
    if len(sys.argv) == 4:
        tareas = [(sys.argv[1], date.fromisoformat(sys.argv[2]), date.fromisoformat(sys.argv[3]))]
    else:
        tareas = [(p, a, b) for p in PRODUCTOS for a, b in TEMPORADAS.values()]
    px = pixeles()
    tok = token()
    t0 = time.time()

    rechazado = []

    def una(x):
        producto, dia = x
        if rechazado:
            return "sin intentar"
        sesion = requests.Session()
        sesion.headers["Authorization"] = f"Bearer {tok}"
        try:
            return extraer(producto, dia, px, sesion)
        except Rechazo as e:
            rechazado.append(str(e))
            return "sin intentar"
        except Exception as e:  # one bad night must not stop the rest; it is reported and retried next run
            return f"ERROR {producto} {dia}: {type(e).__name__} {str(e)[:90]}"

    for producto, ini, fin in tareas:
        fin = min(fin, date.today())
        dias = [(producto, ini + timedelta(k)) for k in range((fin - ini).days + 1)]
        with ThreadPoolExecutor(HILOS) as ex:
            res = list(ex.map(una, dias))
        print(f"{producto} {ini} a {fin}: {res.count('nueva')} nuevas, {res.count('ya estaba')} ya estaban, "
              f"{res.count('sin publicar')} sin publicar, {time.time() - t0:.0f} s")
        for r in res:
            if r.startswith("ERROR"):
                print("  ", r)
        if rechazado:
            sys.exit(f"{rechazado[0]}: the token expired or there were too many requests. "
                     f"{res.count('sin intentar')} nights left; wait a few minutes and run it again.")


if __name__ == "__main__":
    main()
