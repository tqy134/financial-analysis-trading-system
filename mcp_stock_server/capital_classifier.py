"""
资金分类器 - 根据框架决策树识别个股主导资金类型
基于 TRADING_SYSTEM.md Section 5.2 + 资金识别与借力打力实战手册
"""

import sys
import os
from typing import Dict, Any, Optional, List, Tuple
from datetime import datetime, timedelta

# 确保能导入同目录的 data_provider
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import data_provider as dp


# ==================== 游资席位库 ====================
# 知名游资席位 → 营业部名称关键词
HOT_MONEY_SEATS = {
    "中信上海分公司": ["中信证券", "上海分公司"],
    "华鑫上海分公司": ["华鑫证券", "上海分公司"],
    "国泰君安上海分公司": ["国泰君安", "上海分公司"],
    "银河证券绍兴": ["银河证券", "绍兴"],
    "光大深圳金田": ["光大证券", "金田"],
    "华泰深圳益田": ["华泰证券", "益田"],
    "东方财富拉萨": ["东方财富", "拉萨"],
    "中金财富深圳": ["中金财富", "深圳"],
    "海通证券上海": ["海通证券", "上海"],
    "兴业证券福州": ["兴业证券", "福州"],
}

# 机构席位关键词
INSTITUTIONAL_SEAT_KEYS = ["机构专用", "深股通专用", "沪股通专用"]

# 北向席位关键词
NORTHBOUND_SEAT_KEYS = ["深股通专用", "沪股通专用", "香港中央结算"]


def _match_seat_type(seat_name: str) -> str:
    """根据席位名称判断资金类型"""
    if not seat_name:
        return "unknown"

    for key in INSTITUTIONAL_SEAT_KEYS:
        if key in str(seat_name):
            return "institution"

    for key in NORTHBOUND_SEAT_KEYS:
        if key in str(seat_name):
            return "northbound"

    for seat_id, keywords in HOT_MONEY_SEATS.items():
        if all(kw in str(seat_name) for kw in keywords):
            return "hot_money"

    return "unknown"


# ==================== 主导资金分类 ====================


def classify_dominant_capital(stock_code: str) -> Dict[str, Any]:
    """
    识别个股主导资金类型并返回完整分析报告。

    决策树（按 TRADING_SYSTEM.md Section 5.2）：
      北向持续增持 + 权重/龙头 = 外资主导
      公募持仓增加 + 行业景气 = 公募主导
      股东人数下降 + 底部堆量 = 大户主导
      增持/回购 + 股价企稳 = 产业资本主导
      涨停 + 高换手 + 游资席位 = 游资主导
      无消息异动 + 因子联动 = 量化主导
      7只ETF篮子净申购↑ = 国家队护盘
    """
    result = {
        "stock_code": stock_code,
        "analysis_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "signals": {},
        "dominant_capital": None,
        "confidence": 0,
        "allied_capital": [],
        "opposing_capital": [],
        "recommendation": "观望",
        "evidence": [],
    }

    # 收集各维度信号
    try:
        _check_northbound(result, stock_code)
    except Exception as e:
        result["signals"]["northbound_error"] = str(e)

    try:
        _check_institutional(result, stock_code)
    except Exception as e:
        result["signals"]["institutional_error"] = str(e)

    try:
        _check_whale(result, stock_code)
    except Exception as e:
        result["signals"]["whale_error"] = str(e)

    try:
        _check_hot_money(result, stock_code)
    except Exception as e:
        result["signals"]["hot_money_error"] = str(e)

    try:
        _check_national_team(result, stock_code)
    except Exception as e:
        result["signals"]["national_team_error"] = str(e)

    try:
        _check_margin_signal(result, stock_code)
    except Exception as e:
        result["signals"]["margin_error"] = str(e)

    # 综合判断——打分制
    _determine_dominant(result)

    return result


def _check_northbound(result: Dict, code: str):
    """检测北向资金信号"""
    signal = {"active": False, "score": 0}
    try:
        nb = dp.get_northbound_holding(code)

        # 从返回数据中提取关键字段
        share_ratio = None
        change_qty = None
        if isinstance(nb, dict):
            share_ratio = nb.get("share_ratio")
            change_qty = nb.get("change_share")
            signal["share_ratio"] = share_ratio
            signal["change_share"] = change_qty

            # 持股比例 > 3% = 北向明显参与
            if share_ratio and share_ratio > 3:
                signal["score"] += 3
                signal["active"] = True
                result["evidence"].append(f"北向持股{share_ratio}%>3%，外资明显参与")
            elif share_ratio and share_ratio > 1:
                signal["score"] += 1
                signal["active"] = True
                result["evidence"].append(f"北向持股{share_ratio}%，外资有持仓")

            # 当日增持判断
            if change_qty is not None:
                if change_qty > 0:
                    signal["buying"] = True
                    signal["score"] += 2
                    result["evidence"].append(f"北向当日增持{change_qty}股")
                else:
                    signal["selling"] = True

        # 检查是否为权重股（通过PE/PB粗略判断）
        try:
            quote = dp.get_realtime_quote(code)
            market_cap = quote.get("pe", 0) or 0
            if market_cap and market_cap < 20:
                signal["blue_chip"] = True
                signal["score"] += 1
        except Exception:
            pass

    except Exception:
        pass

    result["signals"]["northbound"] = signal


def _check_institutional(result: Dict, code: str):
    """检测公募/机构信号"""
    signal = {"active": False, "score": 0}
    try:
        # 股东数据中的前十大是否有基金
        shareholder = dp.get_shareholder_data(code)
        top10 = shareholder.get("top_ten_holders", [])

        fund_count = 0
        for h in top10:
            holder_name = str(h.get("holder_name", "") or h.get("股东名称", ""))
            # 匹配公募/社保/保险/养老金/QFII/香港中央结算(北向)
            if any(kw in holder_name for kw in ["基金", "社保", "保险", "养老金", "QFII", "香港中央结算"]):
                fund_count += 1
                if "香港中央结算" in holder_name:
                    result["signals"]["northbound"]["active"] = True
                    result["signals"]["northbound"]["score"] += 2
                    result["evidence"].append("前十大股东中有香港中央结算(北向资金)")

        signal["fund_in_top10"] = fund_count
        if fund_count >= 3:
            signal["score"] += 3
            signal["active"] = True
            result["evidence"].append(f"前十大股东中有{fund_count}家机构，机构主导特征明显")
        elif fund_count >= 1:
            signal["score"] += 1
            signal["active"] = True
            result["evidence"].append(f"前十大股东中有{fund_count}家机构")

    except Exception:
        try:
            # Fallback: 基金持仓
            holdings = dp.get_fund_holdings(code)
            if holdings and len(holdings) > 3:
                signal["active"] = True
                signal["score"] += 2
                signal["fund_holding_count"] = len(holdings)
                result["evidence"].append(f"基金持仓报告数{len(holdings)}，机构有配置")
        except Exception:
            pass

    result["signals"]["institutional"] = signal


def _check_whale(result: Dict, code: str):
    """检测大户/牛散信号（股东人数下降 + 底部堆量）"""
    signal = {"active": False, "score": 0}
    try:
        shareholder = dp.get_shareholder_data(code)
        counts = shareholder.get("shareholder_count", [])

        # 检查股东人数趋势
        if counts and len(counts) >= 3:
            recent_counts = []
            for c in counts[-5:]:
                # 新接口字段可能是 "股东户数" 或 "股东人数"
                for k, v in c.items():
                    if v is not None:
                        try:
                            val = float(str(v).replace(",", "").replace("%", ""))
                            if val > 100:  # 股东人数通常远大于100
                                recent_counts.append(val)
                                break
                        except (ValueError, TypeError):
                            continue

            if len(recent_counts) >= 3:
                if recent_counts[-1] < recent_counts[0] * 0.9:
                    signal["declining"] = True
                    signal["score"] += 3
                    signal["active"] = True
                    result["evidence"].append("股东人数持续下降>10%，筹码在集中")
                elif recent_counts[-1] < recent_counts[0]:
                    signal["declining_slight"] = True
                    signal["score"] += 1

    except Exception:
        pass

    # 底部堆量检测（通过技术指标中的量比）
    try:
        indicators = dp.get_technical_indicators(code)
        vol_ratio = indicators.get("volume", {}).get("volume_ratio")
        obv_div = indicators.get("obv", {}).get("divergence")
        ma_state = indicators.get("ma_alignment", {}).get("state")

        if vol_ratio and vol_ratio > 1.5:
            signal["volume_heavy"] = True
            # 放量但不是空头排列（可能在吸筹）
            if ma_state != "bearish" and obv_div == "bullish":
                signal["score"] += 2
                result["evidence"].append("放量+OBV底背离，可能有大户在底部吸筹")
            elif ma_state != "bearish":
                signal["score"] += 1
    except Exception:
        pass

    result["signals"]["whale"] = signal


def _check_hot_money(result: Dict, code: str):
    """检测游资信号（涨停+高换手+游资席位）"""
    signal = {"active": False, "score": 0}
    try:
        # 查龙虎榜
        dt_data = dp.get_dragon_tiger(stock_code=code)
        if dt_data and len(dt_data) > 0:
            hot_money_seats_found = []
            inst_seats_found = []

            for row in dt_data[:20]:
                seat = str(row.get("exalter", "") or row.get("营业部名称", ""))
                seat_type = _match_seat_type(seat)
                if seat_type == "hot_money":
                    hot_money_seats_found.append(seat)
                elif seat_type == "institution":
                    inst_seats_found.append(seat)

            signal["hot_money_seats"] = len(set(hot_money_seats_found))
            signal["inst_seats"] = len(set(inst_seats_found))

            if signal["hot_money_seats"] > 0:
                signal["active"] = True
                signal["score"] += 3
                result["evidence"].append(
                    f"龙虎榜出现{signal['hot_money_seats']}个游资席位：{hot_money_seats_found[:3]}"
                )
                # 游资是双刃剑——可以利用但不跟随
                result["opposing_capital"].append("hot_money")
                result["allied_capital"].append("hot_money_可利用")

            if signal["inst_seats"] > 0:
                signal["score"] += 2
                result["evidence"].append(f"龙虎榜{signal['inst_seats']}个机构席位净买入，机构在参与")
    except Exception:
        pass

    # 检查是否近期涨停+高换手
    try:
        quote = dp.get_realtime_quote(code)
        turnover = quote.get("turnover")
        change_pct = quote.get("change_pct")
        if turnover and change_pct:
            if turnover > 10 and abs(change_pct) > 7:
                signal["high_turnover_limit"] = True
                signal["score"] += 1
                result["evidence"].append(f"换手率{turnover}%+涨跌幅{change_pct}%，游资特征")
    except Exception:
        pass

    result["signals"]["hot_money"] = signal


def _check_national_team(result: Dict, code: str):
    """检测国家队护盘信号"""
    signal = {"active": False, "score": 0}
    try:
        etf = dp.get_etf_flow()
        nt_signal = etf.get("national_team_signal", "")

        if "偏多" in str(nt_signal):
            signal["active"] = True
            signal["score"] += 2
            result["evidence"].append(f"国家队ETF信号：{nt_signal}")
        elif "偏空" in str(nt_signal):
            signal["active"] = True
            signal["score"] -= 1
            result["evidence"].append(f"国家队ETF信号：{nt_signal}")

        # 如果当前股票是沪深300成分股/权重，国家队影响力更大
        try:
            quote = dp.get_realtime_quote(code)
            amount = quote.get("amount", 0)
            if amount and amount > 1e9:  # 日成交额>10亿
                signal["large_cap"] = True
                signal["score"] += 1
        except Exception:
            pass

    except Exception:
        pass

    result["signals"]["national_team"] = signal


def _check_margin_signal(result: Dict, code: str):
    """检测杠杆资金信号"""
    signal = {"active": False, "score": 0}
    try:
        margin = dp.get_margin_data(stock_code=code)
        margin_bal = margin.get("margin_balance")
        margin_buy = margin.get("margin_buy")

        if margin_bal and margin_bal > 5e8:
            signal["high_margin"] = True
            signal["score"] += 1
            result["evidence"].append(f"融资余额{margin_bal/1e8:.1f}亿，杠杆资金参与度高")

        # 融资买入量判断方向
        if margin_buy and margin_bal:
            buy_ratio = margin_buy / margin_bal
            if buy_ratio > 0.1:
                signal["bullish_margin"] = True
                signal["score"] += 1
    except Exception:
        pass

    result["signals"]["margin"] = signal


def _determine_dominant(result: Dict):
    """综合打分确定主导资金类型"""
    signals = result["signals"]
    candidates = []

    # 北向（权重最高，同盟资金）
    nb = signals.get("northbound", {})
    if nb.get("active") and nb.get("score", 0) >= 3:
        candidates.append(("外资主导", nb["score"], "northbound"))

    # 机构
    inst = signals.get("institutional", {})
    if inst.get("active") and inst.get("score", 0) >= 2:
        candidates.append(("公募/机构主导", inst["score"], "institutional"))

    # 大户
    whale = signals.get("whale", {})
    if whale.get("active") and whale.get("score", 0) >= 3:
        candidates.append(("大户/牛散主导", whale["score"], "whale"))

    # 游资（不跟，但可以利用）
    hm = signals.get("hot_money", {})
    if hm.get("active") and hm.get("score", 0) >= 2:
        candidates.append(("游资主导", hm["score"], "hot_money"))

    # 国家队
    nt = signals.get("national_team", {})
    if nt.get("active") and nt.get("score", 0) >= 2:
        candidates.append(("国家队护盘", nt["score"], "national_team"))

    # 排序取最高分
    if candidates:
        candidates.sort(key=lambda x: x[1], reverse=True)
        top = candidates[0]
        result["dominant_capital"] = top[0]
        result["confidence"] = min(top[1] / 10, 1.0)

        # 第二第三资金类型
        if len(candidates) > 1:
            result["secondary_capital"] = [c[0] for c in candidates[1:3]]

    else:
        # 默认判断
        # 有融资+无明确主导 → 散户/游资博弈
        margin = signals.get("margin", {})
        if margin.get("high_margin"):
            result["dominant_capital"] = "杠杆资金活跃（无明确主导）"
            result["confidence"] = 0.3
        else:
            result["dominant_capital"] = "无明显主导资金"
            result["confidence"] = 0.1

    # 生成建议
    dom = result["dominant_capital"]
    if "外资" in str(dom) or "机构" in str(dom):
        result["recommendation"] = "同盟（可跟随）"
        result["allied_capital"].extend(["northbound", "institutional"])
    elif "大户" in str(dom):
        result["recommendation"] = "核心同盟（重点跟随）"
        result["allied_capital"].append("whale")
    elif "游资" in str(dom):
        result["recommendation"] = "可利用但不跟随（等待大户接手）"
    elif "国家队" in str(dom):
        result["recommendation"] = "安全确认（但需要大户共振）"
        result["allied_capital"].append("national_team")
    else:
        result["recommendation"] = "观望（等待明确主导资金出现）"

    # 整体风险提示
    if hm.get("active") and dom != "游资主导":
        result["warning"] = "游资活跃，注意高位跟风风险；如大户同步入场则更可靠"
    if nb.get("selling"):
        result["warning"] = (result.get("warning", "") + "；北向在减持，注意外资态度").strip("；")


if __name__ == "__main__":
    import json
    result = classify_dominant_capital("000506")
    print(json.dumps(result, ensure_ascii=False, indent=2))
