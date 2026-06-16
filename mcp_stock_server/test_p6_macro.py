"""
P6 Test: Verify macro economic data
"""
import json
import data_provider as dp

def test_macro_data():
    print("=" * 60)
    print("P6 Test: Macro Economic Data")
    print("=" * 60)

    print("\n>>> Test: All macro indicators")
    try:
        result = dp.get_macro_data()

        indicators = ['shibor', 'lpr', 'pmi', 'cpi', 'ppi', 'gdp',
                      'bond_yield', 'exchange_rate', 'money_supply', 'fx_reserves']
        available = 0
        for ind in indicators:
            present = ind in result
            if present:
                available += 1
                val = result[ind]
                if isinstance(val, dict):
                    print(f"  {ind}:")
                    for k, v in val.items():
                        if k not in ('history', 'recent', 'rates'):
                            print(f"    {k}: {v}")
                else:
                    print(f"  {ind}: {val}")
            else:
                print(f"  {ind}: NOT AVAILABLE")

        print(f"\n  Indicators available: {available}/{len(indicators)}")
        print(f"  Macro signal: {result.get('macro_signal')}")

        assert available >= 5, f"Only {available} indicators available, expected >=5"
        print("  PASS")
    except Exception as e:
        print(f"  FAIL: {e}")
        return False

    return True

if __name__ == "__main__":
    test_macro_data()
