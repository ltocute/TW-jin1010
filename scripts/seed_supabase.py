#!/usr/bin/env python3
"""
台股版金十數據 (TW-Jin10) — 一次性 Supabase 測試資料寫入腳本
用途：使用 SUPABASE_SERVICE_ROLE_KEY 將 Phase 1 的 6 個連動指標、15 則快訊、
      8 筆台美財經日曆事件與 2 篇盤前／盤後深度報告寫入 Supabase。

執行方式：
  python scripts/seed_supabase.py

環境變數（自動讀取專案根目錄 .env.local 或系統環境變數）：
  - NEXT_PUBLIC_SUPABASE_URL（或 SUPABASE_URL）
  - SUPABASE_SERVICE_ROLE_KEY

無須額外安裝第三方套件，直接使用 Python 3.11+ 標準函式庫執行。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TW_TZ = timezone(timedelta(hours=8))


def load_dotenv_file(env_path: Path) -> None:
    """簡易讀取 .env.local / .env（不覆蓋已設定之系統環境變數）"""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def tw_iso(offset_days: int, hhmm: str) -> str:
    """產生以今日台灣時間 (UTC+8) 為基準偏移 offset_days 天的 ISO-8601 時間字串"""
    now_tw = datetime.now(TW_TZ)
    target_date = (now_tw + timedelta(days=offset_days)).strftime("%Y-%m-%d")
    return f"{target_date}T{hhmm}:00+08:00"


def build_seed_payload() -> dict[str, list[dict[str, Any]]]:
    updated_at = datetime.now(TW_TZ).isoformat(timespec="seconds")

    market_tickers = [
        {
            "symbol": "^TWII",
            "name": "加權指數",
            "price": 23185.42,
            "change_pct": 1.24,
            "updated_at": updated_at,
        },
        {
            "symbol": "TSM",
            "name": "台積電 ADR",
            "price": 204.85,
            "change_pct": 2.68,
            "updated_at": updated_at,
        },
        {
            "symbol": "^SOX",
            "name": "費城半導體",
            "price": 5248.60,
            "change_pct": 1.92,
            "updated_at": updated_at,
        },
        {
            "symbol": "NVDA",
            "name": "輝達 NVDA",
            "price": 142.30,
            "change_pct": 3.15,
            "updated_at": updated_at,
        },
        {
            "symbol": "TWD=X",
            "name": "美元兌台幣",
            "price": 32.415,
            "change_pct": -0.18,
            "updated_at": updated_at,
        },
        {
            "symbol": "^VIX",
            "name": "VIX 恐慌指數",
            "price": 13.82,
            "change_pct": -6.45,
            "updated_at": updated_at,
        },
    ]

    flash_news = [
        {
            "hash_id": "twjin10-mock-fn-01",
            "published_at": tw_iso(0, "12:32"),
            "title": "輝達 GB200 NVL72 機櫃出貨放量，美系雲端大廠追加明年首季訂單",
            "content": "供應鏈消息指出，北美四大雲端服務商（CSP）針對輝達（NVIDIA）GB200 NVL72 整機櫃系統啟動新一波拉貨，液冷散熱與伺服器代工組裝產線稼動率同步攀升至滿載水位。",
            "tw_impact": "歷史經驗顯示北美 CSP 資本支出上修與整機櫃放量，將直接帶動鴻海 (2317.TW)、廣達 (2382.TW) 及液冷散熱廠奇鋐 (3017.TW) 的出貨動能與市場資金關注度。",
            "importance": 5,
            "sentiment": "bullish",
            "tags": ["NVDA", "AI伺服器", "2317", "2382", "3017"],
            "category": "industry",
            "source_name": "全球供應鏈快訊",
            "source_url": "https://example.com/news/gb200-csp-orders",
            "slug": "nvidia-gb200-nvl72-csp-order-surge",
        },
        {
            "hash_id": "twjin10-mock-fn-02",
            "published_at": tw_iso(0, "12:18"),
            "title": "台股午盤：加權指數站穩 23,150 點之上，半導體與 BBU 族群領漲",
            "content": "台股早盤開高震盪後維持強勢格局，權值股台積電 (2330.TW) 盤中漲逾 1.8%，電池備援電力模組（BBU）與電源管理族群成交比重明顯放大，預估全場成交量約 4,150 億元。",
            "tw_impact": "盤面資金高度集中於電子權值股與資料中心電力備援供應鏈，台達電 (2308.TW) 與台積電 (2330.TW) 為午盤指數撐盤核心焦點。",
            "importance": 3,
            "sentiment": "bullish",
            "tags": ["加權指數", "2330", "2308", "BBU"],
            "category": "tw_stock",
            "source_name": "TW-Jin10 盤中速報",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-03",
            "published_at": tw_iso(0, "11:52"),
            "title": "【重訊】台積電 (2330.TW) 公告斥資逾 180 億元添購先進封裝機器設備",
            "content": "公開資訊觀測站（MOPS）最新公告，台積電 (2330.TW) 向多家國際與本土設備商採購一批先進封裝及測試生產設備，交易總金額達新台幣 184.6 億元，以擴充產能滿足客戶需求。",
            "tw_impact": "CoWoS 與 SoIC 先進封裝擴產進度持續推進，市場資金普遍關注日月光投控 (3711.TW) 委外封測外溢效應及本土濕製程設備供應鏈。",
            "importance": 4,
            "sentiment": "bullish",
            "tags": ["2330", "CoWoS", "先進封裝", "3711", "重訊"],
            "category": "mops",
            "source_name": "公開資訊觀測站 MOPS",
            "source_url": "https://mops.twse.com.tw",
            "slug": "tsmc-2330-cowos-equipment-capex-announcement",
        },
        {
            "hash_id": "twjin10-mock-fn-04",
            "published_at": tw_iso(0, "11:25"),
            "title": "新台幣兌美元早盤升值 5.8 分，外資保管行偏向匯入",
            "content": "台北外匯市場早盤交投熱絡，受美元指數回落與台股走揚帶動，新台幣兌美元盤中一度升抵 32.405 元，外資保管行出現實質拋匯力道，出口商則於 32.45 附近逢高掛單。",
            "tw_impact": "匯率轉升歷史上通常伴隨外資現貨買盤回流大型權值股，有利於舒緩電子權值族群的籌碼調節壓力。",
            "importance": 2,
            "sentiment": "bullish",
            "tags": ["新台幣", "外資動向", "匯率"],
            "category": "macro",
            "source_name": "台北外匯市場速報",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-05",
            "published_at": tw_iso(0, "10:58"),
            "title": "美商務部擬收緊成熟製程晶片原產地查核，中國晶圓代工報價承壓",
            "content": "外電報導美國商務部正研議針對車用與工控領域的成熟製程晶片強化供應鏈溯源申報機制，促使歐美品牌客戶加速執行「非中產能（China+1）」轉單評估。",
            "tw_impact": "歐美車用與工控客戶分散產地風險的趨勢，使市場重新評估聯電 (2303.TW) 與世界先進 (5347.TW) 在特殊成熟製程的產能利用率表現。",
            "importance": 4,
            "sentiment": "neutral",
            "tags": ["成熟製程", "2303", "5347", "半導體政策"],
            "category": "us_market",
            "source_name": "華盛頓政策快訊",
            "source_url": "https://example.com/news/us-mature-node-audit",
            "slug": "us-commerce-mature-node-supply-chain-audit",
        },
        {
            "hash_id": "twjin10-mock-fn-06",
            "published_at": tw_iso(0, "10:30"),
            "title": "上海出口集裝箱運價指數（SCFI）歐線報價微幅回落 2.4%",
            "content": "最新一期遠東至歐洲航線現貨攬貨報價出現農曆年前拉貨高峰後的溫和修正，美西線運價則維持平盤整理，船公司持續透過空白航班調控艙位供給。",
            "tw_impact": "歐線現貨運價高檔震盪且未見大幅鬆動，但短線報價回落使貨櫃三雄長榮 (2603.TW)、陽明 (2609.TW) 盤中追價買盤轉趨觀望。",
            "importance": 2,
            "sentiment": "bearish",
            "tags": ["航運", "SCFI", "2603", "2609"],
            "category": "industry",
            "source_name": "航運運價監測",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-07",
            "published_at": tw_iso(0, "10:04"),
            "title": "【重訊】聯發科 (2454.TW) 宣布天璣旗艦 AI 晶片獲多家陸系與國際品牌新機採用",
            "content": "聯發科 (2454.TW) 發佈最新產品動態，新一代整合邊緣端生成式 AI 運算單元的旗艦 SoC 首季備貨需求優於原先季節性水準，並同步推進與輝達合作的車用座艙平台進度。",
            "tw_impact": "手機旗艦晶片單價（ASP）提升有助抵銷傳統淡季影響，市場聚焦聯發科 (2454.TW) 及下游封測供應鏈首季營運表現。",
            "importance": 3,
            "sentiment": "bullish",
            "tags": ["2454", "邊緣AI", "IC設計", "NVDA"],
            "category": "mops",
            "source_name": "公開資訊觀測站 MOPS",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-08",
            "published_at": tw_iso(0, "09:35"),
            "title": "台灣央行今日下午召開第四季理監事會議，市場普遍預期政策利率連三凍",
            "content": "中央銀行將於今日下午公布最新利率決議與全年經濟成長率預測，多數機構預期重貼現率將維持在 2.000% 不變，市場高度關注第七波房市信用管制後續成效評估。",
            "tw_impact": "若利率維持不變且未再加碼信用管制，金融股與營建族群不確定性有望降低；反之若調升存準率則可能短暫收緊市場流動性。",
            "importance": 4,
            "sentiment": "neutral",
            "tags": ["台灣央行", "利率決議", "金融股", "營建"],
            "category": "macro",
            "source_name": "總經日曆追蹤",
            "source_url": "https://example.com/news/cbc-q4-rate-preview",
            "slug": "taiwan-cbc-q4-rate-decision-preview",
        },
        {
            "hash_id": "twjin10-mock-fn-09",
            "published_at": tw_iso(0, "09:08"),
            "title": "經濟部公布台灣 11 月外銷訂單年增 8.5%，顯著高於市場預期的 6.2%",
            "content": "受惠於高效能運算（HPC）與人工智慧應用需求強勁，11 月資訊通信產品與電子產品接單金額雙雙創下歷年同月新高，整體外銷訂單表現優於市場共識。",
            "tw_impact": "接單數據高於預期印證台灣 AI 伺服器與半導體出口動能延續，對廣達 (2382.TW)、緯穎 (6669.TW) 等伺服器組裝廠基本面具正面支撐意義。",
            "importance": 4,
            "sentiment": "bullish",
            "tags": ["外銷訂單", "AI伺服器", "2382", "6669"],
            "category": "macro",
            "source_name": "經濟部統計處",
            "source_url": "https://example.com/news/tw-export-orders-nov",
            "slug": "taiwan-export-orders-beat-consensus",
        },
        {
            "hash_id": "twjin10-mock-fn-10",
            "published_at": tw_iso(0, "09:01"),
            "title": "台股開盤：加權指數跳空開高漲 215 點，台積電 (2330.TW) 開盤報 1,085 元",
            "content": "反映隔夜費城半導體指數與台積電 ADR 強勁漲幅，台股早盤跳空開高並收復短期均線，電子成交比重開盤即達 74%。",
            "tw_impact": "美股科技股夜盤強勢直接傳導至台股現貨開盤表現，觀察早盤跳空缺口支撐力道與外資期貨未平倉變化。",
            "importance": 3,
            "sentiment": "bullish",
            "tags": ["加權指數", "2330", "費半"],
            "category": "tw_stock",
            "source_name": "TWSE 盤況速報",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-11",
            "published_at": tw_iso(0, "08:30"),
            "title": "日本財務省公布 11 月貿易統計，半導體製造設備對台出口年增 21.4%",
            "content": "日本最新海關數據顯示，受台灣晶圓代工與先進封裝擴廠拉貨帶動，日本東京威力科創等設備商對台灣半導體設備出口額連續第 6 個月呈現雙位數成長。",
            "tw_impact": "設備進口數據客觀反映台灣本地晶圓廠資本支出執行率穩健，與國內廠務工程及耗材供應鏈景氣連動密切。",
            "importance": 1,
            "sentiment": "bullish",
            "tags": ["半導體設備", "2330", "資本支出"],
            "category": "industry",
            "source_name": "日本財務省統計",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-12",
            "published_at": tw_iso(0, "07:40"),
            "title": "美光（Micron）盤後電話會議示警消費性 NAND 庫存調整延續至首季",
            "content": "儘管高頻寬記憶體（HBM3E）產能已全數售罄且毛利率擴張，美光管理層指出 PC 與智慧型手機客戶針對傳統 NAND Flash 拉貨節奏仍偏保守，致使盤後股價震盪。",
            "tw_impact": "記憶體產業呈現「HBM 強、傳統消費性弱」的雙軌分化，台灣記憶體模組廠群聯 (8299.TW) 與南亞科 (2408.TW) 短線氣氛易受美光財測指引牽動。",
            "importance": 3,
            "sentiment": "bearish",
            "tags": ["記憶體", "HBM", "8299", "2408"],
            "category": "us_market",
            "source_name": "美股財報追蹤",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-13",
            "published_at": tw_iso(0, "05:10"),
            "title": "美股收盤：費半指數勁揚 1.92%、台積電 ADR 大漲 2.68% 領跑晶片股",
            "content": "美股四大指數全面收紅，道瓊漲 0.64%、那斯達克漲 1.48%、費城半導體指數上漲 1.92%；輝達（NVDA）收漲 3.15%，台積電 ADR 收報 204.85 美元，較台北交易溢價擴大至約 19.8%。",
            "tw_impact": "台積電 ADR 溢價幅度維持高檔且費半突破月線反壓，依歷史連動關係對今日台股電子權值股與台指期開盤具正向引導作用。",
            "importance": 5,
            "sentiment": "bullish",
            "tags": ["費半", "TSM", "NVDA", "2330", "美股收盤"],
            "category": "us_market",
            "source_name": "NYSE / NASDAQ 收盤快訊",
            "source_url": "https://example.com/news/us-market-close-sox-tsm",
            "slug": "us-market-close-sox-tsmc-adr-rally",
        },
        {
            "hash_id": "twjin10-mock-fn-14",
            "published_at": tw_iso(0, "04:15"),
            "title": "美國 10 年期公債殖利率回落至 4.24%，科技成長股估值壓力舒緩",
            "content": "隨聯準會決議符合市場預期且主席談話未釋出額外鷹派訊號，美債長端殖利率尾盤下滑 6 個基點，美元指數同步回測 106.4 關卡。",
            "tw_impact": "美債殖利率回落有助減輕高本益比 AI 科技股與新興市場外資匯出壓力。",
            "importance": 2,
            "sentiment": "bullish",
            "tags": ["美債殖利率", "Fed", "外資動向"],
            "category": "macro",
            "source_name": "全球債市速報",
            "source_url": None,
            "slug": None,
        },
        {
            "hash_id": "twjin10-mock-fn-15",
            "published_at": tw_iso(0, "03:02"),
            "title": "美國聯準會 FOMC 宣布降息 1 碼至 4.25%-4.50% 區間，符合市場預期",
            "content": "聯準會（Fed）貨幣政策委員會決議調降聯邦基金利率 25 個基點，最新點陣圖顯示明年降息步伐將視通膨與就業數據動態調整，重申美國經濟維持穩健擴張。",
            "tw_impact": "利率決議符合市場共識且肯定經濟軟著陸，消弭盤前最大總經不確定性，資金焦點回歸半導體與 AI 企業獲利基本面。",
            "importance": 1,
            "sentiment": "neutral",
            "tags": ["Fed", "FOMC", "降息", "總經"],
            "category": "macro",
            "source_name": "Federal Reserve",
            "source_url": None,
            "slug": None,
        },
    ]

    economic_events = [
        {
            "event_key": "us-core-cpi-yoy-prevday",
            "event_time": tw_iso(-1, "21:30"),
            "country": "US",
            "title": "美國 11 月核心 CPI 年增率",
            "importance": 3,
            "previous_val": "3.3%",
            "forecast_val": "3.3%",
            "actual_val": "3.2%",
            "impact_label": "bullish_tw",
            "tw_note": "核心通膨略低於市場預期，壓低美債殖利率並提振費半與台股高估值電子權值股資金動能。",
        },
        {
            "event_key": "us-fomc-rate-decision-today",
            "event_time": tw_iso(0, "03:00"),
            "country": "US",
            "title": "美國聯準會 (Fed) FOMC 利率決議上限",
            "importance": 3,
            "previous_val": "4.75%",
            "forecast_val": "4.50%",
            "actual_val": "4.50%",
            "impact_label": "neutral",
            "tw_note": "降息 1 碼完全符合市場定價，總經不確定性落地後，外資對台股現貨配置回歸半導體基本面。",
        },
        {
            "event_key": "tw-export-orders-yoy-today",
            "event_time": tw_iso(0, "09:00"),
            "country": "TW",
            "title": "台灣 11 月外銷訂單年增率",
            "importance": 2,
            "previous_val": "4.9%",
            "forecast_val": "6.2%",
            "actual_val": "8.5%",
            "impact_label": "bullish_tw",
            "tw_note": "實際值顯著高於預期，反映 AI 伺服器與先進製程晶片海外接單暢旺，直接牽動電子代工營收預期。",
        },
        {
            "event_key": "tw-cbc-rate-decision-today",
            "event_time": tw_iso(0, "16:00"),
            "country": "TW",
            "title": "台灣央行第四季理監事會議重貼現率決議",
            "importance": 3,
            "previous_val": "2.000%",
            "forecast_val": "2.000%",
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": "觀察是否維持利率不變及房市信用管制措辭，直接影響新台幣匯率波動、金融股淨利差與營建族群氣氛。",
        },
        {
            "event_key": "us-initial-jobless-claims-today",
            "event_time": tw_iso(0, "21:30"),
            "country": "US",
            "title": "美國當週初領失業救濟金人數",
            "importance": 3,
            "previous_val": "24.2萬",
            "forecast_val": "23.5萬",
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": "衡量美國勞動市場降溫速度的高頻指標，公佈瞬間常引發台指期夜盤與美股期指快速波動。",
        },
        {
            "event_key": "us-retail-sales-mom-today",
            "event_time": tw_iso(0, "21:30"),
            "country": "US",
            "title": "美國 11 月零售銷售月增率",
            "importance": 2,
            "previous_val": "0.4%",
            "forecast_val": "0.5%",
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": "年底歐美消費旺季終端需求風向球，關係台灣筆電、網通與消費性電子品牌廠庫存去化進度。",
        },
        {
            "event_key": "tw-industrial-production-yoy-tmr",
            "event_time": tw_iso(1, "16:00"),
            "country": "TW",
            "title": "台灣 11 月工業生產指數年增率",
            "importance": 2,
            "previous_val": "8.85%",
            "forecast_val": "9.40%",
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": "檢視台灣晶圓製造與伺服器組裝實質產出動能是否與外銷訂單同步擴張。",
        },
        {
            "event_key": "us-core-pce-yoy-tmr",
            "event_time": tw_iso(1, "21:30"),
            "country": "US",
            "title": "美國 11 月核心 PCE 物價指數年增率",
            "importance": 3,
            "previous_val": "2.8%",
            "forecast_val": "2.8%",
            "actual_val": None,
            "impact_label": "pending",
            "tw_note": "聯準會最重視的通膨指標，若數據低於或符合預期，有利美股科技股與外資對台股的風險偏好延續。",
        },
    ]

    daily_reports = [
        {
            "slug": "pre-market-sox-tsmc-adr-ai-server-brief",
            "report_type": "pre_market",
            "title": "台股盤前早報：費半大漲 1.92% 與台積電 ADR 溢價擴大，AI 伺服器與 CoWoS 成開盤焦點",
            "summary_bullets": [
                "隔夜美股四大指數齊揚，費城半導體指數勁揚 1.92%、輝達 (NVDA) 漲 3.15%、台積電 ADR 漲 2.68%。",
                "聯準會 FOMC 降息 1 碼符合市場預期，美國 10 年期公債殖利率回落至 4.24%，緩解科技股估值壓力。",
                "台股盤面關注台積電 (2330.TW) 先進封裝擴產動能，以及鴻海 (2317.TW)、廣達 (2382.TW) 伺服器機櫃出貨進度。",
                "今日下午 16:00 台灣央行將公佈第四季利率決議，晚間 21:30 美國公佈初領失業金人數與零售銷售數據。",
            ],
            "content_md": """## 一、隔夜美股與台美關鍵連動指標總覽

隔夜美股在 FOMC 決議符合共識後展開反彈，資金重新聚焦 AI 算力與先進製程供應鏈。以下為主要連動指數與指標收盤表現：

| 指標名稱 | 代號 | 最新收盤價 | 漲跌幅 | 對台股開盤連動意義 |
| --- | --- | --- | --- | --- |
| 費城半導體指數 | `^SOX` | 5,248.60 | +1.92% | 突破短期均線，帶動台灣半導體權值開盤氣氛 |
| 台積電 ADR | `TSM` | 204.85 | +2.68% | 折合台北溢價約 19.8%，直接牽動台積電 (2330.TW) |
| 輝達 NVIDIA | `NVDA` | 142.30 | +3.15% | GB200 機櫃拉貨消息提振 AI 伺服器代工族群 |
| 美元兌新台幣 | `TWD=X` | 32.415 | -0.18% | 新台幣偏升，有利外資現貨買盤回流電子權值 |
| VIX 恐慌指數 | `^VIX` | 13.82 | -6.45% | 市場避險情緒明顯降溫，風險偏好回升 |

## 二、今日台股盤前焦點族群觀察

- **先進製程與封裝設備**：台積電 (2330.TW) 持續擴充 CoWoS 先進封裝產能，市場同步關注日月光投控 (3711.TW) 委外封測訂單能見度。
- **AI 伺服器與液冷散熱**：隨北美四大雲端業者推進 GB200 NVL72 整機櫃部署，鴻海 (2317.TW)、廣達 (2382.TW)、奇鋐 (3017.TW) 及電源管理廠台達電 (2308.TW) 為盤面核心觀察指標。
- **記憶體族群分化**：美光（Micron）HBM3E 需求維持高檔，但消費性 NAND 庫存調整延續，群聯 (8299.TW) 與南亞科 (2408.TW) 短線走勢受法說指引影響。

> 觀察重點：今日 16:00 台灣央行理監事會議決議與 21:30 美國初領失業救濟金人數公佈前後，台指期夜盤波動度可能放大。
""",
            "published_at": tw_iso(0, "08:00"),
        },
        {
            "slug": "post-market-twii-23185-semiconductor-bbu-recap",
            "report_type": "post_market",
            "title": "台股盤後覆盤：加權指數站穩 23,185 點，半導體權值與 AI 電力備援族群資金集中",
            "summary_bullets": [
                "台灣加權指數收漲 1.24% 報 23,185.42 點，電子成交比重維持高檔，外資匯入帶動新台幣早盤偏升。",
                "經濟部公佈 11 月外銷訂單年增 8.5% 顯著高於預期，印證 AI 伺服器與高效能運算出口動能延續。",
                "台積電 (2330.TW) 公告斥資 184.6 億元添購先進封裝設備，持續支撐半導體設備與封測供應鏈能見度。",
            ],
            "content_md": """## 一、今日台股大盤與核心權值表現整理

受惠美股費半強勢與台灣外銷訂單數據高於市場共識，台股開高走穩並收復短期均線。以下為今日盤面焦點個股與族群表現摘要：

| 個股／族群 | 標準代號 | 盤面焦點題材 | 市場資金關聯 |
| --- | --- | --- | --- |
| 台積電 | `2330.TW` | 公告斥資 184.6 億元添購先進封裝設備 | 撐盤主力，連動台積電 ADR 與費半走勢 |
| 廣達 | `2382.TW` | 台灣外銷訂單年增 8.5% 優於預期 | 反映北美 CSP 伺服器拉貨動能延續 |
| 鴻海 | `2317.TW` | GB200 NVL72 整機櫃產線稼動率攀升 | AI 伺服器組裝與液冷供應鏈指標 |
| 台達電 | `2308.TW` | 資料中心電源管理與 BBU 備援需求增溫 | 電子權值與 AI 電力基礎設施受惠題材 |
| 長榮 | `2603.TW` | SCFI 歐線現貨報價微幅回落 2.4% | 貨櫃族群短線買盤轉趨觀望 |

## 二、晚間美股與總經觀察清單

- **21:30 美國當週初領失業救濟金人數**：前值 24.2 萬、預期 23.5 萬，觀察美國就業市場降溫幅度。
- **21:30 美國 11 月零售銷售月增率**：前值 0.4%、預期 0.5%，檢視歐美消費旺季終端需求強弱。
- **明日 21:30 美國 11 月核心 PCE 年增率**：聯準會最關注之核心通膨指標，將牽動本週尾盤外資籌碼態度。
""",
            "published_at": tw_iso(0, "14:30"),
        },
    ]

    return {
        "market_tickers": market_tickers,
        "flash_news": flash_news,
        "economic_events": economic_events,
        "daily_reports": daily_reports,
    }


def upsert_table(
    supabase_url: str,
    service_role_key: str,
    table: str,
    conflict_column: str,
    rows: list[dict[str, Any]],
) -> None:
    endpoint = (
        f"{supabase_url.rstrip('/')}/rest/v1/{table}"
        f"?on_conflict={urllib.parse.quote(conflict_column)}"
    )
    payload = json.dumps(rows, ensure_ascii=False).encode("utf-8")

    request = urllib.request.Request(
        endpoint,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = response.getcode()
            print(f"  [OK] {table}: 已寫入 / 更新 {len(rows)} 筆資料 (HTTP {status})")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"寫入 {table} 失敗 (HTTP {exc.code}): {body}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"連線 Supabase 失敗 ({table}): {exc.reason}") from exc


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv_file(repo_root / ".env.local")
    load_dotenv_file(repo_root / ".env")

    supabase_url = (
        os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
        or os.environ.get("SUPABASE_URL")
        or ""
    ).strip()
    service_role_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    if not supabase_url or not service_role_key:
        print(
            "[ERROR] 缺少必要環境變數。請確認 .env.local 或系統環境已設定：\n"
            "  - NEXT_PUBLIC_SUPABASE_URL（或 SUPABASE_URL）\n"
            "  - SUPABASE_SERVICE_ROLE_KEY",
            file=sys.stderr,
        )
        return 1

    print("開始將 TW-Jin10 測試資料寫入 Supabase...")
    payload = build_seed_payload()

    plan = [
        ("market_tickers", "symbol"),
        ("flash_news", "hash_id"),
        ("economic_events", "event_key"),
        ("daily_reports", "slug"),
    ]

    try:
        for table, conflict_col in plan:
            upsert_table(
                supabase_url=supabase_url,
                service_role_key=service_role_key,
                table=table,
                conflict_column=conflict_col,
                rows=payload[table],
            )
    except RuntimeError as err:
        print(f"[ERROR] {err}", file=sys.stderr)
        return 1

    print("\n寫入完成！可啟動 Next.js 預覽以下頁面驗證真實資料庫讀取：")
    print("  - 首頁快訊時間軸：http://localhost:3000/")
    print("  - 台美財經日曆：  http://localhost:3000/calendar")
    print(
        "  - 重點快訊詳情：  http://localhost:3000/news/nvidia-gb200-nvl72-csp-order-surge"
    )
    print("  - 個股聚合專頁：  http://localhost:3000/stock/2330")
    print(
        "  - 盤前早報長文：  http://localhost:3000/reports/pre-market-sox-tsmc-adr-ai-server-brief"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
