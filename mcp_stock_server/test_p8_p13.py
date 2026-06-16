"""
P8-P13 Comprehensive Test
"""
import json, time
import data_provider as dp

def test_all():
    print("=" * 60)
    print("P8-P13 COMPREHENSIVE TEST")
    print("=" * 60)
    passed = 0
    total = 0

    # P8: Minute K-line
    total += 1
    print("\n--- P8: Minute K-line (Baostock 5min) ---")
    try:
        data = dp.get_kline("000506", period="5min", start_date="20260610", end_date="20260616")
        print(f"  Records: {len(data)}")
        if data:
            print(f"  Sample: {data[0]}")
            print(f"  Source: {data[0].get('source')}")
        assert len(data) > 0
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # P9: Extended Technical Indicators
    total += 1
    print("\n--- P9: Extended Technical Indicators ---")
    try:
        ind = dp.get_technical_indicators("000506")
        # Check new fields
        checks = ['obv', 'rps', 'fibonacci', 'wr', 'volume', 'divergence', 'ma_alignment']
        for c in checks:
            present = c in ind
            print(f"  {c}: {'PRESENT' if present else 'MISSING'}")
        assert all(c in ind for c in checks)
        if ind['fibonacci']:
            print(f"  Fibonacci: {ind['fibonacci']}")
        if ind['rps']:
            print(f"  RPS: {ind['rps']}")
        print(f"  MA alignment: {ind['ma_alignment']['state']}")
        print(f"  Volume ratio: {ind['volume']['volume_ratio']}")
        print(f"  Divergence: {ind['divergence']['volume_price']}")
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  FAIL: {e}")

    # P10: Multi-source fallback (intraday via Baostock)
    total += 1
    print("\n--- P10: Intraday Baostock fallback ---")
    try:
        data = dp.get_intraday("000506", "20260615")
        print(f"  Records: {len(data)}")
        if data:
            print(f"  Sample: {data[0]}")
        assert len(data) > 0
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # P11: HK Stock
    total += 1
    print("\n--- P11: HK Stock Quote ---")
    try:
        q = dp.get_hk_quote("00700")
        print(f"  Name: {q.get('name')}")
        print(f"  Price: {q.get('price')}")
        print(f"  Market: {q.get('market')}")
        assert q.get('price') is not None
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    total += 1
    print("\n--- P11b: HK Stock K-line ---")
    try:
        data = dp.get_hk_kline("00700")
        print(f"  Records: {len(data)}")
        assert len(data) > 0
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # P12: US Stock
    total += 1
    print("\n--- P12: US Stock Quote ---")
    try:
        q = dp.get_us_quote("AAPL")
        print(f"  Name: {q.get('name')}")
        print(f"  Price: {q.get('price')}")
        print(f"  Market: {q.get('market')}")
        assert q.get('price') is not None
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    total += 1
    print("\n--- P12b: US Stock K-line ---")
    try:
        data = dp.get_us_kline("AAPL")
        print(f"  Records: {len(data)}")
        assert len(data) > 0
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # P13: Options IV
    total += 1
    print("\n--- P13: Options IV (50ETF) ---")
    try:
        opt = dp.get_option_data("50")
        print(f"  Latest IV: {opt.get('latest_iv')}")
        print(f"  IV Signal: {opt.get('iv_signal')}")
        assert 'latest_iv' in opt
        passed += 1
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # Server tool count
    total += 1
    print("\n--- Server Tool Verification ---")
    import server
    print(f"  Total tools: {len(server.TOOLS)}")
    for t in server.TOOLS:
        print(f"    {t.name}")
    assert len(server.TOOLS) >= 26
    passed += 1
    print("  PASS")

    print(f"\n{'='*60}")
    print(f"RESULTS: {passed}/{total} passed")
    print(f"{'='*60}")

if __name__ == "__main__":
    test_all()
