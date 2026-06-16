# 股票数据 MCP Server

基于 Model Context Protocol (MCP) 的A股数据检索服务。

**数据源优先级**（自动回退）：
1. **新浪/腾讯**（免费实时行情，无需Token）
2. **Baostock**（免费历史K线，无需Token）
3. **Tushare**（需Token，数据质量高）
4. **AKShare**（备用，东方财富接口）

## 功能覆盖

| 数据类型 | 工具名 | 数据源 |
|----------|--------|--------|
| 股票搜索 | `search_stock` | 腾讯/AKShare |
| 实时行情 | `get_realtime_quote` | 新浪/腾讯/Tushare/AKShare |
| K线数据 | `get_kline` | Baostock/Tushare/AKShare |
| 技术指标 | `get_technical_indicators` | 基于K线计算 |
| 分时数据 | `get_intraday` | AKShare |
| 个股资金流向 | `get_fund_flow` | Tushare/AKShare |
| 板块资金流向 | `get_sector_fund_flow` | AKShare |
| 北向资金 | `get_northbound_holding` | Tushare/AKShare |
| 基金持仓 | `get_fund_holdings` | Tushare/AKShare |
| 龙虎榜 | `get_dragon_tiger` | Tushare/AKShare |
| 大宗交易 | `get_block_trade` | AKShare |
| 股东数据 | `get_shareholder_data` | AKShare |
| 财务数据 | `get_financial_data` | Tushare/AKShare |
| 新闻 | `get_news` | AKShare |
| 公告 | `get_announcements` | AKShare |
| 综合分析 | `get_full_analysis` | 组合 |

## 安装

```bash
cd mcp_stock_server
pip install -r requirements.txt
```

## 配置（可选）

```bash
cp .env.example .env
# 编辑 .env，填入 Tushare Token（可选，新浪/腾讯/Baostock免费优先）
```

## 运行方式

```bash
python server.py
```

## 与 Claude Code 集成

在项目 `.claude/settings.local.json` 中添加：

```json
{
  "mcpServers": {
    "stock-data": {
      "command": "python",
      "args": [
        "E:\\claude\\project\\finacialanalysistextkimi\\mcp_stock_server\\server.py"
      ]
    }
  }
}
```

如果 `python` 命令找不到，使用完整路径：

```json
{
  "mcpServers": {
    "stock-data": {
      "command": "D:\\python-3.11.7-amd64\\python.exe",
      "args": [
        "E:\\claude\\project\\finacialanalysistextkimi\\mcp_stock_server\\server.py"
      ]
    }
  }
}
```

## 测试

不启动 MCP，直接测试数据层：

```bash
python test_direct.py
```

## 东方财富被屏蔽怎么办？

本 Server 默认优先使用**新浪/腾讯/Baostock**，不依赖东方财富。如果某些接口（如龙虎榜、公告）仍需要东方财富，可以：

1. 配置 Tushare Token（覆盖大部分数据）
2. 更换网络环境
3. 使用 `USE_SYSTEM_PROXY=true` 环境变量（如果必须走代理）

## 注意事项

1. Baostock 首次使用会自动登录，无需手动操作。
2. Tushare 部分高级接口需要积分，免费 Token 可能受限。
3. 实时行情有轻微延迟，交易请以券商软件为准。
4. 龙虎榜、北向等数据T+1披露，有滞后性。

## 文件结构

```
mcp_stock_server/
├── requirements.txt      # 依赖
├── .env.example         # 环境变量模板
├── data_provider.py     # 数据获取层（多数据源）
├── server.py            # MCP Server 主程序
├── test_direct.py       # 直接测试脚本
└── README.md            # 本文件
```
