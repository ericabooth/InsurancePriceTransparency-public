# Texas Insurance Price Transparency (TiC) Data Pipeline

Federal rules require health insurers to post the prices they have negotiated with each provider, in monthly "machine-readable files". The files are public but hard to use: some are over 100 GB when unpacked, and every insurer posts them differently. These scripts find the files of 15 insurers that sell in Texas, download them, and keep the procedures and providers you choose in two tables for Python, R or Stata.

## Quick start

You need Python 3.10 or later. Run every command from the repository folder.

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt pytest
python -m pytest -q
```

Try the pipeline on Harbor Health, a small insurer with one 12 MB file:

```bash
python 01b_discover_texas.py --payer harbor --month 2026-12 --out data/staging/harbor.csv
python 04_run.py --inventory data/staging/harbor.csv --codes config/target_codes.csv --out-dir data/staging/harbor
```

Use the current month; the vendor may remove older indexes. The results are in `data/staging/harbor/`.

## Steps

1. **List the Texas providers** (once a quarter). The download is about 1 GB, and about 9 GB unpacked. Without this list, step 3 keeps every provider in the file, in any state.

   ```bash
   CSV=$(python 00a_fetch_nppes.py --dest scratch/nppes)
   python 00_build_tx_npi.py --nppes "$CSV" --out config/npi_tx_xwalk.csv
   ```

2. **Find the files.** This reads only the insurer's index. `--payer all` lists every insurer below.

   ```bash
   python 01b_discover_texas.py --payer curative --month 2026-12 --out data/staging/curative_2026-12.csv
   ```

   For the plans of particular employers at Blue Cross and Blue Shield of Texas, use their tax IDs (EINs):

   ```bash
   python 01_discover.py --config config/payers/bcbstx.json --route aso --tx-only \
       --eins 123456789,987654321 --out data/staging/bcbstx_employers.csv
   ```

3. **Download the files and extract the prices.** List the procedure codes you want in `config/target_codes.csv`. Start with `--limit 1`: some insurers post files of many gigabytes.

   ```bash
   python 04_run.py --inventory data/staging/curative_2026-12.csv --codes config/target_codes.csv \
       --providers-filter config/npi_tx_xwalk.csv --out-dir data/staging/curative
   ```

4. **Make a Stata file** (optional), or run `build_dta.do` in Stata.

   ```bash
   python 03_to_dta.py --in data/staging/curative/rates_long.csv --out data/dta/curative_rates.dta
   ```

5. **Look for files the index leaves out** (optional). Some insurers keep files online that their index does not list.

   ```bash
   python 05_find_missed.py --inventory data/staging/curative_2026-12.csv --month 2026-10
   ```

## Results

| File | One row per |
| :--- | :--- |
| `rates_long.csv` | procedure code, provider group and price |
| `providers.csv` | provider group and provider (NPI), with the group's tax ID |
| `files.csv` | downloaded file, with its size, checksum, number of rows and any error |

Before you compare prices:

* Join the first two tables on `source_file` **and** `provider_group_id`. Insurers reuse the same group numbers in different files.
* Check `negotiated_type`. Some values are percentages or daily rates, not dollar amounts for a service.
* Compare like with like: `billing_class` (professional or institutional), `setting`, `service_codes` (place of service) and `billing_code_modifiers` all change the price.
* A listed price does not mean the provider performs that service. Many files list prices for services a provider never bills.

## Insurers

Checked in December 2026. Sites change, so expect to repair an address now and then.

| `--payer` | Insurer | What to know |
| :--- | :--- | :--- |
| `aetna` | Aetna | Posted on the 5th. Months back to September 2025 were still online. |
| `ambetter` | Ambetter (Superior HealthPlan) | One file for Texas. |
| `bcbstx` | Blue Cross and Blue Shield of Texas | The day of posting changes, often around the 20th. The website's own link can lag a month, so this script looks for the newest index. |
| `bsw` | Baylor Scott & White Health Plan | 7-Zip files. |
| `christus` | CHRISTUS Health Plan | Folder listing. |
| `cigna` | Cigna | Links expire, so download right after step 2. Only networks named for Texas places are taken; national networks also hold Texas providers. |
| `curative` | Curative, an employer health plan based in Austin | Older files stay online under dated names. |
| `harbor` | Harbor Health | One file, reused all year. UTF-16 text. |
| `integon` | Allstate Benefits (Integon) | The files carry the network's name, Healthcare Highways. Some months the posted file is empty. |
| `moda` | Moda Health | Some text is not valid UTF-8; `04_run.py` repairs it. |
| `molina` | Molina Healthcare | The index has an irregular date in its name. |
| `oscar` | Oscar | About 150 files; most are out-of-network files listed as in-network, and give no prices here. Zip files that hold several files are not read. |
| `sendero` | Sendero Health Plans | The index gives links that browsers cannot open; the script uses the working address. One set of files, reused all year. |
| `uhc` | UnitedHealthcare | Files of UnitedHealthcare of Texas only. |
| `wellpoint` | Wellpoint (Elevance) | Three files for Texas. |

Drug prices are in separate files that these scripts do not read. Files of UMR, which runs employer plans for UnitedHealthcare, are left out because they are very large and mostly copies of one another.

To add an insurer, write a function in `01b_discover_texas.py` that returns its files, and add it to `PAYERS`. The federal file layout is the same for everyone: [CMS price transparency guide](https://github.com/CMSgov/price-transparency-guide).

## Files in this repository

| File | Purpose |
| :--- | :--- |
| `00a_fetch_nppes.py`, `00_build_tx_npi.py` | Download the national provider registry and keep the Texas providers |
| `01_discover.py` | Files of particular BCBSTX employers |
| `01b_discover_texas.py` | Files of 15 Texas insurers |
| `02_extract.py` | Reads one file (JSON, gzip, zip, 7-Zip, UTF-8 or UTF-16) |
| `03_to_dta.py`, `build_dta.do` | Make Stata files |
| `04_run.py` | Downloads and extracts every file in an inventory |
| `05_find_missed.py` | Looks for files an index leaves out |
| `tic_common.py` | Shared functions |
| `tests/` | Tests on small made-up files; no network needed |
| `data_elements.xlsx`, `data_elements_menu.csv` | Description of the fields in the insurers' files |
| `nextsteps_plan.md`, `originalask.md` | Early planning notes from May 2026 |

7-Zip files need `bsdtar`, which macOS includes. On Debian or Ubuntu, install `libarchive-tools`.

## Author

**Eric A. Booth**, Sr Researcher, Texas 2036
[eric.a.booth@gmail.com](mailto:eric.a.booth@gmail.com) | [www.texas2036.org](https://www.texas2036.org)

## License

MIT. See `LICENSE`.
