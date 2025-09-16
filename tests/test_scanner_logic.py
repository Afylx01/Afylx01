import os
import sys
from datetime import date, timedelta

import pandas as pd
import pytest

# Add the root directory to the Python path to allow importing the main script
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from stock_scanner import run_high_delivery_scan

@pytest.fixture
def mock_config():
    """Provides a mock configuration dictionary for tests."""
    return {
        'storage': {'db_file': 'test_data.parquet'},
        'filters': {
            'min_delivery_qty': 10000,
            'min_delivery_times': 3.0,
            'min_price_change_pct': 0.0,
        }
    }

@pytest.fixture
def sample_stock_data():
    """Creates a sample DataFrame for testing the scan logic."""
    base_date = date(2025, 8, 19)
    dates = [base_date - timedelta(days=i) for i in range(7)]

    data = []
    # Historical data for 5 days
    for i in range(1, 6):
        d = dates[i]
        data.extend([
            # Stock A: Will meet criteria
            {'SYMBOL': 'STOCK_A', 'DATE': d, 'PREV_CLOSE': 100, 'CLOSE_PRICE': 102, 'DELIV_QTY': 5000, 'DELIV_PER': 50.0},
            # Stock B: Will NOT meet criteria (low delivery times)
            {'SYMBOL': 'STOCK_B', 'DATE': d, 'PREV_CLOSE': 200, 'CLOSE_PRICE': 201, 'DELIV_QTY': 8000, 'DELIV_PER': 40.0},
            # Stock C: Will NOT meet criteria (% change negative)
            {'SYMBOL': 'STOCK_C', 'DATE': d, 'PREV_CLOSE': 300, 'CLOSE_PRICE': 305, 'DELIV_QTY': 15000, 'DELIV_PER': 60.0},
        ])

    # Scan day data (latest date)
    scan_date = dates[0]
    data.extend([
        # STOCK_A: Should be identified by the scan
        # Avg delivery = 5000. Today's delivery = 20000 (4x). %Change > 0. Deliv Qty > 10000.
        {'SYMBOL': 'STOCK_A', 'DATE': scan_date, 'PREV_CLOSE': 110, 'CLOSE_PRICE': 115, 'DELIV_QTY': 20000, 'DELIV_PER': 70.0},
        # STOCK_B: Should be filtered out (delivery_times < 3)
        # Avg delivery = 8000. Today's delivery = 15000 (1.875x)
        {'SYMBOL': 'STOCK_B', 'DATE': scan_date, 'PREV_CLOSE': 210, 'CLOSE_PRICE': 215, 'DELIV_QTY': 15000, 'DELIV_PER': 55.0},
        # STOCK_C: Should be filtered out (% change is negative)
        {'SYMBOL': 'STOCK_C', 'DATE': scan_date, 'PREV_CLOSE': 310, 'CLOSE_PRICE': 308, 'DELIV_QTY': 50000, 'DELIV_PER': 80.0},
        # STOCK_D: Should be filtered out (delivery_qty < 10000)
        {'SYMBOL': 'STOCK_D', 'DATE': scan_date, 'PREV_CLOSE': 400, 'CLOSE_PRICE': 405, 'DELIV_QTY': 9000, 'DELIV_PER': 90.0},
    ])

    df = pd.DataFrame(data)
    df['DATE'] = pd.to_datetime(df['DATE'])
    return df

def test_high_delivery_scan_logic(mocker, mock_config, sample_stock_data):
    """
    Tests the core analysis and filtering logic of `run_high_delivery_scan`.
    """
    # Mock the file system and file reading
    mocker.patch('os.path.exists', return_value=True)
    mocker.patch('pandas.read_parquet', return_value=sample_stock_data)

    # The date here doesn't matter as much since the function uses the latest from the DF
    latest_date = sample_stock_data['DATE'].max()

    # Run the function under test
    results_df = run_high_delivery_scan(mock_config, latest_date)

    # --- Assertions ---

    # 1. Check that only STOCK_A was selected
    assert len(results_df) == 1
    assert results_df['SYMBOL'].iloc[0] == 'STOCK_A'

    # 2. Check the calculated values for STOCK_A
    stock_a_result = results_df.iloc[0]

    # Expected 5-day average delivery for STOCK_A is 5000
    assert stock_a_result['AVG_DELIV_QTY_5D'] == 5000.0

    # Expected % change: ((115 - 110) / 110) * 100 = 4.5454...
    assert pytest.approx(stock_a_result['%CHANGE'], 0.01) == 4.55

    # Expected delivery times: 20000 / 5000 = 4.0
    assert stock_a_result['DELIVERY_TIMES'] == 4.0

def test_scan_with_insufficient_data(mocker, mock_config, sample_stock_data):
    """
    Tests that the scan returns an empty DataFrame if there aren't enough historical days.
    """
    # Create data for only 4 days, using .copy() to avoid SettingWithCopyWarning
    insufficient_data = sample_stock_data[sample_stock_data['DATE'] >= (sample_stock_data['DATE'].max() - timedelta(days=3))].copy()

    mocker.patch('os.path.exists', return_value=True)
    mocker.patch('pandas.read_parquet', return_value=insufficient_data)

    latest_date = insufficient_data['DATE'].max()

    results_df = run_high_delivery_scan(mock_config, latest_date)

    assert results_df.empty
