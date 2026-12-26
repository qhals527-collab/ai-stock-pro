import time
from google import genai
from groq import Groq
from indicators import calculate_tech_score, extract_score, get_grade, fmt_price

GEMINI_MODEL = "gemini-3.5-flash-lite"
GROQ_MODEL = "openai/gpt-oss-120b"

FACT_RULE = """
[필수 작성 규칙]
- 반드시 아래 [종목 데이터]에 실제로 주어진 수치(현재가, RSI, 20/60일선, PER/PBR, 트레이딩뷰 신호, DART 공시명, 뉴스 제목)를 최소 1개 이상 직접 인용해 근거로 삼아라.
- 제공되지 않은 실적, 매출 수치, 목표주가, 뉴스를 절대 지어내지 마라. 데이터가 N/A이거나 없으면 "데이터 미제공"으로 명시하라.
- 원화(KRW) 가격은 소수점 없이 정수로 깔끔하게 표기하라. (예: 183,700원 또는 183,700 KRW)
- "글로벌 경기 불안", "장기 성장 기대" 같은 뻔한 일반론만 늘어놓지 말고 이 종목만의 구체적인 근거를 써라.
"""

SCORE_RUBRIC = """
[채점 기준표 (0~100점)]
- 80~100점: 추세·밸류에이션·공시/뉴스 모두 우호적, 즉각 매수 검토 구간
- 60~79점: 긍정 요인 우세하나 단기 과열 또는 일부 불확실성 존재 (분할 접근)
- 40~59점: 호재와 악재 혼재, 방향성 확인 필요 (관망)
- 0~39점: 하락 추세·악재 공시·고평가 등 리스크 과다 (진입 비추천)
"""


def _is_retryable_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(k in msg for k in ("429", "resource_exhausted", "503", "unavailable", "rate limit", "overloaded", "timeout"))


def call_gemini_safe(client, prompt: str, t_stats: dict, status_cb=None, max_retries: int = 3):
    for attempt in range(max_retries):
        try:
            resp = client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
            if resp.usage_metadata:
                t_stats["gemini"] += getattr(resp.usage_metadata, "total_token_count", 0) or 0
            return resp.text
        except Exception as e:
            if attempt < max_retries - 1 and _is_retryable_error(e):
                wait_sec = 8 * (attempt + 1)
                if status_cb:
                    status_cb(f"⏳ Gemini 일시적 한도/혼잡 감지 — {wait_sec}초 후 자동 재시도 ({attempt + 1}/{max_retries - 1})...")
                time.sleep(wait_sec)
            else:
                raise e


def call_groq_safe(client, prompt: str, t_stats: dict, status_cb=None, max_retries: int = 3):
    for attempt in range(max_retries):
        try:
            raw = client.chat.completions.with_raw_response.create(
                model=GROQ_MODEL, messages=[{"role": "user", "content": prompt}]
            )
            h = raw.headers
            t_stats["rem_req"] = h.get("x-ratelimit-remaining-requests", "확인 불가")
            t_stats["lim_req"] = h.get("x-ratelimit-limit-requests", "")
            t_stats["rem_tok"] = h.get("x-ratelimit-remaining-tokens", "확인 불가")
            t_stats["lim_tok"] = h.get("x-ratelimit-limit-tokens", "")
            parsed = raw.parse()
            if parsed.usage:
                t_stats["groq"] += parsed.usage.total_tokens or 0
            return parsed.choices[0].message.content
        except Exception as e:
            if attempt < max_retries - 1 and _is_retryable_error(e):
                wait_sec = 8 * (attempt + 1)
                if status_cb:
                    status_cb(f"⏳ Groq 일시적 한도/혼잡 감지 — {wait_sec}초 후 자동 재시도 ({attempt + 1}/{max_retries - 1})...")
                time.sleep(wait_sec)
            else:
                raise e


def run_deliberation(
    gemini_key: str,
    groq_key: str,
    stock_summary: str,
    tech: dict,
    tv_summary: dict,
    strategy_instruction: str,
    currency: str,
    is_deep: bool = False,
    status_cb=None,
):
    gemini_client = genai.Client(api_key=gemini_key)
    groq_client = Groq(api_key=groq_key)
    t_stats = {"gemini": 0, "groq": 0, "rem_req": "확인 불가", "lim_req": "", "rem_tok": "확인 불가", "lim_tok": ""}

    sl_str = fmt_price(tech["stop_loss"], currency)
    tp_str = fmt_price(tech["take_profit"], currency)
    loss_str = fmt_price(tech["expected_stop_loss_amt"], currency)

    analyst_res, bull_r2, bear_r2, risk_res = None, None, None, None

    if is_deep:
        if status_cb:
            status_cb("📋 [1/5] 수석 애널리스트 객관적 브리핑 작성 중...")
        analyst_res = call_gemini_safe(gemini_client, f"""
        너는 수석 주식 애널리스트야. 매수파와 비판파의 토론에 앞서 아래 데이터를 편향 없이 객관적으로 요약해 줘.
        {FACT_RULE}
        1) 차트/기술적 현황 (트레이딩뷰 신호, 20/60일선, RSI 수치 인용)
        2) 밸류에이션(PER/PBR) 및 DART 공시·뉴스 핵심 이슈
        3) 이번 토론에서 가장 중요하게 다뤄야 할 핵심 쟁점 2가지
        [종목 데이터]
        {stock_summary}
        """, t_stats, status_cb)

        if status_cb:
            status_cb("⚔️ [2/5] 1라운드 토론 진행 중 (매수파 vs 비판파)...")
        bull_r1 = call_gemini_safe(gemini_client, f"""
        너는 공격적인 매수파(강세론자) 애널리스트야. 아래 데이터와 브리핑을 바탕으로 이 종목을 매수해야 할 핵심 근거 3가지를 한국어 불릿으로 주장해 줘.
        {FACT_RULE}
        [종목 데이터]\n{stock_summary}\n[애널리스트 브리핑]\n{analyst_res}
        """, t_stats, status_cb)

        bear_r1 = call_groq_safe(groq_client, f"""
        너는 냉철하고 독한 비판파(약세론자) 애널리스트야. 아래 데이터와 브리핑을 바탕으로 이 종목을 매수하면 안 되는 리스크와 허점 3가지를 한국어 불릿으로 날카롭게 지적해 줘.
        {FACT_RULE}
        [종목 데이터]\n{stock_summary}\n[애널리스트 브리핑]\n{analyst_res}
        """, t_stats, status_cb)

        if status_cb:
            status_cb("🔥 [3/5] 2라운드 상호 반박 진행 중...")
        bull_r2 = call_gemini_safe(gemini_client, f"""
        너는 매수파 애널리스트야. [1라운드 주장]을 그대로 반복하지 말고, 아래 비판파 주장의 가장 약한 논리 1~2개를 직접 지목해 숫자와 팩트로 반박해 줘(3개 이내 불릿).
        {FACT_RULE}
        [비판파 1라운드 주장]\n{bear_r1}\n[종목 데이터]\n{stock_summary}
        """, t_stats, status_cb)

        bear_r2 = call_groq_safe(groq_client, f"""
        너는 비판파 애널리스트야. [1라운드 주장]을 그대로 반복하지 말고, 아래 매수파의 1~2라운드 낙관론 중 가장 허술한 논리 1~2개를 직접 지목해 숫자와 팩트로 재반박해 줘(3개 이내 불릿).
        {FACT_RULE}
        [매수파 1라운드]\n{bull_r1}\n[매수파 2라운드 반박]\n{bull_r2}\n[종목 데이터]\n{stock_summary}
        """, t_stats, status_cb)

        if status_cb:
            status_cb("⚖️ [4/5] 리더 AI 종합 판정 및 채점 중...")
        leader_res = call_gemini_safe(gemini_client, f"""
        너는 투자심의위원장(리더 AI)이야. 애널리스트 브리핑과 1~2라운드 토론을 종합해 최종 판정을 내려줘.
        {FACT_RULE}
        {SCORE_RUBRIC}
        반드시 첫 줄에 **[리더 의견: 매수 고려 / 관망 / 비추천]**을 굵게 쓰고,
        둘째 줄에 위 채점 기준표에 따라 **[AI점수: 0~100 숫자]**를 적어줘. (예: **[AI점수: 74]**)
        그 아래에 다음 3가지를 한국어로 깔끔하게 정리해 줘.
        1) 토론 승자 및 핵심 결론 (양측의 결정적 근거 비교)
        2) 실전 매매 전략 ({strategy_instruction})
        3) 핵심 체크포인트 3가지

        [종목·보유 현황]\n{stock_summary}
        [브리핑]\n{analyst_res}
        [1R] 매수:{bull_r1} / 비판:{bear_r1}
        [2R] 매수:{bull_r2} / 비판:{bear_r2}
        """, t_stats, status_cb)

        if status_cb:
            status_cb("🛡️ [5/5] 중립 리스크 매니저 최종 결재 및 안전도 채점 중...")
        risk_res = call_gemini_safe(gemini_client, f"""
        너는 트레이딩 팀의 **중립 성향 리스크 매니저(Neutral Risk Manager)**야.
        과도한 공포로 기회를 놓치지도, 무리한 진입으로 계좌를 위험에 빠뜨리지도 않는 균형 잡힌 최종 결재자야.
        {FACT_RULE}
        {SCORE_RUBRIC}
        반드시 첫 줄에 **[리스크 매니저 결재: 승인 (APPROVE) / 조건부 승인 (분할 진입) / 보류 (HOLD)]**를 굵게 쓰고,
        둘째 줄에 위 채점 기준표에 따라 **[안전도: 0~100 숫자]**를 적어줘. (예: **[안전도: 68]**)
        그 아래에 다음 3가지를 구체적인 숫자와 함께 정리해 줘.
        1) 균형 리스크 평가 (기회 요인 vs 하방 리스크)
        2) 실전 비중·대응 가이드 ({strategy_instruction})
        3) 필수 방어선: 손절가({sl_str} {currency}) 도달 시 예상 손실금(약 {loss_str} {currency})과 1차 목표가({tp_str} {currency}) 운용 원칙

        [종목 및 파이썬 리스크 지표]\n{stock_summary}
        [리더 AI 판정]\n{leader_res}
        """, t_stats, status_cb)

        ai_score = extract_score(leader_res, "AI점수", default=50)
        risk_score = extract_score(risk_res, "안전도", default=50)
    else:
        if status_cb:
            status_cb("⚔️ [1/2] 매수파(Gemini) vs 비판파(Groq) 핵심 토론 중...")
        bull_r1 = call_gemini_safe(gemini_client, f"""
        너는 매수파 애널리스트야. 아래 데이터를 바탕으로 매수해야 할 핵심 근거 3가지를 간결한 한국어 불릿으로 주장해 줘.
        {FACT_RULE}
        [종목 데이터]\n{stock_summary}
        """, t_stats, status_cb)

        bear_r1 = call_groq_safe(groq_client, f"""
        너는 냉철한 비판파 애널리스트야. 아래 데이터를 바탕으로 매수하면 안 되는 리스크 3가지를 날카로운 한국어 불릿으로 지적해 줘.
        {FACT_RULE}
        [종목 데이터]\n{stock_summary}
        """, t_stats, status_cb)

        if status_cb:
            status_cb("⚖️ [2/2] 리더 AI & 중립 리스크 매니저 통합 판정 중...")
        leader_res = call_gemini_safe(gemini_client, f"""
        너는 투자심의위원장 겸 중립 리스크 매니저야. 아래 데이터와 매수파/비판파 의견을 종합해 빠르게 최종 결론을 내려줘.
        {FACT_RULE}
        {SCORE_RUBRIC}
        반드시 첫 줄에 **[최종 의견: 매수 고려 / 관망 / 비추천]**과 **[리스크 결재: 승인 / 조건부 승인 / 보류]**를 굵게 쓰고,
        둘째 줄에 위 채점 기준표에 따라 **[AI점수: 0~100 숫자]** **[안전도: 0~100 숫자]**를 적어줘. (예: **[AI점수: 72] [안전도: 65]**)
        그 아래에 다음 3가지를 간결하게 정리해 줘.
        1) 핵심 결론
        2) 실전 대응 전략 ({strategy_instruction})
        3) 손절가({sl_str} {currency}, 손절 시 예상 손실금 약 {loss_str} {currency}) 및 목표가({tp_str} {currency}) 가이드

        [종목 데이터]\n{stock_summary}\n[매수파]\n{bull_r1}\n[비판파]\n{bear_r1}
        """, t_stats, status_cb)

        ai_score = extract_score(leader_res, "AI점수", default=50)
        risk_score = extract_score(leader_res, "안전도", default=50)

    tech_score = calculate_tech_score(tech, tv_summary)
    total_score = int(round(tech_score * 0.3 + ai_score * 0.4 + risk_score * 0.3))
    scores = {
        "total": total_score,
        "grade": get_grade(total_score),
        "tech": tech_score,
        "ai": ai_score,
        "risk": risk_score,
    }

    return {
        "analyst_res": analyst_res,
        "bull_r1": bull_r1,
        "bear_r1": bear_r1,
        "bull_r2": bull_r2,
        "bear_r2": bear_r2,
        "leader_res": leader_res,
        "risk_res": risk_res,
        "scores": scores,
        "t_stats": t_stats,
    }


def run_followup_chat(gemini_key: str, res: dict, chat_messages: list):
    gemini_client = genai.Client(api_key=gemini_key)
    t_stats = {"gemini": 0}
    history_text = "\n".join(
        [f"{'사용자' if m['role'] == 'user' else 'AI'}: {m['content']}" for m in chat_messages[-6:]]
    )
    chat_prompt = f"""
    너는 방금 {res['display_name']}({res['ticker']}) 심의를 마친 투자심의위원장 겸 리스크 매니저야.
    {FACT_RULE}
    아래 종목 데이터(내 보유 현황 포함), 최종 판정, 대화 기록을 바탕으로 현실적이고 구체적인 숫자를 들어 답변해 줘. (최종 투자 판단은 본인 책임임을 자연스럽게 덧붙여 줘.)

    [종목 데이터]\n{res['stock_summary']}
    [리더 판정]\n{res['leader_res']}
    [리스크 매니저 결재]\n{res.get('risk_res') or '통합 판정에 포함됨'}
    [대화 기록]\n{history_text}
    """
    reply = call_gemini_safe(gemini_client, chat_prompt, t_stats)
    return reply, t_stats["gemini"]
