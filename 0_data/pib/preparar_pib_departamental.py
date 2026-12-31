"""GDP by department at current prices, from the BCP's regional accounts, for clima_luces.qmd.

Source: Banco Central del Paraguay, Cuentas Regionales Anuales (CRA), "Anexo estadístico", series
2021-2025, base year 2014 (https://www.bcp.gov.py/en/cuentas-regionales-anuales-). The BCP site
blocks scripted downloads, so the workbook is downloaded by hand into this folder as
Anexo_Estadístico_CRA.xlsx.

The script reads the sheet PIB_corriente (GDP at current prices, millions of guaraníes, the 17
departments and Asunción by year), checks that the departments add up to the national total, and
writes pib_departamental_bcp.csv next to this script: one row per department and year, with the
BCP's department code and name, the value, and whether the BCP marks the year as preliminary.

Usage:  python preparar_pib_departamental.py
"""
import re
import sys
from pathlib import Path

import openpyxl
import pandas as pd

AQUI = Path(__file__).parent
ENTRADA = AQUI / "Anexo_Estadístico_CRA.xlsx"
SALIDA = AQUI / "pib_departamental_bcp.csv"
HOJA = "PIB_corriente"


def leer(ruta: Path) -> tuple[pd.DataFrame, pd.Series]:
    """Department rows and the national total, by year, from the PIB_corriente sheet."""
    ws = openpyxl.load_workbook(ruta, data_only=True)[HOJA]
    filas = [list(f) for f in ws.iter_rows(values_only=True)]
    # header: the row that starts with "Departamento" names the years; the next one marks the
    # "Valor" column of each year (the others are shares and growth rates)
    i_enc = next(i for i, f in enumerate(filas) if str(f[0]).strip() == "Departamento")
    anios, columnas = {}, {}
    for j, v in enumerate(filas[i_enc]):
        m = re.fullmatch(r"Año (\d{4})(\*?)", str(v).strip()) if v is not None else None
        if m:
            anios[j] = (int(m.group(1)), m.group(2) == "*")
    for j, (anio, prelim) in anios.items():
        assert str(filas[i_enc + 1][j]).strip() == "Valor", (anio, filas[i_enc + 1][j])
        columnas[anio] = (j, prelim)
    datos, total = [], None
    for f in filas[i_enc + 2:]:
        codigo, nombre = f[0], f[1]
        if str(codigo).strip().upper() == "TOTAL NACIONAL":
            total = pd.Series({anio: float(f[j]) for anio, (j, _) in columnas.items()})
            break
        if codigo is None or not re.fullmatch(r"\d{1,2}", str(codigo).strip()):
            continue
        for anio, (j, prelim) in columnas.items():
            datos.append({"anio": anio, "dep_cod_bcp": int(str(codigo).strip()), "departamento": str(nombre).strip(),
                          "pib_corriente_millones_gs": float(f[j]), "preliminar": prelim})
    if total is None:
        sys.exit("No TOTAL NACIONAL row in the sheet")
    return pd.DataFrame(datos), total


def main():
    df, total = leer(ENTRADA)
    n = df.groupby("anio").size()
    assert (n == 18).all(), f"expected 18 departments per year, found {n.to_dict()}"
    suma = df.groupby("anio")["pib_corriente_millones_gs"].sum()
    dif = (suma / total - 1).abs()
    assert (dif < 1e-6).all(), f"departments do not add up to the national total: {dif.to_dict()}"
    df["fuente"] = "BCP, Cuentas Regionales Anuales, serie 2021-2025 (año base 2014), hoja PIB_corriente"
    df.to_csv(SALIDA, index=False)
    print(f"Saved {SALIDA.name}: {len(df)} rows, years {sorted(df['anio'].unique())}, "
          f"preliminary {sorted(df.loc[df['preliminar'], 'anio'].unique())}")
    print("National total (millions of ₲):", {a: round(v, 1) for a, v in total.items()})


if __name__ == "__main__":
    main()
