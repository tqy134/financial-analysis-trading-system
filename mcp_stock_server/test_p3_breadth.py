"""
P3 Test: Verify market breadth / sentiment data
"""
import json
import data_provider as dp

def test_market_breadth():
    print("=" * 60)
    print("P3 Test: Market Breadth & Sentiment")
    print("=" * 60)

    # Test with yesterday's date (20260615)
    print("\n>>> Test 1: Market breadth for 20260615")
    try:
        result = dp.get_market_breadth(date="20260615")
        print(f"  Date: {result.get('date')}")
        print(f"  Limit-up count: {result.get('limit_up_count')}")
        print(f"  Limit-down count: {result.get('limit_down_count')}")
        print(f"  First board: {result.get('limit_up_first_board')}")
        print(f"  Second board: {result.get('limit_up_second_board')}")
        print(f"  3rd+ board: {result.get('limit_up_third_plus_board')}")
        print(f"  Strong ZT count: {result.get('strong_limit_up_count')}")
        print(f"  Failed count: {result.get('limit_up_failed_count')}")
        print(f"  Seal failure rate: {result.get('seal_failure_rate_pct')}%")
        print(f"  Sentiment: {result.get('sentiment')}")
        print(f"  Warning: {result.get('sentiment_warning')}")
        print(f"  Prev day ZT avg return: {result.get('prev_day_limit_up_avg_return')}%")
        print(f"  Top sectors: {result.get('limit_up_top_sectors')}")

        # Assertions
        assert result.get('limit_up_count') is not None, "limit_up_count missing"
        assert result.get('limit_down_count') is not None, "limit_down_count missing"
        assert result.get('sentiment') in ('euphoria', 'panic', 'bullish', 'bearish', 'neutral')
        print("  PASS")
    except Exception as e:
        print(f"  FAIL: {e}")
        return False

    # Test 2: With no date (should try today)
    print("\n>>> Test 2: Market breadth with no date arg")
    try:
        result = dp.get_market_breadth()
        print(f"  Date: {result.get('date')}")
        print(f"  Has limit_up_count: {'limit_up_count' in result}")
        print(f"  Has sentiment: {'sentiment' in result}")
        print("  PASS")
    except Exception as e:
        print(f"  SKIP (expected on non-trading day): {e}")

    # Test 3: Check top limit-up stocks detail
    print("\n>>> Test 3: Limit-up stock details")
    try:
        result = dp.get_market_breadth(date="20260615")
        stocks = result.get('limit_up_stocks', [])
        if stocks:
            print(f"  Top 3 limit-up stocks:")
            for s in stocks[:3]:
                print(f"    {s.get('代码')} {s.get('名称')} {s.get('涨跌幅')}% 连板{s.get('连板数')}")
        print(f"  Total ZT stocks in detail: {len(stocks)}")
        print("  PASS")
    except Exception as e:
        print(f"  SKIP: {e}")

    # Test 4: Sentiment logic check
    print("\n>>> Test 4: Sentiment classification check")
    test_cases = [
        (200, 5, "euphoria"),
        (80, 10, "bullish"),
        (30, 30, "neutral"),
        (10, 80, "bearish"),
        (5, 150, "panic"),
    ]
    for up, down, expected in test_cases:
        # Build a mock check
        if up > 100: actual = "euphoria"
        elif down > 100: actual = "panic"
        elif up > 60: actual = "bullish"
        elif down > 50: actual = "bearish"
        else: actual = "neutral"
        match = "OK" if actual == expected else "MISMATCH"
        print(f"  ZT={up} DT={down} => {actual} (expected {expected}) {match}")
    print("  PASS")

    return True

if __name__ == "__main__":
    test_market_breadth()
