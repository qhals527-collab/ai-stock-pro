import re
import io
import zipfile
import requests
import yfinance as yf
import pandas as pd
import streamlit as st
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import quote
from indicators import calculate_technicals, fmt_price


def resolve_ticker(user_input: str):
    q = user_input.strip()
    if q.upper().endswith((".KS", ".KQ")):
        return q.upper(), q.upper()

    try:
        url = "https://ac.stock.naver.com/ac"
        params = {"q": q, "target": "stock"}
        headers = {"User-Agent": "Mozilla/5.0"}
        res = requests.get(url, params=params, headers=headers, timeout=5)
        items = res.json().get("items", [])

        if items:
            top = items[0]
            code = top.get("code", "")
            name = top.get("name", q)
            market = top.get("typeCode", "")
            nation = top.get("nationCode", "")

            if nation == "KOR":
                if "KOSPI" in market:
                    return f"{code}.KS", name
                elif "KOSDAQ" in market:
                    return f"{code}.KQ", name
            elif code:
                return code, name
    except Exception:
        pass

    return q.upper(), q.upper()


def fetch_kr_per_pbr(ticker: str):
    if not ticker.upper().endswith((".KS", ".KQ")):
        return None, None
    code = ticker.split(".")[0]
    try:
        url = f"https://m.stock.naver.com/api/stock/{code}/integration"
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        data = res.json()
        per, pbr = None, None
        for item in data.get("totalInfos", []):
            item_code = str(item.get("code", "")).lower()
            val_str = str(item.get("value", ""))
            num_match = re.search(r"-?[\d,]+\.?\d*", val_str)
            if not num_match:
                continue
            num_val = float(num_match.group(0).replace(",", ""))
            if item_code == "per":
                per = num_val
            elif item_code == "pbr":
                pbr = num_val
        return per, pbr
    except Exception:
        return None, None


def get_tradingview_symbol(ticker: str, info: dict):
    t = ticker.upper()
    if t.endswith((".KS", ".KQ")):
        code = t.split(".")[0]
        return f"KRX:{code}", "korea"

    exch = (info.get("exchange") or "").upper() if info else ""
    if exch in ("NMS", "NGM", "NCM", "NAS", "NASDAQ"):
        return f"NASDAQ:{t}", "america"
    elif exch in ("NYQ", "NYSE"):
        return f"NYSE:{t}", "america"
    elif exch in ("PCX", "ASE", "BTS", "AMEX"):
        return f"AMEX:{t}", "america"
    return f"NASDAQ:{t}", "america"


def score_to_tv_label(score):
    if score is None:
        return "데이터 없음"
    if score >= 0.5:
        return "강력 매수"
    elif score >= 0.1:
        return "매수"
    elif score > -0.1:
        return "중립"
    elif score > -0.5:
        return "매도"
    else:
        return "강력 매도"


def fetch_tradingview_summary(tv_symbol: str, market: str):
    try:
        url = f"https://scanner.tradingview.com/{market}/scan"
        payload = {
            "symbols": {"tickers": [tv_symbol], "query": {"types": []}},
            "columns": [
                "Recommend.All",
                "Recommend.MA",
                "Recommend.Other",
                "price_earnings_ttm",
                "price_book_ratio",
            ]
        }
        res = requests.post(url, json=payload, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        data = res.json().get("data", [])
        if data and len(data[0].get("d", [])) >= 3:
            d = data[0]["d"]
            return {
                "status": "성공",
                "all_score": d[0],
                "all_label": score_to_tv_label(d[0]),
                "ma_label": score_to_tv_label(d[1]),
                "osc_label": score_to_tv_label(d[2]),
                "tv_per": d[3] if len(d) > 3 else None,
                "tv_pbr": d[4] if len(d) > 4 else None,
            }
    except Exception:
        pass
    return {
        "status": "조회 불가",
        "all_score": None,
        "all_label": "조회 불가",
        "ma_label": "-",
        "osc_label": "-",
        "tv_per": None,
        "tv_pbr": None,
    }


def fetch_latest_news(keyword: str, limit: int = 5):
    news_list = []
    try:
        encoded_q = quote(f"{keyword} 주가 OR 실적 OR 전망")
        rss_url = f"https://news.google.com/rss/search?q={encoded_q}&hl=ko&gl=KR&ceid=KR:ko"
        res = requests.get(rss_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        root = ET.fromstring(res.content)

        for item in root.findall(".//item")[:limit]:
            title = item.findtext("title", "").strip()
            link = item.findtext("link", "").strip()
            pub_date = item.findtext("pubDate", "").strip()
            short_date = " ".join(pub_date.split()[:4]) if pub_date else ""
            if title:
                news_list.append({"title": title, "link": link, "date": short_date})
    except Exception:
        pass
    return news_list


@st.cache_data(ttl=86400, show_spinner=False)
def load_dart_corp_map(dart_key: str):
    corp_map = {}
    try:
        url = f"https://opendart.fss.or.kr/api/corpCode.xml?crtfc_key={dart_key}"
        res = requests.get(url, timeout=15)
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            xml_data = zf.read("CORPCODE.xml")
            root = ET.fromstring(xml_data)
            for child in root.findall("list"):
                stock_code = (child.findtext("stock_code") or "").strip()
                corp_code = (child.findtext("corp_code") or "").strip()
                if stock_code and corp_code:
                    corp_map[stock_code] = corp_code
    except Exception:
        pass
    return corp_map


def fetch_dart_disclosures(dart_key: str, ticker: str, limit: int = 8):
    if not dart_key:
        return [], "DART API 키 미입력"
    if not ticker.upper().endswith((".KS", ".KQ")):
        return [], "해외 종목 (DART 대상 아님)"

    stock_code = ticker.split(".")[0]
    corp_map = load_dart_corp_map(dart_key)
    corp_code = corp_map.get(stock_code)
    if not corp_code:
        return [], "DART 고유번호를 찾을 수 없음 (API 키 확인 필요)"

    try:
        bgn_de = (datetime.now() - timedelta(days=90)).strftime("%Y%m%d")
        url = "https://opendart.fss.or.kr/api/list.json"
        params = {"crtfc_key": dart_key, "corp_code": corp_code, "bgn_de": bgn_de, "page_count": limit}
        res = requests.get(url, params=params, timeout=10).json()
        if res.get("status") != "000":
            return [], res.get("message", "최근 3개월 공시 없음")

        disclosures = []
        for item in res.get("list", [])[:limit]:
            rcept_no = item.get("rcept_no", "")
            rcept_dt = item.get("rcept_dt", "")
            formatted_dt = f"{rcept_dt[:4]}-{rcept_dt[4:6]}-{rcept_dt[6:]}" if len(rcept_dt) == 8 else rcept_dt
            disclosures.append({
                "title": item.get("report_nm", "").strip(),
                "date": formatted_dt,
                "submitter": item.get("flr_nm", "").strip(),
                "link": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
            })
        return disclosures, "성공"
    except Exception as e:
        return [], f"공시 조회 오류: {e}"


def scan_favorites(fav_list):
    rows = []
    for name in fav_list:
        try:
            ticker, matched = resolve_ticker(name)
            hist = yf.Ticker(ticker).history(period="6mo")
            if hist.empty or len(hist) < 2:
                continue
            price = float(hist["Close"].iloc[-1])
            prev = float(hist["Close"].iloc[-2])
            chg = ((price - prev) / prev) * 100
            cur = "KRW" if ticker.upper().endswith((".KS", ".KQ")) else "USD"

            _, tech = calculate_technicals(hist, 1000000, 2.0)
            tv_sym, tv_mkt = get_tradingview_symbol(ticker, {})
            tv = fetch_tradingview_summary(tv_sym, tv_mkt)

            rows.append({
                "종목명": matched,
                "티커": ticker,
                "현재가": f"{fmt_price(price, cur)} {cur}",
                "등락률": f"{chg:+.2f}%",
                "RSI(14)": round(tech["rsi14"], 1),
                "추세": tech["trend"],
                "트레이딩뷰": tv["all_label"],
            })
        except Exception:
            continue
    return pd.DataFrame(rows)
