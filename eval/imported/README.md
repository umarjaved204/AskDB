# OurAirports, five Nordic countries

Test data for the small check of the CSV import.

- **Source:** [OurAirports](https://ourairports.com/data/), by David Megginson and its contributors
- **License:** public domain. The page says: "All data is released to the Public Domain, and comes with no guarantee of accuracy or fitness for use."
- **Downloaded:** 2027-01-01, the same as commit [`e47cce3`](https://github.com/davidmegginson/ourairports-data/tree/e47cce32ae8be0f132f3d74359b99f08858ae134) of the source repository
- **Countries:** Denmark, Finland, Iceland, Norway and Sweden. Åland and Svalbard are included, as regions of Finland and Norway. Greenland and the Faroe Islands have country codes of their own and are not

| File | Rows kept |
|---|---|
| `airports.csv` | in the five countries |
| `runways.csv` | of those airports |
| `airport-frequencies.csv` | of those airports |
| `regions.csv` | of the five countries |
| `countries.csv` | all |

Only rows were left out, with `make_files.py`. Column names and values are unchanged. The data is not for navigation.

`columns.json` lists the columns that are stored and left out. The names in it belong to places, not to people, so all are kept.
