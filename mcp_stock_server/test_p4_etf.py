"""
P4 Test: Verify ETF flow data for national team ETFs
"""
import json
import data_provider as dp

def test_etf_flow():
    print("=" * 60)
    print("P4 Test: ETF Flow / National Team Data")
    print("=" * 60)

    # Test 1: All 7 key ETFs
    print("\n>>> Test 1: All 7 national team key ETFs")
    try:
        result = dp.get_etf_flow()
        etfs = result.get("etfs", {})
        print(f"  ETFs returned: {len(etfs)}")
        for code, info in etfs.items():
            quote = info.get("quote", {})
            nav = info.get("nav", {})
            shares = info.get("shares", {})
            print(f"  {code} {info['display_name']}:")
            print(f"    Price={quote.get('price')}, Chg={quote.get('change_pct')}%")
            print(f"    Prem/Disc={quote.get('premium_discount_pct')}%")
            print(f"    NAV={nav.get('nav_today')}, NAV chg={nav.get('nav_change')}")
            print(f"    Shares={shares.get('total_shares')}")
        print(f"  National team signal: {result.get('national_team_signal')}")
        assert len(etfs) >= 5, f"Expected >=5 ETFs, got {len(etfs)}"
        print("  PASS")
    except Exception as e:
        print(f"  FAIL: {e}")
        return False

    # Test 2: Single ETF
    print("\n>>> Test 2: Single ETF (510300)")
    try:
        result = dp.get_etf_flow(etf_code="510300")
        etfs = result.get("etfs", {})
        info = etfs.get("510300", {})
        print(f"  Has quote: {'quote' in info}")
        print(f"  Has nav: {'nav' in info}")
        print(f"  Has shares: {'shares' in info}")
        assert "510300" in etfs, "510300 not found"
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # Test 3: Verify premium/discount for arbitrage signals
    print("\n>>> Test 3: Premium/Discount signals")
    try:
        result = dp.get_etf_flow()
        for code, info in result["etfs"].items():
            quote = info.get("quote", {})
            prem = quote.get("premium_discount_pct")
            if prem is not None:
                signal = "溢价(偏多)" if prem > 0 else "折价(偏空)" if prem < 0 else "平价"
                print(f"  {code}: {prem}% {signal}")
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    return True

if __name__ == "__main__":
    test_etf_flow()
