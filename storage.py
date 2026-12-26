import os
import json
from datetime import datetime
import streamlit as st

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FAV_FILE = os.path.join(BASE_DIR, "favorites.json")
KEYS_FILE = os.path.join(BASE_DIR, "keys.json")
HISTORY_FILE = os.path.join(BASE_DIR, "history.json")
DEFAULT_FAVS = ["삼성전자", "SK하이닉스", "엔비디아", "SCHD"]


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_secret(key_name: str, default: str = "") -> str:
    """Streamlit Cloud Secrets 또는 로컬 환경에서 안전하게 비밀값 조회"""
    try:
        if key_name in st.secrets:
            return str(st.secrets[key_name]).strip()
    except Exception:
        pass
    return os.environ.get(key_name, default).strip()


def load_favorites():
    data = load_json(FAV_FILE, DEFAULT_FAVS.copy())
    return data if isinstance(data, list) else DEFAULT_FAVS.copy()


def save_favorites(fav_list):
    save_json(FAV_FILE, fav_list)


def load_keys():
    """Streamlit Secrets 우선, 없으면 로컬 keys.json 사용"""
    local_data = load_json(KEYS_FILE, {"gemini": "", "groq": "", "dart": ""})
    if not isinstance(local_data, dict):
        local_data = {"gemini": "", "groq": "", "dart": ""}

    return {
        "gemini": get_secret("GEMINI_API_KEY") or local_data.get("gemini", ""),
        "groq": get_secret("GROQ_API_KEY") or local_data.get("groq", ""),
        "dart": get_secret("DART_API_KEY") or local_data.get("dart", ""),
    }


def save_keys(gemini_key: str, groq_key: str, dart_key: str):
    save_json(KEYS_FILE, {"gemini": gemini_key, "groq": groq_key, "dart": dart_key})


def load_history():
    data = load_json(HISTORY_FILE, [])
    return data if isinstance(data, list) else []


def save_history_entry(res: dict, max_items: int = 50):
    """분석 결과 중 JSON 저장 가능한 항목만 추려 history.json에 최신순 저장"""
    history = load_history()
    entry = {
        "id": datetime.now().strftime("%Y%m%d_%H%M%S"),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "is_deep": res.get("is_deep", False),
        "display_name": res.get("display_name", ""),
        "ticker": res.get("ticker", ""),
        "tv_symbol": res.get("tv_symbol", ""),
        "tv_summary": res.get("tv_summary", {}),
        "price": res.get("price", 0),
        "change_pct": res.get("change_pct", 0),
        "per": res.get("per", "N/A"),
        "pbr": res.get("pbr", "N/A"),
        "currency": res.get("currency", ""),
        "holding_info": res.get("holding_info"),
        "tech": res.get("tech", {}),
        "scores": res.get("scores", {}),
        "news_items": res.get("news_items", []),
        "dart_items": res.get("dart_items", []),
        "dart_status": res.get("dart_status", ""),
        "stock_summary": res.get("stock_summary", ""),
        "analyst_res": res.get("analyst_res"),
        "bull_r1": res.get("bull_r1", ""),
        "bear_r1": res.get("bear_r1", ""),
        "bull_r2": res.get("bull_r2"),
        "bear_r2": res.get("bear_r2"),
        "leader_res": res.get("leader_res", ""),
        "risk_res": res.get("risk_res"),
        "gemini_run_tokens": res.get("gemini_run_tokens", 0),
        "groq_run_tokens": res.get("groq_run_tokens", 0),
        "groq_rem_req": res.get("groq_rem_req", "확인 불가"),
        "groq_lim_req": res.get("groq_lim_req", ""),
    }
    history.insert(0, entry)
    history = history[:max_items]
    save_json(HISTORY_FILE, history)
    return history


def delete_history_entry(entry_id: str):
    history = [h for h in load_history() if h.get("id") != entry_id]
    save_json(HISTORY_FILE, history)
    return history
