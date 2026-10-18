from backend.pipeline.parse import precti_soubor   # náš parser

cesta = "data/raw/H_0-203-1-294000_HQ_2025.json"   # hodinové průměry Bohumína za rok 2025
zaznamy = precti_soubor(cesta)

for den in ("2025-03-30", "2025-10-26"):           # přechod na letní čas a zpět
    # časy řady HH, které začínají daným datem
    casy = [z["ts"] for z in zaznamy if z["tscon_id"] == "HH" and z["ts"].startswith(den)]
    print(den, "hodnot:", len(casy))
    print("  ", [cas[11:16] for cas in casy])      # cas[11:16] = jen hodina a minuta, např. 02:00