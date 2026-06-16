"""
股票数据 MCP Server
提供A股实时行情、K线、技术指标、资金流向、北向/公募、龙虎榜等数据检索工具
"""

import os
import json
from typing import Any
from dotenv import load_dotenv

from mcp.server.models import InitializationOptions
from mcp.server import NotificationOptions, Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    Resource,
    Tool,
    TextContent,
    ImageContent,
    EmbeddedResource,
    LoggingLevel
)

import data_provider as dp
import capital_classifier as cc

# 加载环境变量
load_dotenv()

# 创建 MCP Server
server = Server("stock-data-server")


# ==================== Tools 定义 ====================

TOOLS = [
    Tool(
        name="search_stock",
        description="根据股票名称或代码搜索A股股票",
        inputSchema={
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "股票名称或代码，如\"统一股份\"或\"600506\""
                }
            },
            "required": ["keyword"]
        }
    ),
    Tool(
        name="get_realtime_quote",
        description="获取A股实时行情数据（价格、涨跌幅、成交量、换手率、市盈率等）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，如600506"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_kline",
        description="获取A股K线历史数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "period": {
                    "type": "string",
                    "description": "周期：daily/weekly/monthly/1min/5min/15min/30min/60min",
                    "default": "daily"
                },
                "start_date": {
                    "type": "string",
                    "description": "开始日期，格式YYYYMMDD",
                    "default": ""
                },
                "end_date": {
                    "type": "string",
                    "description": "结束日期，格式YYYYMMDD",
                    "default": ""
                },
                "adjust": {
                    "type": "string",
                    "description": "复权方式：qfq（前复权）/hfq（后复权）/不复权",
                    "default": "qfq"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_technical_indicators",
        description="获取A股技术指标（MA、MACD、RSI、KDJ、布林带、ATR等）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "period": {
                    "type": "string",
                    "description": "周期：daily/weekly/monthly",
                    "default": "daily"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_intraday",
        description="获取A股分时交易数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "date": {
                    "type": "string",
                    "description": "日期，格式YYYYMMDD，默认今天",
                    "default": ""
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_fund_flow",
        description="获取个股资金流向（主力/超大单/大单/中单/小单）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "period": {
                    "type": "string",
                    "description": "周期：近5日/近10日/近20日/近60日",
                    "default": "近5日"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_sector_fund_flow",
        description="获取板块资金流向排行（行业/概念/地域）",
        inputSchema={
            "type": "object",
            "properties": {
                "sector_type": {
                    "type": "string",
                    "description": "板块类型：行业/概念/地域",
                    "default": "行业"
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_northbound_holding",
        description="获取北向资金持股数据。不传入stock_code则返回北向净流入历史",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，不传则返回北向整体数据",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_fund_holdings",
        description="获取公募基金持仓数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "quarter": {
                    "type": "string",
                    "description": "季度，如2024Q1",
                    "default": ""
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_dragon_tiger",
        description="获取龙虎榜数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，不传则返回全市场",
                    "default": ""
                },
                "start_date": {
                    "type": "string",
                    "description": "开始日期YYYYMMDD",
                    "default": ""
                },
                "end_date": {
                    "type": "string",
                    "description": "结束日期YYYYMMDD",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_block_trade",
        description="获取大宗交易数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，不传则返回全市场",
                    "default": ""
                },
                "start_date": {
                    "type": "string",
                    "description": "开始日期YYYYMMDD",
                    "default": ""
                },
                "end_date": {
                    "type": "string",
                    "description": "结束日期YYYYMMDD",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_shareholder_data",
        description="获取股东人数和十大流通股东数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_financial_data",
        description="获取财务报表数据（资产负债表、利润表、现金流量表）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_news",
        description="获取个股最新新闻",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "num": {
                    "type": "integer",
                    "description": "返回条数",
                    "default": 10
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_announcements",
        description="获取公司公告",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                },
                "num": {
                    "type": "integer",
                    "description": "返回条数",
                    "default": 10
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_full_analysis",
        description="获取个股综合分析数据（实时行情+技术指标+资金流向+北向+新闻）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_margin_data",
        description="获取融资融券数据。传入stock_code获取个股融资融券明细，不传则返回市场整体融资融券概况（融资余额、融券余额、融资买入占比等）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，不传则返回市场整体融资融券概况",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_market_breadth",
        description="获取市场情绪数据：涨跌停家数、炸板率、连板统计、昨日涨停今日表现、市场情绪标签（euphoria/panic/bullish/bearish/neutral）",
        inputSchema={
            "type": "object",
            "properties": {
                "date": {
                    "type": "string",
                    "description": "日期，格式YYYYMMDD，默认今天",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_etf_flow",
        description="获取ETF申赎数据。不传etf_code默认返回国家队7只关键ETF（510300/510050/510500/159919/510310/512100/588000）的实时行情、净值、折溢价和份额数据",
        inputSchema={
            "type": "object",
            "properties": {
                "etf_code": {
                    "type": "string",
                    "description": "ETF代码，如510300，不传则返回7只国家队关键ETF",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_pledge_data",
        description="获取股权质押数据。传入stock_code查询个股质押比例（含硬筛选判断），不传则返回全行业质押概况",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，不传则返回行业质押概况",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_macro_data",
        description="获取宏观经济数据：SHIBOR、LPR（1年/5年）、PMI、CPI、PPI、GDP、国债收益率（2/5/10年）、人民币汇率、M2货币供应、外汇储备等关键宏观指标，含市场宏观信号判断",
        inputSchema={
            "type": "object",
            "properties": {
                "indicator": {
                    "type": "string",
                    "description": "特定指标名称（可选），不传返回所有指标",
                    "default": ""
                }
            },
            "required": []
        }
    ),
    Tool(
        name="get_hk_quote",
        description="获取港股实时行情（如00700、09988等香港交易所股票代码）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "港股代码，如00700（腾讯）、09988（阿里巴巴）"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_hk_kline",
        description="获取港股历史K线数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "港股代码，如00700"
                },
                "period": {
                    "type": "string",
                    "description": "周期：daily/weekly/monthly",
                    "default": "daily"
                },
                "start_date": {
                    "type": "string",
                    "description": "开始日期YYYYMMDD",
                    "default": ""
                },
                "end_date": {
                    "type": "string",
                    "description": "结束日期YYYYMMDD",
                    "default": ""
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_us_quote",
        description="获取美股实时行情（如AAPL、TSLA、MSFT等）",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "美股代码，如AAPL、TSLA、MSFT"
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_us_kline",
        description="获取美股历史K线数据",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "美股代码，如AAPL"
                },
                "period": {
                    "type": "string",
                    "description": "周期：daily/weekly/monthly",
                    "default": "daily"
                },
                "start_date": {
                    "type": "string",
                    "description": "开始日期YYYYMMDD",
                    "default": ""
                },
                "end_date": {
                    "type": "string",
                    "description": "结束日期YYYYMMDD",
                    "default": ""
                }
            },
            "required": ["stock_code"]
        }
    ),
    Tool(
        name="get_option_data",
        description="获取50ETF/300ETF/500ETF期权隐含波动率(IV)数据，用于恐慌/贪婪情绪判断。etf_type可选50/300/500",
        inputSchema={
            "type": "object",
            "properties": {
                "etf_type": {
                    "type": "string",
                    "description": "期权标的类型：50(50ETF) / 300(300ETF) / 500(500ETF)",
                    "default": "50"
                }
            },
            "required": []
        }
    ),
    Tool(
        name="classify_capital",
        description="识别个股主导资金类型（外资/公募/大户/游资/国家队/量化）。基于TRADING_SYSTEM.md决策树，综合北向、机构持仓、股东人数、龙虎榜、融资融券、ETF等多维度数据，返回主导资金类型+置信度+同盟资金+操作建议",
        inputSchema={
            "type": "object",
            "properties": {
                "stock_code": {
                    "type": "string",
                    "description": "股票代码，如000506"
                }
            },
            "required": ["stock_code"]
        }
    )
]


# ==================== Server Handlers ====================

@server.list_resources()
async def handle_list_resources() -> list[Resource]:
    """列出可用资源"""
    return []


@server.list_tools()
async def handle_list_tools() -> list[Tool]:
    """列出可用工具"""
    return TOOLS


@server.call_tool()
async def handle_call_tool(name: str, arguments: Any) -> list[TextContent | ImageContent | EmbeddedResource]:
    """处理工具调用"""
    try:
        result = await _execute_tool(name, arguments)
        return [
            TextContent(
                type="text",
                text=json.dumps(result, ensure_ascii=False, indent=2)
            )
        ]
    except Exception as e:
        return [
            TextContent(
                type="text",
                text=json.dumps({"error": str(e)}, ensure_ascii=False, indent=2)
            )
        ]


async def _execute_tool(name: str, arguments: Any) -> dict:
    """执行具体工具"""
    args = arguments or {}

    if name == "search_stock":
        return {"result": dp.search_stock(args["keyword"])}

    elif name == "get_realtime_quote":
        return dp.get_realtime_quote(args["stock_code"])

    elif name == "get_kline":
        return {"result": dp.get_kline(
            args["stock_code"],
            period=args.get("period", "daily"),
            start_date=args.get("start_date", ""),
            end_date=args.get("end_date", ""),
            adjust=args.get("adjust", "qfq")
        )}

    elif name == "get_technical_indicators":
        return dp.get_technical_indicators(
            args["stock_code"],
            period=args.get("period", "daily")
        )

    elif name == "get_intraday":
        return {"result": dp.get_intraday(
            args["stock_code"],
            date=args.get("date", "")
        )}

    elif name == "get_fund_flow":
        return dp.get_fund_flow(
            args["stock_code"],
            period=args.get("period", "近5日")
        )

    elif name == "get_sector_fund_flow":
        return {"result": dp.get_sector_fund_flow(
            args.get("sector_type", "行业")
        )}

    elif name == "get_northbound_holding":
        return dp.get_northbound_holding(
            args.get("stock_code") or None
        )

    elif name == "get_fund_holdings":
        return {"result": dp.get_fund_holdings(
            args["stock_code"],
            quarter=args.get("quarter", "")
        )}

    elif name == "get_dragon_tiger":
        return {"result": dp.get_dragon_tiger(
            stock_code=args.get("stock_code", "") or None,
            start_date=args.get("start_date", ""),
            end_date=args.get("end_date", "")
        )}

    elif name == "get_block_trade":
        return {"result": dp.get_block_trade(
            stock_code=args.get("stock_code", "") or None,
            start_date=args.get("start_date", ""),
            end_date=args.get("end_date", "")
        )}

    elif name == "get_shareholder_data":
        return dp.get_shareholder_data(args["stock_code"])

    elif name == "get_financial_data":
        return dp.get_financial_data(args["stock_code"])

    elif name == "get_news":
        return {"result": dp.get_news(
            args["stock_code"],
            num=args.get("num", 10)
        )}

    elif name == "get_announcements":
        return {"result": dp.get_announcements(
            args["stock_code"],
            num=args.get("num", 10)
        )}

    elif name == "get_full_analysis":
        code = args["stock_code"]
        return {
            "stock_code": code,
            "realtime_quote": dp.get_realtime_quote(code),
            "technical_indicators": dp.get_technical_indicators(code),
            "fund_flow": dp.get_fund_flow(code),
            "northbound": dp.get_northbound_holding(code),
            "news": dp.get_news(code, num=5),
            "announcements": dp.get_announcements(code, num=5)
        }

    elif name == "get_margin_data":
        stock_code = args.get("stock_code", "")
        return dp.get_margin_data(stock_code or None)

    elif name == "get_market_breadth":
        return dp.get_market_breadth(
            date=args.get("date", "") or None
        )

    elif name == "get_etf_flow":
        return dp.get_etf_flow(
            etf_code=args.get("etf_code", "") or None
        )

    elif name == "get_pledge_data":
        return dp.get_pledge_data(
            stock_code=args.get("stock_code", "") or None
        )

    elif name == "get_macro_data":
        return dp.get_macro_data(
            indicator=args.get("indicator", "") or None
        )

    elif name == "get_hk_quote":
        return dp.get_hk_quote(args["stock_code"])

    elif name == "get_hk_kline":
        return {"result": dp.get_hk_kline(
            args["stock_code"],
            period=args.get("period", "daily"),
            start_date=args.get("start_date", ""),
            end_date=args.get("end_date", "")
        )}

    elif name == "get_us_quote":
        return dp.get_us_quote(args["stock_code"])

    elif name == "get_us_kline":
        return {"result": dp.get_us_kline(
            args["stock_code"],
            period=args.get("period", "daily"),
            start_date=args.get("start_date", ""),
            end_date=args.get("end_date", "")
        )}

    elif name == "get_option_data":
        return dp.get_option_data(
            etf_type=args.get("etf_type", "50")
        )

    elif name == "classify_capital":
        return cc.classify_dominant_capital(args["stock_code"])

    else:
        raise ValueError(f"未知工具：{name}")


# ==================== Main ====================

async def main():
    """启动 MCP Server"""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="stock-data-server",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=NotificationOptions(),
                    experimental_capabilities={}
                )
            )
        )


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
