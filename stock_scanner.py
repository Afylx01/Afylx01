import argparse
import logging
import os
import sys
from datetime import date, timedelta

import pandas as pd
import requests
import yaml
from tqdm import tqdm

# Constants
NSE_URL_PATTERN = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"
DATE_FORMAT_URL = "%d%m%Y"
DATE_FORMAT_LOG = "%Y%m%d"
DATE_FORMAT_PANDAS = "%d-%b-%Y"


def setup_logging(log_dir, run_date):
    """Configures logging to file and console."""
    os.makedirs(log_dir, exist_ok=True)
    log_filename = os.path.join(log_dir, f"scan_{run_date.strftime(DATE_FORMAT_LOG)}.log")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[
            logging.FileHandler(log_filename),
            logging.StreamHandler(sys.stdout)
        ]
    )
    logging.info("Logging configured.")


def load_config():
    """Loads configuration from config.yaml."""
    try:
        with open("config.yaml", "r") as f:
            config = yaml.safe_load(f)
            logging.info("Configuration file 'config.yaml' loaded successfully.")
            return config
    except FileNotFoundError:
        logging.error("CRITICAL: Configuration file 'config.yaml' not found. Exiting.")
        sys.exit(1)
    except yaml.YAMLError as e:
        logging.error(f"CRITICAL: Error parsing 'config.yaml': {e}. Exiting.")
        sys.exit(1)


def download_bhavcopy(check_date, config):
    """
    Downloads a single Bhavcopy file for a given date.

    Args:
        check_date (date): The date for which to download the Bhavcopy.
        config (dict): The application configuration.

    Returns:
        str: The path to the downloaded file if successful, otherwise None.
    """
    url = NSE_URL_PATTERN.format(ddmmyyyy=check_date.strftime(DATE_FORMAT_URL))
    download_dir = config['download']['download_dir']
    user_agent = config['download']['user_agent']
    os.makedirs(download_dir, exist_ok=True)

    filepath = os.path.join(download_dir, os.path.basename(url))

    if os.path.exists(filepath):
        logging.debug(f"File already exists: {filepath}. Skipping download.")
        return filepath

    try:
        logging.info(f"Attempting to download from: {url}")
        headers = {'User-Agent': user_agent}
        response = requests.get(url, headers=headers, timeout=15)

        if response.status_code == 200:
            with open(filepath, 'wb') as f:
                f.write(response.content)
            logging.info(f"Successfully downloaded {filepath}")
            return filepath
        elif response.status_code == 404:
            logging.info(f"No data for {check_date.strftime('%Y-%m-%d')} (holiday/weekend).")
            return None
        else:
            logging.warning(f"Failed to download for {check_date.strftime('%Y-%m-%d')}. Status: {response.status_code}")
            return None

    except requests.exceptions.RequestException as e:
        logging.error(f"Network error for {check_date.strftime('%Y-%m-%d')}: {e}")
        return None


def get_latest_trading_date(config):
    """
    Finds the most recent date with an available Bhavcopy by checking backwards from today.
    """
    logging.info("Searching for the latest available trading day's Bhavcopy...")
    max_retries = config['download']['max_retries_today']
    user_agent = config['download']['user_agent']
    check_date = date.today()

    for i in range(max_retries + 1):
        url = NSE_URL_PATTERN.format(ddmmyyyy=check_date.strftime(DATE_FORMAT_URL))
        try:
            headers = {'User-Agent': user_agent}
            response = requests.head(url, headers=headers, timeout=5)
            if response.status_code == 200:
                logging.info(f"Found latest available data date: {check_date.strftime('%Y-%m-%d')}")
                return check_date
            else:
                logging.debug(f"No data for {check_date.strftime('%Y-%m-%d')}, trying previous day.")
        except requests.exceptions.RequestException:
            logging.warning(f"Network error checking {check_date.strftime('%Y-%m-%d')}, trying previous day.")

        check_date -= timedelta(days=1)

    logging.error(f"CRITICAL: Could not find any Bhavcopy data in the last {max_retries} days. Exiting.")
    sys.exit(1)


def fetch_required_bhavcopies(config, latest_date):
    """
    Downloads all necessary Bhavcopy files for the analysis, going back from the latest date.
    """
    days_to_fetch = config['download']['days_back']
    # Look back up to 3x the required days to account for long holidays/weekends
    lookback_limit = days_to_fetch * 3

    downloaded_paths = []
    check_date = latest_date

    logging.info(f"Attempting to secure {days_to_fetch} Bhavcopy files, with the latest being {latest_date.strftime('%Y-%m-%d')}.")

    progress = tqdm(total=days_to_fetch, desc="Ensuring Bhavcopy files are present")

    # First, ensure the latest date's file is present
    filepath = download_bhavcopy(check_date, config)
    if filepath:
        downloaded_paths.append(filepath)
        progress.update(1)

    check_date -= timedelta(days=1)

    for _ in range(lookback_limit):
        if len(downloaded_paths) >= days_to_fetch:
            break  # We have enough files

        filepath = download_bhavcopy(check_date, config)
        if filepath:
            downloaded_paths.append(filepath)
            progress.update(1)

        check_date -= timedelta(days=1)

    progress.close()

    if len(downloaded_paths) < days_to_fetch:
        logging.warning(f"Could only secure {len(downloaded_paths)} of {days_to_fetch} required files.")
    else:
        logging.info(f"Successfully secured {len(downloaded_paths)} files for analysis.")

    # Return paths sorted from oldest to newest for sequential processing
    return sorted(downloaded_paths)


def process_bhavcopy_files(config, downloaded_files):
    """
    Reads new Bhavcopy CSVs, cleans them, and appends to the historical Parquet database.
    It's designed to be idempotent, skipping files already processed.
    """
    db_file = config['storage']['db_file']

    # Define columns to keep and their desired final types
    keep_cols = {
        'SYMBOL': 'str',
        'SERIES': 'str',
        'DATE1': 'str',  # Will be converted to datetime
        'PREV_CLOSE': 'float64',
        'CLOSE_PRICE': 'float64',
        'DELIV_QTY': 'str',  # Read as string to handle '-'
        'DELIV_PER': 'str'   # Read as string to handle '-'
    }

    # Load existing database if it exists
    if os.path.exists(db_file):
        logging.info(f"Loading existing database from {db_file}")
        hist_df = pd.read_parquet(db_file)
        hist_df['DATE'] = pd.to_datetime(hist_df['DATE'])
        processed_dates = set(hist_df['DATE'].dt.date)
    else:
        logging.info("No existing database found. Creating a new one.")
        hist_df = pd.DataFrame()
        processed_dates = set()

    new_data_frames = []

    logging.info(f"Checking {len(downloaded_files)} downloaded files for new data...")
    for f_path in downloaded_files:
        try:
            date_str = os.path.basename(f_path).split('_')[3].split('.')[0]
            file_date = pd.to_datetime(date_str, format=DATE_FORMAT_URL).date()
        except (IndexError, ValueError):
            logging.warning(f"Could not parse date from filename: {f_path}. Skipping.")
            continue

        if file_date in processed_dates:
            logging.debug(f"Data for {file_date} already in database. Skipping file {f_path}.")
            continue

        logging.info(f"Processing new file: {f_path}")
        try:
            # Read the full CSV first to inspect and clean headers
            daily_df = pd.read_csv(f_path)

            # Clean column names by stripping whitespace
            daily_df.columns = daily_df.columns.str.strip()

            # Now, check if all required columns exist after cleaning
            required_cols = list(keep_cols.keys())
            if not all(col in daily_df.columns for col in required_cols):
                missing = [col for col in required_cols if col not in daily_df.columns]
                logging.error(f"File {f_path} is missing required columns: {missing}. Skipping.")
                continue

            daily_df = daily_df[daily_df['SERIES'] == 'EQ'].copy()

            if daily_df.empty:
                logging.info(f"No 'EQ' series data in {f_path}.")
                continue

            # Select only the columns we need to work with
            daily_df = daily_df[required_cols].rename(columns={'DATE1': 'DATE'})
            daily_df['DATE'] = pd.to_datetime(daily_df['DATE'], format=DATE_FORMAT_PANDAS)

            # Coerce delivery columns to numeric, setting non-numeric (like '-') to NaN
            daily_df['DELIV_QTY'] = pd.to_numeric(daily_df['DELIV_QTY'], errors='coerce')
            daily_df['DELIV_PER'] = pd.to_numeric(daily_df['DELIV_PER'], errors='coerce')

            daily_df.dropna(subset=['CLOSE_PRICE', 'PREV_CLOSE', 'DELIV_QTY'], inplace=True)

            # Cast to final integer type for memory efficiency
            daily_df['DELIV_QTY'] = daily_df['DELIV_QTY'].astype('int64')

            # Select final columns, dropping the now redundant SERIES
            final_cols = ['SYMBOL', 'DATE', 'PREV_CLOSE', 'CLOSE_PRICE', 'DELIV_QTY', 'DELIV_PER']
            new_data_frames.append(daily_df[final_cols])
            logging.info(f"Processed {len(daily_df)} EQ records from {f_path}.")

        except Exception as e:
            logging.error(f"Failed to process file {f_path}: {e}", exc_info=True)

    if not new_data_frames:
        logging.info("No new data to add to the database.")
        return

    logging.info(f"Adding data from {len(new_data_frames)} new file(s) to the database.")
    new_df = pd.concat(new_data_frames, ignore_index=True)

    combined_df = pd.concat([hist_df, new_df], ignore_index=True)
    combined_df.drop_duplicates(subset=['SYMBOL', 'DATE'], keep='last', inplace=True)
    combined_df.sort_values(by=['SYMBOL', 'DATE'], inplace=True)

    try:
        combined_df.to_parquet(db_file, index=False)
        logging.info(f"Successfully saved updated database with {len(combined_df)} total records to {db_file}")
    except Exception as e:
        logging.error(f"Failed to save data to Parquet file {db_file}: {e}", exc_info=True)


def run_high_delivery_scan(config, latest_date):
    """
    Performs the high-delivery analysis on the latest data using the historical database.
    """
    db_file = config['storage']['db_file']
    if not os.path.exists(db_file):
        logging.error(f"Database file not found at {db_file}. Cannot run analysis.")
        return pd.DataFrame()

    logging.info("Running the high-delivery stock scan...")
    all_data = pd.read_parquet(db_file)
    all_data['DATE'] = pd.to_datetime(all_data['DATE'])

    # Get the unique, sorted list of dates from our database
    unique_dates = sorted(all_data['DATE'].unique())

    # Need at least 6 days for a 5-day average + scan day
    if len(unique_dates) < 6:
        logging.warning(f"Insufficient data. Need at least 6 trading days, found {len(unique_dates)}. Skipping scan.")
        return pd.DataFrame()

    # The scan date is the most recent date in our database, which should align with latest_date
    scan_date = unique_dates[-1]
    logging.info(f"Analysis will be performed on data from: {pd.to_datetime(scan_date).strftime('%Y-%m-%d')}")

    # Historical data is from the 5 days prior to the scan date
    historical_dates = unique_dates[-6:-1]

    today_df = all_data[all_data['DATE'] == scan_date].copy()
    hist_df = all_data[all_data['DATE'].isin(historical_dates)]

    if today_df.empty:
        logging.error(f"No data found for the scan date {scan_date}. Cannot proceed.")
        return pd.DataFrame()

    logging.info("Calculating 5-day average delivery quantities...")
    avg_deliv_series = hist_df.groupby('SYMBOL')['DELIV_QTY'].mean()
    avg_deliv_df = avg_deliv_series.reset_index()
    avg_deliv_df.rename(columns={'DELIV_QTY': 'AVG_DELIV_QTY_5D'}, inplace=True)
    avg_deliv_df['AVG_DELIV_QTY_5D'] = avg_deliv_df['AVG_DELIV_QTY_5D'].round(2)

    analysis_df = pd.merge(today_df, avg_deliv_df, on='SYMBOL', how='left')
    analysis_df['AVG_DELIV_QTY_5D'] = analysis_df['AVG_DELIV_QTY_5D'].fillna(0) # Fill stocks with no history with 0
    analysis_df['AVG_DELIV_QTY_5D'] = analysis_df['AVG_DELIV_QTY_5D'].replace(0, pd.NA)

    logging.info("Calculating price change and delivery multiples...")
    analysis_df['%CHANGE'] = ((analysis_df['CLOSE_PRICE'] - analysis_df['PREV_CLOSE']) / analysis_df['PREV_CLOSE']) * 100
    analysis_df['DELIVERY_TIMES'] = analysis_df['DELIV_QTY'] / analysis_df['AVG_DELIV_QTY_5D']

    filters = config['filters']
    logging.info(f"Applying filters: {filters}")

    # Create a boolean mask for each condition
    cond1 = analysis_df['DELIV_QTY'] >= filters['min_delivery_qty']
    # The prompt implies SERIES == "EQ" but we already filtered that at the processing stage.
    cond3 = analysis_df['%CHANGE'] > filters['min_price_change_pct']
    cond4 = analysis_df['DELIVERY_TIMES'] >= filters['min_delivery_times']

    # Combine conditions
    filtered_df = analysis_df[cond1 & cond3 & cond4]

    logging.info(f"Scan complete. Found {len(filtered_df)} stocks matching the criteria.")

    if filtered_df.empty:
        return pd.DataFrame()

    output_cols = [
        'SYMBOL', 'DATE', 'PREV_CLOSE', 'CLOSE_PRICE',
        'DELIV_QTY', 'DELIV_PER', '%CHANGE', 'AVG_DELIV_QTY_5D', 'DELIVERY_TIMES'
    ]
    final_df = filtered_df[output_cols].copy()
    final_df.sort_values(by='DELIVERY_TIMES', ascending=False, inplace=True)

    final_df['DATE'] = final_df['DATE'].dt.strftime('%Y-%m-%d')
    final_df['%CHANGE'] = final_df['%CHANGE'].round(2)
    final_df['DELIVERY_TIMES'] = pd.to_numeric(final_df['DELIVERY_TIMES']).round(2)

    return final_df


def save_results_to_csv(results_df, config, report_date):
    """Saves the final DataFrame to a CSV file in the output directory."""
    if results_df.empty:
        logging.info("No results to save.")
        return None

    output_dir = config['output']['output_dir']
    os.makedirs(output_dir, exist_ok=True)

    # Use the date from the actual data for the filename
    report_date_str = pd.to_datetime(results_df['DATE'].iloc[0]).strftime(DATE_FORMAT_LOG)
    filename = f"high_delivery_stocks_{report_date_str}.csv"
    filepath = os.path.join(output_dir, filename)

    try:
        results_df.to_csv(filepath, index=False)
        logging.info(f"Successfully saved results to {filepath}")
        return filepath
    except Exception as e:
        logging.error(f"Failed to save results to CSV file {filepath}: {e}", exc_info=True)
        return None


def send_telegram_notification(token, chat_id, file_path, caption):
    """Sends a file to a Telegram chat via the bot API."""
    if not all([token, chat_id, file_path]):
        logging.warning("Telegram notification skipped due to missing token, chat_id, or file_path.")
        return

    logging.info(f"Sending {file_path} to Telegram chat {chat_id}...")
    url = f"https://api.telegram.org/bot{token}/sendDocument"

    try:
        with open(file_path, 'rb') as f:
            files = {'document': f}
            payload = {'chat_id': chat_id, 'caption': caption}

            response = requests.post(url, data=payload, files=files, timeout=20)

            if response.status_code == 200 and response.json().get("ok"):
                logging.info("Telegram notification sent successfully.")
            else:
                logging.error(f"Failed to send Telegram notification. Status: {response.status_code}, Response: {response.text}")

    except FileNotFoundError:
        logging.error(f"Cannot send Telegram notification. File not found: {file_path}")
    except Exception as e:
        logging.error(f"An error occurred while sending Telegram notification: {e}", exc_info=True)


def main():
    """Main function to orchestrate the scanner."""
    run_date = date.today()
    # Setup logging first, without config, to catch early errors.
    # The log directory is hardcoded for now, but can be moved to config.
    os.makedirs("logs", exist_ok=True)
    setup_logging("logs", run_date)

    parser = argparse.ArgumentParser(description="NSE High-Delivery Stock Scanner.")
    parser.add_argument("--telegram-token", help="Telegram Bot Token for notifications.")
    parser.add_argument("--telegram-chatid", help="Telegram Chat ID for notifications.")
    args = parser.parse_args()

    try:
        # 1. Setup & Configuration
        config = load_config()
        if config is None:
            return  # Exit if config loading failed

        # 2. Find the latest available trading day
        latest_date = get_latest_trading_date(config)
        if not latest_date:
            return # Exit if no data found

        # 3. Download required Bhavcopy files
        # This function will ensure all required files for the analysis period are downloaded.
        downloaded_files = fetch_required_bhavcopies(config, latest_date)
        if not downloaded_files:
            logging.error("No files were downloaded. Cannot proceed with analysis.")
            return

        # 4. Process new files and update database
        process_bhavcopy_files(config, downloaded_files)

        # 5. Run the analysis
        final_results = run_high_delivery_scan(config, latest_date)

        # 6. Handle output and notifications
        if not final_results.empty:
            logging.info(f"Top 5 results:\n{final_results.head().to_string()}")
            # Save results to CSV
            output_filepath = save_results_to_csv(final_results, config, latest_date)

            # Send Telegram notification if token/chatid are provided and file was saved
            if args.telegram_token and args.telegram_chatid and output_filepath:
                caption = f"High-Delivery Stocks for {latest_date.strftime('%d-%b-%Y')}. Found {len(final_results)} stocks."
                send_telegram_notification(args.telegram_token, args.telegram_chatid, output_filepath, caption)

        else:
            logging.info("No stocks met the filtering criteria for the latest date.")

        logging.info("Script finished successfully.")

    except Exception as e:
        logging.error(f"An unexpected error occurred: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
