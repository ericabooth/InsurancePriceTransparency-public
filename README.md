# Texas Insurance Price Transparency (TiC) Data Pipeline

These scripts find, download, and extract **Transparency in Coverage (TiC)** data for Texas. They turn multi-terabyte sets of machine-readable files (MRFs) from insurers into flat files that you can use for policy analysis in Stata.

## Overview

The CMS Transparency in Coverage Final Rule requires insurance carriers (BCBS, UHC, etc.) to publish monthly "Machine Readable Files" with negotiated rates for every procedure and provider. The files are often 100GB+ per JSON, too large for a standard workflow that downloads everything and then processes it.

The pipeline works in three steps:
1. It finds the URLs for specific employers or plans from their EINs or from Table of Contents (TOC) indices.
2. It downloads the files one at a time, reads each as a stream so that memory use stays low, and deletes it after extraction.
3. It keeps only the CPT/HCPCS codes on a list that you supply. This filter is the "sieve" in the file descriptions below.

## Research uses

Previous work, such as the [Texas 2036 Hospital Pricing Tool](https://texas2036.shinyapps.io/hospital-pricing/), has mapped hospital-side charge data. This pipeline adds the insurer-side negotiated rates, so you can study both sides of the market. Because it filters the files as it reads them, researchers can analyze data that technical and infrastructure limits had made inaccessible.

You can use the data to:
*   Compare the rates hospitals say they negotiate with the rates insurers report.
*   Find sharp regional differences in price ("price cliffs") across Texas for identical procedures.
*   Study how insurance products (HMO vs. PPO) and health systems use their scale to influence pricing.
*   Give legislators a baseline of negotiated rates for work on healthcare affordability and network adequacy.

## Repository structure

The numbered scripts cover the workflow from finding the files to making the Stata dataset:

| File | Description |
| :--- | :--- |
| **Workflow Scripts** | |
| `00_build_tx_npi.py` | Filters the national NPPES registry for Texas-specific NPIs to reduce join overhead. |
| `00a_fetch_nppes.py` | Downloads a monthly NPPES file from the CMS page. If the page lists more than one month, it takes the first file name in alphabetical order; use `--url` to choose another. |
| `01_discover.py` | Finds the file URLs. Built to handle multiple providers. |
| `02_extract.py` | The "sieve": streams each large file and extracts the rates for the codes on your list. |
| `03_to_dta.py` | Converts extracted CSV data into Stata `.dta` format with standard labels. |
| `04_run.py` | Downloads each file in an inventory made by `01_discover.py` and runs `02_extract.py` on it. |
| **Legacy/Support** | |
| `bcbs_url_discovery.py`| Early tool for finding BCBS TX links by EIN. Kept for reference; it needs the team's shared drive. |
| `tic_extractor.py` | First prototype of the extraction. Kept for reference; it needs the team's shared drive, and every rate it writes is a made-up 150.00. |
| `tic_common.py` | Shared utility functions (compression handling, schema paths). |
| `build_dta.do` | Stata do-file for final data cleaning and harmonization. |
| **Data & Docs** | |
| `data_elements.xlsx` | The master schema, which defines the variables (columns) for the committee. |
| `data_elements_menu.csv`| Menu of data elements in the payer files, with a description and a rationale for each. |
| `initialtest_extracted_rates.csv` | Placeholder output from the first prototype. Every rate in it is a made-up 150.00; do not use it as price data. |
| `nextsteps_plan.md` | Strategic plan and committee discussion points. |
| `originalask.md` | Technical background and project requirements. |

## Setup and requirements

The tools are written in Python 3 and optimized for macOS. To install the necessary libraries:

```bash
python3 -m pip install ijson requests beautifulsoup4 pandas openpyxl --break-system-packages
```

## Usage

Two input files are not in the repository. Create them before you start, and run every command from the repository folder.

`config/target_codes.csv` lists the procedure codes to keep, with these two columns:

```text
billing_code_type,billing_code
CPT,99213
CPT,70551
```

`config/payers/bcbstx.json` describes the payer. `filelist_url` is the address of the payer's list of employers (`si-filelist.json` for BCBS TX), and `record_map` gives the names that list uses for its fields:

```json
{
  "payer_id": "bcbstx",
  "routes": {
    "aso": {
      "filelist_url": "https://...",
      "state_filter": ["TX"],
      "record_map": {"ein": "ein", "name": "name", "toc_url": "url", "state": "state"}
    }
  }
}
```

1. **List the Texas providers.** The NPPES download is about 1 GB, and about 9 GB after it is unzipped.

   ```bash
   CSV=$(python3 00a_fetch_nppes.py --dest scratch/nppes)
   python3 00_build_tx_npi.py --nppes "$CSV" --out config/npi_tx_xwalk.csv
   ```

2. **Find the files.** Replace the numbers after `--eins` with the employers you want.

   ```bash
   python3 01_discover.py --config config/payers/bcbstx.json --route aso \
       --eins 123456789,987654321 --out data/staging/bcbstx_inventory.csv
   ```

3. **Download the files and extract the rates.** This step writes `data/staging/rates_long.csv` and `data/staging/providers.csv`.

   ```bash
   python3 04_run.py --inventory data/staging/bcbstx_inventory.csv \
       --codes config/target_codes.csv --providers-filter config/npi_tx_xwalk.csv \
       --out-dir data/staging
   ```

4. **Make the Stata file.** To do this step in Stata, run `build_dta.do` instead; it also saves the provider crosswalk.

   ```bash
   mkdir -p data/dta
   python3 03_to_dta.py --in data/staging/rates_long.csv --out data/dta/rates.dta
   ```

## Adding other providers

Current development focuses on BCBS TX, but you can extend the pipeline to other carriers:

*   All providers (UHC, Cigna, Aetna, etc.) are required to use the same CMS JSON schema. `02_extract.py` works on any file that follows the schema, but it skips provider lists that are held in separate files.
*   For each carrier, you need the URL of its central Table of Contents (TOC).
    *   *UHC:* `https://transparency-in-coverage.uhc.com/`
    *   *Anthem/Elevance:* `https://www.anthem.com/machine-readable-file/search/`
*   To add a payer, add a JSON file for it in `config/payers/`.

## Checking the data
Each row has the name of its source file (`source_file`) and any code modifiers (`billing_code_modifiers`). Most rates are dollar amounts, but some are percentages, so check `negotiated_type` before you compare them.

## Author
**Eric A. Booth**, Sr Researcher, Texas 2036  
[eric.a.booth@gmail.com](mailto:eric.a.booth@gmail.com) | [www.texas2036.org](https://www.texas2036.org)

## License
Licensed under the MIT License. See `LICENSE` for details.
