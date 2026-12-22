"""
台股版金十數據 (TW-Jin10) — 共用設定、Supabase / Gemini 初始化、民國年解析與防呆工具
嚴格遵守 AGENTS.md 第 2 節（零成本限制）與第 6 節（台灣法規合規護欄）。
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args: Any, **_kwargs: Any) -> bool:
        return False

# 載入專案根目錄 .env.local 與 .env（系統環境變數 / GitHub Secrets 優先，不被覆蓋）
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env.local", override=False)
load_dotenv(REPO_ROOT / ".env", override=False)

# 核心常數與分層模型鏈（依 Google AI Studio 免費配額分流：高頻池 1,020 RPD / 報告旗艦池 80 RPD）
NEWS_MODEL_CHAIN: list[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
CALENDAR_MODEL_CHAIN: list[str] = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
]
REPORT_MODEL_CHAIN: list[str] = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
HTTP_TIMEOUT = 10  # 秒
TW_TZ = timezone(timedelta(hours=8))

# 台灣官方免費公開重訊 OpenAPI 端點（上市 TWSE / 上櫃 TPEx）
TWSE_MOPS_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
TPEX_MOPS_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"

# 30 檔台股高連動權值股與熱門指標股代號清單（供重要度加權與重訊／法說會過濾）
TW_BLUE_CHIP_CODES: set[str] = {
    "2330",  # 台積電
    "2317",  # 鴻海
    "2454",  # 聯發科
    "2382",  # 廣達
    "2308",  # 台達電
    "3231",  # 緯創
    "6669",  # 緯穎
    "3008",  # 大立光
    "2303",  # 聯電
    "3711",  # 日月光投控
    "2603",  # 長榮
    "2609",  # 陽明
    "2615",  # 萬海
    "2881",  # 富邦金
    "2882",  # 國泰金
    "2891",  # 中信金
    "2886",  # 兆豐金
    "2412",  # 中華電
    "3017",  # 奇鋐
    "2357",  # 華碩
    "2376",  # 技嘉
    "2379",  # 瑞昱
    "2345",  # 智邦
    "3034",  # 聯詠
    "3037",  # 欣興
    "3661",  # 世芯-KY
    "2408",  # 南亞科
    "8299",  # 群聯（上櫃）
    "5347",  # 世界先進（上櫃）
    "6488",  # 環球晶（上櫃）
}

# 美股關鍵科技股財報追蹤清單（高度連動台股半導體、AI 伺服器、記憶體與蘋概族群）
# 合規護欄：僅描述客觀供應鏈關聯與市場觀察焦點，嚴禁任何買賣建議
US_TECH_WATCHLIST: dict[str, dict[str, Any]] = {
    "TSM": {
        "name": "台積電 ADR",
        "importance": 3,
        "tw_note": "台積電 (2330.TW) 先進製程、資本支出與 CoWoS 展望核心指標，直接牽動台股大盤、日月光投控 (3711.TW) 與本土半導體設備供應鏈。",
    },
    "NVDA": {
        "name": "輝達",
        "importance": 3,
        "tw_note": "全球 AI 算力需求風向球，財報與資料中心指引高度連動台積電 (2330.TW)、鴻海 (2317.TW)、廣達 (2382.TW)、緯穎 (6669.TW) 與奇鋐 (3017.TW) 等 AI 供應鏈。",
    },
    "AAPL": {
        "name": "蘋果",
        "importance": 3,
        "tw_note": "iPhone 與邊緣 AI 裝置出貨進度關鍵指標，高度連動鴻海 (2317.TW)、台積電 (2330.TW) 與大立光 (3008.TW) 等台灣蘋概供應鏈。",
    },
    "MU": {
        "name": "美光",
        "importance": 3,
        "tw_note": "HBM 高頻寬記憶體與 DRAM/NAND 報價週期風向球，財測指引直接影響南亞科 (2408.TW)、群聯 (8299.TW) 與記憶體模組族群氣氛。",
    },
    "AMD": {
        "name": "超微",
        "importance": 3,
        "tw_note": "AI 加速器與伺服器 CPU 市佔消長焦點，連動台積電 (2330.TW) 先進製程產能利用率、日月光投控 (3711.TW) 封測與伺服器代工鏈。",
    },
    "AVGO": {
        "name": "博通",
        "importance": 3,
        "tw_note": "雲端客製化晶片 (ASIC) 與高速網通交換器指標，連動台積電 (2330.TW) 代工與智邦 (2345.TW) 等網通硬體供應鏈。",
    },
    "MSFT": {
        "name": "微軟",
        "importance": 3,
        "tw_note": "北美雲端服務商 (CSP) AI 資本支出關鍵觀察點，牽動廣達 (2382.TW)、緯穎 (6669.TW) 與台達電 (2308.TW) 伺服器與電力供應鏈。",
    },
    "META": {
        "name": "Meta",
        "importance": 3,
        "tw_note": "AI 資料中心與自研晶片資本支出指引，高度連動緯穎 (6669.TW)、廣達 (2382.TW) 與伺服器網通族群。",
    },
    "GOOGL": {
        "name": "Google",
        "importance": 3,
        "tw_note": "雲端運算與 TPU 基礎設施資本支出動向，連動台積電 (2330.TW)、廣達 (2382.TW) 與台達電 (2308.TW) 等資料中心供應鏈。",
    },
    "AMZN": {
        "name": "亞馬遜",
        "importance": 3,
        "tw_note": "AWS 雲端成長與自研 AI 晶片拉貨節奏，連動緯穎 (6669.TW)、世芯-KY (3661.TW) 與台灣網通伺服器廠。",
    },
    "INTC": {
        "name": "英特爾",
        "importance": 2,
        "tw_note": "PC 終端復甦與晶圓代工委外策略焦點，市場關注華碩 (2357.TW)、技嘉 (2376.TW) 及台積電 (2330.TW) 委外訂單變化。",
    },
    "ASML": {
        "name": "艾司摩爾",
        "importance": 3,
        "tw_note": "EUV 曝光機接單與出貨能見度，為全球半導體資本支出與台積電 (2330.TW) 先進製程擴產之重要先行指標。",
    },
    "QCOM": {
        "name": "高通",
        "importance": 2,
        "tw_note": "智慧型手機與邊緣 AI 晶片需求風向球，連動聯發科 (2454.TW) 市場競爭動態與台積電 (2330.TW) 行動晶片代工。",
    },
    "MRVL": {
        "name": "邁威爾",
        "importance": 2,
        "tw_note": "資料中心光通訊與客製化 AI 晶片展望指標，連動台積電 (2330.TW)、智邦 (2345.TW) 與台灣光收發模組族群。",
    },
    "SMCI": {
        "name": "美超微",
        "importance": 2,
        "tw_note": "AI 伺服器整機櫃與液冷方案出貨進度參考，牽動台灣伺服器組裝、機殼與液冷散熱供應鏈市場關注度。",
    },
}

US_TECH_CORE_FALLBACK: tuple[str, ...] = ("TSM", "NVDA", "AAPL", "MU", "AMD", "AVGO")

# 政府部會與政治新聞白名單：標題或摘要須命中至少一詞才保留（濾除純娛樂／地方瑣事，保留會影響台股產業鏈之政治財經事件）
GOV_INDUSTRY_KEYWORDS: tuple[str, ...] = (
    "半導體",
    "晶片",
    "AI",
    "算力",
    "電價",
    "電力",
    "核電",
    "能源",
    "綠能",
    "重電",
    "儲能",
    "軍工",
    "國防",
    "軍售",
    "無人機",
    "關稅",
    "制裁",
    "出口管制",
    "匯率",
    "減稅",
    "預算",
    "當沖",
    "ETF",
    "房市",
    "信用管制",
    "投資台灣",
    "國發基金",
    "外銷訂單",
    "工業生產",
    "出口",
    "貿易",
    "生技",
    "航運",
    "補貼",
    "供應鏈",
    "台海",
    "兩岸",
    "美債",
    "聯準會",
    "央行",
    "科技",
    "經濟",
    "金融",
    "股市",
    "tariff",
    "sanction",
    "export control",
    "chip",
    "semiconductor",
    "taiwan",
    "china",
    "trade",
    "fed",
    "treasury",
    "defense",
    "energy",
    "nvidia",
    "tsmc",
    "rate",
    "inflation",
    "economy",
)

# 四大情報層多來源 RSS 設定（政府政策層、台灣財經媒體層、國際連動層；另搭配官方重訊與處置股 JSON 層）
# 註：資料庫 flash_news.category 允許值為 us_market | tw_stock | macro | mops | industry，
# 政府政策新聞統一歸類於 macro 並搭配「政策／行政院／經濟部」標籤呈現。
NEWS_SOURCES: list[dict[str, Any]] = [
    # 1. 政府政策層 (category='macro', 需通過 GOV_INDUSTRY_KEYWORDS 預過濾)
    {
        "name": "行政院",
        "layer": "政府政策",
        "url": "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 12,
    },
    {
        "name": "行政院院會",
        "layer": "政府政策",
        "url": "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=6",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 10,
    },
    {
        "name": "經濟部",
        "layer": "政府政策",
        "url": "https://www.moea.gov.tw/MNS/populace/news/NewsRSSdetail.aspx?Kind=1",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 12,
    },
    {
        "name": "財經部會",
        "layer": "政府政策",
        "url": "https://news.google.com/rss/search?q=(site:fsc.gov.tw+OR+site:ndc.gov.tw+OR+site:mof.gov.tw)+when:12h&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 10,
    },
    {
        "name": "中央社政治",
        "layer": "政府政策",
        "url": "https://feeds.feedburner.com/rsscna/politics",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 10,
    },
    {
        "name": "中央社兩岸",
        "layer": "政府政策",
        "url": "https://feeds.feedburner.com/rsscna/mainland",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 10,
    },
    {
        "name": "自由政治",
        "layer": "政府政策",
        "url": "https://news.ltn.com.tw/rss/politics.xml",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 10,
    },
    # 2. 台灣財經媒體層 (category='tw_stock' / 'industry')
    {
        "name": "財訊",
        "layer": "台灣財經媒體",
        "url": "https://news.google.com/rss/search?q=site:wealth.com.tw+when:8h&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "hint_category": "industry",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "鉅亨網",
        "layer": "台灣財經媒體",
        "url": "https://news.cnyes.com/rss/v1/news/category/headline",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "鉅亨網台股",
        "layer": "台灣財經媒體",
        "url": "https://news.cnyes.com/rss/v1/news/category/tw_stock",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "中央社",
        "layer": "台灣財經媒體",
        "url": "https://feeds.feedburner.com/rsscna/finance",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "Yahoo台股",
        "layer": "台灣財經媒體",
        "url": "https://tw.stock.yahoo.com/rss?category=tw-market",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "Yahoo美股",
        "layer": "台灣財經媒體",
        "url": "https://tw.stock.yahoo.com/rss?category=intl-markets",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "科技新報",
        "layer": "台灣財經媒體",
        "url": "https://technews.tw/feed/",
        "hint_category": "industry",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "自由財經",
        "layer": "台灣財經媒體",
        "url": "https://news.ltn.com.tw/rss/business.xml",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "台股精選媒體",
        "layer": "台灣財經媒體",
        "url": "https://news.google.com/rss/search?q=(site:money.udn.com+OR+site:ctee.com.tw+OR+site:technews.tw)+(台股+OR+台積電+OR+AI+OR+半導體+OR+外資)+when:6h&hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
        "hint_category": "tw_stock",
        "require_gov_filter": False,
        "max_entries": 10,
    },
    # 3. 國際連動層 (category='us_market' / 'macro')
    {
        "name": "Fed官方",
        "layer": "國際連動",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
        "hint_category": "macro",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "CNBC Finance",
        "layer": "國際連動",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "CNBC Tech",
        "layer": "國際連動",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "CNBC Economy",
        "layer": "國際連動",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
        "hint_category": "macro",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "MarketWatch",
        "layer": "國際連動",
        "url": "https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "SeekingAlpha",
        "layer": "國際連動",
        "url": "https://seekingalpha.com/market_currents.xml",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 7,
    },
    {
        "name": "Investing股市",
        "layer": "國際連動",
        "url": "https://www.investing.com/rss/news_25.rss",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "Investing經濟",
        "layer": "國際連動",
        "url": "https://www.investing.com/rss/news_14.rss",
        "hint_category": "macro",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "國際半導體總經",
        "layer": "國際連動",
        "url": "https://news.google.com/rss/search?q=(TSMC+OR+NVIDIA+OR+Micron+OR+ASML+OR+%22Federal+Reserve%22)+when:6h&hl=en-US&gl=US&ceid=US:en",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "CNBC政治",
        "layer": "國際連動",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000113",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "CNBC國際",
        "layer": "國際連動",
        "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "Politico經濟",
        "layer": "國際連動",
        "url": "https://rss.politico.com/economy.xml",
        "hint_category": "macro",
        "require_gov_filter": False,
        "max_entries": 6,
    },
    {
        "name": "Politico國會",
        "layer": "國際連動",
        "url": "https://rss.politico.com/congress.xml",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "BBC商業",
        "layer": "國際連動",
        "url": "https://feeds.bbci.co.uk/news/business/rss.xml",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "中央社國際",
        "layer": "國際連動",
        "url": "https://feeds.feedburner.com/rsscna/intworld",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "美國關稅貿易",
        "layer": "國際連動",
        "url": "https://news.google.com/rss/search?q=(tariff+OR+sanctions+OR+Taiwan+OR+chips+OR+Trump+OR+%22White+House%22)+when:8h&hl=en-US&gl=US&ceid=US:en",
        "hint_category": "macro",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    # 參考 ntamero/globalpulse 精選實測通過 (HTTP 200) 之國際政經、亞太供應鏈、矽谷科技與國防軍工來源
    {
        "name": "FT金融時報",
        "layer": "國際連動",
        "url": "https://www.ft.com/rss/home",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "SEC官方",
        "layer": "國際連動",
        "url": "https://www.sec.gov/news/pressreleases.rss",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 6,
    },
    {
        "name": "BBC亞洲",
        "layer": "國際連動",
        "url": "https://feeds.bbci.co.uk/news/world/asia/rss.xml",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "CNA亞洲",
        "layer": "國際連動",
        "url": "https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "TheDiplomat亞太",
        "layer": "國際連動",
        "url": "https://thediplomat.com/feed/",
        "hint_category": "macro",
        "require_gov_filter": True,
        "max_entries": 8,
    },
    {
        "name": "TechMeme",
        "layer": "國際連動",
        "url": "https://www.techmeme.com/feed.xml",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "ArsTechnica",
        "layer": "國際連動",
        "url": "https://feeds.arstechnica.com/arstechnica/technology-lab",
        "hint_category": "industry",
        "require_gov_filter": True,
        "max_entries": 6,
    },
    {
        "name": "DefenseOne",
        "layer": "國際連動",
        "url": "https://www.defenseone.com/rss/all/",
        "hint_category": "industry",
        "require_gov_filter": True,
        "max_entries": 6,
    },
    {
        "name": "BreakingDefense",
        "layer": "國際連動",
        "url": "https://breakingdefense.com/feed/",
        "hint_category": "industry",
        "require_gov_filter": True,
        "max_entries": 6,
    },
    {
        "name": "Reuters市場",
        "layer": "國際連動",
        "url": "https://news.google.com/rss/search?q=site:reuters.com+(markets+OR+stocks+OR+chips+OR+tariff)+when:8h&hl=en-US&gl=US&ceid=US:en",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "Nikkei亞洲",
        "layer": "國際連動",
        "url": "https://news.google.com/rss/search?q=site:asia.nikkei.com+when:12h&hl=en-US&gl=US&ceid=US:en",
        "hint_category": "industry",
        "require_gov_filter": False,
        "max_entries": 8,
    },
    {
        "name": "Bloomberg市場",
        "layer": "國際連動",
        "url": "https://news.google.com/rss/search?q=site:bloomberg.com+(markets+OR+chips+OR+Fed+OR+Taiwan)+when:8h&hl=en-US&gl=US&ceid=US:en",
        "hint_category": "us_market",
        "require_gov_filter": False,
        "max_entries": 8,
    },
]

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36 TW-Jin10-Pipeline/1.0"
    ),
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

# 台灣《證券投資信託及顧問法》強制合規護欄（供所有 Gemini System Prompt 引用）
COMPLIANCE_SYSTEM_RULE = """
【台灣法規合規最高原則 — 絕對不可違反】
1. 嚴禁出現任何投顧帶單、明示或暗示買賣建議的字眼，包括但不限於：
   「建議買進」、「建議賣出」、「買進」、「賣出」、「目標價」、「抄底」、「必漲」、「穩賺」、「逢低布局」、「加碼」、「停損」、「獲利了結」。
2. 僅能以客觀中立的財經記者口吻，描述「事實數據」、「歷史連動關係」、「供應鏈營收關聯」、「市場資金關注焦點」與「數據高於／低於市場預期」。
3. 全文使用台灣繁體中文財經慣用語（如：台積電、輝達、聯準會、殖利率、重訊、外銷訂單、費半）。
4. 提及台股上市公司時，盡量標準化標註完整名稱與代號，例如「台積電 (2330.TW)」、「鴻海 (2317.TW)」。
""".strip()

FORBIDDEN_ADVISORY_TERMS = [
    "建議買進",
    "建議賣出",
    "目標價",
    "抄底",
    "必漲",
    "穩賺",
]


def configure_logging(name: str) -> logging.Logger:
    """設定統一格式之標準輸出日誌，並抑制第三方 HTTP 套件詳細日誌以防公開 Log 雜訊或標頭資訊外洩"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for noisy_logger in (
        "httpx",
        "httpcore",
        "urllib3",
        "google_genai",
        "google.genai",
    ):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    return logging.getLogger(name)


def get_supabase_client() -> Any:
    """使用 SUPABASE_SERVICE_ROLE_KEY 初始化具寫入權限的 Supabase Client"""
    from supabase import create_client

    url = (
        os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
        or os.environ.get("SUPABASE_URL")
        or ""
    ).strip()
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    if not url or not service_key:
        raise RuntimeError(
            "缺少 Supabase 環境變數，請確認已設定 NEXT_PUBLIC_SUPABASE_URL 與 SUPABASE_SERVICE_ROLE_KEY。"
        )

    return create_client(url, service_key)


def get_gemini_client() -> Any:
    """初始化新版 google-genai Client（搭配分層模型鏈使用）"""
    from google import genai

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "缺少 GEMINI_API_KEY 環境變數，請於 .env.local 或 GitHub Secrets 設定。"
        )
    return genai.Client(api_key=api_key)


def _is_rate_limit_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code == 429:
        return True
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "RATE_LIMIT" in msg


def _is_transient_server_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (500, 502, 503, 504):
        return True
    msg = str(exc).upper()
    return "503" in msg or "UNAVAILABLE" in msg or "OVERLOADED" in msg


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    err_name = type(exc).__name__.lower()
    if "timeout" in err_name:
        return True
    msg = str(exc).upper()
    return any(
        token in msg
        for token in ("TIMEOUT", "TIMED OUT", "DEADLINE_EXCEEDED", "DEADLINE EXCEEDED", "504")
    )


def call_gemini_with_fallback(
    prompt: str,
    schema: Any,
    model_chain: list[str],
    *,
    system_instruction: str | None = None,
    temperature: float = 0.2,
    logger: logging.Logger | None = None,
    retry_wait_seconds: int = 20,
    timeout_seconds: int = 45,
) -> Any | None:
    """
    統一 Gemini 呼叫與 429／超時降級切換工具：
    - 依序嘗試 model_chain 中的每個模型
    - 遇 429 限流時印出觸發限流的模型名稱與完整錯誤類別，先等 retry_wait_seconds 秒重試 1 次
    - 遇超時 (Timeout / DEADLINE_EXCEEDED) 時立即切換至備援模型，避免卡死 GitHub Actions
    - 若全數耗盡則回傳 None 交由呼叫端執行規則式降級備援
    """
    from google.genai import types

    log = logger or logging.getLogger("gemini_fallback")
    client = get_gemini_client()

    config_kwargs: dict[str, Any] = {
        "system_instruction": system_instruction,
        "response_mime_type": "application/json",
        "response_schema": schema,
        "temperature": temperature,
    }
    if hasattr(types, "HttpOptions") and timeout_seconds > 0:
        config_kwargs["http_options"] = types.HttpOptions(timeout=timeout_seconds * 1000)

    config = types.GenerateContentConfig(**config_kwargs)

    for model_idx, model_name in enumerate(model_chain):
        for attempt in range(1, 3):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config,
                )
                return schema.model_validate_json(response.text)
            except Exception as exc:
                err_type = f"{type(exc).__module__}.{type(exc).__name__}"
                if _is_rate_limit_error(exc):
                    log.warning(
                        "[Gemini 429 限流] 模型=%s | 第 %d/2 次嘗試 | 錯誤類別=%s | 訊息=%s",
                        model_name,
                        attempt,
                        err_type,
                        str(exc)[:300],
                    )
                    if attempt == 1:
                        log.warning(
                            "等待 %d 秒後重試同一模型 %s...",
                            retry_wait_seconds,
                            model_name,
                        )
                        if retry_wait_seconds > 0:
                            time.sleep(retry_wait_seconds)
                        continue
                    if model_idx + 1 < len(model_chain):
                        log.warning(
                            "模型 %s 重試仍觸發 429，立即切換至下一個模型：%s",
                            model_name,
                            model_chain[model_idx + 1],
                        )
                    break

                if _is_timeout_error(exc):
                    log.warning(
                        "[Gemini 超時降級] 模型=%s | 錯誤類別=%s | 訊息=%s",
                        model_name,
                        err_type,
                        str(exc)[:300],
                    )
                    if model_idx + 1 < len(model_chain):
                        log.warning(
                            "模型 %s 請求超時，立即切換至備援模型：%s",
                            model_name,
                            model_chain[model_idx + 1],
                        )
                    break

                if _is_transient_server_error(exc):
                    log.warning(
                        "[Gemini 503 高負載] 模型=%s | 第 %d/2 次嘗試 | 錯誤類別=%s | 訊息=%s",
                        model_name,
                        attempt,
                        err_type,
                        str(exc)[:300],
                    )
                    if attempt == 1:
                        log.warning("等待 8 秒後重試同一模型 %s...", model_name)
                        if retry_wait_seconds > 0:
                            time.sleep(min(8, retry_wait_seconds))
                        continue
                    if model_idx + 1 < len(model_chain):
                        log.warning(
                            "模型 %s 重試仍 503 高負載，切換至備援模型：%s",
                            model_name,
                            model_chain[model_idx + 1],
                        )
                    break

                log.warning(
                    "[Gemini 呼叫失敗] 模型=%s | 錯誤類別=%s | 訊息=%s",
                    model_name,
                    err_type,
                    str(exc)[:300],
                )
                if model_idx + 1 < len(model_chain):
                    log.warning("切換至備援模型：%s", model_chain[model_idx + 1])
                break

    log.error(
        "model_chain %s 所有模型皆已耗盡或失敗，回傳 None 交由呼叫端執行降級備援。",
        model_chain,
    )
    return None


def safe_http_get(
    url: str,
    *,
    logger: logging.Logger,
    timeout: int = HTTP_TIMEOUT,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> requests.Response | None:
    """
    共用防呆 HTTP GET 請求：
    - 強制設定 Timeout (預設 10 秒) 與標準 User-Agent Header
    - 單一來源失敗時僅記錄 WARNING 並回傳 None，絕不中斷主流程
    """
    merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
    try:
        response = requests.get(
            url,
            params=params,
            headers=merged_headers,
            timeout=timeout,
        )
        response.raise_for_status()
        return response
    except requests.RequestException as exc:
        logger.warning("來源抓取失敗（略過不中斷） %s -> %s", url, exc)
        return None


def now_tw() -> datetime:
    """取得目前台灣時間 (UTC+8)"""
    return datetime.now(TW_TZ)


def parse_roc_datetime(date_str: str, time_str: str = "000000") -> str:
    """
    安全解析民國年或西元年日期與時間，並轉為 UTC+8 (+08:00) ISO 字串：
    - 相容 `1151217`、`115/12/17`、`115-12-17`、`20261217`、`2026/12/17`、`2026-12-17` 等格式
    - 相容 `143000`、`14:30:00`、`14:30`、`93000` 等時間格式
    - 解析失敗時安全回傳當前台北時間而不報錯
    """
    fallback = now_tw().isoformat(timespec="seconds")
    raw_date = str(date_str or "").strip()
    if not raw_date:
        return fallback

    year: int | None = None
    month: int | None = None
    day: int | None = None

    # 1. 分隔符格式：115/12/17、115-12-17、2026/12/17、2026-12-17
    sep_match = re.match(r"^(\d{2,4})[/\-.](\d{1,2})[/\-.](\d{1,2})$", raw_date)
    if sep_match:
        y, m, d = (
            int(sep_match.group(1)),
            int(sep_match.group(2)),
            int(sep_match.group(3)),
        )
        year = y + 1911 if y < 1911 else y
        month, day = m, d
    else:
        digits = re.sub(r"\D", "", raw_date)
        if len(digits) == 8:
            # 西元年 YYYYMMDD
            year = int(digits[:4])
            month = int(digits[4:6])
            day = int(digits[6:8])
        elif len(digits) == 7:
            # 民國年 YYYMMDD (例如 1151217)
            year = int(digits[:3]) + 1911
            month = int(digits[3:5])
            day = int(digits[5:7])
        elif len(digits) == 6:
            # 民國年 YYMMDD (例如 991217)
            year = int(digits[:2]) + 1911
            month = int(digits[2:4])
            day = int(digits[4:6])

    if year is None or month is None or day is None:
        return fallback

    # 解析時間（預設 00:00:00）
    hour, minute, second = 0, 0, 0
    raw_time = str(time_str or "").strip()
    if raw_time:
        t_sep = re.match(r"^(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$", raw_time)
        if t_sep:
            hour = int(t_sep.group(1))
            minute = int(t_sep.group(2))
            second = int(t_sep.group(3) or 0)
        else:
            t_digits = re.sub(r"\D", "", raw_time)
            if len(t_digits) == 4:
                hour, minute = int(t_digits[:2]), int(t_digits[2:4])
            elif len(t_digits) in (5, 6):
                padded = t_digits.zfill(6)
                hour = int(padded[:2])
                minute = int(padded[2:4])
                second = int(padded[4:6])

    try:
        dt = datetime(year, month, day, hour, minute, second, tzinfo=TW_TZ)
        return dt.isoformat(timespec="seconds")
    except ValueError:
        return fallback


def _pick_first_field(record: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = record.get(key)
        if val is not None:
            s = re.sub(r"\s+", " ", str(val)).strip()
            if s:
                return s
    return ""


def fetch_tw_mops_announcements(
    logger: logging.Logger,
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """
    上市 (TWSE t187ap04_L) + 上櫃 (TPEx mopsfin_t187ap04_O) 重大訊息統一轉接器。
    統一輸出格式：{code, name, subject, description, published_at, market, seq, raw_date}
    任一端點失敗或單筆欄位缺失僅記錄 warning 不中斷主流程。
    """
    endpoints = [
        ("TWSE", TWSE_MOPS_URL),
        ("TPEx", TPEX_MOPS_URL),
    ]
    normalized: list[dict[str, str]] = []
    counts = {"TWSE": 0, "TPEx": 0}

    for market, url in endpoints:
        resp = safe_http_get(url, logger=logger)
        if resp is None:
            continue

        try:
            records = resp.json()
        except Exception as exc:
            logger.warning("解析 %s OpenAPI JSON 失敗（略過）: %s", market, exc)
            continue

        if not isinstance(records, list):
            logger.warning("%s OpenAPI 回傳非陣列格式（略過）。", market)
            continue

        skipped = 0
        for raw_rec in records:
            if not isinstance(raw_rec, dict):
                skipped += 1
                continue

            # 清理官方 OpenAPI 偶發的欄位名稱尾端空白（例如 TWSE 的 "主旨 "）
            rec = {str(k).strip(): v for k, v in raw_rec.items()}

            code = _pick_first_field(
                rec,
                ("公司代號", "SecuritiesCompanyCode", "CompanyCode", "Code"),
            )
            name = _pick_first_field(
                rec,
                ("公司簡稱", "公司名稱", "CompanyName", "Name"),
            )
            subject = _pick_first_field(rec, ("主旨", "Subject", "Title"))
            description = _pick_first_field(
                rec, ("說明", "Description", "Content", "主旨", "Subject")
            )
            raw_date = _pick_first_field(
                rec,
                (
                    "發言日期",
                    "DateOfSpokesman",
                    "Date",
                    "出表日期",
                    "ReportDate",
                ),
            )
            raw_time = _pick_first_field(
                rec, ("發言時間", "TimeOfSpokesman", "Time")
            )
            seq = _pick_first_field(rec, ("序號", "SeqNo", "Sequence"))

            if not code or not subject:
                skipped += 1
                continue

            normalized.append(
                {
                    "code": code,
                    "name": name or code,
                    "subject": subject,
                    "description": description or subject,
                    "published_at": parse_roc_datetime(raw_date, raw_time),
                    "market": market,
                    "seq": seq,
                    "raw_date": raw_date,
                }
            )
            counts[market] += 1

        if skipped > 0:
            logger.warning("%s OpenAPI 有 %d 筆紀錄缺少必要欄位已略過。", market, skipped)
        logger.info("%s OpenAPI 重訊抓取完成：有效解析 %d 筆。", market, counts[market])

    return normalized, counts


def slugify_ascii(text: str, date_prefix: str, fallback_suffix: str) -> str:
    """將文字清理為合法英文 SEO slug（格式：YYYY-MM-DD-short-keyword）"""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    if not cleaned:
        cleaned = f"flash-{fallback_suffix[:8]}"
    if not re.match(r"^\d{4}-\d{2}-\d{2}-", cleaned):
        cleaned = f"{date_prefix}-{cleaned}"
    return cleaned[:90].rstrip("-")


def enforce_compliance_text(text: str | None) -> str | None:
    """額外防呆檢查：若模型意外輸出禁詞，替換為中性客觀用語"""
    if not text:
        return text
    result = text
    for term in FORBIDDEN_ADVISORY_TERMS:
        if term in result:
            result = result.replace(term, "市場關注")
    return result


def warm_vercel_cache(logger: logging.Logger, paths: tuple[str, ...] = ("/",)) -> None:
    """
    寫入 Supabase 後主動對 Vercel 正式站發送兩次輕量 GET（間隔 3 秒）：
    第 1 次觸發 ISR Stale-While-Revalidate 背景重建，第 2 次確認邊緣節點已暖機為最新 HTML，
    讓網頁前端在每次排程結束後立刻看到最新新聞與綜合報告。
    """
    site_url = (
        os.environ.get("NEXT_PUBLIC_SITE_URL") or "https://tw-jin1010.vercel.app"
    ).strip().rstrip("/")
    if not site_url.startswith("http"):
        return

    for path in paths:
        url = f"{site_url}{path}"
        resp1 = safe_http_get(url, logger=logger, timeout=10)
        if resp1 is None:
            continue
        cache1 = resp1.headers.get("x-vercel-cache", "")
        if cache1 in ("STALE", "MISS"):
            time.sleep(3)
            resp2 = safe_http_get(url, logger=logger, timeout=10)
            cache2 = resp2.headers.get("x-vercel-cache", "") if resp2 is not None else "err"
            logger.info("已自動刷新 Vercel 前端快取 %s (%s -> %s)", path, cache1, cache2)
        else:
            logger.info("已檢查 Vercel 前端快取 %s (%s)", path, cache1 or "OK")
