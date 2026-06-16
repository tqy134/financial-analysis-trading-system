"""
直接测试数据提供层，不经过 MCP
"""
import json
import data_provider as dp

if __name__ == "__main__":
    stock_code = "000506"

    print("=" * 60)
    print(f"测试股票：{stock_code}")
    print("=" * 60)

    print("\n1. 实时行情：")
    try:
        quote = dp.get_realtime_quote(stock_code)
        print(json.dumps(quote, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"失败：{e}")

    print("\n2. 技术指标：")
    try:
        indicators = dp.get_technical_indicators(stock_code)
        print(json.dumps(indicators, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"失败：{e}")

    print("\n3. 资金流向：")
    try:
        fund_flow = dp.get_fund_flow(stock_code)
        print(json.dumps(fund_flow, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"失败：{e}")

    print("\n4. 北向持股：")
    try:
        north = dp.get_northbound_holding(stock_code)
        print(json.dumps(north, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"失败：{e}")

    print("\n5. 最新新闻：")
    try:
        news = dp.get_news(stock_code, num=3)
        print(json.dumps(news, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"失败：{e}")
