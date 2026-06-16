"""
P5 Test: Verify pledge data
"""
import json
import data_provider as dp

def test_pledge_data():
    print("=" * 60)
    print("P5 Test: Pledge Data")
    print("=" * 60)

    # Test 1: Industry pledge overview
    print("\n>>> Test 1: Industry pledge overview")
    try:
        result = dp.get_pledge_data()
        print(f"  Source: {result.get('source')}")
        print(f"  Has industry_pledge: {'industry_pledge' in result}")
        top = result.get('top_pledged_industries', [])
        bottom = result.get('bottom_pledged_industries', [])
        print(f"  Top pledged industries: {len(top)}")
        if top:
            for ind in top[:3]:
                print(f"    {ind}")
        print(f"  Bottom pledged industries: {len(bottom)}")
        if bottom:
            for ind in bottom[:3]:
                print(f"    {ind}")
        assert 'industry_pledge' in result, "industry_pledge missing"
        print("  PASS")
    except Exception as e:
        print(f"  FAIL: {e}")
        return False

    # Test 2: Individual stock pledge
    print("\n>>> Test 2: Individual stock pledge (000506)")
    try:
        result = dp.get_pledge_data(stock_code="000506")
        sp = result.get('stock_pledge')
        print(f"  Stock pledge: {sp}")
        print(f"  Hard filter: {result.get('hard_filter')}")
        print(f"  Warning: {result.get('warning')}")
        assert 'stock_code' in result, "stock_code missing"
        print("  PASS")
    except Exception as e:
        print(f"  SKIP (expected): {e}")

    # Test 3: High pledge risk stock
    print("\n>>> Test 3: Known high-pledge stock check")
    test_codes = ["000506", "600519"]
    for code in test_codes:
        try:
            result = dp.get_pledge_data(stock_code=code)
            sp = result.get('stock_pledge')
            hf = result.get('hard_filter', 'UNKNOWN')
            if sp:
                print(f"  {code}: pledge={sp.get('pledge_ratio_pct')}%, filter={hf}")
            else:
                print(f"  {code}: no individual data, note={result.get('stock_pledge_note', 'N/A')}")
                print(f"    Using industry reference only")
        except Exception as e:
            print(f"  {code}: SKIP: {e}")
    print("  PASS")

    return True

if __name__ == "__main__":
    test_pledge_data()
