"""
股票数据提供层
支持多数据源回退：新浪/腾讯（免费实时）-> Baostock（免费历史K线）-> Tushare（需Token）-> AKShare（备用）
"""

import os
import json
import time
import re
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, List, Union
from functools import wraps
from urllib import request as urllib_request

# 强制禁用代理，避免环境代理导致接口连接失败
# 如果用户需要代理，可以在 .env 中设置 USE_SYSTEM_PROXY=true
USE_SYSTEM_PROXY = os.getenv("USE_SYSTEM_PROXY", "false").lower() == "true"
if not USE_SYSTEM_PROXY:
    # 1. 清理所有代理环境变量
    for key in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                "NO_PROXY", "no_proxy"]:
        os.environ.pop(key, None)
    os.environ["NO_PROXY"] = "*"

    # 2. Patch urllib.request.getproxies() — 阻止从Windows注册表读取代理
    _original_getproxies = urllib_request.getproxies
    def _no_proxies():
        return {}
    urllib_request.getproxies = _no_proxies

    # 3. Patch requests.utils.getproxies() — AKShare依赖requests
    try:
        import requests as _req
        _original_req_getproxies = _req.utils.getproxies
        _req.utils.getproxies = _no_proxies

        # 3a. Patch Session.__init__ 确保 trust_env=False
        _original_session_init = _req.Session.__init__
        def _patched_session_init(self, *args, **kwargs):
            _original_session_init(self, *args, **kwargs)
            self.trust_env = False
            self.proxies = {}
        _req.Session.__init__ = _patched_session_init
    except ImportError:
        pass

import pandas as pd
import numpy as np

# 可选加载 Tushare
try:
    import tushare as ts
    TUSHARE_TOKEN = os.getenv("TUSHARE_TOKEN")
    if TUSHARE_TOKEN and TUSHARE_TOKEN != "your_tushare_token_here":
        ts.set_token(TUSHARE_TOKEN)
        pro = ts.pro_api()
    else:
        pro = None
except ImportError:
    pro = None

# 可选加载 AKShare
try:
    import akshare as ak
    AKSHARE_AVAILABLE = True
except ImportError:
    AKSHARE_AVAILABLE = False
    ak = None

# 可选加载 Baostock
try:
    import baostock as bs
    BAOSTOCK_AVAILABLE = True
except ImportError:
    BAOSTOCK_AVAILABLE = False
    bs = None


class DataError(Exception):
    """数据获取异常"""
    pass


# 简单内存缓存
cache = {}


def cached(ttl_seconds=60):
    """简单缓存装饰器"""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            key = f"{func.__name__}:{str(args)}:{str(kwargs)}"
            now = time.time()
            if key in cache and now - cache[key]["time"] < ttl_seconds:
                return cache[key]["data"]
            result = func(*args, **kwargs)
            cache[key] = {"data": result, "time": now}
            return result
        return wrapper
    return decorator


# ==================== 工具函数 ====================

def normalize_stock_code(code: str) -> str:
    """标准化股票代码，支持600506/sh600506/统一股份"""
    if not code:
        raise DataError("股票代码不能为空")

    code = str(code).strip().lower()

    if code.startswith("sh") or code.startswith("sz") or code.startswith("bj"):
        code = code[2:]

    if code.isdigit() and len(code) == 6:
        return code

    if not code.isdigit():
        result = search_stock(code)
        if result and len(result) > 0:
            return result[0]["code"]
        raise DataError(f"无法识别股票代码或名称：{code}")

    return code


def get_exchange(code: str) -> str:
    """判断交易所并返回市场代码"""
    if code.startswith("6"):
        return "sh"
    elif code.startswith("0") or code.startswith("3"):
        return "sz"
    elif code.startswith("4") or code.startswith("8"):
        return "bj"
    return "sz"


def get_tushare_code(code: str) -> str:
    """返回 Tushare 格式代码：000506.SZ"""
    return f"{code}.{get_exchange(code).upper()}"


def get_baostock_code(code: str) -> str:
    """返回 Baostock 格式代码：sz.000506"""
    return f"{get_exchange(code)}.{code}"


def _df_to_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """DataFrame转字典列表，处理NaN和日期类型"""
    if df is None or df.empty:
        return []
    # 将日期/时间类型转为字符串
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            df[col] = df[col].dt.strftime("%Y-%m-%d")
        elif df[col].dtype == object:
            # 检查是否包含 date 对象
            sample = df[col].dropna()
            if len(sample) > 0:
                first = sample.iloc[0]
                if isinstance(first, (datetime, pd.Timestamp)):
                    df[col] = df[col].apply(lambda x: x.strftime("%Y-%m-%d") if pd.notna(x) and hasattr(x, 'strftime') else x)
    df = df.replace({np.nan: None, pd.NaT: None})
    return df.to_dict(orient="records")


def _http_get(url: str, encoding: str = "gbk", timeout: int = 10) -> str:
    """简单 HTTP GET，优先使用 urllib（避免 requests 代理问题）"""
    try:
        req = urllib_request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode(encoding, errors="ignore")
    except Exception as e:
        raise DataError(f"HTTP请求失败：{str(e)}")


def _to_float(val, default=0.0):
    """安全转float"""
    if val is None or val == "" or val == "-":
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _check_st_status(name: str) -> str:
    """从股票名称检测ST状态，返回 'normal' / 'st' / 'star_st'"""
    if not name:
        return "normal"
    if name.startswith("*ST") or name.startswith("*st"):
        return "star_st"
    if name.startswith("ST") or name.startswith("st"):
        return "st"
    return "normal"


# ==================== 实时行情 ====================

@cached(ttl_seconds=30)
def get_realtime_quote(stock_code: str) -> Dict[str, Any]:
    """获取实时行情，优先新浪/腾讯"""
    code = normalize_stock_code(stock_code)
    errors = []

    # 尝试1：新浪实时行情
    try:
        return _get_sina_realtime(code)
    except Exception as e:
        errors.append(f"新浪：{e}")

    # 尝试2：腾讯实时行情
    try:
        return _get_tencent_realtime(code)
    except Exception as e:
        errors.append(f"腾讯：{e}")

    # 尝试3：Tushare
    if pro:
        try:
            return _get_tushare_realtime(code)
        except Exception as e:
            errors.append(f"Tushare：{e}")

    # 尝试4：AKShare
    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_realtime(code)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"获取实时行情失败：{' | '.join(errors)}")


def _get_sina_realtime(code: str) -> Dict[str, Any]:
    """新浪实时行情"""
    market = get_exchange(code)
    url = f"https://hq.sinajs.cn/list={market}{code}"
    text = _http_get(url, encoding="gbk")

    # 格式：var hq_str_sz000506="招金黄金,15.10,14.29,...";
    match = re.search(r'"([^"]*)"', text)
    if not match or not match.group(1):
        raise DataError("新浪返回数据为空")

    parts = match.group(1).split(",")
    if len(parts) < 33:
        raise DataError(f"新浪返回数据格式异常：{parts}")

    name = parts[0]
    today_open = _to_float(parts[1])
    yesterday_close = _to_float(parts[2])
    current = _to_float(parts[3])
    high = _to_float(parts[4])
    low = _to_float(parts[5])
    volume = int(_to_float(parts[8], 0))  # 手
    amount = _to_float(parts[9], 0)  # 元

    change = current - yesterday_close
    change_pct = (change / yesterday_close * 100) if yesterday_close else 0

    return {
        "code": code,
        "name": name,
        "is_st": _check_st_status(name),
        "price": current,
        "change": round(change, 2),
        "change_pct": round(change_pct, 2),
        "open": today_open,
        "high": high,
        "low": low,
        "pre_close": yesterday_close,
        "volume": volume,
        "amount": round(amount, 2),
        "turnover": None,  # 新浪接口不直接提供
        "pe": None,
        "pb": None,
        "source": "sina",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


def _get_tencent_realtime(code: str) -> Dict[str, Any]:
    """腾讯实时行情"""
    market = get_exchange(code)
    url = f"https://qt.gtimg.cn/q={market}{code}"
    text = _http_get(url, encoding="gbk")

    # 格式：v_sz000506="1~招金黄金~000506~15.10~14.29~...";
    match = re.search(r'"([^"]*)"', text)
    if not match or not match.group(1):
        raise DataError("腾讯返回数据为空")

    parts = match.group(1).split("~")
    if len(parts) < 45:
        raise DataError(f"腾讯返回数据格式异常：{parts}")

    name = parts[1]
    current = _to_float(parts[3])
    yesterday_close = _to_float(parts[4])
    today_open = _to_float(parts[5])
    high = _to_float(parts[33])
    low = _to_float(parts[34])
    volume = int(_to_float(parts[6], 0) / 100)  # 腾讯是股数，转手
    amount = _to_float(parts[37], 0)
    turnover = _to_float(parts[38], 0)
    pe = _to_float(parts[39], 0) if parts[39] else None
    pb = _to_float(parts[46], 0) if len(parts) > 46 and parts[46] else None

    change = current - yesterday_close
    change_pct = (change / yesterday_close * 100) if yesterday_close else 0

    return {
        "code": code,
        "name": name,
        "is_st": _check_st_status(name),
        "price": current,
        "change": round(change, 2),
        "change_pct": round(change_pct, 2),
        "open": today_open,
        "high": high,
        "low": low,
        "pre_close": yesterday_close,
        "volume": volume,
        "amount": round(amount, 2),
        "turnover": turnover,
        "pe": pe,
        "pb": pb,
        "source": "tencent",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


def _get_tushare_realtime(code: str) -> Dict[str, Any]:
    """Tushare 实时行情"""
    if not pro:
        raise DataError("Tushare 未配置")
    ts_code = get_tushare_code(code)
    df = pro.daily(ts_code=ts_code, limit=1)
    if df.empty:
        raise DataError("Tushare 无数据")
    row = df.iloc[0]
    return {
        "code": code,
        "name": None,
        "is_st": None,
        "price": _to_float(row.get("close")),
        "change": _to_float(row.get("change")),
        "change_pct": _to_float(row.get("pct_chg")),
        "open": _to_float(row.get("open")),
        "high": _to_float(row.get("high")),
        "low": _to_float(row.get("low")),
        "pre_close": _to_float(row.get("pre_close")),
        "volume": int(_to_float(row.get("vol"), 0)),
        "amount": _to_float(row.get("amount"), 0),
        "turnover": None,
        "pe": None,
        "pb": None,
        "source": "tushare",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


def _get_akshare_realtime(code: str) -> Dict[str, Any]:
    """AKShare 实时行情"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")
    df = ak.stock_zh_a_spot_em()
    row = df[df["代码"] == code]
    if row.empty:
        raise DataError("AKShare 未找到该股票")
    row = row.iloc[0]
    name = row.get("名称")
    return {
        "code": code,
        "name": name,
        "is_st": _check_st_status(str(name)) if name else None,
        "price": _to_float(row.get("最新价")),
        "change": _to_float(row.get("涨跌额")),
        "change_pct": _to_float(row.get("涨跌幅")),
        "open": _to_float(row.get("开盘价")),
        "high": _to_float(row.get("最高价")),
        "low": _to_float(row.get("最低价")),
        "pre_close": _to_float(row.get("昨收")),
        "volume": int(_to_float(row.get("成交量"), 0)),
        "amount": _to_float(row.get("成交额"), 0),
        "turnover": _to_float(row.get("换手率"), 0),
        "pe": _to_float(row.get("市盈率-动态"), 0),
        "pb": _to_float(row.get("市净率"), 0),
        "source": "akshare",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


# ==================== K线数据 ====================

@cached(ttl_seconds=300)
def get_kline(stock_code: str, period: str = "daily",
              start_date: Optional[str] = None,
              end_date: Optional[str] = None,
              adjust: str = "qfq") -> List[Dict[str, Any]]:
    """获取K线数据，优先 Baostock/Tushare"""
    code = normalize_stock_code(stock_code)

    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_dt = datetime.strptime(end_date, "%Y%m%d") - timedelta(days=180)
        start_date = start_dt.strftime("%Y%m%d")

    errors = []

    # 分钟线走专门通道
    is_intraday = period in ("1min", "5min", "15min", "30min", "60min")

    # 尝试1：Baostock（日线/周线/月线/分钟线）
    if BAOSTOCK_AVAILABLE:
        try:
            return _get_baostock_kline(code, start_date, end_date, adjust, period)
        except Exception as e:
            if not is_intraday:
                errors.append(f"Baostock：{e}")

    # 尝试2：Tushare（仅日线）
    if pro and not is_intraday:
        try:
            return _get_tushare_kline(code, start_date, end_date, adjust)
        except Exception as e:
            errors.append(f"Tushare：{e}")

    # 尝试3：AKShare
    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_kline(code, period, start_date, end_date, adjust)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"获取K线数据失败：{' | '.join(errors)}")


# Baostock 登录状态
_BS_LOGGED_IN = False


def _baostock_login():
    """Baostock 登录"""
    global _BS_LOGGED_IN
    if _BS_LOGGED_IN:
        return
    if not BAOSTOCK_AVAILABLE:
        raise DataError("Baostock 未安装")
    result = bs.login()
    if result.error_code != "0":
        raise DataError(f"Baostock 登录失败：{result.error_msg}")
    _BS_LOGGED_IN = True


def _get_baostock_kline(code: str, start_date: str, end_date: str, adjust: str, period: str = "daily") -> List[Dict[str, Any]]:
    """Baostock K线（支持日/周/月/5/15/30/60分钟）"""
    _baostock_login()

    bs_code = get_baostock_code(code)
    adjust_flag = "2" if adjust == "qfq" else ("1" if adjust == "hfq" else "3")

    # 分钟频率映射
    freq_map = {
        "daily": "d", "weekly": "w", "monthly": "m",
        "5min": "5", "15min": "15", "30min": "30", "60min": "60"
    }
    freq = freq_map.get(period, "d")
    is_intraday = period in ("5min", "15min", "30min", "60min")

    # Baostock 日期格式
    start_date_fmt = datetime.strptime(start_date, "%Y%m%d").strftime("%Y-%m-%d")
    end_date_fmt = datetime.strptime(end_date, "%Y%m%d").strftime("%Y-%m-%d")

    # 分钟线加上时间字段
    fields = "date,time,code,open,high,low,close,volume,amount" if is_intraday else \
             "date,code,open,high,low,close,preclose,volume,amount,turn,pctChg"

    rs = bs.query_history_k_data_plus(
        bs_code, fields,
        start_date=start_date_fmt, end_date=end_date_fmt,
        frequency=freq, adjustflag=adjust_flag
    )

    data_list = []
    while (rs.error_code == "0") and rs.next():
        row = rs.get_row_data()
        if is_intraday:
            data_list.append({
                "datetime": f"{row[0]} {row[1]}" if row[1] else row[0],
                "code": row[2],
                "open": _to_float(row[3]),
                "high": _to_float(row[4]),
                "low": _to_float(row[5]),
                "close": _to_float(row[6]),
                "volume": int(_to_float(row[7], 0)),
                "amount": _to_float(row[8], 0),
                "source": "baostock"
            })
        else:
            data_list.append({
                "date": row[0],
                "code": row[1],
                "open": _to_float(row[2]),
                "high": _to_float(row[3]),
                "low": _to_float(row[4]),
                "close": _to_float(row[5]),
                "pre_close": _to_float(row[6]),
                "volume": int(_to_float(row[7], 0)),
                "amount": _to_float(row[8], 0),
                "turnover": _to_float(row[9], 0),
                "change_pct": _to_float(row[10], 0),
                "source": "baostock"
            })

    if not data_list:
        raise DataError("Baostock 返回空数据")
    return data_list


def _get_tushare_kline(code: str, start_date: str, end_date: str, adjust: str) -> List[Dict[str, Any]]:
    """Tushare K线"""
    if not pro:
        raise DataError("Tushare 未配置")

    ts_code = get_tushare_code(code)
    df = pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
    if df.empty:
        raise DataError("Tushare 无数据")

    df = df.rename(columns={
        "trade_date": "date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "pre_close": "pre_close",
        "vol": "volume",
        "amount": "amount",
        "pct_chg": "change_pct"
    })
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df["source"] = "tushare"
    df["turnover"] = None
    df["code"] = code

    return _df_to_records(df.sort_values("date"))


def _get_akshare_kline(code: str, period: str, start_date: str, end_date: str, adjust: str) -> List[Dict[str, Any]]:
    """AKShare K线（日/周/月/分钟）"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    # 日/周/月线
    period_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}
    if period in period_map:
        df = ak.stock_zh_a_hist(symbol=code, period=period_map[period],
                                start_date=start_date, end_date=end_date, adjust=adjust)
        df = df.rename(columns={
            "日期": "date", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume",
            "成交额": "amount", "涨跌幅": "change_pct", "换手率": "turnover"
        })
    else:
        # 分钟线
        minute_map = {"1min": "1", "5min": "5", "15min": "15", "30min": "30", "60min": "60"}
        ak_freq = minute_map.get(period, "5")
        df = ak.stock_zh_a_hist_min_em(symbol=code, period=ak_freq,
                                       start_date=start_date, end_date=end_date, adjust=adjust)
        df = df.rename(columns={
            "时间": "datetime", "开盘": "open", "收盘": "close",
            "最高": "high", "最低": "low", "成交量": "volume", "成交额": "amount"
        })

    df["source"] = "akshare"
    df["code"] = code
    return _df_to_records(df)


# ==================== 技术指标 ====================

@cached(ttl_seconds=300)
def get_technical_indicators(stock_code: str, period: str = "daily") -> Dict[str, Any]:
    """获取完整技术指标（含背离检测、形态识别、多周期共振）"""
    code = normalize_stock_code(stock_code)

    # 确保有足够数据计算MA250等长周期指标（需要至少300根K线）
    is_intraday = period in ("1min", "5min", "15min", "30min", "60min")
    if is_intraday:
        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.now() - timedelta(days=10)).strftime("%Y%m%d")  # 分钟线取10天
    else:
        end_date = datetime.now().strftime("%Y%m%d")
        start_date = (datetime.now() - timedelta(days=500)).strftime("%Y%m%d")  # 日线取500天确保MA250

    kline = get_kline(code, period=period, start_date=start_date, end_date=end_date, adjust="qfq")

    if len(kline) < 30:
        raise DataError(f"K线数据不足（仅{len(kline)}条），无法计算技术指标")

    df = pd.DataFrame(kline)
    df["close"] = pd.to_numeric(df["close"])
    df["high"] = pd.to_numeric(df["high"])
    df["low"] = pd.to_numeric(df["low"])
    df["volume"] = pd.to_numeric(df["volume"])

    # 移动平均线
    for ma in [5, 10, 20, 30, 60, 120, 200, 250]:
        df[f"MA{ma}"] = df["close"].rolling(window=ma).mean()

    # MACD
    exp1 = df["close"].ewm(span=12, adjust=False).mean()
    exp2 = df["close"].ewm(span=26, adjust=False).mean()
    df["MACD_DIF"] = exp1 - exp2
    df["MACD_DEA"] = df["MACD_DIF"].ewm(span=9, adjust=False).mean()
    df["MACD_HIST"] = 2 * (df["MACD_DIF"] - df["MACD_DEA"])

    # RSI
    delta = df["close"].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df["RSI14"] = 100 - (100 / (1 + rs))

    # KDJ
    low_min = df["low"].rolling(window=9).min()
    high_max = df["high"].rolling(window=9).max()
    rsv = (df["close"] - low_min) / (high_max - low_min) * 100
    df["K"] = rsv.ewm(com=2, adjust=False).mean()
    df["D"] = df["K"].ewm(com=2, adjust=False).mean()
    df["J"] = 3 * df["K"] - 2 * df["D"]

    # 布林带
    df["BOLL_MID"] = df["close"].rolling(window=20).mean()
    df["BOLL_STD"] = df["close"].rolling(window=20).std()
    df["BOLL_UP"] = df["BOLL_MID"] + 2 * df["BOLL_STD"]
    df["BOLL_DOWN"] = df["BOLL_MID"] - 2 * df["BOLL_STD"]

    # ATR
    df["TR1"] = df["high"] - df["low"]
    df["TR2"] = abs(df["high"] - df["close"].shift(1))
    df["TR3"] = abs(df["low"] - df["close"].shift(1))
    df["TR"] = df[["TR1", "TR2", "TR3"]].max(axis=1)
    df["ATR14"] = df["TR"].rolling(window=14).mean()

    # === 新增指标 ===

    # OBV (On-Balance Volume)
    df["OBV"] = (df["volume"] * ((df["close"] > df["close"].shift(1)).astype(int) * 2 - 1)).cumsum()
    df["OBV_MA20"] = df["OBV"].rolling(window=20).mean()

    # WR 威廉指标 (10日和6日)
    for wr_n in [6, 10]:
        high_n = df["high"].rolling(window=wr_n).max()
        low_n = df["low"].rolling(window=wr_n).min()
        df[f"WR{wr_n}"] = (high_n - df["close"]) / (high_n - low_n) * -100

    # 成交量均线
    df["VOL_MA5"] = df["volume"].rolling(window=5).mean()
    df["VOL_MA20"] = df["volume"].rolling(window=20).mean()
    df["volume_ratio"] = df["volume"] / df["VOL_MA20"]

    # 均线排列状态
    ma_cols = ["MA5", "MA10", "MA20", "MA60", "MA120", "MA250"]
    # 多头排列检查
    alignment_bullish = all(
        pd.notna(df[f"MA{ma}"].iloc[-1]) and
        df[f"MA{ma}"].iloc[-1] > df[f"MA{next_ma}"].iloc[-1]
        for ma, next_ma in [(5, 10), (10, 20), (20, 60)]
    )
    # 空头排列检查
    alignment_bearish = all(
        pd.notna(df[f"MA{ma}"].iloc[-1]) and
        df[f"MA{ma}"].iloc[-1] < df[f"MA{next_ma}"].iloc[-1]
        for ma, next_ma in [(5, 10), (10, 20), (20, 60)]
    )

    # RPS 相对强度（近20/60/120日涨幅排名估算）
    if len(df) >= 120:
        rps_periods = {"RPS20": 20, "RPS60": 60, "RPS120": 120}
        rps_result = {}
        for rps_name, rps_n in rps_periods.items():
            chg = (df["close"].iloc[-1] - df["close"].iloc[-rps_n]) / df["close"].iloc[-rps_n] * 100
            rps_result[rps_name] = round(chg, 2)
    else:
        rps_result = {"RPS20": None, "RPS60": None, "RPS120": None}

    # 斐波那契回撤位（基于近N日最高最低点）
    if len(df) >= 120:
        high_120 = df["high"].iloc[-120:].max()
        low_120 = df["low"].iloc[-120:].min()
        diff = high_120 - low_120
        fib_levels = {
            "high_120d": round(float(high_120), 2),
            "low_120d": round(float(low_120), 2),
            "fib_236": round(float(high_120 - diff * 0.236), 2),
            "fib_382": round(float(high_120 - diff * 0.382), 2),
            "fib_500": round(float(high_120 - diff * 0.500), 2),
            "fib_618": round(float(high_120 - diff * 0.618), 2),
            "fib_786": round(float(high_120 - diff * 0.786), 2),
        }
    else:
        fib_levels = None

    # === MACD 背离检测（顶背离/底背离）===
    macd_divergence = "none"
    if len(df) >= 60:
        # 近60日找波段高低点
        window = 60
        recent = df.iloc[-window:]
        # 顶背离：价格创近60日新高，但MACD DIF未创新高
        price_60d_high_idx = recent["close"].idxmax()
        dif_at_price_high = recent.loc[price_60d_high_idx, "MACD_DIF"]
        dif_60d_high = recent["MACD_DIF"].max()
        price_near_high = df["close"].iloc[-1] >= recent["close"].max() * 0.97
        dif_not_confirming = pd.notna(dif_at_price_high) and dif_at_price_high < dif_60d_high * 0.9
        if price_near_high and dif_not_confirming:
            macd_divergence = "bearish"  # 顶背离=看跌

        # 底背离：价格创近60日新低，但MACD DIF未创新低
        price_60d_low_idx = recent["close"].idxmin()
        dif_at_price_low = recent.loc[price_60d_low_idx, "MACD_DIF"]
        dif_60d_low = recent["MACD_DIF"].min()
        price_near_low = df["close"].iloc[-1] <= recent["close"].min() * 1.03
        dif_not_confirming_low = pd.notna(dif_at_price_low) and dif_at_price_low > dif_60d_low * 1.1
        if price_near_low and dif_not_confirming_low:
            macd_divergence = "bullish"  # 底背离=看涨

    # === OBV 背离检测 ===
    obv_divergence = "none"
    if len(df) >= 40:
        recent_40 = df.iloc[-40:]
        price_trend_up = df["close"].iloc[-1] > recent_40["close"].iloc[:20].mean()
        obv_trend = df["OBV"].iloc[-1] > df["OBV_MA20"].iloc[-1] if pd.notna(df["OBV_MA20"].iloc[-1]) else None
        # 价涨OBV不跟 = 量价背离（看跌）
        if price_trend_up and obv_trend is False:
            obv_divergence = "bearish"
        # 价跌OBV不跟 = 底部吸筹（看涨）
        elif not price_trend_up and obv_trend is True:
            obv_divergence = "bullish"

    # === 量价背离（扩展版）===
    vol_price_divergence = "normal"
    if len(df) >= 20:
        close_to_high = df["close"].iloc[-1] >= df["close"].iloc[-20:].max() * 0.98
        vol_shrinking = df["volume"].iloc[-1] < df["VOL_MA20"].iloc[-1] * 0.7
        close_to_low = df["close"].iloc[-1] <= df["close"].iloc[-20:].min() * 1.02
        vol_expanding = df["volume_ratio"].iloc[-1] > 1.5
        if close_to_high and vol_shrinking:
            vol_price_divergence = "bearish"  # 价高量缩=顶背离
        elif close_to_low and vol_expanding:
            vol_price_divergence = "bullish"  # 价低量增=底背离/放量止跌

    # === 形态识别（简版）===
    patterns = []
    if len(df) >= 60:
        # W底检测：两个低点位置接近，中间有一个反弹高点
        low_min_1 = df["low"].iloc[-40:-20].min()
        low_min_2 = df["low"].iloc[-20:].min()
        if abs(low_min_1 - low_min_2) / max(low_min_1, 1) < 0.03:  # 两底相差<3%
            mid_high = df["high"].iloc[-30:-10].max()
            if mid_high > low_min_1 * 1.05:  # 中间反弹>5%
                patterns.append("potential_double_bottom")

        # 头肩底检测：左肩低<头低<右肩低，且右肩成交量放大
        if len(df) >= 90:
            left_low = df["low"].iloc[-90:-60].min()
            head_low = df["low"].iloc[-60:-30].min()
            right_low = df["low"].iloc[-30:].min()
            right_vol = df["volume"].iloc[-30:].mean()
            left_vol = df["volume"].iloc[-90:-60].mean()
            if head_low < left_low and head_low < right_low and right_vol > left_vol * 1.2:
                patterns.append("potential_head_shoulders_bottom")

        # 杯柄形态检测（简化）：圆弧底 + 小幅回调
        if len(df) >= 120:
            quarter_back = df["close"].iloc[-120:-90].max()
            cup_bottom = df["close"].iloc[-90:-30].min()
            cup_rim = df["close"].iloc[-30:].max()
            handle_low = df["close"].iloc[-10:].min()
            if quarter_back > 0 and cup_bottom > 0:
                decline = (quarter_back - cup_bottom) / quarter_back
                recovery = (cup_rim - cup_bottom) / cup_bottom if cup_bottom > 0 else 0
                handle_dip = (cup_rim - handle_low) / cup_rim if cup_rim > 0 else 0
                if 0.1 < decline < 0.4 and recovery > 0.3 and 0.03 < handle_dip < 0.15:
                    patterns.append("potential_cup_handle")

    # === 多周期共振判断 ===
    multi_tf = {"checked": False}
    if period == "daily" and len(kline) >= 250:
        # 用日线均线近似判断周线/月线趋势
        # 周线趋势 ≈ MA20 (约1个月≈4周, MA20代表月线)
        # 月线趋势 ≈ MA60 (约1个季度)
        price = df["close"].iloc[-1]
        ma20_val = df["MA20"].iloc[-1]
        ma60_val = df["MA60"].iloc[-1]
        ma120_val = df["MA120"].iloc[-1]

        short_trend = "up" if df["MA5"].iloc[-1] > ma20_val else "down"
        mid_trend = "up" if price > ma60_val and ma20_val > ma60_val else "down"
        long_trend = "up" if price > ma120_val and ma60_val > ma120_val else "down"

        if short_trend == "up" and mid_trend == "up" and long_trend == "up":
            resonance = "bullish_resonance"  # 短中长多周期共振向上
            resonance_note = "短/中/长周期同时向上，趋势最强"
        elif short_trend == "down" and mid_trend == "down" and long_trend == "down":
            resonance = "bearish_resonance"
            resonance_note = "短/中/长周期同时向下，趋势最弱"
        elif short_trend == "up" and mid_trend == "down":
            resonance = "short_vs_mid_conflict"
            resonance_note = "短线反弹但中线向下，可能只是技术性反弹"
        elif short_trend == "down" and mid_trend == "up":
            resonance = "short_vs_mid_conflict"
            resonance_note = "短线回调但中线向上，可能是买入机会"
        else:
            resonance = "mixed"
            resonance_note = "多周期信号不一致，等待共振"

        multi_tf = {
            "checked": True,
            "short_term": short_trend,
            "mid_term": mid_trend,
            "long_term": long_trend,
            "resonance": resonance,
            "resonance_note": resonance_note
        }

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) > 1 else latest

    return {
        "code": code,
        "period": period,
        "latest_date": str(latest.get("date")),
        "moving_averages": {
            "MA5": round(float(latest["MA5"]), 3) if pd.notna(latest["MA5"]) else None,
            "MA10": round(float(latest["MA10"]), 3) if pd.notna(latest["MA10"]) else None,
            "MA20": round(float(latest["MA20"]), 3) if pd.notna(latest["MA20"]) else None,
            "MA60": round(float(latest["MA60"]), 3) if pd.notna(latest["MA60"]) else None,
            "MA120": round(float(latest["MA120"]), 3) if pd.notna(latest["MA120"]) else None,
            "MA200": round(float(latest["MA200"]), 3) if pd.notna(latest["MA200"]) else None,
            "MA250": round(float(latest["MA250"]), 3) if pd.notna(latest["MA250"]) else None
        },
        "ma_alignment": {
            "bullish_5_10_20_60": alignment_bullish,
            "bearish_5_10_20_60": alignment_bearish,
            "state": "bullish" if alignment_bullish else ("bearish" if alignment_bearish else "mixed"),
            "above_ma20": bool(latest["close"] > latest["MA20"]) if pd.notna(latest["MA20"]) else None,
            "above_ma60": bool(latest["close"] > latest["MA60"]) if pd.notna(latest["MA60"]) else None,
            "above_ma120": bool(latest["close"] > latest["MA120"]) if pd.notna(latest["MA120"]) else None,
            "above_ma200": bool(latest["close"] > latest["MA200"]) if pd.notna(latest["MA200"]) else None,
            "above_ma250": bool(latest["close"] > latest["MA250"]) if pd.notna(latest["MA250"]) else None,
        },
        "macd": {
            "DIF": round(float(latest["MACD_DIF"]), 4) if pd.notna(latest["MACD_DIF"]) else None,
            "DEA": round(float(latest["MACD_DEA"]), 4) if pd.notna(latest["MACD_DEA"]) else None,
            "HIST": round(float(latest["MACD_HIST"]), 4) if pd.notna(latest["MACD_HIST"]) else None,
            "golden_cross": bool(latest["MACD_DIF"] > latest["MACD_DEA"] and prev["MACD_DIF"] <= prev["MACD_DEA"]),
            "death_cross": bool(latest["MACD_DIF"] < latest["MACD_DEA"] and prev["MACD_DIF"] >= prev["MACD_DEA"]),
            "above_zero": bool(latest["MACD_DIF"] > 0) if pd.notna(latest["MACD_DIF"]) else None,
            "divergence": macd_divergence,
            "divergence_note": {
                "bearish": "顶背离：价格新高但MACD未新高，看跌信号",
                "bullish": "底背离：价格新低但MACD未新低，看涨信号",
                "none": "无背离"
            }.get(macd_divergence, "")
        },
        "rsi": {
            "RSI14": round(float(latest["RSI14"]), 2) if pd.notna(latest["RSI14"]) else None,
            "oversold": bool(latest["RSI14"] < 30) if pd.notna(latest["RSI14"]) else None,
            "overbought": bool(latest["RSI14"] > 70) if pd.notna(latest["RSI14"]) else None
        },
        "kdj": {
            "K": round(float(latest["K"]), 2) if pd.notna(latest["K"]) else None,
            "D": round(float(latest["D"]), 2) if pd.notna(latest["D"]) else None,
            "J": round(float(latest["J"]), 2) if pd.notna(latest["J"]) else None
        },
        "wr": {
            "WR6": round(float(latest["WR6"]), 2) if pd.notna(latest["WR6"]) else None,
            "WR10": round(float(latest["WR10"]), 2) if pd.notna(latest["WR10"]) else None,
            "oversold": bool(latest["WR6"] < -80) if pd.notna(latest["WR6"]) else None,
            "overbought": bool(latest["WR6"] > -20) if pd.notna(latest["WR6"]) else None
        },
        "bollinger": {
            "UP": round(float(latest["BOLL_UP"]), 3) if pd.notna(latest["BOLL_UP"]) else None,
            "MID": round(float(latest["BOLL_MID"]), 3) if pd.notna(latest["BOLL_MID"]) else None,
            "DOWN": round(float(latest["BOLL_DOWN"]), 3) if pd.notna(latest["BOLL_DOWN"]) else None,
            "bandwidth_pct": round(float((latest["BOLL_UP"] - latest["BOLL_DOWN"]) / latest["BOLL_MID"] * 100), 2)
                if pd.notna(latest["BOLL_UP"]) and pd.notna(latest["BOLL_DOWN"]) and pd.notna(latest["BOLL_MID"]) else None,
            "position": "upper" if pd.notna(latest["BOLL_UP"]) and latest["close"] >= latest["BOLL_UP"] * 0.98
                else ("lower" if pd.notna(latest["BOLL_DOWN"]) and latest["close"] <= latest["BOLL_DOWN"] * 1.02
                else "middle")
        },
        "atr": {
            "ATR14": round(float(latest["ATR14"]), 3) if pd.notna(latest["ATR14"]) else None
        },
        "obv": {
            "OBV_latest": int(latest["OBV"]) if pd.notna(latest["OBV"]) else None,
            "OBV_MA20": round(float(latest["OBV_MA20"]), 0) if pd.notna(latest["OBV_MA20"]) else None,
            "above_obv_ma": bool(latest["OBV"] > latest["OBV_MA20"]) if pd.notna(latest["OBV"]) and pd.notna(latest["OBV_MA20"]) else None,
            "divergence": obv_divergence
        },
        "rps": rps_result,
        "fibonacci": fib_levels,
        "volume": {
            "volume_latest": int(latest["volume"]),
            "volume_ma5": int(latest["VOL_MA5"]) if pd.notna(latest["VOL_MA5"]) else None,
            "volume_ma20": int(latest["VOL_MA20"]) if pd.notna(latest["VOL_MA20"]) else None,
            "volume_ratio": round(float(latest["volume_ratio"]), 2) if pd.notna(latest["volume_ratio"]) else None,
            "is_heavy": bool(latest["volume_ratio"] > 1.5) if pd.notna(latest["volume_ratio"]) else None,
            "is_shrinking": bool(latest["volume_ratio"] < 0.5) if pd.notna(latest["volume_ratio"]) else None
        },
        "divergence": {
            "volume_price": vol_price_divergence,
            "macd": macd_divergence,
            "obv": obv_divergence
        },
        "patterns": patterns if patterns else None,
        "multi_timeframe": multi_tf
    }


# ==================== 分时数据 ====================

@cached(ttl_seconds=60)
def get_intraday(stock_code: str, date: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取分时数据（1分钟线）"""
    code = normalize_stock_code(stock_code)
    if not date:
        date = datetime.now().strftime("%Y%m%d")

    errors = []

    # 尝试1：Baostock 5分钟线（免费稳定）
    if BAOSTOCK_AVAILABLE:
        try:
            data = _get_baostock_kline(code, date, date, "qfq", "5min")
            if data:
                return data
        except Exception as e:
            errors.append(f"Baostock：{e}")

    # 尝试2：AKShare 1分钟线
    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_zh_a_hist_min_em(symbol=code, period="1",
                                           start_date=date, end_date=date, adjust="qfq")
            df = df.rename(columns={
                "时间": "time", "开盘": "open", "收盘": "close",
                "最高": "high", "最低": "low", "成交量": "volume",
                "成交额": "amount", "均价": "vwap"
            })
            return _df_to_records(df)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"分时数据获取失败：{' | '.join(errors)}")


# ==================== 资金流向 ====================

@cached(ttl_seconds=120)
def get_fund_flow(stock_code: str, period: str = "近5日") -> Dict[str, Any]:
    """获取个股资金流向"""
    code = normalize_stock_code(stock_code)

    # 优先 Tushare
    if pro:
        try:
            return _get_tushare_fund_flow(code, period)
        except Exception as e:
            pass

    # 备用 AKShare（push2屏蔽后受限，尝试可用源）
    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_fund_flow(code, period)
        except Exception:
            pass

        # 备用：从资金流排名中查找该股票
        try:
            df = ak.stock_individual_fund_flow_rank(indicator="今日")
            row = df[df["代码"] == code]
            if not row.empty:
                r = row.iloc[0]
                return {
                    "code": code,
                    "period": "今日",
                    "name": r.get("名称"),
                    "price": _to_float(r.get("最新价")),
                    "change_pct": _to_float(r.get("涨跌幅")),
                    "main_net_inflow": _to_float(r.get("主力净流入")),
                    "main_net_inflow_ratio": _to_float(r.get("主力净流入占比")),
                    "super_large_net": _to_float(r.get("超大单净流入")),
                    "large_net": _to_float(r.get("大单净流入")),
                    "mid_net": _to_float(r.get("中单净流入")),
                    "small_net": _to_float(r.get("小单净流入")),
                    "source": "akshare-rank"
                }
        except Exception:
            pass

    # 兜底：返回融资数据作为替代信号
    try:
        margin = get_margin_data(stock_code=code)
        return {
            "code": code,
            "period": period,
            "note": "资金流向(push2)不可用，返回融资数据作为替代",
            "margin_balance": margin.get("margin_balance"),
            "margin_buy": margin.get("margin_buy"),
            "source": "margin-fallback"
        }
    except Exception:
        pass

    raise DataError("资金流向获取失败（push2屏蔽，融资数据也不可用）")


def _get_tushare_fund_flow(code: str, period: str) -> Dict[str, Any]:
    """Tushare 资金流向"""
    if not pro:
        raise DataError("Tushare 未配置")

    ts_code = get_tushare_code(code)
    # Tushare 资金流接口需要积分，免费用户可能无权访问
    try:
        df = pro.moneyflow(ts_code=ts_code)
        if df.empty:
            raise DataError("Tushare 无资金流向数据")

        # 取最近N日汇总
        days_map = {"近5日": 5, "近10日": 10, "近20日": 20, "近60日": 60}
        days = days_map.get(period, 5)
        df_recent = df.head(days)

        return {
            "code": code,
            "period": period,
            "主力净流入": round(float(df_recent["net_mf_amount"].sum()), 2),
            "小单净流入": round(float(df_recent["net_mf_amount_s"].sum()), 2),
            "中单净流入": round(float(df_recent["net_mf_amount_m"].sum()), 2),
            "大单净流入": round(float(df_recent["net_mf_amount_l"].sum()), 2),
            "特大单净流入": round(float(df_recent["net_mf_amount_xl"].sum()), 2),
            "source": "tushare"
        }
    except Exception as e:
        raise DataError(f"Tushare 资金流向失败：{e}")


def _get_akshare_fund_flow(code: str, period: str) -> Dict[str, Any]:
    """AKShare 资金流向 — push2屏蔽后优先使用非东财源"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    # 优先尝试 stock_individual_fund_flow_rank (非push2)
    try:
        df = ak.stock_individual_fund_flow_rank(indicator="今日")
        row = df[df["代码"] == code]
        if not row.empty:
            r = row.iloc[0]
            return {
                "code": code,
                "period": period,
                "name": r.get("名称"),
                "price": _to_float(r.get("最新价")),
                "change_pct": _to_float(r.get("涨跌幅")),
                "main_net_inflow": _to_float(r.get("主力净流入")),
                "main_net_inflow_ratio": _to_float(r.get("主力净流入占比")),
                "super_large_net": _to_float(r.get("超大单净流入")),
                "large_net": _to_float(r.get("大单净流入")),
                "mid_net": _to_float(r.get("中单净流入")),
                "small_net": _to_float(r.get("小单净流入")),
                "source": "akshare-rank"
            }
    except Exception:
        pass

    # 尝试 push2 源（大概率被屏蔽）
    df = ak.stock_individual_fund_flow(stock=code, market=get_exchange(code))
    if df is None or df.empty:
        raise DataError("AKShare 无资金流向数据")

    cols = [str(c) for c in df.columns]

    # 若存在日期列，统一按日期降序，确保 head(N) 是最近 N 日
    for col in cols:
        if "日期" in col or "date" in col.lower():
            try:
                df = df.sort_values(by=col, ascending=False)
                break
            except Exception:
                pass

    # 方案A：列名包含按日资金流，直接汇总近N日
    daily_candidates = {
        "主力净流入": ["主力净流入", "主力净流入额", "net_mf_amount"],
        "超大单净流入": ["超大单净流入", "超大单净流入额", "net_mf_amount_xl"],
        "大单净流入": ["大单净流入", "大单净流入额", "net_mf_amount_l"],
        "中单净流入": ["中单净流入", "中单净流入额", "net_mf_amount_m"],
        "小单净流入": ["小单净流入", "小单净流入额", "net_mf_amount_s"]
    }

    days_map = {"近5日": 5, "近10日": 10, "近20日": 20, "近60日": 60}
    days = days_map.get(period, 5)

    def find_col(candidates):
        for c in candidates:
            for col in cols:
                if c in col:
                    return col
        return None

    result = {"code": code, "period": period, "source": "akshare", "columns": cols}

    # 优先按日汇总
    has_daily = False
    for key, cand in daily_candidates.items():
        col = find_col(cand)
        if col:
            has_daily = True
            try:
                df[col] = pd.to_numeric(df[col], errors="coerce")
                result[key] = round(float(df[col].head(days).sum()), 2)
            except Exception:
                result[key] = None

    if has_daily:
        return result

    # 方案B：列名已包含“5日/10日/20日/60日”汇总字段
    period_prefix_map = {
        "近5日": "5日",
        "近10日": "10日",
        "近20日": "20日",
        "近60日": "60日"
    }
    prefix = period_prefix_map.get(period, "5日")
    for col in cols:
        if prefix in col:
            try:
                result[col] = float(df.iloc[0][col]) if pd.notna(df.iloc[0][col]) else 0
            except Exception:
                result[col] = None

    if len(result) > 4:
        return result

    # 方案C：兜底，返回第一行所有数值列
    row = df.iloc[0]
    for col in cols:
        try:
            val = float(row[col]) if pd.notna(row[col]) else None
            if val is not None:
                result[col] = val
        except Exception:
            pass

    return result


@cached(ttl_seconds=120)
def get_sector_fund_flow(sector_type: str = "行业") -> List[Dict[str, Any]]:
    """获取板块资金流向"""
    if AKSHARE_AVAILABLE:
        # 尝试1：stock_sector_fund_flow_rank
        try:
            df = ak.stock_sector_fund_flow_rank(indicator="今日", sector_type=f"{sector_type}资金流")
            return _df_to_records(df.head(20))
        except Exception:
            pass

        # 尝试2：stock_sector_fund_flow_summary
        try:
            df = ak.stock_sector_fund_flow_summary()
            return _df_to_records(df.head(20))
        except Exception:
            pass

    # 兜底：用市场情绪数据作为替代
    try:
        breadth = get_market_breadth()
        return [{
            "note": "板块资金流(push2)不可用，返回市场情绪作为替代",
            "market_breadth": breadth
        }]
    except Exception:
        pass

    raise DataError("板块资金流向获取失败（push2屏蔽）")


# ==================== 北向/公募 ====================

@cached(ttl_seconds=300)
def get_northbound_holding(stock_code: Optional[str] = None) -> Union[Dict[str, Any], List[Dict[str, Any]]]:
    """获取北向资金持股"""
    if pro:
        try:
            return _get_tushare_northbound(stock_code)
        except Exception as e:
            pass

    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_northbound(stock_code)
        except Exception as e:
            pass

    raise DataError("北向资金数据获取失败")


def _get_tushare_northbound(stock_code: Optional[str]) -> Union[Dict[str, Any], List[Dict[str, Any]]]:
    """Tushare 北向资金"""
    if not pro:
        raise DataError("Tushare 未配置")

    if stock_code:
        ts_code = get_tushare_code(normalize_stock_code(stock_code))
        df = pro.hk_hold(ts_code=ts_code, limit=20)
        if df.empty:
            raise DataError("Tushare 无北向数据")
        df = df.rename(columns={
            "trade_date": "date",
            "vol": "share_holding",
            "ratio": "share_ratio"
        })
        return {"code": stock_code, "data": _df_to_records(df)}
    else:
        df = pro.hk_hold(limit=100)
        return _df_to_records(df)


def _get_akshare_northbound(stock_code: Optional[str]) -> Union[Dict[str, Any], List[Dict[str, Any]]]:
    """AKShare 北向资金 — push2不可用，使用AKShare非东财源"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    if stock_code:
        code = normalize_stock_code(stock_code)

        # 尝试1：北向个股历史明细 (stock_hsgt_individual_em — 独立源已验证可用)
        try:
            df = ak.stock_hsgt_individual_em(symbol=code)
            if not df.empty:
                latest = df.iloc[-1]
                return {
                    "code": code,
                    "data": _df_to_records(df.tail(20)),
                    "latest": {
                        "date": str(latest.get("持股日期", "")),
                        "close": _to_float(latest.get("当日收盘价")),
                        "hold": _to_float(latest.get("持股数量")),
                        "hold_value": _to_float(latest.get("持股数值")),
                        "ratio": _to_float(latest.get("持股数量占A股百分比")),
                        "change": _to_float(latest.get("持股数量变化")),
                        "change_amount": _to_float(latest.get("当日持股市值变化")),
                    },
                    "share_ratio": _to_float(latest.get("持股数量占A股百分比")),
                    "change_share": _to_float(latest.get("持股数量变化")),
                    "source": "akshare-individual"
                }
        except Exception as e:
            pass

        # 尝试2：通过流通股东数据间接获取北向信息（香港中央结算=北向）
        try:
            df = ak.stock_circulate_stock_holder(symbol=code)
            hk_row = df[df["股东名称"].str.contains("香港中央结算", na=False)]
            if not hk_row.empty:
                row = hk_row.iloc[0]
                return {
                    "code": code,
                    "share_ratio": _to_float(row.get("占流通股本比例")),
                    "share_holding": _to_float(row.get("持股数量")),
                    "note": "从十大流通股东中提取（香港中央结算=北向资金），数据滞后1-3个月",
                    "source": "akshare-shareholder"
                }
        except Exception:
            pass

        raise DataError(f"未找到 {code} 北向持股数据（push2屏蔽+AKShare受限，建议配置Tushare Token）")
    else:
        # 北向资金流汇总（实时）
        errors = []
        try:
            df = ak.stock_hsgt_fund_flow_summary_em()
            if not df.empty:
                return _df_to_records(df)
        except Exception as e:
            errors.append(f"北向汇总：{e}")

        try:
            df = ak.stock_hsgt_individual_em(symbol="600519")
            return _df_to_records(df.tail(20))
        except Exception as e:
            errors.append(f"北向个股：{e}")

        raise DataError(f"北向资金整体数据获取失败：{' | '.join(errors)}")


@cached(ttl_seconds=3600)
def get_fund_holdings(stock_code: str, quarter: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取基金持仓"""
    code = normalize_stock_code(stock_code)

    if pro:
        try:
            ts_code = get_tushare_code(code)
            df = pro.fund_portfolio(ts_code=ts_code)
            if not df.empty:
                return _df_to_records(df.head(20))
        except Exception as e:
            pass

    if AKSHARE_AVAILABLE:
        # 尝试1：stock_fund_stock_holder（已验证可用）
        try:
            df = ak.stock_fund_stock_holder(symbol=code)
            if not df.empty:
                return _df_to_records(df.head(20))
        except Exception:
            pass

        # 尝试2：stock_report_fund_hold
        try:
            if not quarter:
                quarter = _get_latest_quarter()
            df = ak.stock_report_fund_hold(symbol=code, date=quarter)
            return _df_to_records(df.head(20))
        except Exception:
            pass

    raise DataError("基金持仓获取失败")


# ==================== 龙虎榜/大宗交易 ====================

@cached(ttl_seconds=300)
def get_dragon_tiger(start_date: Optional[str] = None,
                     end_date: Optional[str] = None,
                     stock_code: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取龙虎榜数据"""
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_date = (datetime.strptime(end_date, "%Y%m%d") - timedelta(days=7)).strftime("%Y%m%d")

    if pro:
        try:
            ts_code = get_tushare_code(normalize_stock_code(stock_code)) if stock_code else None
            df = pro.top_list(ts_code=ts_code, start_date=start_date, end_date=end_date)
            if not df.empty:
                return _df_to_records(df)
        except Exception as e:
            pass

    if AKSHARE_AVAILABLE:
        if stock_code:
            # 查询特定个股的龙虎榜
            code = normalize_stock_code(stock_code)
            # 尝试1：新浪源龙虎榜
            try:
                df = ak.stock_lhb_detail_daily_sina(date=end_date)
                for col in ["股票代码", "代码"]:
                    if col in df.columns:
                        df = df[df[col] == code]
                        break
                if not df.empty:
                    return _df_to_records(df)
            except Exception:
                pass

            # 尝试2：stock_lhb_stock_detail_em
            try:
                df = ak.stock_lhb_stock_detail_em(symbol=code, date=end_date, flag="全部")
                if not df.empty:
                    return _df_to_records(df)
            except Exception:
                pass

            # 尝试3：stock_lhb_stock_detail_date_em
            try:
                df = ak.stock_lhb_stock_detail_date_em(symbol=code)
                if not df.empty:
                    return _df_to_records(df)
            except Exception:
                pass
        else:
            # 查询全市场龙虎榜
            try:
                df = ak.stock_lhb_detail_daily_sina(date=end_date)
                if not df.empty:
                    return _df_to_records(df)
            except Exception:
                pass

    raise DataError("龙虎榜获取失败")


@cached(ttl_seconds=300)
def get_block_trade(stock_code: Optional[str] = None,
                   start_date: Optional[str] = None,
                   end_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取大宗交易数据"""
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_date = (datetime.strptime(end_date, "%Y%m%d") - timedelta(days=30)).strftime("%Y%m%d")

    errors = []

    # 尝试1：Tushare
    if pro:
        try:
            ts_code = get_tushare_code(normalize_stock_code(stock_code)) if stock_code else None
            df = pro.block_trade(ts_code=ts_code, start_date=start_date, end_date=end_date)
            if not df.empty:
                return _df_to_records(df)
        except Exception as e:
            errors.append(f"Tushare：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_dzjy_mrmx(start_date=start_date, end_date=end_date)
            if stock_code:
                code = normalize_stock_code(stock_code)
                df = df[df["证券代码"] == code]
            return _df_to_records(df)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"大宗交易获取失败：{' | '.join(errors)}")


# ==================== 股东/基本面 ====================

@cached(ttl_seconds=3600)
def get_shareholder_data(stock_code: str) -> Dict[str, Any]:
    """获取股东数据"""
    code = normalize_stock_code(stock_code)
    errors = []

    # 尝试1：Tushare
    if pro:
        try:
            ts_code = get_tushare_code(code)
            df_top10 = pro.top10_holders(ts_code=ts_code, limit=10)
            df_holders = pro.stk_holdernumber(ts_code=ts_code, limit=10)
            if not df_top10.empty or not df_holders.empty:
                return {
                    "code": code,
                    "top_ten_holders": _df_to_records(df_top10),
                    "shareholder_count": _df_to_records(df_holders),
                    "source": "tushare"
                }
        except Exception as e:
            errors.append(f"Tushare：{e}")

    # 尝试2：AKShare（修正后的函数签名）
    if AKSHARE_AVAILABLE:
        try:
            exchange = get_exchange(code)
            ak_symbol = f"{exchange}{code}"

            # 前十大股东（含持股数和比例）
            df_top = None
            try:
                df_top = ak.stock_gdfx_top_10_em(symbol=ak_symbol)
            except Exception:
                try:
                    df_top = ak.stock_gdfx_free_top_10_em(symbol=ak_symbol)
                except Exception:
                    pass

            # 股东人数变化历史
            df_count = None
            try:
                df_count = ak.stock_shareholder_change_ths(symbol=code)
            except Exception:
                pass

            result = {"code": code, "source": "akshare"}
            if df_top is not None and not df_top.empty:
                result["top_ten_holders"] = _df_to_records(df_top.head(10))
            if df_count is not None and not df_count.empty:
                result["shareholder_count"] = _df_to_records(df_count.tail(10))

            if result.get("top_ten_holders") or result.get("shareholder_count"):
                return result
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"股东数据获取失败：{' | '.join(errors)}")


@cached(ttl_seconds=3600)
def get_financial_data(stock_code: str) -> Dict[str, Any]:
    """获取财务数据"""
    code = normalize_stock_code(stock_code)

    if pro:
        try:
            ts_code = get_tushare_code(code)
            df_income = pro.income(ts_code=ts_code, limit=4)
            df_balance = pro.balancesheet(ts_code=ts_code, limit=4)
            df_cash = pro.cashflow(ts_code=ts_code, limit=4)
            return {
                "code": code,
                "income_statement": _df_to_records(df_income),
                "balance_sheet": _df_to_records(df_balance),
                "cash_flow": _df_to_records(df_cash)
            }
        except Exception as e:
            pass

    if AKSHARE_AVAILABLE:
        try:
            df_main = ak.stock_financial_report_sina(stock=code, symbol="资产负债表")
            df_profit = ak.stock_financial_report_sina(stock=code, symbol="利润表")
            df_cash = ak.stock_financial_report_sina(stock=code, symbol="现金流量表")
            return {
                "code": code,
                "balance_sheet": _df_to_records(df_main.tail(4)),
                "income_statement": _df_to_records(df_profit.tail(4)),
                "cash_flow": _df_to_records(df_cash.tail(4))
            }
        except Exception as e:
            pass

    raise DataError("财务数据获取失败")


# ==================== 新闻/公告 ====================

@cached(ttl_seconds=300)
def get_news(stock_code: str, num: int = 10) -> List[Dict[str, Any]]:
    """获取个股新闻"""
    code = normalize_stock_code(stock_code)

    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_news_em(symbol=code)
            return _df_to_records(df.head(num))
        except Exception as e:
            pass

    # 备用：新浪新闻搜索（简化版）
    raise DataError("新闻获取失败")


@cached(ttl_seconds=600)
def get_announcements(stock_code: str, num: int = 10) -> List[Dict[str, Any]]:
    """获取公司公告"""
    code = normalize_stock_code(stock_code)

    if AKSHARE_AVAILABLE:
        # stock_notice_report 按日期查询全市场（已验证可用）
        try:
            today = datetime.now().strftime("%Y%m%d")
            df = ak.stock_notice_report(symbol="全部", date=today)
            if not df.empty:
                # 筛选该股票代码
                for col in ["代码", "股票代码", "symbol"]:
                    if col in df.columns:
                        mask = df[col].astype(str).str.contains(code, na=False)
                        df = df[mask]
                        break
                if not df.empty:
                    return _df_to_records(df.head(num))
        except Exception:
            pass

    # 兜底：使用新闻数据作为替代
    try:
        news = get_news(stock_code, num=num)
        return [{"note": "公告接口暂不可用，返回相关新闻", "news": news}]
    except Exception:
        pass

    raise DataError(f"公告获取失败：{code}")


# ==================== 搜索 ====================

@cached(ttl_seconds=3600)
def search_stock(keyword: str) -> List[Dict[str, Any]]:
    """搜索股票"""
    # 优先使用腾讯接口搜索
    try:
        url = f"https://smartbox.gtimg.cn/s3/?q={keyword}&t=all"
        text = _http_get(url, encoding="utf-8")
        # 格式：v_hint="..."
        match = re.search(r'"([^"]*)"', text)
        if match:
            items = match.group(1).split(";")
            results = []
            for item in items[:10]:
                parts = item.split("~")
                if len(parts) >= 4:
                    name = parts[2]
                    results.append({
                        "code": parts[1],
                        "name": name,
                        "is_st": _check_st_status(name),
                        "price": None,
                        "change_pct": None
                    })
            if results:
                return results
    except Exception as e:
        pass

    # 备用：AKShare
    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_zh_a_spot_em()
            df = df[df["名称"].str.contains(keyword, na=False) | df["代码"].str.contains(keyword, na=False)]
            df = df[["代码", "名称", "最新价", "涨跌幅"]].head(10)
            df.columns = ["code", "name", "price", "change_pct"]
            df["is_st"] = df["name"].apply(lambda n: _check_st_status(str(n)) if n else "normal")
            return _df_to_records(df)
        except Exception as e:
            pass

    raise DataError(f"搜索股票失败：{keyword}")


# ==================== 融资融券 ====================

@cached(ttl_seconds=120)
def get_margin_data(stock_code: str = None) -> Dict[str, Any]:
    """获取融资融券数据：融资余额、融券余额、融资买入占比等"""
    errors = []

    # 尝试1：Tushare
    if pro:
        try:
            return _get_tushare_margin(stock_code)
        except Exception as e:
            errors.append(f"Tushare：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_margin(stock_code)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"融资融券数据获取失败：{' | '.join(errors)}")


def _get_tushare_margin(stock_code: str = None) -> Dict[str, Any]:
    """Tushare 融资融券"""
    if not pro:
        raise DataError("Tushare 未配置")

    if stock_code:
        code = normalize_stock_code(stock_code)
        ts_code = get_tushare_code(code)
        # Tushare margin_detail 需要较高积分，尝试 margin 接口
        try:
            df = pro.margin(ts_code=ts_code, limit=20)
            if df.empty:
                raise DataError("Tushare 无融资融券数据")
            df = df.rename(columns={
                "trade_date": "date",
                "rzye": "margin_balance",
                "rqye": "short_balance",
                "rzmre": "margin_buy",
                "rqyl": "short_sell_volume"
            })
            return {
                "stock_code": stock_code,
                "data": _df_to_records(df),
                "source": "tushare"
            }
        except Exception as e:
            raise DataError(f"Tushare 融资融券失败：{e}")
    else:
        # 返回市场整体融资融券
        try:
            df = pro.margin(limit=5)
            if df.empty:
                raise DataError("Tushare 无市场融资融券数据")
            latest = df.iloc[0]
            return {
                "type": "market_overview",
                "latest_date": str(latest.get("trade_date", "")),
                "total_margin_balance": _to_float(latest.get("rzye")),
                "total_short_balance": _to_float(latest.get("rqye")),
                "source": "tushare"
            }
        except Exception as e:
            raise DataError(f"Tushare 市场融资融券失败：{e}")


def _get_akshare_margin(stock_code: str = None) -> Dict[str, Any]:
    """AKShare 融资融券（东财源）"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    if stock_code:
        code = normalize_stock_code(stock_code)
        exchange = get_exchange(code)

        # 尝试获取个股融资融券明细
        try:
            if exchange == "sh":
                df = ak.stock_margin_detail_sse()
                code_col = "标的证券代码"
            else:
                df = ak.stock_margin_detail_szse()
                code_col = "证券代码"

            # 统一列名查找：标的证券代码 > 股票代码 > 证券代码
            for col_candidate in [code_col, "股票代码", "证券代码", "标的证券代码"]:
                if col_candidate in df.columns:
                    code_col = col_candidate
                    break

            row = df[df[code_col].astype(str) == code]
            if row.empty:
                raise DataError(f"AKShare 未找到 {code} 融资融券数据")

            row = row.iloc[0]
            # 统一字段：融资余额、融资买入额、融券余量/融券余量金额
            margin_bal = _to_float(row.get("融资余额") or row.get("本日融资余额"))
            margin_buy = _to_float(row.get("融资买入额") or row.get("本日融资买入额"))
            margin_repay = _to_float(row.get("融资偿还额") or row.get("融资偿还"))
            short_qty = _to_float(row.get("融券余量") or row.get("本日融券余量"))
            short_sell = _to_float(row.get("融券卖出量") or row.get("融券卖出"))
            short_repay = _to_float(row.get("融券偿还量") or row.get("融券偿还"))
            date_val = row.get("日期") or row.get("信用交易日期")

            return {
                "stock_code": code,
                "margin_balance": margin_bal,
                "margin_buy": margin_buy,
                "margin_repay": margin_repay,
                "short_balance": short_qty,
                "short_sell": short_sell,
                "short_repay": short_repay,
                "date": str(date_val) if date_val else None,
                "source": "akshare"
            }
        except Exception:
            pass

        # 备用：尝试用东财整体数据筛选（如果个股明细接口不行）
        raise DataError(f"AKShare 个股融资融券明细未找到 {code}（免费接口仅提供当日全市场数据，建议配置 Tushare Token）")

    else:
        # 返回市场整体融资融券（沪+深）
        try:
            df_sh = ak.stock_margin_sse()
            df_sz = ak.stock_margin_szse()

            if df_sh.empty and df_sz.empty:
                raise DataError("AKShare 无市场融资融券数据")

            latest_sh = df_sh.iloc[0] if not df_sh.empty else None
            latest_sz = df_sz.iloc[0] if not df_sz.empty else None

            margin_sh = _to_float(latest_sh.get("融资余额")) if latest_sh is not None else 0
            margin_sz = _to_float(latest_sz.get("融资余额")) if latest_sz is not None else 0
            short_sh = _to_float(latest_sh.get("融券余量金额")) if latest_sh is not None else 0
            short_sz = _to_float(latest_sz.get("融券余量金额")) if latest_sz is not None else 0
            buy_sh = _to_float(latest_sh.get("融资买入额")) if latest_sh is not None else 0
            buy_sz = _to_float(latest_sz.get("融资买入额")) if latest_sz is not None else 0
            total_sh = _to_float(latest_sh.get("融资融券余额")) if latest_sh is not None else 0
            total_sz = _to_float(latest_sz.get("融资融券余额")) if latest_sz is not None else 0
            date_sh = str(latest_sh.get("信用交易日期", "")) if latest_sh is not None else ""
            date_sz = str(latest_sz.get("信用交易日期", "")) if latest_sz is not None else ""

            return {
                "type": "market_overview",
                "latest_date": date_sh or date_sz,
                "total_margin_balance": round(margin_sh + margin_sz, 2),
                "total_short_balance": round(short_sh + short_sz, 2),
                "total_margin_buy": round(buy_sh + buy_sz, 2),
                "total_margin_short_total": round(total_sh + total_sz, 2),
                "shanghai": {
                    "margin_balance": margin_sh,
                    "short_balance": short_sh,
                    "margin_buy": buy_sh,
                    "date": date_sh
                },
                "shenzhen": {
                    "margin_balance": margin_sz,
                    "short_balance": short_sz,
                    "margin_buy": buy_sz,
                    "date": date_sz
                },
                "source": "akshare-sse-szse"
            }
        except Exception as e:
            raise DataError(f"AKShare 市场融资融券失败：{e}")


# ==================== 市场情绪 / 涨跌统计 ====================

@cached(ttl_seconds=120)
def get_market_breadth(date: Optional[str] = None) -> Dict[str, Any]:
    """获取市场情绪数据：涨跌停家数、炸板率、昨日涨停表现等"""
    if not date:
        date = datetime.now().strftime("%Y%m%d")

    errors = []

    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_market_breadth(date)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"市场情绪数据获取失败：{' | '.join(errors)}")


def _get_akshare_market_breadth(date: str) -> Dict[str, Any]:
    """AKShare 市场情绪数据"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    result = {"date": date, "source": "akshare"}

    # 1. 涨停池
    try:
        df_zt = ak.stock_zt_pool_em(date=date)
        result["limit_up_count"] = len(df_zt)
        if not df_zt.empty:
            if "连板数" in df_zt.columns:
                result["limit_up_first_board"] = int((df_zt["连板数"] == 1).sum())
                result["limit_up_second_board"] = int((df_zt["连板数"] == 2).sum())
                result["limit_up_third_plus_board"] = int((df_zt["连板数"] >= 3).sum())
            if "炸板次数" in df_zt.columns:
                result["limit_up_failed_count"] = int(df_zt["炸板次数"].sum())
            if "所属行业" in df_zt.columns:
                result["limit_up_top_sectors"] = (
                    df_zt["所属行业"].value_counts().head(5).to_dict()
                )
            cols = [c for c in ["代码", "名称", "涨跌幅", "连板数", "封板时间", "所属行业"] if c in df_zt.columns]
            if cols:
                result["limit_up_stocks"] = _df_to_records(df_zt[cols].head(20))
    except Exception as e:
        result["limit_up_count"] = None
        result["limit_up_error"] = str(e)

    # 2. 跌停池
    try:
        df_dt = ak.stock_zt_pool_dtgc_em(date=date)
        result["limit_down_count"] = len(df_dt)
        if not df_dt.empty and "连续跌停" in df_dt.columns:
            result["limit_down_consecutive"] = int((df_dt["连续跌停"] >= 2).sum())
        cols = [c for c in ["代码", "名称", "涨跌幅", "连续跌停", "所属行业"] if c in df_dt.columns]
        if cols:
            result["limit_down_stocks"] = _df_to_records(df_dt[cols].head(10))
    except Exception as e:
        result["limit_down_count"] = None
        result["limit_down_error"] = str(e)

    # 3. 强势涨停池（一字板等）
    try:
        df_strong = ak.stock_zt_pool_strong_em(date=date)
        result["strong_limit_up_count"] = len(df_strong)
    except Exception:
        result["strong_limit_up_count"] = None

    # 4. 昨涨停今日表现
    try:
        df_prev = ak.stock_zt_pool_previous_em(date=date)
        result["prev_day_limit_up_count"] = len(df_prev)
        if not df_prev.empty and "涨跌幅" in df_prev.columns:
            result["prev_day_limit_up_avg_return"] = round(float(df_prev["涨跌幅"].mean()), 2)
    except Exception:
        result["prev_day_limit_up_count"] = None

    # 5. 市场情绪标签
    limit_up = result.get("limit_up_count") or 0
    limit_down = result.get("limit_down_count") or 0

    if limit_up > 100:
        result["sentiment"] = "euphoria"
        result["sentiment_warning"] = "涨停家数>100，情绪过热，注意追高风险"
    elif limit_down > 100:
        result["sentiment"] = "panic"
        result["sentiment_warning"] = "跌停家数>100，恐慌蔓延，关注错杀机会但需等待右侧信号"
    elif limit_up > 60:
        result["sentiment"] = "bullish"
    elif limit_down > 50:
        result["sentiment"] = "bearish"
    else:
        result["sentiment"] = "neutral"

    # 6. 炸板率
    if result.get("limit_up_count") and result.get("limit_up_failed_count") is not None:
        total_attempts = result["limit_up_count"] + result["limit_up_failed_count"]
        result["seal_failure_rate_pct"] = (
            round(result["limit_up_failed_count"] / total_attempts * 100, 1)
            if total_attempts else None
        )
    else:
        result["seal_failure_rate_pct"] = None

    return result


# ==================== ETF 数据 ====================

# 国家队关键ETF列表
KEY_ETF_CODES = ["510300", "510050", "510500", "159919", "510310", "512100", "588000"]
KEY_ETF_NAMES = {
    "510300": "沪深300ETF(华泰柏瑞)",
    "510050": "上证50ETF(华夏)",
    "510500": "中证500ETF(南方)",
    "159919": "沪深300ETF(嘉实)",
    "510310": "沪深300ETF(易方达)",
    "512100": "中证1000ETF(南方)",
    "588000": "科创50ETF(华夏)"
}


@cached(ttl_seconds=120)
def get_etf_flow(etf_code: Optional[str] = None) -> Dict[str, Any]:
    """获取ETF申赎数据，默认返回国家队7只关键ETF"""
    errors = []

    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_etf_flow(etf_code)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"ETF数据获取失败：{' | '.join(errors)}")


def _get_akshare_etf_flow(etf_code: Optional[str] = None) -> Dict[str, Any]:
    """AKShare ETF数据"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    codes_to_check = [etf_code] if etf_code else KEY_ETF_CODES

    # 1. 获取ETF实时行情（含折溢价、最新份额）
    etf_quotes = {}
    try:
        df_spot = ak.fund_etf_spot_em()
        for code in codes_to_check:
            row = df_spot[df_spot["代码"] == code]
            if not row.empty:
                r = row.iloc[0]
                iopv = _to_float(r.get("IOPV实时净值"))
                price = _to_float(r.get("最新价"))
                # 折价率 = (price - IOPV) / IOPV * 100
                if iopv and price:
                    premium = round((price - iopv) / iopv * 100, 3)
                else:
                    premium = None
                etf_quotes[code] = {
                    "name": r.get("名称"),
                    "price": price,
                    "change_pct": _to_float(r.get("涨跌幅")),
                    "volume": int(_to_float(r.get("成交量"), 0)),
                    "amount": _to_float(r.get("成交额"), 0),
                    "iopv": iopv,
                    "premium_discount_pct": premium,
                    "latest_shares": _to_float(r.get("最新份额")),
                    "circulation_value": _to_float(r.get("流通市值")),
                }
    except Exception as e:
        pass

    # 2. 获取ETF净值数据（近两日）
    etf_nav = {}
    try:
        df_nav = ak.fund_etf_fund_daily_em()
        for code in codes_to_check:
            row = df_nav[df_nav.iloc[:, 0].astype(str).str.strip() == code]
            if not row.empty:
                r = row.iloc[0]
                nav_cols = [c for c in df_nav.columns if "单位净值" in c]
                nav_today = _to_float(r.get(nav_cols[0])) if nav_cols else None
                nav_prev = _to_float(r.get(nav_cols[1])) if len(nav_cols) > 1 else None
                etf_nav[code] = {
                    "name": r.get(df_nav.columns[1]) if len(df_nav.columns) > 1 else None,
                    "nav_today": nav_today,
                    "nav_prev": nav_prev,
                    "nav_change": round(nav_today - nav_prev, 4) if nav_today and nav_prev else None,
                    "nav_change_pct": _to_float(r.get("日增长率")),
                    "discount_pct": _to_float(r.get("贴水率")),
                }
    except Exception as e:
        pass

    # 3. 获取份额数据（上交所 + 深交所）
    etf_shares = {}
    for scale_func in [ak.fund_etf_scale_sse, ak.fund_etf_scale_szse]:
        try:
            df_scale = scale_func()
            # 找到代码列（可能是"基金代码"）
            code_col = next((c for c in df_scale.columns if "代码" in c), df_scale.columns[0])
            for code in codes_to_check:
                if code in etf_shares:
                    continue  # 已有数据
                row = df_scale[df_scale[code_col].astype(str).str.strip() == code]
                if not row.empty:
                    r = row.iloc[0]
                    name_col = next((c for c in df_scale.columns if "简称" in c or "名称" in c), df_scale.columns[2] if len(df_scale.columns) > 2 else None)
                    etf_shares[code] = {
                        "name": r.get(name_col) if name_col else None,
                        "total_shares": _to_float(r.get("基金份额")),
                        "etf_scale": r.get("ETF规模"),
                        "stat_date": str(r.get("统计日期", "")),
                        "source": "sse" if "sse" in scale_func.__name__ else "szse"
                    }
        except Exception:
            pass

    # 4. 补充spot里的最新份额（深交所ETF可能不在scale_sse中）
    for code in codes_to_check:
        if code not in etf_shares and code in etf_quotes:
            spot_shares = etf_quotes[code].get("latest_shares")
            if spot_shares:
                etf_shares[code] = {
                    "total_shares": spot_shares,
                    "source": "spot"
                }

    # 5. 汇总
    result = {
        "source": "akshare",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "etfs": {}
    }

    for code in codes_to_check:
        entry = {"code": code, "display_name": KEY_ETF_NAMES.get(code, "")}
        if code in etf_quotes:
            entry["quote"] = etf_quotes[code]
        if code in etf_nav:
            entry["nav"] = etf_nav[code]
        if code in etf_shares:
            entry["shares"] = etf_shares[code]
        result["etfs"][code] = entry

    # 5. 国家队动向解读
    if not etf_code:
        total_discount = 0
        count = 0
        for code, info in result["etfs"].items():
            if "quote" in info and info["quote"].get("premium_discount_pct") is not None:
                total_discount += info["quote"]["premium_discount_pct"]
                count += 1

        if count > 0:
            avg_discount = round(total_discount / count, 3)
            if avg_discount < -0.5:
                result["national_team_signal"] = "折价扩大，可能有资金在赎回（偏空）"
            elif avg_discount > 0.3:
                result["national_team_signal"] = "溢价交易，可能有资金在申购（偏多）"
            else:
                result["national_team_signal"] = "折溢价正常，无明显国家队异动"

    return result


# ==================== 质押数据 ====================

@cached(ttl_seconds=3600)
def get_pledge_data(stock_code: Optional[str] = None) -> Dict[str, Any]:
    """获取股权质押数据：个股质押比例、行业质押概况"""
    errors = []

    if AKSHARE_AVAILABLE:
        try:
            return _get_akshare_pledge(stock_code)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"质押数据获取失败：{' | '.join(errors)}")


def _get_akshare_pledge(stock_code: Optional[str] = None) -> Dict[str, Any]:
    """AKShare 质押数据"""
    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    result = {"source": "akshare", "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    # 行业质押概况（速度快）
    try:
        df_ind = ak.stock_gpzy_industry_data_em()
        if not df_ind.empty:
            result["industry_pledge"] = _df_to_records(df_ind)
            if "平均质押比例" in df_ind.columns:
                result["top_pledged_industries"] = _df_to_records(df_ind.nlargest(5, "平均质押比例"))
                result["bottom_pledged_industries"] = _df_to_records(df_ind.nsmallest(5, "平均质押比例"))
    except Exception as e:
        result["industry_pledge_error"] = str(e)

    # 个股质押比例
    if stock_code:
        code = normalize_stock_code(stock_code)
        result["stock_code"] = code

        # 方案A：个股质押明细（快速、可靠）
        try:
            df = ak.stock_gpzy_individual_pledge_ratio_detail_em(symbol=code)
            if not df.empty:
                # 只统计"未质押"和"已质押"状态的（排除已解押）
                active = df[df["状态"].isin(["未质押", "已质押"])]
                total_pledge_ratio = _to_float(active["占总股本比例"].sum()) if not active.empty else 0

                # 股东层面统计
                shareholders = active["股东名称"].nunique() if not active.empty else 0

                result["stock_pledge"] = {
                    "code": code,
                    "total_pledge_ratio_pct": round(total_pledge_ratio, 3),
                    "active_pledge_entries": len(active),
                    "pledge_shareholders": shareholders,
                    "detail": _df_to_records(active.head(10))
                }

                # 硬筛选判断
                if total_pledge_ratio > 50:
                    result["hard_filter"] = "FAIL"
                    result["warning"] = f"质押占总股本比例{total_pledge_ratio}%>50%，触发硬筛选排除"
                elif total_pledge_ratio > 30:
                    result["hard_filter"] = "WARNING"
                    result["warning"] = f"质押比例{total_pledge_ratio}%，偏高需关注"
                else:
                    result["hard_filter"] = "PASS"
        except Exception as e:
            # 方案B：全量质押比例表（不稳定，做fallback）
            try:
                for days_back in [0, 1, 2, 3, 4, 7]:
                    try_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%d")
                    try:
                        df = ak.stock_gpzy_pledge_ratio_em(date=try_date)
                        row = df[df.iloc[:, 0].astype(str).str.strip() == code]
                        if not row.empty:
                            r = row.iloc[0]
                            pledge_pct = _to_float(r.get("质押比例") or r.get("质押占总股本比例"))
                            result["stock_pledge"] = {
                                "code": code,
                                "date": try_date,
                                "total_pledge_ratio_pct": pledge_pct,
                            }
                            if pledge_pct is not None:
                                if pledge_pct > 50:
                                    result["hard_filter"] = "FAIL"
                                    result["warning"] = f"质押比例{pledge_pct}%>50%，触发硬筛选排除"
                                elif pledge_pct > 30:
                                    result["hard_filter"] = "WARNING"
                                    result["warning"] = f"质押比例{pledge_pct}%，偏高需关注"
                                else:
                                    result["hard_filter"] = "PASS"
                            break
                    except Exception:
                        continue
            except Exception:
                pass

        if "stock_pledge" not in result:
            result["stock_pledge"] = None
            result["stock_pledge_note"] = "个股质押数据暂不可用，请参考行业平均质押比例做判断"

    return result


# ==================== 宏观数据 ====================

@cached(ttl_seconds=600)
def get_macro_data(indicator: Optional[str] = None) -> Dict[str, Any]:
    """获取宏观经济数据：LPR、PMI、CPI、PPI、GDP、汇率、利率、国债收益率等"""
    result = {
        "source": "akshare",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    # 上海银行间拆借利率 SHIBOR
    try:
        df = ak.macro_china_shibor_all()
        if not df.empty:
            result["shibor"] = {
                "latest": _df_to_records(df.tail(3)),
                "overnight": _to_float(df.iloc[-1].get("O/N")),
                "one_week": _to_float(df.iloc[-1].get("1W")),
                "one_month": _to_float(df.iloc[-1].get("1M")),
            }
    except Exception:
        pass

    # LPR
    try:
        df = ak.macro_china_lpr()
        if not df.empty:
            latest = df.iloc[-1]
            result["lpr"] = {
                "date": str(latest.get("TRADE_DATE", "")),
                "lpr_1y": _to_float(latest.get("LPR1Y")),
                "lpr_5y": _to_float(latest.get("LPR5Y")),
                "history": _df_to_records(df.tail(6))
            }
    except Exception:
        pass

    # PMI / CPI / PPI / GDP / 国债 / 汇率 / 货币供应 / 外汇储备
    # 直接返回原始数据，由调用方（AI）解析，避免中文编码问题
    macro_funcs = {
        "pmi": ak.macro_china_pmi_yearly,
        "cpi": ak.macro_china_cpi_monthly,
        "ppi": ak.macro_china_ppi_yearly,
        "gdp": ak.macro_china_gdp_yearly,
    }
    for key, func in macro_funcs.items():
        try:
            df = func()
            if not df.empty:
                result[key] = {
                    "columns": df.columns.tolist(),
                    "tail_6": _df_to_records(df.tail(6))
                }
        except Exception:
            pass

    # 国债收益率
    try:
        df = ak.bond_china_yield()
        if not df.empty:
            result["bond_yield"] = {
                "columns": df.columns.tolist(),
                "tail_3": _df_to_records(df.tail(3))
            }
    except Exception:
        pass

    # 汇率
    try:
        df = ak.currency_boc_sina()
        if not df.empty:
            result["exchange_rate"] = {
                "columns": df.columns.tolist(),
                "head_8": _df_to_records(df.head(8))
            }
    except Exception:
        pass

    # 货币供应量
    try:
        df = ak.macro_china_money_supply()
        if not df.empty:
            result["money_supply"] = {
                "columns": df.columns.tolist(),
                "tail_3": _df_to_records(df.tail(3))
            }
    except Exception:
        pass

    # 外汇储备
    try:
        df = ak.macro_china_fx_reserves_yearly()
        if not df.empty:
            result["fx_reserves"] = {
                "columns": df.columns.tolist(),
                "tail_3": _df_to_records(df.tail(3))
            }
    except Exception:
        pass

    # 市场宏观情绪总结
    pmi_val = result.get("pmi", {}).get("manufacturing")
    cpi_val = result.get("cpi", {}).get("cpi_yoy")
    lpr_5y = result.get("lpr", {}).get("lpr_5y")

    if pmi_val is not None and cpi_val is not None:
        if pmi_val > 50 and cpi_val < 3:
            result["macro_signal"] = "经济温和扩张+低通胀 = 有利于股市"
        elif pmi_val < 50:
            result["macro_signal"] = "PMI<50，经济收缩，防御为主"
        elif cpi_val > 3:
            result["macro_signal"] = "通胀上行，关注货币政策收紧风险"

    return result


# ==================== 港股数据 ====================

@cached(ttl_seconds=30)
def get_hk_quote(stock_code: str) -> Dict[str, Any]:
    """获取港股实时行情（腾讯接口直连，免费稳定）"""
    errors = []

    # 尝试1：腾讯港股实时行情
    try:
        url = f"https://qt.gtimg.cn/q=hk{stock_code}"
        text = _http_get(url, encoding="gbk")
        match = re.search(r'"([^"]*)"', text)
        if match and match.group(1):
            parts = match.group(1).split("~")
            if len(parts) >= 40:
                return {
                    "code": stock_code,
                    "name": parts[1],
                    "price": _to_float(parts[3]),
                    "change": _to_float(parts[31]),
                    "change_pct": _to_float(parts[32]),
                    "open": _to_float(parts[5]),
                    "high": _to_float(parts[33]),
                    "low": _to_float(parts[34]),
                    "pre_close": _to_float(parts[4]),
                    "volume": int(_to_float(parts[6], 0)),
                    "amount": _to_float(parts[37], 0),
                    "turnover": _to_float(parts[38], 0),
                    "pe": _to_float(parts[39], 0),
                    "pb": _to_float(parts[46], 0) if len(parts) > 46 else None,
                    "market_cap": _to_float(parts[44], 0) if len(parts) > 44 else None,
                    "market": "HK",
                    "source": "tencent",
                    "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
    except Exception as e:
        errors.append(f"腾讯：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_hk_spot_em()
            row = df[df["代码"] == stock_code]
            if not row.empty:
                r = row.iloc[0]
                return {
                    "code": stock_code, "name": r.get("名称"),
                    "price": _to_float(r.get("最新价")),
                    "change_pct": _to_float(r.get("涨跌幅")),
                    "open": _to_float(r.get("今开")),
                    "high": _to_float(r.get("最高")),
                    "low": _to_float(r.get("最低")),
                    "volume": _to_float(r.get("成交量")),
                    "amount": _to_float(r.get("成交额")),
                    "pe": _to_float(r.get("市盈率")),
                    "market": "HK", "source": "akshare",
                    "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"港股行情获取失败：{' | '.join(errors)}")


@cached(ttl_seconds=300)
def get_hk_kline(stock_code: str, period: str = "daily",
                 start_date: Optional[str] = None,
                 end_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取港股K线（优先腾讯，免费稳定）"""
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_dt = datetime.strptime(end_date, "%Y%m%d") - timedelta(days=180)
        start_date = start_dt.strftime("%Y%m%d")

    errors = []

    # 尝试1：腾讯K线API
    try:
        period_map = {"daily": "day", "weekly": "week", "monthly": "month"}
        tk_period = period_map.get(period, "day")
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=hk{stock_code},{tk_period},,,365,qfq"
        text = _http_get(url, encoding="utf-8")
        import json
        data = json.loads(text)
        kdata = data.get("data", {}).get(f"hk{stock_code}", {}).get(tk_period, [])
        if not kdata and period == "daily":
            kdata = data.get("data", {}).get(f"hk{stock_code}", {}).get("day", [])

        if kdata:
            result = []
            for row in kdata:
                result.append({
                    "date": row[0],
                    "open": _to_float(row[1]),
                    "close": _to_float(row[2]),
                    "high": _to_float(row[3]),
                    "low": _to_float(row[4]),
                    "volume": int(_to_float(row[5], 0)),
                    "source": "tencent",
                    "code": stock_code
                })
            return result
    except Exception as e:
        errors.append(f"腾讯：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            period_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}
            df = ak.stock_hk_hist(symbol=stock_code, period=period_map.get(period, "daily"),
                                  start_date=start_date, end_date=end_date, adjust="qfq")
            df = df.rename(columns={
                "日期": "date", "开盘": "open", "收盘": "close",
                "最高": "high", "最低": "low", "成交量": "volume",
                "成交额": "amount", "涨跌幅": "change_pct"
            })
            df["source"] = "akshare"
            df["code"] = stock_code
            return _df_to_records(df)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"港股K线获取失败：{' | '.join(errors)}")


# ==================== 美股数据 ====================

@cached(ttl_seconds=30)
def get_us_quote(stock_code: str) -> Dict[str, Any]:
    """获取美股实时行情（腾讯接口直连，免费稳定）"""
    code = stock_code.upper()
    errors = []

    # 尝试1：腾讯美股实时行情
    try:
        url = f"https://qt.gtimg.cn/q=us{code}"
        text = _http_get(url, encoding="gbk")
        match = re.search(r'"([^"]*)"', text)
        if match and match.group(1):
            parts = match.group(1).split("~")
            if len(parts) >= 40:
                return {
                    "code": code,
                    "name": parts[1],
                    "price": _to_float(parts[3]),
                    "change": _to_float(parts[31]),
                    "change_pct": _to_float(parts[32]),
                    "open": _to_float(parts[5]),
                    "high": _to_float(parts[33]),
                    "low": _to_float(parts[34]),
                    "pre_close": _to_float(parts[4]),
                    "volume": int(_to_float(parts[6], 0)),
                    "amount": _to_float(parts[37], 0),
                    "pe": _to_float(parts[39], 0),
                    "pb": _to_float(parts[46], 0) if len(parts) > 46 else None,
                    "market_cap": _to_float(parts[44], 0) if len(parts) > 44 else None,
                    "currency": parts[35] if len(parts) > 35 else "USD",
                    "market": "US",
                    "source": "tencent",
                    "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
    except Exception as e:
        errors.append(f"腾讯：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            df = ak.stock_us_spot_em()
            row = df[df["代码"] == code]
            if not row.empty:
                r = row.iloc[0]
                return {
                    "code": code, "name": r.get("名称"),
                    "price": _to_float(r.get("最新价")),
                    "change_pct": _to_float(r.get("涨跌幅")),
                    "open": _to_float(r.get("今开")),
                    "high": _to_float(r.get("最高")),
                    "low": _to_float(r.get("最低")),
                    "volume": _to_float(r.get("成交量")),
                    "pe": _to_float(r.get("市盈率")),
                    "market": "US", "source": "akshare",
                    "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"美股行情获取失败：{' | '.join(errors)}")


@cached(ttl_seconds=300)
def get_us_kline(stock_code: str, period: str = "daily",
                 start_date: Optional[str] = None,
                 end_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取美股K线（优先腾讯，免费稳定）"""
    code = stock_code.upper()
    if not end_date:
        end_date = datetime.now().strftime("%Y%m%d")
    if not start_date:
        start_dt = datetime.strptime(end_date, "%Y%m%d") - timedelta(days=180)
        start_date = start_dt.strftime("%Y%m%d")

    errors = []

    # 尝试1：腾讯K线API
    try:
        period_map = {"daily": "day", "weekly": "week", "monthly": "month"}
        tk_period = period_map.get(period, "day")
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=us{code},{tk_period},,,365,qfq"
        text = _http_get(url, encoding="utf-8")
        import json
        data = json.loads(text)
        kdata = data.get("data", {}).get(f"us{code}", {}).get(tk_period, [])
        if not kdata and period == "daily":
            kdata = data.get("data", {}).get(f"us{code}", {}).get("day", [])

        if kdata:
            result = []
            for row in kdata:
                result.append({
                    "date": row[0],
                    "open": _to_float(row[1]),
                    "close": _to_float(row[2]),
                    "high": _to_float(row[3]),
                    "low": _to_float(row[4]),
                    "volume": int(_to_float(row[5], 0)),
                    "source": "tencent",
                    "code": code
                })
            return result
    except Exception as e:
        errors.append(f"腾讯：{e}")

    # 尝试2：AKShare
    if AKSHARE_AVAILABLE:
        try:
            period_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly"}
            df = ak.stock_us_hist(symbol=code, period=period_map.get(period, "daily"),
                                  start_date=start_date, end_date=end_date, adjust="qfq")
            df = df.rename(columns={
                "日期": "date", "开盘": "open", "收盘": "close",
                "最高": "high", "最低": "low", "成交量": "volume",
                "成交额": "amount", "涨跌幅": "change_pct"
            })
            df["source"] = "akshare"
            df["code"] = code
            return _df_to_records(df)
        except Exception as e:
            errors.append(f"AKShare：{e}")

    raise DataError(f"美股K线获取失败：{' | '.join(errors)}")


# ==================== 期权数据 ====================

@cached(ttl_seconds=120)
def get_option_data(etf_type: str = "50") -> Dict[str, Any]:
    """获取期权PCR和隐含波动率数据。etf_type: 50(50ETF) / 300(300ETF) / 500(500ETF)"""
    result = {
        "etf_type": etf_type,
        "source": "akshare",
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

    if not AKSHARE_AVAILABLE:
        raise DataError("AKShare 未安装")

    iv_funcs = {
        "50": ("index_option_50etf_qvix", "index_option_50etf_min_qvix"),
        "300": ("index_option_300etf_qvix", "index_option_300etf_min_qvix"),
        "500": ("index_option_500etf_qvix", "index_option_500etf_min_qvix"),
    }
    funcs = iv_funcs.get(etf_type)
    if not funcs:
        raise DataError(f"不支持的ETF类型：{etf_type}，可选：50/300/500")

    # 日线IV
    try:
        daily_func = getattr(ak, funcs[0], None)
        if daily_func:
            df = daily_func()
            if not df.empty:
                result["iv_daily"] = {
                    "columns": df.columns.tolist(),
                    "tail_5": _df_to_records(df.tail(5))
                }
                # 提取最新IV值
                latest = df.iloc[-1]
                result["latest_iv"] = {
                    "close": _to_float(latest.get("close")),
                    "open": _to_float(latest.get("open")),
                    "high": _to_float(latest.get("high")),
                    "low": _to_float(latest.get("low")),
                }
                # IV情绪判断
                iv_close = result["latest_iv"]["close"]
                if iv_close:
                    if iv_close > 25:
                        result["iv_signal"] = f"IV={iv_close} > 25，恐慌情绪高涨，市场风险偏好极低"
                    elif iv_close > 20:
                        result["iv_signal"] = f"IV={iv_close}，略偏高，市场谨慎"
                    elif iv_close < 12:
                        result["iv_signal"] = f"IV={iv_close} < 12，过度安逸，关注尾部风险"
                    else:
                        result["iv_signal"] = f"IV={iv_close}，正常区间"
    except Exception as e:
        result["iv_daily_error"] = str(e)

    # 分钟线IV（最新日内）
    try:
        min_func = getattr(ak, funcs[1], None)
        if min_func:
            df_min = min_func()
            if not df_min.empty:
                result["iv_intraday"] = {
                    "columns": df_min.columns.tolist(),
                    "tail_3": _df_to_records(df_min.tail(3))
                }
    except Exception:
        pass

    return result


# ==================== 工具函数 ====================

def _get_latest_quarter() -> str:
    """获取最近季度"""
    now = datetime.now()
    year = now.year
    month = now.month

    if month <= 3:
        quarter = "Q4"
        year -= 1
    elif month <= 6:
        quarter = "Q1"
    elif month <= 9:
        quarter = "Q2"
    else:
        quarter = "Q3"

    return f"{year}{quarter}"


if __name__ == "__main__":
    print(json.dumps(get_realtime_quote("000506"), ensure_ascii=False, indent=2))
