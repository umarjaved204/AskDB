"""Cut the OurAirports files to the five Nordic countries: python eval/imported/make_files.py FOLDER
FOLDER holds the downloaded originals. Only rows are left out: headers and values stay as they are."""
import csv
import sys
from pathlib import Path

COUNTRIES = {"DK", "FI", "IS", "NO", "SE"}  # Denmark, Finland, Iceland, Norway, Sweden
HERE = Path(__file__).parent


def main(folder: Path) -> None:
    def cut(name: str, keep) -> list[dict[str, str]]:
        with open(folder / name, encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            rows = [row for row in reader if keep(row)]
        with open(HERE / name, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, reader.fieldnames, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print(f"{name}: {len(rows)} rows")
        return rows

    airports = {row["id"] for row in cut("airports.csv", lambda row: row["iso_country"] in COUNTRIES)}
    cut("runways.csv", lambda row: row["airport_ref"] in airports)
    cut("airport-frequencies.csv", lambda row: row["airport_ref"] in airports)
    cut("regions.csv", lambda row: row["iso_country"] in COUNTRIES)
    cut("countries.csv", lambda row: True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
