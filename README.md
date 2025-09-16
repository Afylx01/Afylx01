# High-Delivery Stock Scanner for NSE

This script automates the process of identifying stocks on the National Stock Exchange (NSE) of India that have shown unusually high delivery volumes, a potential indicator of strong investor interest. It replicates the "High Delivery Scan" available on platforms like StockEdge.

## Features

- **Automated Bhavcopy Downloads**: Fetches historical end-of-day data (Bhavcopy) from the NSE archives.
- **Resilient & Smart**: Automatically handles weekends, trading holidays, and missing data by iterating backwards to find the latest available report.
- **Configurable**: Easily adjust settings like the number of days to analyze via `config.yaml`.
- **Data Processing**: Cleans the raw data, filters for equity stocks (`EQ` series), and stores it efficiently in a single Parquet file.
- **Core Analysis**:
    - Calculates the 5-day average delivery quantity for each stock.
    - Compares the latest day's delivery volume against this average (`DELIVERY_TIMES`).
    - Calculates the daily price change (`%CHANGE`).
- **Filtering**: Identifies stocks based on a combination of criteria:
    - Minimum delivery quantity.
    - Positive price change.
    - Delivery volume significantly higher than the 5-day average.
- **Outputs**:
    - Generates a clean CSV file in the `output/` directory with the list of stocks that meet the criteria.
    - Creates a detailed log file in `logs/` for each run, capturing download status, processing stats, and any errors.

## How It Works

1.  **Download**: The script fetches Bhavcopy CSVs for the last `N` trading days from the NSE archives. It starts from today and goes back until it finds the most recent report.
2.  **Store**: It processes these CSVs, filters for equity stocks, and appends the data to a local Parquet database (`nse_data.parquet`). This database builds up over time, so the script only downloads new files.
3.  **Analyze**: For the most recent day's data, it calculates:
    - The 5-day average delivery quantity using the historical data already stored.
    - The ratio of the current day's delivery to the 5-day average.
4.  **Filter & Report**: It filters the stocks based on the criteria defined in `config.yaml` and saves the result to a new CSV file.

## Quick Start

### 1. Prerequisites

- Python 3.8 or newer.

### 2. Installation

Clone this repository and install the required packages:

```bash
# It is recommended to use a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows, use `venv\Scripts\activate`

pip install -r requirements.txt
```

### 3. Configuration

Modify the `config.yaml` file to customize the script's behavior. The default settings are a good starting point.

- `days_back`: How many past trading days to fetch (default: 10). The analysis requires at least 6 days of data (5 for the average + 1 for the scan).
- `download_dir`: Where to save the raw Bhavcopy CSVs.
- `output_dir`: Where to save the final results.

### 4. Running the Scan

Execute the main script from your terminal:

```bash
python stock_scanner.py
```

The script will:
- Create necessary directories (`bhavcopy_data`, `output`, `logs`).
- Download any new Bhavcopy files required for the analysis.
- Process the data and perform the scan.
- Save the results in `output/high_delivery_stocks_<YYYYMMDD>.csv`.
- Log the entire process in `logs/scan_<YYYYMMDD>.log`.

## (Optional) Telegram Notifications

To send the output CSV to a Telegram chat, you can use the command-line flags. First, you need a Telegram Bot token and your Chat ID.

```bash
python stock_scanner.py --telegram-token YOUR_TELEGRAM_BOT_TOKEN --telegram-chatid YOUR_CHAT_ID
```
> **Note**: This feature is planned and will be implemented in the script. You will need to provide your actual token and chat ID.
