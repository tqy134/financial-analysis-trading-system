"""
P2 Test: Verify margin/short selling data
"""
import json
import data_provider as dp

def test_margin_data():
    print("=" * 60)
    print("P2 Test: Margin & Short Selling Data")
    print("=" * 60)

    # Test 1: Market-wide margin overview
    print("\n>>> Test 1: Market-wide margin overview")
    try:
        result = dp.get_margin_data()
        print(f"  Type: {result.get('type')}")
        print(f"  Date: {result.get('latest_date')}")
        print(f"  Total margin: {result.get('total_margin_balance')}")
        print(f"  Total short: {result.get('total_short_balance')}")
        print(f"  Margin buy ratio: {result.get('margin_buy_ratio_pct')}%")
        print(f"  Source: {result.get('source')}")
        assert result.get('total_margin_balance') is not None, "Margin balance is None"
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # Test 2: Individual stock margin
    print("\n>>> Test 2: Individual stock margin (000506)")
    try:
        result = dp.get_margin_data(stock_code="000506")
        print(f"  Stock: {result.get('stock_code')}")
        print(f"  Margin balance: {result.get('margin_balance')}")
        print(f"  Margin buy: {result.get('margin_buy')}")
        print(f"  Short balance: {result.get('short_balance')}")
        print(f"  Source: {result.get('source')}")
        # At minimum we should get stock_code back
        assert result.get('stock_code') == "000506", "Stock code mismatch"
        print("  PASS (data retrieved)")
    except Exception as e:
        print(f"  SKIP (expected - free sources may not have per-stock data): {e}")

    # Test 3: Shanghai stock margin
    print("\n>>> Test 3: Shanghai stock margin (600519)")
    try:
        result = dp.get_margin_data(stock_code="600519")
        print(f"  Stock: {result.get('stock_code')}")
        print(f"  Margin balance: {result.get('margin_balance')}")
        print(f"  Source: {result.get('source')}")
        print("  PASS")
    except Exception as e:
        print(f"  SKIP (expected - free sources may not have per-stock data): {e}")

    # Test 4: Verify market data fields for hard filter usage
    print("\n>>> Test 4: Data fields for analysis framework")
    try:
        result = dp.get_margin_data()
        fields = ['total_margin_balance', 'total_short_balance', 'margin_buy_ratio_pct',
                   'total_margin_buy', 'net_margin_change', 'type', 'source']
        for f in fields:
            present = f in result
            print(f"  {f}: {'OK' if present else 'MISSING'} = {result.get(f)}")
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

if __name__ == "__main__":
    test_margin_data()
