import json
import pandas as pd
import yfinance as yf
import streamlit as st
import streamlit.components.v1 as components

import storage
from indicators import calculate_technicals, fmt_price
from data_fetcher import (
    resolve_ticker,
    fetch_kr_per_pbr,
    get_tradingview_symbol,
    fetch_tradingview_summary,
    fetch_latest_news,
    fetch_dart_disclosures,
    scan_favorites,
)
from agents import run_deliberation, run_followup_chat

st.set_page_config(page_title="AI 주식 투자심의위원회", layout="wide")

# --- 클라우드 배포용 비밀번호 잠금 (APP_PASSWORD 설정 시 활성화) ---
app_password = storage.get_secret("APP_PASSWORD")
if app_password:
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if not st.session_state["authenticated"]:
        st.title("🔒 AI 주식 투자심의위원회")
        st.caption("개인 전용 투자 대시보드입니다. 비밀번호를 입력해 주세요.")
        pw_input = st.text_input("비밀번호", type="password")
        if st.button("로그인", type="primary"):
            if pw_input == app_password:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("비밀번호가 올바르지 않습니다.")
        st.stop()

st.title("⚖️ AI 주식 투자심의위원회 (TradingAgents Pro)")

# --- 세션 상태 초기화 ---
if "gemini_session_tokens" not in st.session_state:
    st.session_state["gemini_session_tokens"] = 0
if "analysis_result" not in st.session_state:
    st.session_state["analysis_result"] = None
if "chat_messages" not in st.session_state:
    st.session_state["chat_messages"] = []
if "favorites" not in st.session_state:
    st.session_state["favorites"] = storage.load_favorites()
if "saved_keys" not in st.session_state:
    st.session_state["saved_keys"] = storage.load_keys()
if "history" not in st.session_state:
    st.session_state["history"] = storage.load_history()
if "query_input" not in st.session_state:
    st.session_state["query_input"] = "삼성전자"
if "scanner_df" not in st.session_state:
    st.session_state["scanner_df"] = None


def select_favorite(name: str):
    st.session_state["query_input"] = name


def add_favorite():
    item = st.session_state["query_input"].strip()
    if item and item not in st.session_state["favorites"]:
        st.session_state["favorites"].append(item)
        storage.save_favorites(st.session_state["favorites"])


def remove_favorite(name: str):
    if name in st.session_state["favorites"]:
        st.session_state["favorites"].remove(name)
        storage.save_favorites(st.session_state["favorites"])


def render_tradingview_chart(tv_symbol: str, df_calc: pd.DataFrame = None, height: int = 460):
    if tv_symbol.startswith("KRX:") and df_calc is not None:
        candles, ma20_data, ma60_data = [], [], []
        for idx, row in df_calc.iterrows():
            t = idx.strftime("%Y-%m-%d")
            if pd.notna(row["Open"]) and pd.notna(row["Close"]):
                candles.append({
                    "time": t,
                    "open": round(float(row["Open"])),
                    "high": round(float(row["High"])),
                    "low": round(float(row["Low"])),
                    "close": round(float(row["Close"])),
                })
            if pd.notna(row.get("MA20")):
                ma20_data.append({"time": t, "value": round(float(row["MA20"]))})
            if pd.notna(row.get("MA60")):
                ma60_data.append({"time": t, "value": round(float(row["MA60"]))})

        html_code = f"""
        <div id="tv-chart" style="width:100%; height:{height}px;"></div>
        <script src="https://unpkg.com/lightweight-charts@4.1.1/dist/lightweight-charts.standalone.production.js"></script>
        <script>
          const container = document.getElementById('tv-chart');
          const chart = LightweightCharts.createChart(container, {{
            width: container.clientWidth,
            height: {height},
            layout: {{ background: {{ color: '#131722' }}, textColor: '#d1d4dc' }},
            grid: {{ vertLines: {{ color: '#1e222d' }}, horzLines: {{ color: '#1e222d' }} }},
            crosshair: {{ mode: LightweightCharts.CrosshairMode.Normal }},
            rightPriceScale: {{ borderColor: '#2B2B43' }},
            timeScale: {{ borderColor: '#2B2B43' }},
          }});
          const candleSeries = chart.addCandlestickSeries({{
            upColor: '#ef5350', downColor: '#2962ff', borderVisible: false,
            wickUpColor: '#ef5350', wickDownColor: '#2962ff',
            priceFormat: {{ type: 'price', precision: 0, minMove: 1 }}
          }});
          candleSeries.setData({json.dumps(candles)});
          const ma20 = chart.addLineSeries({{ color: '#f59e0b', lineWidth: 1.5, title: 'MA20', priceFormat: {{ type: 'price', precision: 0, minMove: 1 }} }});
          ma20.setData({json.dumps(ma20_data)});
          const ma60 = chart.addLineSeries({{ color: '#a855f7', lineWidth: 1.5, title: 'MA60', priceFormat: {{ type: 'price', precision: 0, minMove: 1 }} }});
          ma60.setData({json.dumps(ma60_data)});
          chart.timeScale().fitContent();
          window.addEventListener('resize', () => chart.applyOptions({{ width: container.clientWidth }}));
        </script>
        """
        components.html(html_code, height=height + 10)
        st.caption(f"💡 빨강=상승 · 파랑=하락 · 노랑=20일선 · 보라=60일선 | [트레이딩뷰에서 크게 보기](https://kr.tradingview.com/chart/?symbol={tv_symbol})")
        return

    if tv_symbol.startswith("KRX:") and df_calc is None:
        st.info(f"🗂️ 저장된 과거 기록을 보고 있습니다. [트레이딩뷰에서 최신 차트 열기](https://kr.tradingview.com/chart/?symbol={tv_symbol})")
        return

    html_code = f"""
    <div class="tradingview-widget-container" style="height:{height}px;width:100%">
      <div class="tradingview-widget-container__widget" style="height:100%;width:100%"></div>
      <script type="text/javascript" src="https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js" async>
      {{
        "autosize": true,
        "symbol": "{tv_symbol}",
        "interval": "D",
        "timezone": "Asia/Seoul",
        "theme": "dark",
        "style": "1",
        "locale": "kr",
        "allow_symbol_change": true,
        "calendar": false,
        "studies": ["STD;MA%Ribbon", "STD;RSI"],
        "support_host": "https://www.tradingview.com"
      }}
      </script>
    </div>
    """
    components.html(html_code, height=height + 10)


# ================= 왼쪽 사이드바 =================
with st.sidebar:
    keys_ready = bool(st.session_state["saved_keys"].get("gemini") and st.session_state["saved_keys"].get("groq"))
    with st.expander("🔑 API 키 설정", expanded=not keys_ready):
        gemini_key = st.text_input("Gemini API 키", value=st.session_state["saved_keys"].get("gemini", ""), type="password")
        groq_key = st.text_input("Groq API 키", value=st.session_state["saved_keys"].get("groq", ""), type="password")
        dart_key = st.text_input("OpenDART API 키 (선택·국내공시)", value=st.session_state["saved_keys"].get("dart", ""), type="password")
        if st.button("💾 API 키 저장 (keys.json)", use_container_width=True):
            storage.save_keys(gemini_key, groq_key, dart_key)
            st.session_state["saved_keys"] = {"gemini": gemini_key, "groq": groq_key, "dart": dart_key}
            st.success("저장 완료! 다음부터는 자동 입력됩니다.")

    st.divider()
    st.header("⭐ 즐겨찾기 종목")
    if st.session_state["favorites"]:
        for idx, fav in enumerate(st.session_state["favorites"]):
            fc1, fc2 = st.columns([4, 1])
            fc1.button(f"📌 {fav}", key=f"fav_sel_{idx}_{fav}", use_container_width=True, on_click=select_favorite, args=(fav,))
            fc2.button("✕", key=f"fav_del_{idx}_{fav}", use_container_width=True, on_click=remove_favorite, args=(fav,))
    else:
        st.caption("등록된 즐겨찾기가 없습니다.")

    st.divider()
    st.header("🔍 종목 분석 설정")
    query = st.text_input("종목명 또는 티커 입력", key="query_input", help="한글 종목명 또는 티커(NVDA, SCHD 등)")
    st.button("⭐ 현재 종목 즐겨찾기 추가", on_click=add_favorite, use_container_width=True)

    analysis_mode = st.radio(
        "🎛️ 심의 모드 선택",
        ["⚡ 빠른 요약 (3회 호출)", "🔬 정밀 심의 (5단계 · 7회 호출)"],
        index=0,
    )

    with st.expander("🧩 모듈 ON / OFF 설정", expanded=False):
        use_tv = st.checkbox("트레이딩뷰 기술적 신호 사용", value=True)
        use_dart = st.checkbox("DART 전자공시 수집 (국내)", value=True)
        use_news = st.checkbox("Google 최신 뉴스 수집", value=True)

    st.divider()
    st.header("💼 내 보유 현황 (선택)")
    my_avg_price = st.number_input("내 평단가 (미보유 시 0)", min_value=0.0, value=0.0, step=1000.0)
    my_qty = st.number_input("보유 수량 (주)", min_value=0, value=0, step=1)

    st.divider()
    st.header("🛡️ 리스크 관리 (포지션 계산)")
    budget = st.number_input("종목 투자 예산 (종목 통화 기준)", min_value=100, value=1000000, step=100000)
    risk_pct = st.slider("1회 허용 손실률 (%)", min_value=0.5, max_value=5.0, value=2.0, step=0.5)

    run_btn = st.button("🚀 AI 심의 시작", type="primary", use_container_width=True)

    st.divider()
    with st.expander("📡 API 토큰 사용량", expanded=False):
        res_tmp = st.session_state.get("analysis_result")
        st.metric("Gemini 세션 누적 토큰", f"{st.session_state['gemini_session_tokens']:,}")
        if res_tmp:
            st.caption(f"최근 분석: Gemini {res_tmp.get('gemini_run_tokens', 0):,} / Groq {res_tmp.get('groq_run_tokens', 0):,}")
            st.caption(f"Groq 일일 잔여 요청: {res_tmp.get('groq_rem_req', '-')} / {res_tmp.get('groq_lim_req', '')}")

# ================= 0. 상단 유틸리티 (1초 스캐너 & 과거 심의 기록) =================
top_c1, top_c2 = st.columns(2)

with top_c1:
    with st.expander("⚡ 즐겨찾기 1초 스캐너 (토큰 0원)", expanded=False):
        if st.button("🔄 즐겨찾기 일괄 스캔", use_container_width=True):
            with st.spinner("즐겨찾기 시세와 트레이딩뷰 신호를 불러오는 중..."):
                st.session_state["scanner_df"] = scan_favorites(st.session_state["favorites"])
        if st.session_state["scanner_df"] is not None and not st.session_state["scanner_df"].empty:
            st.dataframe(st.session_state["scanner_df"], use_container_width=True, hide_index=True)
        else:
            st.caption("버튼을 누르면 즐겨찾기 종목의 현재가·등락률·RSI·트레이딩뷰 의견을 한눈에 봅니다.")

with top_c2:
    hist_list = st.session_state["history"]
    with st.expander(f"🗂️ 과거 심의 기록 ({len(hist_list)}건 · 토큰 0원)", expanded=False):
        if hist_list:
            options = {
                f"[{h['timestamp']}] {h['display_name']} — {h.get('scores', {}).get('total', '-')}점 ({'정밀' if h.get('is_deep') else '빠른'})": h
                for h in hist_list
            }
            selected_label = st.selectbox("기록 선택", list(options.keys()), label_visibility="collapsed")
            hc1, hc2 = st.columns([3, 1])
            if hc1.button("📂 이 기록 불러오기", use_container_width=True):
                st.session_state["analysis_result"] = options[selected_label]
                st.session_state["chat_messages"] = []
                st.rerun()
            if hc2.button("🗑️ 삭제", use_container_width=True):
                st.session_state["history"] = storage.delete_history_entry(options[selected_label]["id"])
                st.rerun()
        else:
            st.caption("아직 저장된 심의 기록이 없습니다. 분석을 실행하면 history.json에 자동 저장됩니다.")

# ================= 1. AI 심의 실행 =================
if run_btn:
    if not gemini_key or not groq_key:
        st.error("왼쪽 사이드바의 '🔑 API 키 설정'에서 Gemini와 Groq API 키를 입력하고 저장해 주세요.")
        st.stop()

    is_deep = "정밀" in analysis_mode
    with st.status(f"🤖 '{query}' {'정밀 5단계' if is_deep else '빠른 요약'} 심의 진행 중...", expanded=True) as status:
        st.write("📡 주가 · 기술적 지표 · 외부 데이터 수집 중...")
        ticker, matched_name = resolve_ticker(query)
        stock = yf.Ticker(ticker)
        hist_1y = stock.history(period="1y")
        info = stock.info

        if hist_1y.empty:
            status.update(label="종목 데이터를 찾을 수 없습니다.", state="error")
            st.error(f"'{query}' (변환된 티커: {ticker}) 데이터를 찾을 수 없습니다.")
            st.stop()

        display_name = matched_name if matched_name != ticker else info.get("shortName", ticker)
        df_calc, tech = calculate_technicals(hist_1y, budget, risk_pct)
        tv_symbol, tv_market = get_tradingview_symbol(ticker, info)
        tv_summary = fetch_tradingview_summary(tv_symbol, tv_market) if use_tv else {
            "status": "미사용", "all_score": None, "all_label": "미사용", "ma_label": "-", "osc_label": "-", "tv_per": None, "tv_pbr": None
        }

        price = float(df_calc["Close"].iloc[-1])
        prev_price = float(df_calc["Close"].iloc[-2]) if len(df_calc) > 1 else price
        change_pct = ((price - prev_price) / prev_price) * 100

        # PER / PBR 수집
        per, pbr = None, None
        if ticker.upper().endswith((".KS", ".KQ")):
            per, pbr = fetch_kr_per_pbr(ticker)
        if per is None and tv_summary.get("tv_per") is not None:
            per = tv_summary["tv_per"]
        if pbr is None and tv_summary.get("tv_pbr") is not None:
            pbr = tv_summary["tv_pbr"]
        if per is None:
            per = info.get("trailingPE", "N/A")
        if pbr is None:
            pbr = info.get("priceToBook", "N/A")
        currency = info.get("currency", "")

        p_str = fmt_price(price, currency)
        high_str = fmt_price(df_calc["High"].max(), currency)
        low_str = fmt_price(df_calc["Low"].min(), currency)
        ma20_str = fmt_price(tech["ma20"], currency)
        ma60_str = fmt_price(tech["ma60"], currency)
        atr_str = fmt_price(tech["atr14"], currency)
        sl_str = fmt_price(tech["stop_loss"], currency)
        tp_str = fmt_price(tech["take_profit"], currency)
        inv_str = fmt_price(tech["rec_invest"], currency)
        loss_str = fmt_price(tech["expected_stop_loss_amt"], currency)

        holding_text = "미보유 (신규 진입 검토)"
        holding_info = None
        if my_avg_price > 0:
            pnl_pct = ((price - my_avg_price) / my_avg_price) * 100
            pnl_amt = (price - my_avg_price) * my_qty if my_qty > 0 else 0
            holding_info = {"avg": my_avg_price, "qty": my_qty, "pnl_pct": pnl_pct, "pnl_amt": pnl_amt}
            avg_str = fmt_price(my_avg_price, currency)
            holding_text = f"보유 중 (평단가 {avg_str} {currency}, 보유수량 {my_qty}주, 현재 수익률 {pnl_pct:+.2f}%, 평가손익 {pnl_amt:+,.0f} {currency})"
            strategy_instruction = f"사용자는 이미 평단가 {avg_str} {currency}에 보유 중이다. 신규 매수 대신 **추가 매수(물타기) 여부, 손절/익절 라인, 비중 축소 전략**을 구체적 가격으로 제시하라."
        else:
            strategy_instruction = f"사용자는 미보유 상태다. 예산({budget:,.0f} {currency})과 권장 수량({tech['rec_qty']}주)을 기준으로 **1차/2차 분할 진입 가격대와 비중**을 구체적으로 제시하라."

        news_items = fetch_latest_news(display_name, limit=5) if use_news else []
        dart_items, dart_status = fetch_dart_disclosures(dart_key, ticker, limit=8) if use_dart else ([], "DART 모듈 OFF")
        news_text = "\n".join([f"  - {n['title']} ({n['date']})" for n in news_items]) if news_items else "  - 최신 뉴스 없음"
        dart_text = "\n".join([f"  - [{d['date']}] {d['title']} (제출: {d['submitter']})" for d in dart_items]) if dart_items else f"  - {dart_status}"

        stock_summary = f"""
        - 종목명: {display_name} ({ticker} / TradingView: {tv_symbol})
        - 현재가: {p_str} {currency} (전일 대비 {change_pct:+.2f}%)
        - 내 보유 현황: {holding_text}
        - 최근 1년 최고가: {high_str} / 최저가: {low_str} {currency}
        - PER: {per}, PBR: {pbr}, 섹터: {info.get('sector', '정보 없음')}
        - [트레이딩뷰 기술적 종합 의견]
          · 종합: {tv_summary['all_label']} (점수: {tv_summary['all_score']}) / 이평: {tv_summary['ma_label']} / 오실레이터: {tv_summary['osc_label']}
        - [파이썬 계산 기술적 지표]
          · 20일선 {ma20_str} / 60일선 {ma60_str} {currency} ({tech['trend']})
          · RSI(14): {tech['rsi14']:.1f} ({tech['rsi_status']}) / ATR(14): {atr_str} {currency}
          · 위험 점검: {tech['risk_signal']} ({', '.join(tech['warnings']) if tech['warnings'] else '특이 경고 없음'})
        - [파이썬 계산 리스크 관리 (예산 {budget:,.0f} {currency}, 허용손실 {risk_pct}%)]
          · 손절가: {sl_str} {currency} / 1차 목표가(1:2): {tp_str} {currency}
          · 권장 수량: {tech['rec_qty']}주 (예상 투입금 {inv_str} {currency}, 손절 시 예상 손실금 약 {loss_str} {currency})
        - [최근 3개월 DART 전자공시]
{dart_text}
        - [최신 관련 뉴스]
{news_text}
        """

        try:
            ai_out = run_deliberation(
                gemini_key=gemini_key,
                groq_key=groq_key,
                stock_summary=stock_summary,
                tech=tech,
                tv_summary=tv_summary,
                strategy_instruction=strategy_instruction,
                currency=currency,
                is_deep=is_deep,
                status_cb=st.write,
            )
        except Exception as e:
            status.update(label="API 호출 중 오류가 발생했습니다.", state="error")
            st.error(f"AI 호출 오류: {e}\n\n잠시 후 다시 시도하시거나 '⚡ 빠른 요약' 모드로 실행해 보세요.")
            st.stop()

        status.update(label=f"✅ '{display_name}' 심의 완료 및 기록 저장!", state="complete", expanded=False)

    t_stats = ai_out["t_stats"]
    st.session_state["gemini_session_tokens"] += t_stats["gemini"]

    result_payload = {
        "is_deep": is_deep,
        "display_name": display_name,
        "ticker": ticker,
        "tv_symbol": tv_symbol,
        "tv_summary": tv_summary,
        "price": price,
        "change_pct": change_pct,
        "per": per,
        "pbr": pbr,
        "currency": currency,
        "holding_info": holding_info,
        "df_calc": df_calc,
        "tech": tech,
        "scores": ai_out["scores"],
        "news_items": news_items,
        "dart_items": dart_items,
        "dart_status": dart_status,
        "stock_summary": stock_summary,
        "analyst_res": ai_out["analyst_res"],
        "bull_r1": ai_out["bull_r1"],
        "bear_r1": ai_out["bear_r1"],
        "bull_r2": ai_out["bull_r2"],
        "bear_r2": ai_out["bear_r2"],
        "leader_res": ai_out["leader_res"],
        "risk_res": ai_out["risk_res"],
        "gemini_run_tokens": t_stats["gemini"],
        "groq_run_tokens": t_stats["groq"],
        "groq_rem_req": t_stats["rem_req"],
        "groq_lim_req": t_stats["lim_req"],
    }

    st.session_state["analysis_result"] = result_payload
    st.session_state["history"] = storage.save_history_entry(result_payload)
    st.session_state["chat_messages"] = []

# ================= 2. 분석 결과 화면 표시 =================
res = st.session_state["analysis_result"]
if res:
    tech = res["tech"]
    tv = res["tv_summary"]
    sc = res["scores"]
    cur = res["currency"]

    title_suffix = f" (기록 시점: {res['timestamp']})" if res.get("timestamp") else ""
    st.subheader(f"📊 {res['display_name']} ({res['ticker']}){title_suffix}")

    st.markdown(f"### 🏆 AI 종합 투자 점수: **{sc['total']}점 / 100점** &nbsp; `등급: {sc['grade']}`")
    st.progress(sc["total"] / 100)
    s1, s2, s3 = st.columns(3)
    s1.metric("📈 기술적 점수 (30%)", f"{sc['tech']}점")
    s2.metric("⚖️ AI 심의 점수 (40%)", f"{sc['ai']}점")
    s3.metric("🛡️ 리스크 안전도 (30%)", f"{sc['risk']}점")

    hi = res.get("holding_info")
    if hi:
        st.info(
            f"💼 **내 보유 현황:** 평단가 `{fmt_price(hi['avg'], cur)} {cur}` · "
            f"수량 `{hi['qty']}주` · 수익률 **`{hi['pnl_pct']:+.2f}%`**"
            + (f" (평가손익 `{hi['pnl_amt']:+,.0f} {cur}`)" if hi["qty"] > 0 else "")
        )

    st.divider()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("현재가", f"{fmt_price(res['price'], cur)} {cur}", f"{res['change_pct']:+.2f}%")
    c2.metric(
        "PER / PBR",
        f"{res['per']:.2f}" if isinstance(res["per"], (int, float)) else str(res["per"]),
        f"PBR: {res['pbr']:.2f}" if isinstance(res["pbr"], (int, float)) else f"PBR: {res['pbr']}"
    )
    c3.metric("트레이딩뷰 종합 의견", tv["all_label"], f"이평: {tv['ma_label']} · 오실: {tv['osc_label']}")
    c4.metric("위험 점검", tech["risk_signal"], tech["trend"])

    render_tradingview_chart(res["tv_symbol"], res.get("df_calc"), height=460)

    st.markdown("#### 📐 파이썬 자동 계산 (기술적 지표 · 리스크 관리)")
    t1, t2, t3, t4 = st.columns(4)
    t1.metric("RSI (14일)", f"{tech['rsi14']:.1f}", tech["rsi_status"])
    t2.metric("권장 손절가 (-1.5 ATR)", f"{fmt_price(tech['stop_loss'], cur)} {cur}")
    t3.metric("1차 목표가 (+3.0 ATR)", f"{fmt_price(tech['take_profit'], cur)} {cur}", "손익비 1:2")
    t4.metric("권장 매수 수량", f"{tech['rec_qty']} 주", f"약 {fmt_price(tech['rec_invest'], cur)} {cur}")

    if tech.get("warnings"):
        st.warning("⚠️ **주의 신호 감지:** " + " / ".join(tech["warnings"]))

    d_col, n_col = st.columns(2)
    with d_col:
        with st.expander(f"🏛️ 최근 3개월 DART 전자공시 ({len(res.get('dart_items', []))}건)", expanded=False):
            if res.get("dart_items"):
                for d in res["dart_items"]:
                    st.markdown(f"- `[{d['date']}]` [{d['title']}]({d['link']})")
            else:
                st.caption(res.get("dart_status", ""))
    with n_col:
        with st.expander(f"📰 AI 분석에 반영된 최신 뉴스 ({len(res.get('news_items', []))}건)", expanded=False):
            if res.get("news_items"):
                for n in res["news_items"]:
                    st.markdown(f"- [{n['title']}]({n['link']}) `({n['date']})`")
            else:
                st.write("관련 최신 뉴스를 찾지 못했습니다.")

    st.divider()
    if res.get("is_deep"):
        st.markdown("### 🤖 트레이딩에이전트 5단계 정밀 심의 결과")
        with st.expander("📋 [1단계] 수석 애널리스트 객관적 브리핑", expanded=True):
            st.markdown(res["analyst_res"])

        tab_r1, tab_r2 = st.tabs(["⚔️ 1라운드: 초기 주장", "🔥 2라운드: 상호 반박"])
        with tab_r1:
            col_b1, col_s1 = st.columns(2)
            with col_b1:
                st.success("📈 **매수파 AI (1라운드 - Gemini)**")
                st.markdown(res["bull_r1"])
            with col_s1:
                st.error("📉 **비판파 AI (1라운드 - Groq)**")
                st.markdown(res["bear_r1"])
        with tab_r2:
            col_b2, col_s2 = st.columns(2)
            with col_b2:
                st.success("📈 **매수파 AI (2라운드 반박 - Gemini)**")
                st.markdown(res["bull_r2"])
            with col_s2:
                st.error("📉 **비판파 AI (2라운드 재반박 - Groq)**")
                st.markdown(res["bear_r2"])

        st.divider()
        col_lead, col_risk = st.columns(2)
        with col_lead:
            st.info("⚖️ **[4단계] 리더 AI 종합 판정**")
            st.markdown(res["leader_res"])
        with col_risk:
            st.warning("🛡️ **[5단계] 중립 리스크 매니저 최종 결재**")
            st.markdown(res["risk_res"])
    else:
        st.markdown("### ⚡ AI 빠른 요약 심의 결과")
        col_b1, col_s1 = st.columns(2)
        with col_b1:
            st.success("📈 **매수파 AI (Gemini)**")
            st.markdown(res["bull_r1"])
        with col_s1:
            st.error("📉 **비판파 AI (Groq)**")
            st.markdown(res["bear_r1"])
        st.divider()
        st.info("⚖️ **리더 AI & 중립 리스크 매니저 통합 판정**")
        st.markdown(res["leader_res"])

    # --- 3. 추가 질문 채팅 섹션 ---
    st.divider()
    st.subheader(f"💬 {res['display_name']} 추가 상담")
    for msg in st.session_state["chat_messages"]:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    user_q = st.chat_input("분할 매수 구간, 평단가 대응, 손절 기준 등 궁금한 점을 물어보세요.")
    if user_q:
        st.session_state["chat_messages"].append({"role": "user", "content": user_q})
        with st.chat_message("user"):
            st.markdown(user_q)

        with st.chat_message("assistant"):
            with st.spinner("답변 작성 중..."):
                try:
                    reply, used = run_followup_chat(gemini_key, res, st.session_state["chat_messages"])
                    st.session_state["gemini_session_tokens"] += used
                    st.markdown(reply)
                    st.session_state["chat_messages"].append({"role": "assistant", "content": reply})
                except Exception as e:
                    st.error(f"답변 생성 중 오류가 발생했습니다: {e}")
