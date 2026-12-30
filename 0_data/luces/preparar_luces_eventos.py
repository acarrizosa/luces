"""From the daily images to districts and events, for clima_luces.qmd (step 2 of 2).

Run it after preparar_luces_diarias.py. It reads every extracted night of the three seasons (September to
December of 2024, 2025 and 2026, NOAA-20 and NOAA-21) and

1. keeps the clear pixels whose cloud mask is of high quality. The rest are discarded even on clear nights:
   undetected thin cloud dims them by up to half, or makes them glow;
2. computes the normal light of each pixel, satellite and season: the median of its nights in the base period
   (BASE). Values far above it (fires, lightning) are discarded;
3. estimates two things that change the light seen from space without any change on the ground, with the
   ordinary nights of the three seasons. It does so for each district, separately for the ground that was dry
   and under water in December 2026 (flooded ground is dimmer), and pulls each estimate towards its
   department's in proportion to how few nights it has:
   - the viewing angle. The satellites repeat the same track, and so the same angles, every 16 nights, so it is
     one factor per satellite and night of the cycle;
   - moonlight. NASA subtracts it, but too much of it: with a high, full Moon the dim districts look 5-20 %
     darker (Asunción and Central, which are bright, do not change);
4. adds up, for each night, district and zone (dry or flooded), the light seen, corrected for both, and the
   normal light of the same pixels.

Output, next to this script:
- luces_diarias_distritos.npz: for each night and satellite, by district and zone (0 dry, 1 flooded on
  17-22 December, 2 flooded only on 23-29 December), `vista` (light seen), `esperada` (normal light of the same
  pixels) and `total` (normal light of all the pixels). light seen / normal = vista / esperada, and the share
  of the district that was seen = esperada / total. Any group of districts or zones is the ratio of the sums.
  `luna_altura` and `luna_fase` are the Moon's altitude (degrees) and lit fraction at the time of the pass;
- luces_eventos_pixeles.npz: for each lit pixel, its normal light, how much of it was under water, and for
  each window of VENTANAS the light seen as a share of normal.

Usage:  python preparar_luces_eventos.py
"""
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta

import numpy as np

from preparar_luces import AQUI, RES
from preparar_luces_diarias import DIARIAS, PRODUCTOS, SIN_DATO, pixeles

CICLO = 16           # nights
# Base period of each season: nights that define the normal light of each pixel
BASE = {2024: (date(2024, 10, 16), date(2024, 11, 30)),
        2025: (date(2025, 10, 9), date(2025, 11, 30)),
        2026: (date(2026, 10, 9), date(2026, 11, 30))}
# Nights that cannot be used to learn the angle effect: the events of 2026
EVENTOS = [(date(2026, 10, 4), date(2026, 10, 8)), (date(2026, 12, 9), date(2026, 12, 31))]
MIN_NOCHES = 5       # nights a pixel needs in the base period
MIN_VISIBLE = 0.5    # share of a district that must be seen for the night to teach the angle effect
PASO_UTC = {"VJ146A2": timedelta(hours=5, minutes=11), "VJ246A2": timedelta(hours=4, minutes=32)}  # median pass
RUIDO = 0.06         # sd of the log light of one night
# Prior sd of the 32 angle effects and of the two Moon terms (moonlight, Moon above the horizon): of a
# department around zero, and of a district's zone around its department
LIBRE = np.r_[np.full(2 * CICLO, 0.30), 1.0, 0.10]
PREVIA = np.r_[np.full(2 * CICLO, 0.10), 0.30, 0.05]
VUELTAS = 2          # normal light -> angle and Moon -> normal light corrected for them -> ...
# Nights with a map by pixel: the first ones after the hail, and those of the windstorm and the flood
VENTANAS = {f"dia_{d}": (d, d) for d in (date(2026, 10, 7), date(2026, 10, 8), date(2026, 12, 8), date(2026, 12, 10),
                                         date(2026, 12, 13), date(2026, 12, 16), date(2026, 12, 17), date(2026, 12, 18))}
VENTANAS["dia_2026-12-19_22"] = (date(2026, 12, 19), date(2026, 12, 22))
VENTANAS["dia_2026-12-23_31"] = (date(2026, 12, 23), date(2026, 12, 31))
PX = pixeles()
DIS = PX["dis"].astype(int) - 1
ZONAS = 3            # 0 dry, 1 flooded on 17-22 December, 2 flooded only on 23-29 December


def leer(ruta) -> np.ndarray:
    """Radiance of the lit pixels in one night; NaN without a clear, high-quality observation."""
    with np.load(ruta) as z:
        rad = z["rad"]
        alta = np.unpackbits(z["alta"], count=len(rad)).astype(bool)
    return np.where((rad != SIN_DATO) & alta, rad / 100.0, np.nan).astype(np.float32)


def suma(valores: np.ndarray, grupo: np.ndarray, n: int) -> np.ndarray:
    """Sum by group of [night, pixel] values (NaN counts as zero)."""
    return np.stack([np.bincount(grupo, np.nan_to_num(f), n) for f in valores])


def zonas() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Quarters of each lit pixel under water (0-4) in the two flood maps, and its zone."""
    z = np.load(AQUI.parent / "clima" / "inundacion_2026_12.npz")
    cuartos = []
    for mapa in ("d17_22", "d23_29"):
        agua = np.isin(z[mapa], (2, 3))
        cuartos.append(sum(agua[2 * PX["ii"] + a, 2 * PX["jj"] + b].astype(np.uint8) for a in (0, 1) for b in (0, 1)))
    return cuartos[0], cuartos[1], np.where(cuartos[0] > 0, 1, np.where(cuartos[1] > 0, 2, 0))


def luna(t: datetime, lat=-25.3, lon=-57.6) -> tuple[float, float]:
    """Altitude (degrees) and lit fraction of the Moon over Paraguay at a UTC time. Main terms of Meeus,
    Astronomical Algorithms (1998), chapter 47: good to a few tenths of a degree."""
    dias = (t - datetime(2000, 1, 1, 12)).total_seconds() / 86400
    T, sen, cos = dias / 36525, lambda g: np.sin(np.deg2rad(g)), lambda g: np.cos(np.deg2rad(g))
    D, M = 297.8501921 + 445267.1114034 * T, 357.5291092 + 35999.0502909 * T
    N, K = 134.9633964 + 477198.8675055 * T, 93.2720950 + 483202.0175233 * T
    lon_l = (218.3164477 + 481267.88123421 * T + 6.288774 * sen(N) + 1.274027 * sen(2 * D - N) + 0.658314 * sen(2 * D)
             + 0.213618 * sen(2 * N) - 0.185116 * sen(M) - 0.114332 * sen(2 * K) + 0.058793 * sen(2 * D - 2 * N)
             + 0.057066 * sen(2 * D - M - N) + 0.053322 * sen(2 * D + N) + 0.045758 * sen(2 * D - M))
    lat_l = (5.128122 * sen(K) + 0.280602 * sen(N + K) + 0.277693 * sen(N - K) + 0.173237 * sen(2 * D - K)
             + 0.055413 * sen(2 * D - N + K) + 0.046271 * sen(2 * D - N - K))
    lon_s = 280.46646 + 36000.76983 * T + 1.914602 * sen(M) + 0.019993 * sen(2 * M)
    e = 23.439291 - 0.0130042 * T
    ra = np.rad2deg(np.arctan2(sen(lon_l) * cos(e) - np.tan(np.deg2rad(lat_l)) * sen(e), cos(lon_l)))
    dec = np.rad2deg(np.arcsin(sen(lat_l) * cos(e) + cos(lat_l) * sen(e) * sen(lon_l)))
    hora = 280.46061837 + 360.98564736629 * dias + lon - ra
    altura = np.rad2deg(np.arcsin(sen(lat) * sen(dec) + cos(lat) * cos(dec) * cos(hora)))
    return altura - 0.95 * cos(altura), (1 - cos(lat_l) * cos(lon_l - lon_s)) / 2


def luz_de_luna(altura: np.ndarray, fraccion: np.ndarray) -> np.ndarray:
    """Moonlight on the ground, 1 = full Moon at the zenith. Phase law of Krisciunas and Schaefer (1991)."""
    fase = np.rad2deg(np.arccos(np.clip(2 * fraccion - 1, -1, 1)))
    return np.where(altura > 0, np.sin(np.deg2rad(altura)) * 10 ** (-0.4 * (0.026 * fase + 4e-9 * fase ** 4)), 0)


def ajustar(r, peso, fase, lunar, bloque, previo=None):
    """Weighted least squares of r = angle[fase] + Moon terms x lunar + level[bloque]. The angle and Moon effects
    are pulled towards `previo` (zero for the departments); the angle effects average zero over the cycle."""
    na, nf, nb = 2 * CICLO, 2 * CICLO + 2, bloque.max() + 1
    centro, sd = (np.zeros(nf), LIBRE) if previo is None else (previo, PREVIA)
    k = np.isfinite(r) & (peso > 0)
    if k.sum() < 8:
        return centro
    A = np.zeros((k.sum(), nf + nb))
    A[np.arange(k.sum()), fase[k]] = 1
    A[:, na:nf] = lunar[k]
    A[np.arange(k.sum()), nf + bloque[k]] = 1
    H = (A * peso[k, None]).T @ A / RUIDO ** 2
    g = (A * peso[k, None]).T @ r[k] / RUIDO ** 2
    H[np.diag_indices(nf + nb)] += np.r_[1 / sd ** 2, np.full(nb, 1 / 0.5 ** 2)]
    g[:nf] += centro / sd ** 2
    x = np.linalg.solve(H, g)[:nf]
    x[:na] -= np.repeat(x[:na].reshape(2, CICLO).mean(1), CICLO)
    return x


def main():
    t0 = time.time()
    rutas = [(s, f) for s in PRODUCTOS for f in sorted((DIARIAS / s).glob("????-??-??.npz"))]
    sat = np.array([list(PRODUCTOS).index(s) for s, _ in rutas])
    dias = np.array([date.fromisoformat(f.stem) for _, f in rutas])
    anio = np.array([d.year for d in dias])
    with ProcessPoolExecutor(8) as ex:
        L = np.stack(list(ex.map(leer, [f for _, f in rutas], chunksize=8)))
    print(f"{len(rutas)} nights read, {time.time() - t0:.0f} s")

    z = np.load(AQUI / "distritos_15s.npz")
    c17, c23, zona = zonas()
    unidad, n = DIS * ZONAS + zona, len(z["pcode"]) * ZONAS     # district x zone
    dep = np.repeat(z["dep_pcode"], ZONAS)
    lat = 90 - (PX["r0"] + PX["ii"] + 0.5) / RES
    area = ((6371.0088 * np.pi / 180 / RES) ** 2 * np.cos(np.deg2rad(lat))).astype(np.float32)
    fase = sat * CICLO + np.array([d.toordinal() % CICLO for d in dias])
    quincena = np.array([(d.year - 2024) * 8 + (d.month - 9) * 2 + (d.day > 15) for d in dias])
    _, quincena = np.unique(quincena, return_inverse=True)
    altura, fraccion = np.array([luna(datetime(d.year, d.month, d.day) + PASO_UTC[s])
                                 for d, (s, _) in zip(dias, rutas)]).T
    lunar = np.c_[luz_de_luna(altura, fraccion), altura > 0]
    ordinarias = np.ones(len(dias), dtype=bool)
    for a, b in EVENTOS:
        ordinarias &= ~((dias >= a) & (dias <= b))

    efecto = np.zeros((n, 2 * CICLO + 2))

    def correccion(q=slice(None)):
        """Factor by which the angle and the Moon change the light of each pixel in the nights q."""
        c = efecto[:, fase[q]] + efecto[:, 2 * CICLO:] @ lunar[q].T
        return np.exp(c.T[:, unidad]).astype(np.float32)

    for vuelta in range(VUELTAS):
        # normal light of each pixel, satellite and season
        normal = np.full((2, 3, L.shape[1]), np.nan, dtype=np.float32)
        for s in range(2):
            for k, (ini, fin) in enumerate(BASE.values()):
                q = (sat == s) & (dias >= ini) & (dias <= fin)
                x = L[q] / correccion(q)
                with np.errstate(all="ignore"):
                    m = np.nanmedian(x, axis=0)
                m[np.isfinite(x).sum(0) < MIN_NOCHES] = np.nan
                normal[s, k] = m
        N = normal[sat, anio - 2024]
        raro = L > 5 * N + 5                                    # fires, lightning
        x = np.where(raro | np.isnan(N), np.nan, L)
        visto = np.isfinite(x)
        num, den = suma(x * area, unidad, n), suma(np.where(visto, N * area, 0), unidad, n)
        tot = suma(N * area, unidad, n)

        # angle and Moon: departments first, then the zones of each district, pulled towards their department
        def razon(g):
            a, b, c = num[:, g].sum(1), den[:, g].sum(1), tot[:, g].sum(1)
            with np.errstate(divide="ignore", invalid="ignore"):
                r, v = np.where((a > 0) & (b > 0), np.log(a / b), np.nan), b / c
            return r, np.where(ordinarias & (v >= MIN_VISIBLE), v, 0)

        for d in np.unique(dep):
            previo = ajustar(*razon(dep == d), fase, lunar, quincena)
            for i in np.nonzero((dep == d) & (tot.max(0) > 0))[0]:
                efecto[i] = ajustar(*razon(np.arange(n) == i), fase, lunar, quincena, previo)
        print(f"round {vuelta + 1}: {time.time() - t0:.0f} s")
    print("lit pixels without a normal value, by satellite and season:",
          np.round(np.isnan(normal).mean(2), 4).tolist())
    print(f"discarded as fires or lightning: {np.nansum(np.where(raro, L, 0)) / np.nansum(L):.1%} of the light, "
          f"{raro.sum() / np.isfinite(L).sum():.2%} of the observations")

    # by night, district and zone, corrected for the angle and the Moon
    x /= correccion()
    vista, esperada, total = (a.reshape(len(dias), -1, ZONAS) for a in (suma(x * area, unidad, n), den, tot))

    # event maps by pixel: light seen as a share of normal
    mapas = {}
    for nombre, (a, b) in VENTANAS.items():
        q = (dias >= a) & (dias <= b)
        if q.any():
            with np.errstate(divide="ignore", invalid="ignore"):
                mapas[nombre] = (np.nansum(x[q], 0) / np.where(visto[q], N[q], 0).sum(0)).astype(np.float16)

    archivos = [str(a) for _, f in rutas for a in np.load(f)["archivos"]]
    np.savez_compressed(AQUI / "luces_diarias_distritos.npz", fecha=np.array([str(d) for d in dias]),
                        satelite=np.array(list(PRODUCTOS.values()))[sat], pcode=z["pcode"],
                        vista=vista.astype(np.float32), esperada=esperada.astype(np.float32),
                        total=total.astype(np.float32), efecto=efecto.reshape(-1, ZONAS, 2 * CICLO + 2).astype(np.float32),
                        luna_altura=altura.astype(np.float32), luna_fase=fraccion.astype(np.float32),
                        archivos=np.array(archivos))
    np.savez_compressed(AQUI / "luces_eventos_pixeles.npz", fila=PX["ii"].astype(np.uint16),
                        columna=PX["jj"].astype(np.uint16), distrito=PX["dis"].astype(np.uint16),
                        normal=np.nanmean(normal[:, 2], axis=0).astype(np.float32),
                        agua_17_22=c17, agua_23_29=c23, **mapas)
    for f in ("luces_diarias_distritos.npz", "luces_eventos_pixeles.npz"):
        print(f"saved {f}: {(AQUI / f).stat().st_size / 1e6:.1f} MB")
    print(f"{time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
