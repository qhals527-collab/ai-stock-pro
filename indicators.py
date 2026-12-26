import re
import pandas as pd


def fmt_price(val, currency: str = ""):
    if val is None or pd.isna(val):
        return "N/A"
    cur = (currency or "").upper()
    if cur in ("KRW", "JPY"):
        return f"{val:,.0f}"
    return f"{val:,.2f}"


def calculate_technicals(hist_1y: pd.DataFrame, budget: float, risk_pct: float):
    df = hist_1y.copy()
    df["MA20"] = df["Close"].rolling(window=20).mean()
    df["MA60"] = df["Close"].rolling(window=60).mean()

    delta = df["Close"].diff()
    gain = delta.clip(lower=0).rolling(window=14).mean()
    loss = (-delta.clip(upper=0)).rolling(window=14).mean()
    rs = gain / loss.replace(0, float("nan"))
    df["RSI14"] = 100 - (100 / (1 + rs))

    prev_close = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev_close).abs(),
        (df["Low"] - prev_close).abs()
    ], axis=1).max(axis=1)
    df["ATR14"] = tr.rolling(window=14).mean()

    latest = df.iloc[-1]
    price = float(latest["Close"])
    ma20 = float(latest["MA20"]) if pd.notna(latest["MA20"]) else price
    ma60 = float(latest["MA60"]) if pd.notna(latest["MA60"]) else price
    rsi14 = float(latest["RSI14"]) if pd.notna(latest["RSI14"]) else 50.0
    atr14 = float(latest["ATR14"]) if pd.notna(latest["ATR14"]) else price * 0.02

    stop_loss = max(price - (1.5 * atr14), 0.0)
    take_profit = price + (3.0 * atr14)
    risk_per_share = max(price - stop_loss, 0.01)

    max_loss_amount = budget * (risk_pct / 100.0)
    qty_by_risk = int(max_loss_amount // risk_per_share)
    qty_by_budget = int(budget // price) if price > 0 else 0
    rec_qty = max(min(qty_by_risk, qty_by_budget), 0)
    rec_invest = rec_qty * price
    expected_stop_loss_amt = rec_qty * risk_per_share

    if price > ma20 > ma60:
        trend = "정배열 (상승)"
    elif price < ma20 < ma60:
        trend = "역배열 (하락)"
    else:
        trend = "혼조 / 횡보"

    if rsi14 >= 70:
        rsi_status = "과매수 주의"
    elif rsi14 <= 30:
        rsi_status = "과매도 주시"
    else:
        rsi_status = "중립"

    warnings = []
    if rsi14 >= 75:
        warnings.append("RSI 75 이상 단기 과열")
    if price < ma60 and ma20 < ma60:
        warnings.append("중기 하락 추세(역배열)")
    risk_signal = "CAUTION (주의)" if warnings else "PASS (양호)"

    return df, {
        "ma20": ma20,
        "ma60": ma60,
        "rsi14": rsi14,
        "rsi_status": rsi_status,
        "atr14": atr14,
        "trend": trend,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "rec_qty": rec_qty,
        "rec_invest": rec_invest,
        "expected_stop_loss_amt": expected_stop_loss_amt,
        "risk_signal": risk_signal,
        "warnings": warnings,
    }


def calculate_tech_score(tech: dict, tv_summary: dict):
    score = 50
    if "정배열" in tech.get("trend", ""):
        score += 15
    elif "역배열" in tech.get("trend", ""):
        score -= 15

    rsi = tech.get("rsi14", 50.0)
    if 40 <= rsi <= 65:
        score += 10
    elif rsi >= 75:
        score -= 15
    elif rsi <= 30:
        score += 5

    tv_s = (tv_summary or {}).get("all_score")
    if isinstance(tv_s, (int, float)):
        score += int(tv_s * 25)
    return max(0, min(100, score))


def extract_score(text: str, keyword: str, default: int = 50):
    match = re.search(rf"{keyword}\s*[:：]?\s*(\d{{1,3}})", text or "")
    if match:
        return max(0, min(100, int(match.group(1))))
    return default


def get_grade(score: int):
    if score >= 85:
        return "S (매우 우수)"
    elif score >= 70:
        return "A (양호)"
    elif score >= 55:
        return "B (보통)"
    elif score >= 40:
        return "C (주의)"
    return "D (위험)"
