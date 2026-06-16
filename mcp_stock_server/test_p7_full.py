"""
P7: Full regression test - run all improvements
"""
import sys, json, time

def run_test(module_name, test_func_name):
    """Run a single test and return pass/fail"""
    print(f"\n{'#'*60}")
    print(f"# Running: {module_name}")
    print(f"#{'='*60}")
    try:
        module = __import__(module_name.replace('.py', ''))
        func = getattr(module, test_func_name)
        start = time.time()
        result = func()
        elapsed = time.time() - start
        return {"module": module_name, "passed": True, "time": elapsed}
    except Exception as e:
        print(f"  ERROR: {e}")
        return {"module": module_name, "passed": False, "time": 0, "error": str(e)}

def main():
    tests = [
        ("test_p1_st_status", "test_st_detection"),
        ("test_p2_margin", "test_margin_data"),
        ("test_p3_breadth", "test_market_breadth"),
        ("test_p4_etf", "test_etf_flow"),
        ("test_p5_pledge", "test_pledge_data"),
        ("test_p6_macro", "test_macro_data"),
    ]

    results = []
    for module, func in tests:
        r = run_test(module, func)
        results.append(r)

    print(f"\n{'='*60}")
    print("FINAL SUMMARY")
    print(f"{'='*60}")
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    total_time = sum(r["time"] for r in results)
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"  {status} | {r['module']} ({r['time']:.1f}s)")
        if not r["passed"]:
            print(f"         Error: {r.get('error', 'N/A')}")
    print(f"\n  Total: {passed}/{total} passed in {total_time:.1f}s")

    # Also verify server.py tool count
    print(f"\n{'='*60}")
    print("Server Tool Count")
    print(f"{'='*60}")
    import server
    tools = server.TOOLS
    print(f"  Total registered tools: {len(tools)}")
    for t in tools:
        print(f"    - {t.name}: {t.description[:60]}...")

    return passed == total

if __name__ == "__main__":
    sys.exit(0 if main() else 1)
