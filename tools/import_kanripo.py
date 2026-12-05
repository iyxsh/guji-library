#!/usr/bin/env python3
"""從 Kanripo 原始文本批量生成本站書目（僅使用 Python 標準庫）。

用法：
  python tools/import_kanripo.py --list
  python tools/import_kanripo.py --only xinjing --output-root /tmp/kanripo-books
  python tools/import_kanripo.py

預設寫入 data/books；每 20 個原始文件合成一個「在線分編」，不冒充原書卷次。
下載與解析全部成功後才替換目標書目。生成後請運行 python tools/build.py。
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
FILES_PER_VOLUME = 20
RAW_ROOT = "https://raw.githubusercontent.com/kanripo"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REPO_RE = re.compile(r"^KR[0-9][a-z][0-9]{4}$")
ORG_LINK_RE = re.compile(r"\[\[file:([^\]]+)\]\[([^\]]+)\]\]")
PB_RE = re.compile(r"<pb:[^>]*>")
ORG_TARGET_RE = re.compile(r"<<[^>\n]+>>")
HEADING_RE = re.compile(r"^(\*+)\s+(.+?)\s*$")
CODE_RE = re.compile(r"^([AB]?\d+(?:\.\d+)*|[AB])(?=\s|[〈《])")
NO_NUMBER_RE = re.compile(r"^No\.\s*\d+\b.*$", re.IGNORECASE)
SOURCE_NOTE = "古籍原文屬公有領域，數字整理權利歸原項目；未逐字校勘。"


@dataclass(frozen=True)
class Book:
    id: str
    repo: str
    title: str
    dynasty: str
    author: str
    category: str
    subcategory: str
    source: str
    description: str
    topics: tuple[str, ...]
    tags: tuple[str, ...]


BOOKS = (
    Book(
        id="zhouyi", repo="KR1a0001", title="周易", dynasty="先秦", author="佚名",
        category="jing", subcategory="yi", source="https://github.com/kanripo/KR1a0001",
        description="以卦爻辭及《易傳》探究變化之道的中國古代經典。",
        topics=("classics", "thought"), tags=("易經", "卦爻", "先秦"),
    ),
    Book(
        id="shangshu", repo="KR1b0001", title="尚書", dynasty="先秦", author="佚名",
        category="jing", subcategory="shu", source="https://github.com/kanripo/KR1b0001",
        description="匯存上古政令、誓誥與歷史言論的經典文獻。",
        topics=("classics", "history"), tags=("書經", "上古史", "政令"),
    ),
    Book(
        id="liji", repo="KR1d0052", title="禮記", dynasty="西漢", author="戴聖輯",
        category="jing", subcategory="li", source="https://github.com/kanripo/KR1d0052",
        description="記述先秦禮制、禮義與儒家思想的禮學經典。",
        topics=("classics", "thought"), tags=("禮學", "儒家", "先秦"),
    ),
    Book(
        id="zuozhuan", repo="KR1e0001", title="春秋左傳", dynasty="春秋", author="左丘明（傳）",
        category="jing", subcategory="chunqiu", source="https://github.com/kanripo/KR1e0001",
        description="依魯國十二公編年記事，詳述春秋時期政治與列國史事。",
        topics=("classics", "history"), tags=("左傳", "春秋", "編年史"),
    ),
    Book(
        id="shiji", repo="KR2a0001", title="史記", dynasty="西漢", author="司馬遷",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0001",
        description="以本紀、表、書、世家、列傳記述上古至漢代歷史的紀傳體通史。",
        topics=("classics", "history"), tags=("紀傳體", "通史", "司馬遷"),
    ),
    Book(
        id="hanshu", repo="KR2a0007", title="漢書", dynasty="東漢", author="班固",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0007",
        description="記述西漢一代史事的紀傳體斷代史，Kanripo 題作《前漢書》。",
        topics=("classics", "history"), tags=("前漢書", "西漢史", "紀傳體"),
    ),
    Book(
        id="houhanshu", repo="KR2a0009", title="後漢書", dynasty="南朝宋", author="范曄",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0009",
        description="記述東漢歷史與人物的紀傳體斷代史。",
        topics=("classics", "history"), tags=("東漢史", "紀傳體", "范曄"),
    ),
    Book(
        id="sanguozhi", repo="KR2a0012", title="三國志", dynasty="西晉", author="陳壽",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0012",
        description="分魏、蜀、吳三書記述三國時期歷史的紀傳體史籍。",
        topics=("classics", "history"), tags=("三國史", "紀傳體", "陳壽"),
    ),
    Book(
        id="zizhitongjian", repo="KR2b0007", title="資治通鑑", dynasty="北宋", author="司馬光",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0007",
        description="按年編次戰國至五代史事的大型編年體通史。",
        topics=("classics", "history"), tags=("編年體", "通史", "司馬光"),
    ),
    Book(
        id="laozi", repo="KR5c0057", title="老子", dynasty="春秋", author="老子",
        category="zi", subcategory="daojia", source="https://github.com/kanripo/KR5c0057",
        description="以道與德為核心的先秦道家經典，又稱《道德經》。",
        topics=("classics", "thought", "religion"), tags=("道德經", "道家", "先秦"),
    ),
    Book(
        id="zhuangzi", repo="KR5c0126", title="莊子", dynasty="戰國", author="莊周",
        category="zi", subcategory="daojia", source="https://github.com/kanripo/KR5c0126",
        description="以寓言、重言與卮言闡發道家思想的先秦經典。",
        topics=("classics", "thought", "literature"), tags=("南華真經", "道家", "寓言"),
    ),
    Book(
        id="xunzi", repo="KR3a0002", title="荀子", dynasty="戰國", author="荀況",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0002",
        description="系統論述禮法、修身、政治與認知問題的先秦儒家著作。",
        topics=("classics", "thought"), tags=("儒家", "荀況", "先秦"),
    ),
    Book(
        id="mozi", repo="KR3j0002", title="墨子", dynasty="戰國", author="墨翟及其後學",
        category="zi", subcategory="mojia", source="https://github.com/kanripo/KR3j0002",
        description="保存兼愛、非攻、尚賢等墨家學說與相關論辯的文獻。",
        topics=("classics", "thought"), tags=("墨家", "墨翟", "先秦"),
    ),
    Book(
        id="hanfeizi", repo="KR3c0005", title="韓非子", dynasty="戰國", author="韓非",
        category="zi", subcategory="fajia", source="https://github.com/kanripo/KR3c0005",
        description="論述法、術、勢與君主治理之術的先秦法家著作。",
        topics=("classics", "thought"), tags=("法家", "韓非", "先秦"),
    ),
    Book(
        id="sunzi", repo="KR3b0003", title="孫子", dynasty="春秋", author="孫武",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0003",
        description="論述戰略、軍形、兵勢與用間等軍事原則的兵學經典。",
        topics=("classics", "thought"), tags=("孫子兵法", "兵家", "孫武"),
    ),
    Book(
        id="zhanguoce", repo="KR2e0003", title="戰國策", dynasty="西漢", author="劉向輯",
        category="shi", subcategory="zashi", source="https://github.com/kanripo/KR2e0003",
        description="彙編戰國時期策士言行與列國政治外交事跡的史籍。",
        topics=("classics", "history", "literature"), tags=("戰國史", "策士", "劉向"),
    ),
    Book(
        id="guoyu", repo="KR2e0001", title="國語", dynasty="春秋", author="左丘明（傳）",
        category="shi", subcategory="zashi", source="https://github.com/kanripo/KR2e0001",
        description="分國記錄周、魯、齊、晉等國歷史言論的先秦史籍。",
        topics=("classics", "history"), tags=("國別史", "先秦史", "語類文獻"),
    ),
    Book(
        id="shanhaijing", repo="KR3l0090", title="山海經", dynasty="先秦至漢", author="佚名",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR3l0090",
        description="記述山川地理、物產、神話與四方民族傳說的古代文獻。",
        topics=("classics", "history", "religion"), tags=("地理", "神話", "博物"),
    ),
    Book(
        id="shishuoxinyu", repo="KR3l0002", title="世說新語", dynasty="南朝宋", author="劉義慶",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0002",
        description="分門記錄漢末至東晉士族人物言行與軼事的筆記。",
        topics=("classics", "literature", "history"), tags=("志人小說", "魏晉風度", "劉義慶"),
    ),
    Book(
        id="shuijingzhu", repo="KR2k0058", title="水經注", dynasty="北魏", author="酈道元",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0058",
        description="以水道為綱，兼記山川、城邑、史跡與風物的地理著作。",
        topics=("classics", "history", "literature"), tags=("地理", "水文", "酈道元"),
    ),
    Book(
        id="qiminyaoshu", repo="KR3d0001", title="齊民要術", dynasty="北魏", author="賈思勰",
        category="zi", subcategory="nongjia", source="https://github.com/kanripo/KR3d0001",
        description="系統記述農業生產、食品加工與民生技術的農學著作。",
        topics=("classics", "history"), tags=("農學", "技術", "賈思勰"),
    ),
    Book(
        id="suwen", repo="KR3e0001", title="黃帝內經素問", dynasty="先秦至漢", author="佚名",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0001",
        description="闡述醫理、診法、病因與養生思想的醫學經典；底本含歷代校注。",
        topics=("classics", "thought"), tags=("黃帝內經", "醫學", "素問"),
    ),
    Book(
        id="lingshu", repo="KR3e0002", title="靈樞經", dynasty="先秦至漢", author="佚名",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0002",
        description="《黃帝內經》的重要組成部分，詳論經脈、臟腑與針刺理論。",
        topics=("classics", "thought"), tags=("黃帝內經", "醫學", "針灸"),
    ),
    Book(
        id="mengxibitan", repo="KR3j0092", title="夢溪筆談", dynasty="北宋", author="沈括",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0092",
        description="廣涉天文、算學、物理、工程、醫藥與藝文的宋代筆記。",
        topics=("classics", "history", "literature"), tags=("筆記", "科技史", "沈括"),
    ),
    Book(
        id="chajing", repo="KR3i0019", title="茶經", dynasty="唐", author="陸羽",
        category="zi", subcategory="pulu", source="https://github.com/kanripo/KR3i0019",
        description="論述茶之源、具、造、器、煮、飲與產地的茶學專著。",
        topics=("classics", "history"), tags=("茶學", "陸羽", "唐代"),
    ),
    Book(
        id="wenxindiaolong", repo="KR4i0001", title="文心雕龍", dynasty="南朝梁", author="劉勰",
        category="ji", subcategory="shiwenping", source="https://github.com/kanripo/KR4i0001",
        description="系統討論文章體制、創作方法與批評原則的文學理論著作。",
        topics=("classics", "literature"), tags=("文學理論", "詩文評", "劉勰"),
    ),
    Book(
        id="xinjing", repo="KR6c0128", title="般若波羅蜜多心經", dynasty="唐", author="玄奘譯",
        category="zi", subcategory="shijia", source="https://github.com/kanripo/KR6c0128",
        description="玄奘譯本《心經》，底本並存原文件所收序文。",
        topics=("classics", "religion"), tags=("心經", "般若", "玄奘"),
    ),
    Book(
        id="jingangjing", repo="KR6c0023", title="金剛般若波羅蜜經", dynasty="後秦", author="鳩摩羅什譯",
        category="zi", subcategory="shijia", source="https://github.com/kanripo/KR6c0023",
        description="鳩摩羅什譯《金剛經》，闡說般若空義的大乘佛教經典。",
        topics=("classics", "religion"), tags=("金剛經", "般若", "鳩摩羅什"),
    ),
    Book(
        id="liuzutanjing", repo="KR6q0083", title="六祖大師法寶壇經", dynasty="元", author="宗寶編",
        category="zi", subcategory="shijia", source="https://github.com/kanripo/KR6q0083",
        description="記述惠能生平與禪法思想的宗寶編本《六祖壇經》。",
        topics=("classics", "religion"), tags=("六祖壇經", "禪宗", "惠能"),
    ),
    Book(
        id="bencaogangmu", repo="KR3e0079", title="本草綱目", dynasty="明", author="李時珍",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0079",
        description="系統彙考藥物名實、性味、主治與相關文獻的本草學巨著。",
        topics=("classics", "history"), tags=("本草", "藥物學", "李時珍"),
    ),
    Book(
        id="wenxuan", repo="KR4h0001", title="文選", dynasty="南朝梁", author="蕭統編",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0001",
        description="選錄先秦至南朝詩文的大型總集，又稱《昭明文選》。",
        topics=("classics", "literature"), tags=("昭明文選", "詩文總集", "蕭統"),
    ),
    Book(
        id="xiaojing", repo="KR1f0001", title="孝經", dynasty="先秦至漢", author="佚名",
        category="jing", subcategory="xiaojing", source="https://github.com/kanripo/KR1f0001",
        description="論述孝道、孝行與社會倫理的儒家經典。",
        topics=("classics", "thought"), tags=("孝道", "儒家", "倫理"),
    ),
    Book(
        id="zhouli", repo="KR1d0001", title="周禮", dynasty="先秦至漢", author="佚名",
        category="jing", subcategory="li", source="https://github.com/kanripo/KR1d0001",
        description="以六官體系記述官制、職掌與禮制的儒家經典。",
        topics=("classics", "history", "thought"), tags=("周官", "禮制", "官制"),
    ),
    Book(
        id="jinshu", repo="KR2a0015", title="晉書", dynasty="唐", author="房玄齡等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0015",
        description="記述西晉、東晉及十六國相關史事的紀傳體史書。",
        topics=("classics", "history"), tags=("兩晉史", "十六國", "紀傳體"),
    ),
    Book(
        id="songshu", repo="KR2a0016", title="宋書", dynasty="南朝梁", author="沈約",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0016",
        description="記述南朝劉宋一代歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("劉宋史", "南北朝", "沈約"),
    ),
    Book(
        id="nanqishu", repo="KR2a0017", title="南齊書", dynasty="南朝梁", author="蕭子顯",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0017",
        description="記述南朝蕭齊一代歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("南齊史", "南北朝", "蕭子顯"),
    ),
    Book(
        id="liangshu", repo="KR2a0018", title="梁書", dynasty="唐", author="姚思廉",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0018",
        description="記述南朝蕭梁一代歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("蕭梁史", "南北朝", "姚思廉"),
    ),
    Book(
        id="chenshu", repo="KR2a0019", title="陳書", dynasty="唐", author="姚思廉",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0019",
        description="記述南朝陳氏一代歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("南陳史", "南北朝", "姚思廉"),
    ),
    Book(
        id="weishu", repo="KR2a0020", title="魏書", dynasty="北齊", author="魏收",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0020",
        description="記述北魏及東魏歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("北魏史", "東魏史", "魏收"),
    ),
    Book(
        id="beiqishu", repo="KR2a0021", title="北齊書", dynasty="唐", author="李百藥",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0021",
        description="記述北齊一代歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("北齊史", "南北朝", "李百藥"),
    ),
    Book(
        id="zhoushu", repo="KR2a0022", title="周書", dynasty="唐", author="令狐德棻等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0022",
        description="記述西魏、北周歷史的紀傳體斷代史。",
        topics=("classics", "history"), tags=("北周史", "西魏史", "紀傳體"),
    ),
    Book(
        id="suishu", repo="KR2a0023", title="隋書", dynasty="唐", author="魏徵等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0023",
        description="記述隋朝歷史並匯存五代史志的紀傳體史書。",
        topics=("classics", "history"), tags=("隋代史", "五代史志", "魏徵"),
    ),
    Book(
        id="nanshi", repo="KR2a0024", title="南史", dynasty="唐", author="李延壽",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0024",
        description="貫通宋、齊、梁、陳四代史事的紀傳體通史。",
        topics=("classics", "history"), tags=("南朝史", "李延壽", "紀傳體"),
    ),
    Book(
        id="beishi", repo="KR2a0025", title="北史", dynasty="唐", author="李延壽",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0025",
        description="貫通北魏至隋代北方諸朝史事的紀傳體通史。",
        topics=("classics", "history"), tags=("北朝史", "李延壽", "紀傳體"),
    ),
    Book(
        id="jiutangshu", repo="KR2a0026", title="舊唐書", dynasty="後晉", author="劉昫等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0026",
        description="五代後晉官修的唐代紀傳體史書。",
        topics=("classics", "history"), tags=("唐代史", "劉昫", "紀傳體"),
    ),
    Book(
        id="xintangshu", repo="KR2a0027", title="新唐書", dynasty="北宋", author="歐陽修、宋祁等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0027",
        description="北宋重修的唐代紀傳體史書，含本紀、志、表與列傳。",
        topics=("classics", "history"), tags=("唐代史", "歐陽修", "宋祁"),
    ),
    Book(
        id="jiuwudaishi", repo="KR2a0029", title="舊五代史", dynasty="北宋", author="薛居正等",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0029",
        description="記述梁、唐、晉、漢、周五代歷史的紀傳體史書。",
        topics=("classics", "history"), tags=("五代史", "薛居正", "紀傳體"),
    ),
    Book(
        id="xinwudaishi", repo="KR2a0030", title="新五代史", dynasty="北宋", author="歐陽修",
        category="shi", subcategory="zhengshi", source="https://github.com/kanripo/KR2a0030",
        description="歐陽修私修的五代紀傳體史書，又稱《五代史記》。",
        topics=("classics", "history"), tags=("五代史記", "歐陽修", "五代史"),
    ),
    Book(
        id="kongzijiayu", repo="KR3a0001", title="孔子家語", dynasty="三國魏", author="王肅注",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0001",
        description="彙錄孔子及其弟子言行、禮制與政治論說的儒家文獻。",
        topics=("classics", "thought"), tags=("孔子", "儒家", "王肅"),
    ),
    Book(
        id="kongcongzi", repo="KR3a0003", title="孔叢子", dynasty="秦漢", author="孔鮒（舊題）",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0003",
        description="舊題孔鮒所編，記述孔氏先世言行與儒家議論的文獻。",
        topics=("classics", "thought"), tags=("孔氏", "儒家", "舊題文獻"),
    ),
    Book(
        id="xinyu", repo="KR3a0004", title="新語", dynasty="西漢", author="陸賈",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0004",
        description="陸賈論述治國、修身與儒家政治理想的著作。",
        topics=("classics", "thought"), tags=("陸賈", "儒家", "西漢"),
    ),
    Book(
        id="xinshu", repo="KR3a0005", title="新書", dynasty="西漢", author="賈誼",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0005",
        description="匯存賈誼政論、禮制思想與時事奏議的著作。",
        topics=("classics", "thought", "history"), tags=("賈誼", "政論", "西漢"),
    ),
    Book(
        id="yantielun", repo="KR3a0006", title="鹽鐵論", dynasty="西漢", author="桓寬",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0006",
        description="根據鹽鐵會議記錄整理的漢代政治經濟論辯文獻。",
        topics=("classics", "thought", "history"), tags=("鹽鐵會議", "經濟史", "桓寬"),
    ),
    Book(
        id="shuoyuan", repo="KR3a0007", title="說苑", dynasty="西漢", author="劉向",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0007",
        description="分類採錄先秦至漢代故事與言論，以闡明儒家義理。",
        topics=("classics", "thought", "literature"), tags=("劉向", "儒家", "逸事"),
    ),
    Book(
        id="xinxu", repo="KR3a0008", title="新序", dynasty="西漢", author="劉向",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0008",
        description="採錄歷史言行與政治故事，藉古事闡明治道與勸誡。",
        topics=("classics", "thought", "history"), tags=("劉向", "政論", "歷史故事"),
    ),
    Book(
        id="yangzifayan", repo="KR3a0009", title="揚子法言", dynasty="西漢", author="揚雄",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0009",
        description="以問答形式論述儒家倫理、學問與政治的著作。",
        topics=("classics", "thought"), tags=("揚雄", "法言", "儒家"),
    ),
    Book(
        id="qianfulun", repo="KR3a0010", title="潛夫論", dynasty="東漢", author="王符",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0010",
        description="評議東漢政治、社會風俗與人才問題的思想論著。",
        topics=("classics", "thought", "history"), tags=("王符", "東漢", "政論"),
    ),
    Book(
        id="liutao", repo="KR3b0002", title="六韜", dynasty="先秦至漢", author="呂尚（舊題）",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0002",
        description="舊題呂尚所作，以文、武、龍、虎、豹、犬六韜論兵政。",
        topics=("classics", "thought"), tags=("兵法", "呂尚", "六韜"),
    ),
    Book(
        id="wuzi", repo="KR3b0004", title="吳子", dynasty="戰國", author="吳起",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0004",
        description="記述吳起論治軍、將略與國家治理的兵學著作。",
        topics=("classics", "thought"), tags=("吳起", "兵法", "戰國"),
    ),
    Book(
        id="simafa", repo="KR3b0005", title="司馬法", dynasty="戰國", author="司馬穰苴（舊題）",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0005",
        description="保存古代軍禮、軍制與用兵原則的兵學文獻。",
        topics=("classics", "thought", "history"), tags=("司馬穰苴", "軍禮", "兵法"),
    ),
    Book(
        id="weiliaozi", repo="KR3b0006", title="尉繚子", dynasty="戰國", author="尉繚",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0006",
        description="論述軍政、軍制、作戰與治軍原則的戰國兵書。",
        topics=("classics", "thought"), tags=("尉繚", "兵法", "軍制"),
    ),
    Book(
        id="sanlue", repo="KR3b0007", title="黃石公三略", dynasty="秦漢", author="黃石公（舊題）",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3b0007",
        description="舊題黃石公所作，分上、中、下三略論兵謀與治國。",
        topics=("classics", "thought"), tags=("三略", "黃石公", "兵法"),
    ),
    Book(
        id="guanzi", repo="KR3c0001", title="管子", dynasty="先秦至漢", author="管仲（舊題）",
        category="zi", subcategory="fajia", source="https://github.com/kanripo/KR3c0001",
        description="匯集政治、經濟、軍事與哲學論說的古代子書。",
        topics=("classics", "thought", "history"), tags=("管仲", "法家", "治國"),
    ),
    Book(
        id="dengzi", repo="KR3c0003", title="鄧子", dynasty="春秋", author="鄧析（舊題）",
        category="zi", subcategory="mingjia", source="https://github.com/kanripo/KR3c0003",
        description="舊題鄧析所作，保存名辯與治術相關論說的子書。",
        topics=("classics", "thought"), tags=("鄧析", "名家", "名辯"),
    ),
    Book(
        id="shangzi", repo="KR3c0004", title="商子", dynasty="戰國", author="商鞅及其後學",
        category="zi", subcategory="fajia", source="https://github.com/kanripo/KR3c0004",
        description="論述耕戰、法令、賞罰與國家治理的法家著作。",
        topics=("classics", "thought", "history"), tags=("商鞅", "法家", "變法"),
    ),
    Book(
        id="nanjing", repo="KR3e0003", title="黃帝八十一難經", dynasty="先秦至漢", author="秦越人（舊題）",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0003",
        description="以八十一難問答闡發醫理的經典；底本含王翰林集注。",
        topics=("classics", "thought"), tags=("難經", "醫學", "集注"),
    ),
    Book(
        id="zhenjiujiayijing", repo="KR3e0005", title="鍼灸甲乙經", dynasty="西晉", author="皇甫謐",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0005",
        description="系統整理經絡、腧穴與鍼灸診療理論的醫學著作。",
        topics=("classics", "thought"), tags=("鍼灸", "皇甫謐", "經絡"),
    ),
    Book(
        id="jinguiyaolue", repo="KR3e0007", title="金匱要略方論", dynasty="東漢", author="張仲景",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0007",
        description="論述雜病辨證、治法與方劑的中醫經典。",
        topics=("classics", "thought"), tags=("金匱要略", "張仲景", "方劑"),
    ),
    Book(
        id="zhoubisuanjing", repo="KR3f0001", title="周髀算經", dynasty="漢", author="佚名",
        category="zi", subcategory="tianwen", source="https://github.com/kanripo/KR3f0001",
        description="以勾股、測望與蓋天說論述古代數學和天文的典籍。",
        topics=("classics", "thought"), tags=("算學", "天文", "勾股"),
    ),
    Book(
        id="xinyixiangfayao", repo="KR3f0002", title="新儀象法要", dynasty="北宋", author="蘇頌",
        category="zi", subcategory="tianwen", source="https://github.com/kanripo/KR3f0002",
        description="記述水運儀象臺構造、機械裝置與天文觀測的著作。",
        topics=("classics", "history"), tags=("蘇頌", "天文儀器", "科技史"),
    ),
    Book(
        id="yuzi", repo="KR3j0001", title="鬻子", dynasty="西周", author="鬻熊（舊題）",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0001",
        description="舊題鬻熊所作，保存古代政治與思想言論的子書。",
        topics=("classics", "thought"), tags=("鬻熊", "子書", "舊題文獻"),
    ),
    Book(
        id="zihuazi", repo="KR3j0003", title="子華子", dynasty="春秋", author="程本（舊題）",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0003",
        description="舊題程本所作、後世有所依托的古代思想論著。",
        topics=("classics", "thought"), tags=("子華子", "程本", "依托文獻"),
    ),
    Book(
        id="yinwenzi", repo="KR3j0004", title="尹文子", dynasty="戰國", author="尹文",
        category="zi", subcategory="mingjia", source="https://github.com/kanripo/KR3j0004",
        description="論述名實、形名與治國之道的戰國名家文獻。",
        topics=("classics", "thought"), tags=("尹文", "名家", "名實"),
    ),
    Book(
        id="shenzi", repo="KR3j0005", title="慎子", dynasty="戰國", author="慎到",
        category="zi", subcategory="fajia", source="https://github.com/kanripo/KR3j0005",
        description="保存慎到關於勢位、法治與因循思想的論說。",
        topics=("classics", "thought"), tags=("慎到", "法家", "勢治"),
    ),
    Book(
        id="heguanzi", repo="KR3j0006", title="鶡冠子", dynasty="戰國", author="鶡冠子（舊題）",
        category="zi", subcategory="daojia", source="https://github.com/kanripo/KR3j0006",
        description="兼論天道、政治與兵事，具有道家思想色彩的子書。",
        topics=("classics", "thought"), tags=("鶡冠子", "道家", "天道"),
    ),
    Book(
        id="gongsunlongzi", repo="KR3j0007", title="公孫龍子", dynasty="戰國", author="公孫龍",
        category="zi", subcategory="mingjia", source="https://github.com/kanripo/KR3j0007",
        description="以白馬、堅白等論題著稱的戰國名家論辯著作。",
        topics=("classics", "thought"), tags=("公孫龍", "名家", "白馬非馬"),
    ),
    Book(
        id="guiguzi", repo="KR3j0008", title="鬼谷子", dynasty="戰國", author="鬼谷子（舊題）",
        category="zi", subcategory="zonghengjia", source="https://github.com/kanripo/KR3j0008",
        description="論述捭闔、反應、揣情與謀略的縱橫家文獻。",
        topics=("classics", "thought"), tags=("鬼谷子", "縱橫家", "謀略"),
    ),
    Book(
        id="shipin", repo="KR4i0003", title="詩品", dynasty="南朝梁", author="鍾嶸",
        category="ji", subcategory="shiwenping", source="https://github.com/kanripo/KR4i0003",
        description="品評漢魏至齊梁五言詩人及其詩風源流的詩學著作。",
        topics=("classics", "literature"), tags=("鍾嶸", "五言詩", "詩學"),
    ),
    Book(
        id="wenzhangyuanqi", repo="KR4i0004", title="文章緣起", dynasty="南朝梁", author="任昉",
        category="ji", subcategory="shiwenping", source="https://github.com/kanripo/KR4i0004",
        description="考察各類文章體裁名稱與起源的文體論著作。",
        topics=("classics", "literature"), tags=("任昉", "文體論", "文章學"),
    ),
    Book(
        id="benshishi", repo="KR4i0005", title="本事詩", dynasty="唐", author="孟棨",
        category="ji", subcategory="shiwenping", source="https://github.com/kanripo/KR4i0005",
        description="記錄唐代詩歌創作本事、詩人軼事與相關故實。",
        topics=("classics", "literature", "history"), tags=("孟棨", "唐詩", "詩歌本事"),
    ),
    Book(
        id="liuyishihua", repo="KR4i0006", title="六一詩話", dynasty="北宋", author="歐陽修",
        category="ji", subcategory="shiwenping", source="https://github.com/kanripo/KR4i0006",
        description="歐陽修隨筆式評詩論藝的著作，開詩話一體之先。",
        topics=("classics", "literature"), tags=("歐陽修", "詩話", "北宋文學"),
    ),
    Book(
        id="yili", repo="KR1d0026", title="儀禮", dynasty="先秦至漢", author="佚名；鄭玄注",
        category="jing", subcategory="li", source="https://github.com/kanripo/KR1d0026",
        description="記載士冠、士昏、聘、射等禮儀及鄭玄注的三禮文獻。",
        topics=("classics", "history", "thought"), tags=("三禮", "禮制", "鄭玄"),
    ),
    Book(
        id="gongyangzhuan", repo="KR1e0007", title="春秋公羊經傳解詁", dynasty="東漢", author="何休解詁",
        category="jing", subcategory="chunqiu", source="https://github.com/kanripo/KR1e0007",
        description="何休解詁的《公羊傳》經傳文本，闡發春秋大義與歷史書法。",
        topics=("classics", "history", "thought"), tags=("公羊傳", "春秋", "何休"),
    ),
    Book(
        id="guliangzhuan", repo="KR1e0009", title="春秋穀梁傳", dynasty="東晉", author="范甯集解",
        category="jing", subcategory="chunqiu", source="https://github.com/kanripo/KR1e0009",
        description="《春秋》三傳之一，此本屬東晉范甯集解系統的經傳文本。",
        topics=("classics", "history", "thought"), tags=("穀梁傳", "春秋", "范甯"),
    ),
    Book(
        id="erya", repo="KR1j0002", title="爾雅", dynasty="先秦至漢", author="佚名；郭璞注",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1j0002",
        description="以訓詁方式解釋古今名物的早期辭書，此本含郭璞注。",
        topics=("classics", "philology"), tags=("訓詁", "辭書", "郭璞"),
    ),
    Book(
        id="fangyan", repo="KR1j0006", title="方言", dynasty="西漢", author="揚雄撰；郭璞注",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1j0006",
        description="採錄周秦漢代各地詞語及異稱，是研究漢代方言與詞彙的重要文獻。",
        topics=("classics", "philology", "history"), tags=("方言", "揚雄", "郭璞"),
    ),
    Book(
        id="shiming", repo="KR1j0007", title="釋名", dynasty="東漢", author="劉熙",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1j0007",
        description="以聲訓推求名物得名之由，保存東漢語詞、制度與生活資料。",
        topics=("classics", "philology"), tags=("聲訓", "劉熙", "訓詁"),
    ),
    Book(
        id="guangya", repo="KR1j0008", title="廣雅", dynasty="三國魏", author="張揖",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1j0008",
        description="張揖增廣《爾雅》而成的訓詁書，保存大量魏以前詞彙。",
        topics=("classics", "philology"), tags=("訓詁", "張揖", "辭書"),
    ),
    Book(
        id="jijiupian", repo="KR1j0017", title="急就篇", dynasty="西漢", author="史游撰；顏師古注",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1j0017",
        description="漢代蒙學字書，以韻語彙編姓名、器物、動植物等常用字詞，此本含顏師古注。",
        topics=("classics", "philology", "education"), tags=("蒙學", "字書", "顏師古"),
    ),
    Book(
        id="wuyuechunqiu", repo="KR2i0001", title="吴越春秋", dynasty="東漢", author="趙曄",
        category="shi", subcategory="zashi", source="https://github.com/kanripo/KR2i0001",
        description="記述吳、越興亡及伍子胥等人物事跡的東漢雜史。",
        topics=("classics", "history", "literature"), tags=("吳越史", "趙曄", "雜史"),
    ),
    Book(
        id="yuejueshu", repo="KR2i0002", title="越絶書", dynasty="東漢", author="袁康、吳平（舊題）",
        category="shi", subcategory="zashi", source="https://github.com/kanripo/KR2i0002",
        description="記述吳越地域史事、人物與政論的古代雜史。",
        topics=("classics", "history"), tags=("吳越史", "袁康", "雜史"),
    ),
    Book(
        id="zhenguanzhengyao", repo="KR2e0006", title="貞觀政要", dynasty="唐", author="吳兢",
        category="shi", subcategory="zashi", source="https://github.com/kanripo/KR2e0006",
        description="分類輯錄唐太宗與群臣問答、政論及貞觀治道。",
        topics=("classics", "history", "thought"), tags=("貞觀治道", "吳兢", "唐代政治"),
    ),
    Book(
        id="luoyangqielanji", repo="KR2k0090", title="洛陽伽藍記", dynasty="北魏", author="楊衒之",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0090",
        description="以北魏洛陽寺院為綱，兼記都城沿革、人物與社會風貌。",
        topics=("classics", "history", "religion"), tags=("北魏", "洛陽", "寺院"),
    ),
    Book(
        id="datangxiyuji", repo="KR2k0137", title="大唐西域記", dynasty="唐", author="玄奘述、辯機編",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0137",
        description="記述玄奘西行所見諸國地理、風俗、宗教與交通路線。",
        topics=("classics", "history", "religion"), tags=("玄奘", "西域", "行記"),
    ),
    Book(
        id="foguoji", repo="KR2k0136", title="佛國記", dynasty="東晉", author="釋法顯",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0136",
        description="法顯記述西行求法歷程及印度、師子國等地見聞的遊記。",
        topics=("classics", "history", "religion"), tags=("法顯", "求法", "行記"),
    ),
    Book(
        id="dongjingmenghualu", repo="KR2k0111", title="東京夢華錄", dynasty="南宋", author="孟元老",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0111",
        description="追記北宋東京坊市、節令、飲食與典禮的城市生活筆記。",
        topics=("classics", "history", "literature"), tags=("北宋", "開封", "城市風俗"),
    ),
    Book(
        id="lingwaidaida", repo="KR2k0116", title="嶺外代答", dynasty="南宋", author="周去非",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0116",
        description="記載嶺南地理、物產、民族與海外諸國見聞。",
        topics=("classics", "history"), tags=("嶺南", "周去非", "風土"),
    ),
    Book(
        id="guihaiyuhengzhi", repo="KR2k0115", title="桂海虞衡志", dynasty="南宋", author="范成大",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0115",
        description="范成大記述桂海山川、物產、風土與南方民族見聞。",
        topics=("classics", "history", "literature"), tags=("范成大", "廣西", "風土"),
    ),
    Book(
        id="lvshichunqiu", repo="KR3j0009", title="呂氏春秋", dynasty="戰國秦", author="呂不韋等編；高誘注",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0009",
        description="呂不韋門客集體編撰，兼采諸子以論治國、修身與自然時令。",
        topics=("classics", "thought"), tags=("呂不韋", "雜家", "高誘"),
    ),
    Book(
        id="huainanzi", repo="KR3j0010", title="淮南鴻烈解", dynasty="西漢", author="劉安等撰；高誘注",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0010",
        description="西漢淮南王劉安及其賓客撰述，會通道家與陰陽、天文、政論。",
        topics=("classics", "thought"), tags=("劉安", "淮南子", "高誘"),
    ),
    Book(
        id="lunheng", repo="KR3j0080", title="論衡", dynasty="東漢", author="王充",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0080",
        description="王充以問難和考實精神評論天人、性命、鬼神與俗說。",
        topics=("classics", "thought"), tags=("王充", "漢代思想", "考實"),
    ),
    Book(
        id="yanshijiaxun", repo="KR3j0014", title="顔氏家訓", dynasty="北齊", author="顏之推",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0014",
        description="顏之推論修身、治家、教育與文章，保存南北朝社會風俗。",
        topics=("classics", "thought", "education"), tags=("顏之推", "家訓", "南北朝"),
    ),
    Book(
        id="renwuzhi", repo="KR3j0011", title="人物志", dynasty="三國魏", author="劉劭",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0011",
        description="劉劭辨析人物才性、鑒識與任用，是魏晉人物品鑑的重要論著。",
        topics=("classics", "thought", "history"), tags=("劉劭", "才性", "人物品鑑"),
    ),
    Book(
        id="zhujieshanghanlun", repo="KR3e0008", title="注解傷寒論", dynasty="東漢（金注本）", author="張仲景撰；成無己注",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0008",
        description="張仲景傷寒學文本的成無己注本，逐條闡釋六經辨證與方治。",
        topics=("classics", "thought"), tags=("傷寒論", "張仲景", "成無己"),
    ),
    Book(
        id="zhouhoubeijifang", repo="KR3e0010", title="肘後備急方", dynasty="東晉", author="葛洪撰；陶弘景、楊用道增補",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0010",
        description="葛洪原撰的急救方書，後經陶弘景、楊用道增補，便於隨證檢方。",
        topics=("classics", "thought"), tags=("葛洪", "方劑", "急救"),
    ),
    Book(
        id="maijing", repo="KR3e0009", title="新刊王氏脈經", dynasty="西晉", author="王叔和",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0009",
        description="王叔和整理脈學與臟腑經絡診法，是現存重要脈學專著。",
        topics=("classics", "thought"), tags=("王叔和", "脈學", "診法"),
    ),
    Book(
        id="chaoshibingyuan", repo="KR3e0012", title="巢氏諸病源候總論", dynasty="隋", author="巢元方等",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0012",
        description="以病源、證候為綱論述各科疾病成因與症狀的隋代醫著。",
        topics=("classics", "thought"), tags=("巢元方", "病因", "證候"),
    ),
    Book(
        id="waitaimiyaofang", repo="KR3e0015", title="外臺祕要方", dynasty="唐", author="王燾",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0015",
        description="王燾彙輯唐以前醫論與方劑，保存大量已佚醫籍資料。",
        topics=("classics", "history"), tags=("王燾", "方劑", "唐代醫學"),
    ),
    Book(
        id="taipinghuiminhejijufang", repo="KR3e0033", title="太平惠民和劑局方", dynasty="北宋", author="陳師文等奉敕編",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0033",
        description="宋代官修成藥方書，按病證門類收載和劑局常用方。",
        topics=("classics", "history"), tags=("陳師文", "成藥", "方劑"),
    ),
    Book(
        id="yinshanzhengyao", repo="KR3i0043", title="飲膳正要", dynasty="元", author="忽思慧",
        category="zi", subcategory="pulu", source="https://github.com/kanripo/KR3i0043",
        description="忽思慧論述飲食營養、食療、食忌與宮廷膳饌的元代著作。",
        topics=("classics", "history"), tags=("忽思慧", "食療", "飲食"),
    ),
    Book(
        id="soushenji", repo="KR3l0099", title="搜神記", dynasty="東晉", author="干寶",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0099",
        description="干寶輯錄神靈、妖怪、變化與報應故事，是魏晉志怪代表作。",
        topics=("classics", "literature"), tags=("干寶", "志怪", "魏晉小說"),
    ),
    Book(
        id="bowuzhi", repo="KR3l0123", title="博物志", dynasty="西晉", author="張華",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0123",
        description="張華分類記述山川、異物、神話與雜聞的博物志怪文獻。",
        topics=("classics", "literature", "history"), tags=("張華", "博物", "志怪"),
    ),
    Book(
        id="xijingzaji", repo="KR3l0001", title="西京雜記", dynasty="漢", author="劉歆（舊題）",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0001",
        description="記述西漢長安宮室、人物、器物與逸聞的雜記，作者舊題劉歆。",
        topics=("classics", "literature", "history"), tags=("劉歆", "漢代逸聞", "長安"),
    ),
    Book(
        id="shiyiji", repo="KR3l0098", title="拾遺記", dynasty="前秦", author="王嘉",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0098",
        description="王嘉記述上古至晉代神異傳聞與帝王逸事，文辭富麗。",
        topics=("classics", "literature"), tags=("王嘉", "志怪", "前秦"),
    ),
    Book(
        id="beimengsuoyan", repo="KR3l0023", title="北夢瑣言", dynasty="北宋", author="孫光憲",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0023",
        description="孫光憲記錄唐五代政治、人物與士大夫逸事的筆記。",
        topics=("classics", "literature", "history"), tags=("孫光憲", "唐五代", "筆記"),
    ),
    Book(
        id="rizhilu", repo="KR3j0070", title="日知錄", dynasty="清", author="顧炎武",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0070",
        description="顧炎武考論經史、制度、地理、風俗與詩文的學術劄記。",
        topics=("classics", "history", "thought"), tags=("顧炎武", "考據", "學術筆記"),
    ),
    Book(
        id="wangzianji", repo="KR4c0003", title="王子安集", dynasty="唐", author="王勃",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0003",
        description="彙存王勃賦、詩、序、碑等作品，呈現初唐文學風貌。",
        topics=("classics", "literature"), tags=("王勃", "初唐", "別集"),
    ),
    Book(
        id="menghaoranji", repo="KR4c0025", title="孟浩然集", dynasty="唐", author="孟浩然",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0025",
        description="彙存孟浩然山水田園、行旅與贈答詩作，並收相關序文。",
        topics=("classics", "literature"), tags=("孟浩然", "山水田園", "唐詩"),
    ),
    Book(
        id="litaibaiwenji", repo="KR4c0012", title="李太白文集", dynasty="唐", author="李白",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0012",
        description="彙存李白詩文，涵蓋樂府、古近體詩及各類文章。",
        topics=("classics", "literature"), tags=("李白", "唐詩", "別集"),
    ),
    Book(
        id="gaochangshiji", repo="KR4c0023", title="高常侍集", dynasty="唐", author="高適",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0023",
        description="高適詩文別集，以邊塞、送別與感懷作品著稱。",
        topics=("classics", "literature"), tags=("高適", "邊塞詩", "別集"),
    ),
    Book(
        id="weicishishiji", repo="KR4c0033", title="韋刺史詩集", dynasty="唐", author="韋應物",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0033",
        description="韋應物詩歌別集，保存山水田園、酬贈與懷古作品。",
        topics=("classics", "literature"), tags=("韋應物", "山水田園", "唐詩"),
    ),
    Book(
        id="liuhedongji", repo="KR4c0048", title="柳河東集", dynasty="唐", author="柳宗元撰；韓醇音釋",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0048",
        description="柳宗元詩文別集，此本含宋韓醇音釋及外集。",
        topics=("classics", "literature"), tags=("柳宗元", "韓醇", "別集"),
    ),
    Book(
        id="baishiwenji", repo="KR4c0069", title="白氏文集", dynasty="唐", author="白居易",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0069",
        description="彙存白居易詩、賦、策、序、碑等作品的大型別集。",
        topics=("classics", "literature"), tags=("白居易", "唐代文學", "別集"),
    ),
    Book(
        id="yuanshichangqingji", repo="KR4c0068", title="元氏長慶集", dynasty="唐", author="元稹",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0068",
        description="元稹詩文別集，保存樂府、律詩、表狀、書序與碑誌。",
        topics=("classics", "literature"), tags=("元稹", "唐代文學", "別集"),
    ),
    Book(
        id="suxueshiwenji", repo="KR4d0034", title="蘇學士文集", dynasty="北宋", author="蘇舜欽",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4d0034",
        description="蘇舜欽詩文別集，保存其政治議論、書啟與詩歌作品。",
        topics=("classics", "literature"), tags=("蘇舜欽", "北宋文學", "別集"),
    ),
    Book(
        id="huaihaiji", repo="KR4d0091", title="淮海集", dynasty="北宋", author="秦觀",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4d0091",
        description="秦觀詩文別集，兼收詩、文與詞作，呈現北宋晚期文學面貌。",
        topics=("classics", "literature"), tags=("秦觀", "北宋文學", "別集"),
    ),
    Book(
        id="jianzhaiji", repo="KR4d0153", title="簡齋集", dynasty="南宋", author="陳與義",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4d0153",
        description="陳與義詩文別集，以兩宋之交的行旅、感時與詠物詩為重。",
        topics=("classics", "literature"), tags=("陳與義", "南宋詩", "別集"),
    ),
    Book(
        id="weinanwenji", repo="KR4d0268", title="渭南文集", dynasty="南宋", author="陸游",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4d0268",
        description="陸游文章別集，收序、記、書、碑、祭文等多體作品。",
        topics=("classics", "literature"), tags=("陸游", "南宋文學", "別集"),
    ),
    Book(
        id="fenmenjizhudugongbushi", repo="KR4c0018", title="分門集註杜工部詩", dynasty="唐（宋集註本）", author="杜甫撰；宋人集註",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0018",
        description="宋人彙集眾家注釋的杜甫詩集，按題材分門編次。",
        topics=("classics", "literature"), tags=("杜甫", "宋人集註", "唐詩"),
    ),
    Book(
        id="wangyouchengjijianzhu", repo="KR4c0022", title="王右丞集箋注", dynasty="唐（清箋注本）", author="王維撰；趙殿成箋注",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0022",
        description="王維詩文集，清趙殿成箋注並附相關考訂資料。",
        topics=("classics", "literature"), tags=("王維", "趙殿成", "唐詩"),
    ),
    Book(
        id="jingdianshiwen", repo="KR1g0003", title="經典釋文", dynasty="唐", author="陸德明",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0003",
        description="匯釋群經及《老子》《莊子》音義與文字異同的經學著作。",
        topics=("classics", "philology"), tags=("音義", "訓詁", "陸德明"),
    ),
    Book(
        id="liujingzhengwu", repo="KR1g0007", title="六經正誤", dynasty="南宋", author="毛居正",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0007",
        description="考辨六經文字訛誤與刊本異同的宋代校勘著作。",
        topics=("classics", "philology"), tags=("校勘", "六經", "毛居正"),
    ),
    Book(
        id="shixu", repo="KR1c0003", title="詩序", dynasty="先秦至漢", author="舊題子夏",
        category="jing", subcategory="shi", source="https://github.com/kanripo/KR1c0003",
        description="闡說《詩經》篇旨與詩教義理的傳統詩學文獻。",
        topics=("classics", "literature"), tags=("詩經", "詩學", "詩序"),
    ),
    Book(
        id="maoshicaomu", repo="KR1c0005", title="毛詩草木鳥獸蟲魚疏", dynasty="三國吳", author="陸璣",
        category="jing", subcategory="shi", source="https://github.com/kanripo/KR1c0005",
        description="考釋《毛詩》所載草木鳥獸蟲魚名物的博物學著作。",
        topics=("classics", "history"), tags=("毛詩", "名物", "陸璣"),
    ),
    Book(
        id="zhushujinian", repo="KR2b0001", title="竹書紀年", dynasty="先秦（晉人整理）", author="佚名",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0001",
        description="按年記述夏商周至戰國史事的古代編年文獻。",
        topics=("classics", "history"), tags=("編年史", "先秦史", "竹書"),
    ),
    Book(
        id="qianhanji", repo="KR2b0003", title="前漢紀", dynasty="東漢", author="荀悅",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0003",
        description="依《漢書》改編，按年記述西漢史事的編年體史書。",
        topics=("classics", "history"), tags=("西漢史", "編年體", "荀悅"),
    ),
    Book(
        id="houhanji", repo="KR2b0004", title="後漢紀", dynasty="東晉", author="袁宏",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0004",
        description="按年記述東漢史事並附史論的編年體史書。",
        topics=("classics", "history"), tags=("東漢史", "編年體", "袁宏"),
    ),
    Book(
        id="tangchuangye", repo="KR2b0006", title="唐創業起居注", dynasty="唐", author="溫大雅",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0006",
        description="記錄李淵起兵至唐朝建立前後軍政事迹的起居注。",
        topics=("classics", "history"), tags=("唐史", "起居注", "溫大雅"),
    ),
    Book(
        id="sanfuhuangtu", repo="KR2k0001", title="三輔黄圖", dynasty="漢至六朝", author="佚名",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0001",
        description="記述漢代長安三輔地區宮室、城郭與風物的地理文獻。",
        topics=("classics", "history"), tags=("長安", "宮室", "歷史地理"),
    ),
    Book(
        id="yuanhejunxianzhi", repo="KR2k0003", title="元和郡縣志", dynasty="唐", author="李吉甫",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0003",
        description="以唐代元和時期政區為綱記述沿革、山川與貢賦的地志。",
        topics=("classics", "history"), tags=("唐代地理", "郡縣", "李吉甫"),
    ),
    Book(
        id="yuanfengjiuyuzhi", repo="KR2k0005", title="元豐九域志", dynasty="北宋", author="王存等奉敕撰",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0005",
        description="記述北宋元豐年間州縣建置、地理與土貢的官方地志。",
        topics=("classics", "history"), tags=("宋代地理", "政區", "王存"),
    ),
    Book(
        id="yudiguangji", repo="KR2k0006", title="輿地廣記", dynasty="北宋", author="歐陽忞",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0006",
        description="綜述歷代政區沿革與宋代州縣地理的歷史地理著作。",
        topics=("classics", "history"), tags=("歷史地理", "政區沿革", "歐陽忞"),
    ),
    Book(
        id="wujuntujing", repo="KR2k0010", title="吳郡圖經續記", dynasty="北宋", author="朱長文",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0010",
        description="續補吳郡圖經，記述蘇州城邑、山水、人物與風俗。",
        topics=("classics", "history"), tags=("蘇州", "方志", "朱長文"),
    ),
    Book(
        id="chunxisanshanzhi", repo="KR2k0012", title="淳熙三山志", dynasty="南宋", author="梁克家",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0012",
        description="記述南宋福州及屬縣沿革、風土、人物與制度的方志。",
        topics=("classics", "history"), tags=("福州", "方志", "梁克家"),
    ),
    Book(
        id="wujunzhi", repo="KR2k0013", title="吳郡志", dynasty="南宋", author="范成大",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0013",
        description="系統記述平江府及吳地沿革、山川、物產與人物的方志。",
        topics=("classics", "history"), tags=("吳郡", "方志", "范成大"),
    ),
    Book(
        id="tongdian", repo="KR2m0001", title="通典", dynasty="唐", author="杜佑",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0001",
        description="分門記述上古至唐代典章制度沿革的大型政書。",
        topics=("classics", "history"), tags=("典章制度", "政書", "杜佑"),
    ),
    Book(
        id="tanghuiyao", repo="KR2m0002", title="唐會要", dynasty="北宋", author="王溥",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0002",
        description="分門彙錄唐代制度沿革、政事與社會文化資料的政書。",
        topics=("classics", "history"), tags=("唐代制度", "會要", "王溥"),
    ),
    Book(
        id="xihanhuiyao", repo="KR2m0006", title="西漢會要", dynasty="南宋", author="徐天麟",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0006",
        description="分門編次西漢典章制度與相關史事的會要體政書。",
        topics=("classics", "history"), tags=("西漢制度", "會要", "徐天麟"),
    ),
    Book(
        id="donghanhuiyao", repo="KR2m0007", title="東漢會要", dynasty="南宋", author="徐天麟",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0007",
        description="分門編次東漢典章制度與相關史事的會要體政書。",
        topics=("classics", "history"), tags=("東漢制度", "會要", "徐天麟"),
    ),
    Book(
        id="shenjian", repo="KR3a0011", title="申鑒", dynasty="東漢", author="荀悅",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0011",
        description="論述政體、時事、修身與治道的東漢儒家政論著作。",
        topics=("classics", "thought"), tags=("儒家", "政論", "荀悅"),
    ),
    Book(
        id="duduan", repo="KR3j0024", title="獨斷", dynasty="東漢", author="蔡邕",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0024",
        description="考述漢代帝王名號、禮制、服飾與朝廷儀注的典制著作。",
        topics=("classics", "history"), tags=("漢代制度", "禮制", "蔡邕"),
    ),
    Book(
        id="fuzi", repo="KR3a0013", title="傅子", dynasty="西晉", author="傅玄",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0013",
        description="保存傅玄政治、經濟、禮制與修身議論的晉代子書。",
        topics=("classics", "thought"), tags=("儒家", "政論", "傅玄"),
    ),
    Book(
        id="zhongshuo", repo="KR3a0014", title="中說", dynasty="隋", author="王通",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0014",
        description="以問答語錄形式保存王通及門人政治與儒學思想的著作。",
        topics=("classics", "thought"), tags=("文中子", "儒家", "王通"),
    ),
    Book(
        id="difan", repo="KR3a0016", title="帝範", dynasty="唐", author="李世民",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0016",
        description="唐太宗論述君德、納諫、用人與治國原則的帝王訓範。",
        topics=("classics", "thought"), tags=("帝範", "治道", "李世民"),
    ),
    Book(
        id="jiafan", repo="KR3a0020", title="家範", dynasty="北宋", author="司馬光",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0020",
        description="輯錄家庭倫理、親屬相處與治家事例的宋代家訓著作。",
        topics=("classics", "education"), tags=("家訓", "家庭倫理", "司馬光"),
    ),
    Book(
        id="tongrenzhenjiu", repo="KR3e0017", title="銅人鍼灸經", dynasty="宋", author="佚名",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0017",
        description="依經脈與腧穴論述鍼灸定位及主治的宋代醫籍。",
        topics=("classics", "thought"), tags=("鍼灸", "腧穴", "醫學"),
    ),
    Book(
        id="sushenliangfang", repo="KR3e0020", title="蘇沈良方", dynasty="北宋", author="蘇軾、沈括撰；後人輯",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0020",
        description="彙輯蘇軾、沈括相關醫藥論述與驗方的宋代方書。",
        topics=("classics", "thought"), tags=("方劑", "蘇軾", "沈括"),
    ),
    Book(
        id="guhuapinlu", repo="KR3h0001", title="古畫品錄", dynasty="南齊", author="謝赫",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0001",
        description="品評古代畫家並提出繪畫六法的早期畫論著作。",
        topics=("classics", "literature"), tags=("畫論", "六法", "謝赫"),
    ),
    Book(
        id="shupu", repo="KR3h0005", title="書譜", dynasty="唐", author="孫過庭",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0005",
        description="論述書法源流、技法、學習與鑒賞的唐代書論名作。",
        topics=("classics", "literature"), tags=("書法", "書論", "孫過庭"),
    ),
    Book(
        id="shuduan", repo="KR3h0006", title="書斷", dynasty="唐", author="張懷瓘",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0006",
        description="考述書體源流並品評歷代書家的書法理論著作。",
        topics=("classics", "literature"), tags=("書法", "書體", "張懷瓘"),
    ),
    Book(
        id="lidaiminghuaji", repo="KR3h0009", title="歷代名畫記", dynasty="唐", author="張彥遠",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0009",
        description="兼述繪畫史、畫家傳記、理論與收藏鑒賞的畫學著作。",
        topics=("classics", "literature", "history"), tags=("繪畫史", "畫論", "張彥遠"),
    ),
    Book(
        id="changduanjing", repo="KR3j0015", title="長短經", dynasty="唐", author="趙蕤",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0015",
        description="博採經史子集討論王霸、權變、用人與謀略的著作。",
        topics=("classics", "thought", "history"), tags=("謀略", "治道", "趙蕤"),
    ),
    Book(
        id="huashu", repo="KR3j0017", title="化書", dynasty="五代", author="譚峭",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0017",
        description="以變化觀念論說道術、社會與人生問題的五代子書。",
        topics=("classics", "thought"), tags=("化書", "變化", "譚峭"),
    ),
    Book(
        id="baihutong", repo="KR3j0023", title="白虎通德論", dynasty="東漢", author="班固等",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0023",
        description="彙錄白虎觀會議經學義理與禮制名物解釋的文獻。",
        topics=("classics", "thought"), tags=("白虎通", "經學", "禮制"),
    ),
    Book(
        id="fengsutongyi", repo="KR3j0081", title="風俗通義", dynasty="東漢", author="應劭",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0081",
        description="考辨風俗、名物、禮制與社會傳聞的東漢雜考著作。",
        topics=("classics", "history"), tags=("風俗", "名物", "應劭"),
    ),
    Book(
        id="fengshiwenjianji", repo="KR3j0083", title="封氏聞見記", dynasty="唐", author="封演",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0083",
        description="記錄唐代典章、風俗、人物與藝文見聞的筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "見聞", "封演"),
    ),
    Book(
        id="chaoyeqianzai", repo="KR3l0003", title="朝野僉載", dynasty="唐", author="張鷟",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0003",
        description="記述隋唐朝野逸聞、人物言行與社會風俗的筆記。",
        topics=("classics", "history", "literature"), tags=("唐人筆記", "逸聞", "張鷟"),
    ),
    Book(
        id="tangxinyu", repo="KR3l0004", title="唐新語", dynasty="唐", author="劉肅",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0004",
        description="分門記載唐初至大曆年間政治言行與人物逸事的筆記。",
        topics=("classics", "history", "literature"), tags=("唐新語", "唐代史事", "劉肅"),
    ),
    Book(
        id="tangguoshibu", repo="KR3l0006", title="唐國史補", dynasty="唐", author="李肇",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0006",
        description="補錄唐代國史未備的人物、制度與社會見聞的筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "國史補", "李肇"),
    ),
    Book(
        id="mutianzi", repo="KR3l0092", title="穆天子傳", dynasty="先秦（晉註本）", author="佚名撰；郭璞註",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0092",
        description="以周穆王西征巡行為主線的古代傳記文獻，此本含郭璞註。",
        topics=("classics", "history", "literature"), tags=("周穆王", "西行", "郭璞"),
    ),
    Book(
        id="shenyijing", repo="KR3l0093", title="神異經", dynasty="漢（舊題）", author="舊題東方朔",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0093",
        description="記述四方山川、神怪與奇異物產的古代志怪文獻。",
        topics=("classics", "literature"), tags=("志怪", "神話", "東方朔"),
    ),
    Book(
        id="haineishizhouji", repo="KR3l0094", title="海內十洲記", dynasty="漢（舊題）", author="舊題東方朔",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0094",
        description="鋪陳十洲三島仙境、神物與方士傳說的古代志怪文獻。",
        topics=("classics", "literature", "religion"), tags=("十洲", "神仙", "志怪"),
    ),
    Book(
        id="soushenhouji", repo="KR3l0100", title="搜神後記", dynasty="東晉（舊題）", author="舊題陶潛",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0100",
        description="續《搜神記》體例，記述神異、鬼怪與民間傳說的志怪集。",
        topics=("classics", "literature"), tags=("志怪", "民間傳說", "陶潛"),
    ),
    Book(
        id="yutaixinyong", repo="KR4h0005", title="玉臺新詠", dynasty="南朝陳", author="徐陵輯",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0005",
        description="輯錄漢魏至南朝與閨情、女性相關詩歌的總集。",
        topics=("classics", "literature"), tags=("詩歌總集", "宮體詩", "徐陵"),
    ),
    Book(
        id="heyueyinglingji", repo="KR4h0009", title="河嶽英靈集", dynasty="唐", author="殷璠輯",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0009",
        description="殷璠選評盛唐詩人作品的詩歌總集，附作家評語。",
        topics=("classics", "literature"), tags=("唐詩", "詩歌選本", "殷璠"),
    ),
    Book(
        id="hanshanzi", repo="KR4c0002", title="寒山子詩集", dynasty="唐", author="寒山",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0002",
        description="彙存寒山詩作，兼融世俗諷喻、山林生活與佛道意趣。",
        topics=("classics", "literature", "religion"), tags=("寒山", "唐詩", "詩集"),
    ),
    Book(
        id="yangyingchuanji", repo="KR4c0004", title="楊盈川集", dynasty="唐", author="楊炯",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0004",
        description="初唐楊炯詩文別集，保存詩、賦、序、碑等作品。",
        topics=("classics", "literature"), tags=("楊炯", "初唐", "別集"),
    ),
    Book(
        id="youyouziji", repo="KR4c0005", title="幽憂子集", dynasty="唐", author="盧照鄰",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0005",
        description="初唐盧照鄰詩文別集，收錄詩、賦及各體文章。",
        topics=("classics", "literature"), tags=("盧照鄰", "初唐", "別集"),
    ),
    Book(
        id="luobinwangwenji", repo="KR4c0007", title="駱賓王文集", dynasty="唐", author="駱賓王",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0007",
        description="初唐駱賓王詩文別集，兼收詩、賦、書啟與檄文。",
        topics=("classics", "literature"), tags=("駱賓王", "初唐", "別集"),
    ),
    Book(
        id="chenboyuwenji", repo="KR4c0008", title="陳伯玉文集", dynasty="唐", author="陳子昂",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0008",
        description="陳子昂詩文別集，保存感遇詩、政論與各體文章。",
        topics=("classics", "literature"), tags=("陳子昂", "唐詩", "別集"),
    ),
    Book(
        id="lushishuguangyao", repo="KR1c0006", title="陸氏詩疏廣要", dynasty="明", author="毛晉",
        category="jing", subcategory="shi", source="https://github.com/kanripo/KR1c0006",
        description="廣釋陸璣《毛詩草木鳥獸蟲魚疏》，博引典籍考證名物。",
        topics=("classics", "philology"), tags=("詩經", "名物", "毛晉"),
    ),
    Book(
        id="shibenyi", repo="KR1c0008", title="詩本義", dynasty="北宋", author="歐陽修",
        category="jing", subcategory="shi", source="https://github.com/kanripo/KR1c0008",
        description="辨析《詩經》本義與毛鄭舊說的宋代詩學著作。",
        topics=("classics", "thought"), tags=("詩經", "詩學", "歐陽修"),
    ),
    Book(
        id="yuanjing", repo="KR2b0005", title="元經", dynasty="隋（舊題）", author="舊題王通",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0005",
        description="以編年體記述晉至陳史事，舊題王通所撰。",
        topics=("classics", "history"), tags=("編年史", "王通", "南北朝"),
    ),
    Book(
        id="taipinghuanyuji", repo="KR2k0004", title="太平寰宇記", dynasty="北宋", author="樂史",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0004",
        description="記載北宋初年州縣沿革、山川、戶口、風俗與人物的地理總志。",
        topics=("classics", "history"), tags=("地理總志", "宋代地理", "樂史"),
    ),
    Book(
        id="fangyushenglan", repo="KR2k0007", title="方輿勝覽", dynasty="南宋", author="祝穆",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0007",
        description="以臨安及各路州軍為綱，兼記地理、名勝與題詠的總志。",
        topics=("classics", "history", "literature"), tags=("地理總志", "名勝", "祝穆"),
    ),
    Book(
        id="qiandaolinanzhi", repo="KR2k0011", title="乾道臨安志", dynasty="南宋", author="周淙",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0011",
        description="記述南宋臨安府沿革、城池、官署與風物的地方志。",
        topics=("classics", "history"), tags=("臨安", "地方志", "周淙"),
    ),
    Book(
        id="xinanzhi", repo="KR2k0014", title="新安志", dynasty="南宋", author="羅願",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0014",
        description="記載徽州沿革、山川、物產、人物與文獻的宋代方志。",
        topics=("classics", "history"), tags=("新安", "徽州", "地方志"),
    ),
    Book(
        id="shanlu", repo="KR2k0015", title="剡錄", dynasty="南宋", author="高似孫",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0015",
        description="記述剡縣山川、古跡、人物與詩文的宋代地方志。",
        topics=("classics", "history", "literature"), tags=("剡縣", "地方志", "高似孫"),
    ),
    Book(
        id="kuaijizhi", repo="KR2k0016", title="會稽志", dynasty="南宋", author="施宿等",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0016",
        description="記載會稽地區沿革、山川、城池、人物與藝文的方志。",
        topics=("classics", "history"), tags=("會稽", "地方志", "施宿"),
    ),
    Book(
        id="chichengzhi", repo="KR2k0017", title="赤城志", dynasty="南宋", author="陳耆卿",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0017",
        description="記述台州地理、建置、人物、風土與文獻的宋代方志。",
        topics=("classics", "history"), tags=("台州", "赤城", "地方志"),
    ),
    Book(
        id="baoqingsimingzhi", repo="KR2k0018", title="寶慶四明志", dynasty="南宋", author="羅濬",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0018",
        description="記載慶元府及所屬州縣建置、山川、人物與藝文的方志。",
        topics=("classics", "history"), tags=("四明", "慶元府", "地方志"),
    ),
    Book(
        id="haiyanganshuizhi", repo="KR2k0019", title="海鹽澉水志", dynasty="南宋", author="常棠",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0019",
        description="記述海鹽澉浦地理、水利、物產與地方事跡的宋代鎮志。",
        topics=("classics", "history"), tags=("海鹽", "澉浦", "鎮志"),
    ),
    Book(
        id="jingdingyanzhou", repo="KR2k0020", title="景定嚴州續志", dynasty="南宋", author="鄭瑤、方仁榮",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0020",
        description="續記南宋嚴州建置、山川、官守、人物與地方文獻。",
        topics=("classics", "history"), tags=("嚴州", "續志", "地方志"),
    ),
    Book(
        id="wudaihuiyao", repo="KR2m0003", title="五代會要", dynasty="北宋", author="王溥",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0003",
        description="分門輯錄五代各朝典章制度、政事沿革與相關史事。",
        topics=("classics", "history"), tags=("五代史", "會要", "典章制度"),
    ),
    Book(
        id="songchaoshishi", repo="KR2m0004", title="宋朝事實", dynasty="南宋", author="李攸",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0004",
        description="分類記錄宋代祖宗舊制、典章沿革與朝廷故事。",
        topics=("classics", "history"), tags=("宋代制度", "典章", "李攸"),
    ),
    Book(
        id="jianyanzaji", repo="KR2m0005", title="建炎雜記", dynasty="南宋", author="李心傳",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0005",
        description="記述建炎以來朝野史事與典章制度變遷的宋代文獻。",
        topics=("classics", "history"), tags=("建炎", "南宋史", "李心傳"),
    ),
    Book(
        id="luxinjing", repo="KR3e0016", title="顱顖經", dynasty="隋唐", author="佚名",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0016",
        description="論述小兒診候、疾病與治法的早期兒科醫籍。",
        topics=("classics", "thought"), tags=("兒科", "醫學", "顱顖"),
    ),
    Book(
        id="mingtangjiujing", repo="KR3e0018", title="明堂灸經", dynasty="南宋", author="西方子",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0018",
        description="依經脈分部論述灸穴位置、主治與灸法的宋代醫書。",
        topics=("classics", "thought"), tags=("灸法", "腧穴", "西方子"),
    ),
    Book(
        id="bojifang", repo="KR3e0019", title="博濟方", dynasty="北宋", author="王袞",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0019",
        description="彙輯內外各科醫方與臨證治法的宋代方書。",
        topics=("classics", "thought"), tags=("方劑", "醫方", "王袞"),
    ),
    Book(
        id="shouqinyanglaoxinshu", repo="KR3e0021", title="壽親養老新書", dynasty="宋至元", author="陳直撰；鄒鉉續增",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0021",
        description="論述老年人飲食、起居、調攝與醫藥護養的養生著作。",
        topics=("classics", "thought"), tags=("養老", "養生", "陳直"),
    ),
    Book(
        id="shupin", repo="KR3h0002", title="書品", dynasty="南朝梁", author="庾肩吾",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0002",
        description="品第漢魏至南朝書家，論述書法源流與藝術高下。",
        topics=("classics", "literature"), tags=("書法", "書論", "庾肩吾"),
    ),
    Book(
        id="xuhuapin", repo="KR3h0003", title="續畫品", dynasty="南朝陳", author="姚最",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0003",
        description="接續《古畫品錄》，品評南朝畫家及其藝術特色。",
        topics=("classics", "literature"), tags=("畫論", "品評", "姚最"),
    ),
    Book(
        id="zhenguangongsihuashi", repo="KR3h0004", title="貞觀公私畫史", dynasty="唐", author="裴孝源",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0004",
        description="著錄貞觀年間公私收藏名畫及相關畫史資料。",
        topics=("classics", "literature", "history"), tags=("畫史", "著錄", "裴孝源"),
    ),
    Book(
        id="shushufu", repo="KR3h0007", title="述書賦", dynasty="唐", author="竇臮撰；竇蒙註",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0007",
        description="以賦體綜論歷代書家與書法流變，附竇蒙註解。",
        topics=("classics", "literature"), tags=("書法", "書論", "竇臮"),
    ),
    Book(
        id="fashuyaolu", repo="KR3h0008", title="法書要錄", dynasty="唐", author="張彥遠",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0008",
        description="輯錄漢至唐代書論、書家記載與法書著錄文獻。",
        topics=("classics", "literature", "history"), tags=("法書", "書論", "張彥遠"),
    ),
    Book(
        id="tangchaominghualu", repo="KR3h0010", title="唐朝名畫錄", dynasty="唐", author="朱景玄",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0010",
        description="分品記述唐代畫家事跡與作品，保存早期畫史評論。",
        topics=("classics", "literature", "history"), tags=("唐代繪畫", "畫史", "朱景玄"),
    ),
    Book(
        id="liangtongshu", repo="KR3j0016", title="兩同書", dynasty="五代", author="羅隱",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0016",
        description="辨析治亂、用人、修身與政治得失的五代子書。",
        topics=("classics", "thought"), tags=("治道", "子書", "羅隱"),
    ),
    Book(
        id="xixuejiyan", repo="KR3j0021", title="習學記言", dynasty="南宋", author="葉適",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0021",
        description="評論經史諸子與歷代學術政事的宋代學術筆記。",
        topics=("classics", "thought", "history"), tags=("學術評論", "葉適", "宋代"),
    ),
    Book(
        id="gujinzhu", repo="KR3j0025", title="古今註", dynasty="西晉", author="崔豹",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0025",
        description="訓釋古今名物、典制、音樂與鳥獸草木的博物筆記。",
        topics=("classics", "philology", "history"), tags=("名物", "訓詁", "崔豹"),
    ),
    Book(
        id="jianmingshu", repo="KR3j0029", title="兼明書", dynasty="唐", author="丘光庭",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0029",
        description="考辨經史文義、名物制度與世俗疑誤的唐代雜考著作。",
        topics=("classics", "philology"), tags=("考據", "訓詁", "丘光庭"),
    ),
    Book(
        id="tongya", repo="KR3j0066", title="通雅", dynasty="明", author="方以智",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0066",
        description="廣考文字訓詁、名物制度、天文地理與諸家學說。",
        topics=("classics", "philology", "thought"), tags=("考據", "訓詁", "方以智"),
    ),
    Book(
        id="qunshuzhiyao", repo="KR3j0082", title="羣書治要", dynasty="唐", author="魏徵等奉敕輯",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0082",
        description="節錄經史子部要義，為唐代政治借鑑與治道論述選編。",
        topics=("classics", "thought", "history"), tags=("治道", "選編", "魏徵"),
    ),
    Book(
        id="chunmingtuichaolu", repo="KR3j0086", title="春明退朝錄", dynasty="北宋", author="宋敏求",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0086",
        description="記錄北宋朝廷典制、官署故事與士大夫見聞的筆記。",
        topics=("classics", "history"), tags=("宋代筆記", "典制", "宋敏求"),
    ),
    Book(
        id="wenchangzalu", repo="KR3j0091", title="文昌襍錄", dynasty="北宋", author="龐元英",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0091",
        description="記述北宋官制、朝廷典故與政事見聞的筆記。",
        topics=("classics", "history"), tags=("宋代筆記", "官制", "龐元英"),
    ),
    Book(
        id="ciliushijiuwen", repo="KR3l0005", title="次柳氏舊聞", dynasty="唐", author="李德裕",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0005",
        description="記錄唐玄宗朝宮廷舊聞與政治人物逸事的唐代筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "玄宗", "李德裕"),
    ),
    Book(
        id="liubinkejiahualu", repo="KR3l0007", title="劉賓客嘉話錄", dynasty="唐", author="韋絢",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0007",
        description="輯錄劉禹錫談論政事、文藝與人物逸聞的唐代筆記。",
        topics=("classics", "history", "literature"), tags=("劉禹錫", "嘉話", "韋絢"),
    ),
    Book(
        id="yinhualu", repo="KR3l0008", title="因話錄", dynasty="唐", author="趙璘",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0008",
        description="分類記載唐代人物言行、朝廷故事與社會見聞。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "逸聞", "趙璘"),
    ),
    Book(
        id="minghuangzalu", repo="KR3l0009", title="明皇雜錄", dynasty="唐", author="鄭處誨",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0009",
        description="記述唐玄宗朝政事、宮廷生活與人物逸事的筆記。",
        topics=("classics", "history", "literature"), tags=("唐玄宗", "唐代筆記", "鄭處誨"),
    ),
    Book(
        id="hanwugushi", repo="KR3l0095", title="漢武故事", dynasty="漢（舊題）", author="舊題班固",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0095",
        description="敘述漢武帝生平、宮廷逸聞與求仙傳說的古代雜傳。",
        topics=("classics", "history", "literature"), tags=("漢武帝", "雜傳", "班固"),
    ),
    Book(
        id="dongmingji", repo="KR3l0097", title="洞冥記", dynasty="東漢（舊題）", author="舊題郭憲",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0097",
        description="以漢武帝求仙為背景，鋪陳遠方奇物與神異傳聞。",
        topics=("classics", "literature"), tags=("志怪", "漢武帝", "郭憲"),
    ),
    Book(
        id="yiyuan", repo="KR3l0101", title="異苑", dynasty="南朝宋", author="劉敬叔",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0101",
        description="彙錄魏晉南朝神異傳聞、民間故事與人物異事的志怪集。",
        topics=("classics", "literature"), tags=("志怪", "南朝", "劉敬叔"),
    ),
    Book(
        id="xuqiexieji", repo="KR3l0102", title="續齊諧記", dynasty="南朝梁", author="吳均",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0102",
        description="承續《齊諧記》體例，記載志怪傳聞與民間故事。",
        topics=("classics", "literature"), tags=("志怪", "吳均", "南朝"),
    ),
    Book(
        id="qiezhongji", repo="KR4h0008", title="篋中集", dynasty="唐", author="元結輯",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0008",
        description="元結選錄沈千運等七人詩作，崇尚質樸古雅的唐詩選本。",
        topics=("classics", "literature"), tags=("唐詩", "詩歌選本", "元結"),
    ),
    Book(
        id="guoxiuji", repo="KR4h0010", title="國秀集", dynasty="唐", author="芮挺章輯",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0010",
        description="選錄盛唐詩人作品的唐代詩歌總集。",
        topics=("classics", "literature"), tags=("唐詩", "詩歌選本", "芮挺章"),
    ),
    Book(
        id="donggaoziji", repo="KR4c0001", title="東臯子集", dynasty="唐", author="王績",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0001",
        description="王績詩文別集，多寫田園隱逸、飲酒與人生感慨。",
        topics=("classics", "literature"), tags=("王績", "初唐", "別集"),
    ),
    Book(
        id="zhangyangongji", repo="KR4c0009", title="張燕公集", dynasty="唐", author="張說",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0009",
        description="張說詩文別集，兼收詩賦、制誥、碑頌與各體文章。",
        topics=("classics", "literature"), tags=("張說", "盛唐", "別集"),
    ),
    Book(
        id="qujiangzhangxianshengwenji", repo="KR4c0011", title="唐丞相曲江張先生文集", dynasty="唐", author="張九齡",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0011",
        description="張九齡詩文別集，保存感遇詩、制誥與政論文章。",
        topics=("classics", "literature"), tags=("張九齡", "唐詩", "別集"),
    ),
    Book(
        id="cenjiazhoushi", repo="KR4c0029", title="岑嘉州詩", dynasty="唐", author="岑參",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0029",
        description="岑參詩集，以邊塞風光、軍旅生活與送別紀行著稱。",
        topics=("classics", "literature"), tags=("岑參", "邊塞詩", "唐詩"),
    ),
    Book(
        id="liumengdewenji", repo="KR4c0051", title="劉夢得文集", dynasty="唐", author="劉禹錫",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0051",
        description="劉禹錫詩文別集，兼收詩歌、政論、書啟與碑誌。",
        topics=("classics", "literature"), tags=("劉禹錫", "唐詩", "別集"),
    ),
    Book(
        id="mengdongyeshiji", repo="KR4c0058", title="孟東野詩集", dynasty="唐", author="孟郊",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0058",
        description="孟郊詩集，以古拙峻切的語言書寫困苦、離別與世情。",
        topics=("classics", "literature"), tags=("孟郊", "唐詩", "詩集"),
    ),
    Book(
        id="maoshizhishuo", repo="KR1c0007", title="毛詩指說", dynasty="唐", author="成伯璵",
        category="jing", subcategory="shi", source="https://github.com/kanripo/KR1c0007",
        description="總論《毛詩》篇義、詩序、風雅正變與學詩方法的唐代經說。",
        topics=("classics", "thought"), tags=("詩經", "毛詩", "成伯璵"),
    ),
    Book(
        id="bowujingyiyi", repo="KR1g0001", title="駁五經異義", dynasty="東漢", author="許慎撰；鄭玄駁",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0001",
        description="保存《五經異義》所錄今古文經說及鄭玄駁議的經學文獻。",
        topics=("classics", "philology"), tags=("五經", "今古文", "鄭玄"),
    ),
    Book(
        id="zhengzhi", repo="KR1g0002", title="鄭志", dynasty="三國魏", author="鄭小同輯",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0002",
        description="輯錄鄭玄與門人論經問答，保存漢代經學解釋與禮制考辨。",
        topics=("classics", "thought", "philology"), tags=("鄭玄", "經學", "問答"),
    ),
    Book(
        id="chengshijingshuo", repo="KR1g0005", title="程氏經說", dynasty="北宋", author="程頤",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0005",
        description="彙存程頤解說《易》《詩》《書》《春秋》等經典的著述。",
        topics=("classics", "thought"), tags=("程頤", "理學", "經學"),
    ),
    Book(
        id="jiujingsanchuanyangeli", repo="KR1g0008", title="九經三傳沿革例", dynasty="南宋", author="岳珂",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0008",
        description="考述九經三傳版本、刊刻、文字與注疏體例的宋代經學著作。",
        topics=("classics", "philology"), tags=("九經", "版本", "岳珂"),
    ),
    Book(
        id="rongtangsishuguanjian", repo="KR1g0009", title="融堂四書管見", dynasty="南宋", author="錢時",
        category="jing", subcategory="sishu", source="https://github.com/kanripo/KR1g0009",
        description="闡釋《論語》《孟子》《大學》《中庸》義理的宋代四書學著作。",
        topics=("classics", "thought"), tags=("四書", "理學", "錢時"),
    ),
    Book(
        id="sirujianggao", repo="KR1g0010", title="四如講稿", dynasty="南宋", author="黃仲元",
        category="jing", subcategory="sishu", source="https://github.com/kanripo/KR1g0010",
        description="以講學形式闡發四書義理與修身為學之要的南宋經說。",
        topics=("classics", "thought", "education"), tags=("四書", "講學", "黃仲元"),
    ),
    Book(
        id="zhushutongjian", repo="KR2b0002", title="竹書統箋", dynasty="清", author="徐文靖",
        category="shi", subcategory="biannian", source="https://github.com/kanripo/KR2b0002",
        description="箋釋《竹書紀年》並考證古史年代、地理與相關典籍異文。",
        topics=("classics", "history", "philology"), tags=("竹書紀年", "編年史", "徐文靖"),
    ),
    Book(
        id="jinbian", repo="KR2k0002", title="禁扁", dynasty="元", author="王士點",
        category="shi", subcategory="dili", source="https://github.com/kanripo/KR2k0002",
        description="考錄歷代都城、宮室、苑囿與殿閣名稱及建置沿革。",
        topics=("classics", "history"), tags=("宮室", "都城", "王士點"),
    ),
    Book(
        id="hanzhikao", repo="KR2m0008", title="漢制攷", dynasty="南宋", author="王應麟",
        category="shi", subcategory="zhengshu", source="https://github.com/kanripo/KR2m0008",
        description="考證漢代官制、禮制、律令與典章名物的制度史著作。",
        topics=("classics", "history"), tags=("漢代制度", "考據", "王應麟"),
    ),
    Book(
        id="xumengzi", repo="KR3a0017", title="續孟子", dynasty="唐", author="林慎思",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0017",
        description="承續孟子學說，論述仁義、修身與治道的唐代儒家著作。",
        topics=("classics", "thought"), tags=("孟子", "儒家", "林慎思"),
    ),
    Book(
        id="shenmengzi", repo="KR3a0018", title="伸蒙子", dynasty="唐", author="林慎思",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0018",
        description="以問答論辯闡明儒學、政治與修身問題的唐代子書。",
        topics=("classics", "thought"), tags=("儒家", "子書", "林慎思"),
    ),
    Book(
        id="sulvzi", repo="KR3a0019", title="素履子", dynasty="唐", author="張弧",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0019",
        description="論述修身、處世、仁義與政治操守的唐代儒家子書。",
        topics=("classics", "thought"), tags=("修身", "儒家", "張弧"),
    ),
    Book(
        id="jiaoqizhifazongyao", repo="KR3e0022", title="腳氣治法總要", dynasty="北宋", author="董汲",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0022",
        description="總結腳氣病病因、證候、辨治與方藥的宋代醫籍。",
        topics=("classics", "thought"), tags=("腳氣", "醫方", "董汲"),
    ),
    Book(
        id="lvshebeiyaofang", repo="KR3e0023", title="旅舍備要方", dynasty="北宋", author="董汲",
        category="zi", subcategory="yijia", source="https://github.com/kanripo/KR3e0023",
        description="輯錄旅行途中常見急症的簡便治法與備用醫方。",
        topics=("classics", "thought"), tags=("醫方", "急症", "董汲"),
    ),
    Book(
        id="mosou", repo="KR3h0011", title="墨藪", dynasty="唐", author="韋續",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0011",
        description="彙輯書體源流、筆法、書家與法帖考釋的書學文獻。",
        topics=("classics", "literature"), tags=("書法", "書論", "韋續"),
    ),
    Book(
        id="huashanshuifu", repo="KR3h0012", title="畫山水賦", dynasty="五代（舊題）", author="舊題荊浩",
        category="zi", subcategory="yishu", source="https://github.com/kanripo/KR3h0012",
        description="以賦體論述山水畫取景、筆墨與經營位置的早期畫論。",
        topics=("classics", "literature"), tags=("山水畫", "畫論", "荊浩"),
    ),
    Book(
        id="zhaodexinbian", repo="KR3j0018", title="昭德新編", dynasty="北宋", author="晁迥",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0018",
        description="記錄修身治心、儒釋義理與日常省察的宋代筆記。",
        topics=("classics", "thought"), tags=("修身", "宋代筆記", "晁迥"),
    ),
    Book(
        id="chuyan", repo="KR3j0019", title="芻言", dynasty="南宋", author="崔敦禮",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0019",
        description="分篇論述修身、治學、處世與為政道理的宋代子書。",
        topics=("classics", "thought"), tags=("治學", "修身", "崔敦禮"),
    ),
    Book(
        id="leanyulu", repo="KR3j0020", title="樂菴語錄", dynasty="南宋", author="李衡撰；龔昱輯",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0020",
        description="輯錄李衡講學與日常問答，涉及儒學、修身及處世見解。",
        topics=("classics", "thought"), tags=("語錄", "講學", "李衡"),
    ),
    Book(
        id="benyu", repo="KR3j0022", title="本語", dynasty="明", author="高拱",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0022",
        description="辨析經義、性理、政治與學術問題的明代思想著作。",
        topics=("classics", "thought"), tags=("明代思想", "經義", "高拱"),
    ),
    Book(
        id="zixiaji", repo="KR3j0026", title="資暇集", dynasty="唐", author="李匡乂",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0026",
        description="考辨名物、文字、典制與社會風俗的唐代雜考筆記。",
        topics=("classics", "philology", "history"), tags=("唐代筆記", "考據", "李匡乂"),
    ),
    Book(
        id="kanwu", repo="KR3j0027", title="刋誤", dynasty="唐", author="李涪",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0027",
        description="刊正經史文字、禮制、名物與世俗沿誤的唐代考辨著作。",
        topics=("classics", "philology"), tags=("校勘", "考據", "李涪"),
    ),
    Book(
        id="sushiyanyi", repo="KR3j0028", title="蘇氏演義", dynasty="唐", author="蘇鶚",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0028",
        description="考釋經史文義、名物制度與字詞音義的唐代雜學著作。",
        topics=("classics", "philology", "history"), tags=("訓詁", "名物", "蘇鶚"),
    ),
    Book(
        id="jinshihuiyuan", repo="KR3j0030", title="近事會元", dynasty="北宋", author="李上交",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0030",
        description="考述唐五代至宋初典章制度、名物與政事沿革。",
        topics=("classics", "history"), tags=("典章制度", "考據", "李上交"),
    ),
    Book(
        id="shangshugushi", repo="KR3j0084", title="尚書故實", dynasty="唐", author="李綽",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0084",
        description="記錄唐代人物談話、藝文掌故與書畫收藏見聞的筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "掌故", "李綽"),
    ),
    Book(
        id="datangchuanzai", repo="KR3l0010", title="大唐傳載", dynasty="唐", author="佚名",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0010",
        description="記載唐代人物言行、朝廷故事與社會逸聞的筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "逸聞", "大唐"),
    ),
    Book(
        id="huanyuanzhi", repo="KR3l0103", title="還冤志", dynasty="北齊", author="顏之推",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0103",
        description="輯錄冤報、冥報與善惡報應故事的古代志怪著作。",
        topics=("classics", "literature", "religion"), tags=("志怪", "報應", "顏之推"),
    ),
    Book(
        id="jiyiji", repo="KR3l0104", title="集異記", dynasty="唐", author="薛用弱",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0104",
        description="彙錄唐代奇聞異事、人物傳說與文學故事。",
        topics=("classics", "literature"), tags=("唐傳奇", "志怪", "薛用弱"),
    ),
    Book(
        id="boyiji", repo="KR3l0105", title="博異記", dynasty="唐", author="鄭還古",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0105",
        description="記述神仙、鬼怪與奇異人物的唐代志怪傳奇集。",
        topics=("classics", "literature"), tags=("唐傳奇", "志怪", "鄭還古"),
    ),
    Book(
        id="duyangzabian", repo="KR3l0106", title="杜陽雜編", dynasty="唐", author="蘇鶚",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0106",
        description="記錄晚唐宮廷見聞、奇技異物與域外傳聞的筆記。",
        topics=("classics", "history", "literature"), tags=("唐代筆記", "宮廷", "蘇鶚"),
    ),
    Book(
        id="xuanshizhi", repo="KR3l0110", title="宣室志", dynasty="唐", author="張讀",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0110",
        description="廣錄神仙鬼怪、奇聞異事與民間傳說的唐代志怪集。",
        topics=("classics", "literature"), tags=("志怪", "唐傳奇", "張讀"),
    ),
    Book(
        id="tangqueshi", repo="KR3l0111", title="唐闕史", dynasty="唐", author="高彥休",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0111",
        description="補錄唐代史書未載的政事、人物與奇聞逸事。",
        topics=("classics", "history", "literature"), tags=("唐代史事", "筆記", "高彥休"),
    ),
    Book(
        id="ganzeyao", repo="KR3l0112", title="甘澤謠", dynasty="唐", author="袁郊",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0112",
        description="收錄劍俠、奇士與神異故事的唐代傳奇小說集。",
        topics=("classics", "literature"), tags=("唐傳奇", "劍俠", "袁郊"),
    ),
    Book(
        id="kaitianchuanxinji", repo="KR3l0113", title="開天傳信記", dynasty="唐", author="鄭綮",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0113",
        description="記錄開元、天寶年間宮廷故事與朝野傳聞的筆記。",
        topics=("classics", "history", "literature"), tags=("開元天寶", "唐代筆記", "鄭綮"),
    ),
    Book(
        id="jishenlu", repo="KR3l0114", title="稽神錄", dynasty="北宋", author="徐鉉",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0114",
        description="記述五代宋初神異、鬼怪與民間奇聞的志怪集。",
        topics=("classics", "literature"), tags=("志怪", "五代宋初", "徐鉉"),
    ),
    Book(
        id="chucibuzhu", repo="KR4a0003", title="楚辭補注", dynasty="南宋", author="洪興祖",
        category="ji", subcategory="chuci", source="https://github.com/kanripo/KR4a0003",
        description="補釋王逸《楚辭章句》，考證文字、名物與歷代注說。",
        topics=("classics", "literature", "philology"), tags=("楚辭", "注疏", "洪興祖"),
    ),
    Book(
        id="lisaocaomushu", repo="KR4a0005", title="離騷草木疏", dynasty="南宋", author="吳仁傑",
        category="ji", subcategory="chuci", source="https://github.com/kanripo/KR4a0005",
        description="考釋《離騷》及楚辭所涉草木名物，徵引典籍辨析異名。",
        topics=("classics", "literature", "philology"), tags=("離騷", "草木", "吳仁傑"),
    ),
    Book(
        id="libeihaiji", repo="KR4c0010", title="李北海集", dynasty="唐", author="李邕",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0010",
        description="李邕詩文別集，兼收碑誌、書表、序記與詩作。",
        topics=("classics", "literature"), tags=("李邕", "唐代文章", "別集"),
    ),
    Book(
        id="changjianshi", repo="KR4c0024", title="常建詩", dynasty="唐", author="常建",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0024",
        description="常建詩集，以山水清境、邊塞行旅與送別之作著稱。",
        topics=("classics", "literature"), tags=("常建", "唐詩", "山水詩"),
    ),
    Book(
        id="chuguangxishiji", repo="KR4c0026", title="儲光羲詩集", dynasty="唐", author="儲光羲",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0026",
        description="儲光羲詩集，多寫田園、山水、行旅與隱逸情懷。",
        topics=("classics", "literature"), tags=("儲光羲", "田園詩", "唐詩"),
    ),
    Book(
        id="tangyuancishanwenji", repo="KR4c0027", title="唐元次山文集", dynasty="唐", author="元結",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0027",
        description="元結詩文別集，保存山水記、政論、碑銘與古樸詩篇。",
        topics=("classics", "literature"), tags=("元結", "唐代文章", "別集"),
    ),
    Book(
        id="yanlugongwenji", repo="KR4c0028", title="顔魯公文集", dynasty="唐", author="顏真卿",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0028",
        description="顏真卿詩文別集，兼收奏議、書啟、碑誌與祭文。",
        topics=("classics", "literature", "history"), tags=("顏真卿", "唐代文章", "別集"),
    ),
    Book(
        id="zongxuanji", repo="KR4c0030", title="宗玄集", dynasty="唐", author="吳筠",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0030",
        description="吳筠詩文別集，兼融道教思想、山水詠懷與政論文章。",
        topics=("classics", "literature", "religion"), tags=("吳筠", "道教文學", "別集"),
    ),
    Book(
        id="jiaoranji", repo="KR4c0031", title="皎然集", dynasty="唐", author="皎然",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0031",
        description="唐代詩僧皎然詩文集，多寫山林、禪意與文人酬唱。",
        topics=("classics", "literature", "religion"), tags=("皎然", "詩僧", "唐詩"),
    ),
    Book(
        id="liusuizhouwenji", repo="KR4c0032", title="劉隨州文集", dynasty="唐", author="劉長卿",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0032",
        description="劉長卿詩文別集，以五言詩、行旅送別與山水感懷著稱。",
        topics=("classics", "literature"), tags=("劉長卿", "五言詩", "唐詩"),
    ),
    Book(
        id="xiaomaotingwenji", repo="KR4c0035", title="蕭茂挺文集", dynasty="唐", author="蕭穎士",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0035",
        description="蕭穎士詩文別集，保存賦、序、論、書與碑銘作品。",
        topics=("classics", "literature"), tags=("蕭穎士", "唐代古文", "別集"),
    ),
    Book(
        id="lixia-shuwenji", repo="KR4c0036", title="李遐叔文集", dynasty="唐", author="李華",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0036",
        description="李華詩文別集，兼收論、序、碑誌、贊頌與辭賦。",
        topics=("classics", "literature"), tags=("李華", "唐代古文", "別集"),
    ),
    Book(
        id="tangzhangsiyeshiji", repo="KR4c0053", title="唐張司業詩集", dynasty="唐", author="張籍",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0053",
        description="張籍詩集，以樂府、民生諷喻、羈旅送別與日常感懷見長。",
        topics=("classics", "literature"), tags=("張籍", "樂府", "唐詩"),
    ),
    Book(
        id="liyuanbinwenbian", repo="KR4c0057", title="李元賓文編", dynasty="唐", author="李觀",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0057",
        description="李觀詩文別集，兼收辭賦、論說、書啟與碑銘文章。",
        topics=("classics", "literature"), tags=("李觀", "唐代古文", "別集"),
    ),
    Book(
        id="gongshixianshengqijingxiaozhuan", repo="KR1g0004", title="公是先生七經小傳", dynasty="北宋", author="劉敞",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0004",
        description="劉敞疏解《尚書》《毛詩》《周禮》《儀禮》《禮記》《春秋》《論語》等經典疑義。",
        topics=("classics", "thought"), tags=("經學", "劉敞", "北宋"),
    ),
    Book(
        id="liujingtu", repo="KR1g0006", title="六經圖", dynasty="南宋", author="楊甲撰；毛邦翰補",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0006",
        description="以圖表方式梳理六經所涉名物、制度、地理與經義。",
        topics=("classics", "history"), tags=("六經", "圖譜", "楊甲"),
    ),
    Book(
        id="sunzijizhu", repo="KR3a0015", title="孫子集注", dynasty="南宋", author="吉天保輯",
        category="zi", subcategory="bingjia", source="https://github.com/kanripo/KR3a0015",
        description="彙集曹操、杜牧、梅堯臣等十一家《孫子》注說的兵學文獻。",
        topics=("classics", "thought"), tags=("孫子", "兵法", "集注"),
    ),
    Book(
        id="tanwantihu", repo="KR3j0060", title="譚菀醍醐", dynasty="明", author="楊慎",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0060",
        description="楊慎考辨經史、諸子、名物、文字與佛老義理的雜考著作。",
        topics=("classics", "philology", "thought"), tags=("楊慎", "考據", "明代筆記"),
    ),
    Book(
        id="yigu", repo="KR3j0061", title="藝彀", dynasty="明", author="鄧伯羔",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0061",
        description="援引經籍考證文字、史事與名物，兼收續補之作。",
        topics=("classics", "philology"), tags=("考據", "訓詁", "鄧伯羔"),
    ),
    Book(
        id="zhengyang", repo="KR3j0062", title="正楊", dynasty="明", author="陳耀文",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0062",
        description="逐條訂正楊慎著述中的經史、訓詁與名物疑誤。",
        topics=("classics", "philology"), tags=("楊慎", "辨誤", "陳耀文"),
    ),
    Book(
        id="yiyao", repo="KR3j0063", title="疑耀", dynasty="明", author="張萱",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0063",
        description="考辨古籍疑義、典章名物與歷史傳聞的明代雜考筆記。",
        topics=("classics", "philology", "history"), tags=("考據", "名物", "張萱"),
    ),
    Book(
        id="mingyikao", repo="KR3j0064", title="名義考", dynasty="明", author="周祈",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0064",
        description="分類考釋名物詞義、典章制度與日常稱謂的源流。",
        topics=("classics", "philology", "history"), tags=("名物", "訓詁", "周祈"),
    ),
    Book(
        id="xushibijing", repo="KR3j0065", title="徐氏筆精", dynasty="明", author="徐𤊹",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0065",
        description="考辨經史詩文、字義與名物制度的明代學術筆記。",
        topics=("classics", "philology", "literature"), tags=("考據", "詩文", "徐𤊹"),
    ),
    Book(
        id="zhilin", repo="KR3j0067", title="巵林", dynasty="明", author="周嬰",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0067",
        description="考論經史百家、典章名物與詩文疑義的明代筆記。",
        topics=("classics", "philology", "literature"), tags=("考據", "經史", "周嬰"),
    ),
    Book(
        id="shiyilu", repo="KR3j0068", title="拾遺錄", dynasty="明", author="胡爌",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0068",
        description="存本輯錄四書、經說、小學與儷文考辨，訂正舊注疑誤。",
        topics=("classics", "philology"), tags=("訓詁", "四書", "胡爌"),
    ),
    Book(
        id="yifu", repo="KR3j0069", title="義府", dynasty="清", author="黃生",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0069",
        description="訓釋經史諸子詞語，兼考名物、典制與文字音義。",
        topics=("classics", "philology"), tags=("訓詁", "考據", "黃生"),
    ),
    Book(
        id="guanqixiyu", repo="KR3j0085", title="灌畦暇語", dynasty="唐", author="佚名",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0085",
        description="唐人雜記讀書、處世、歷史人物與藝文見聞的短篇筆記。",
        topics=("classics", "thought", "literature"), tags=("唐代筆記", "雜說", "老圃"),
    ),
    Book(
        id="songjingwenbiji", repo="KR3j0087", title="宋景文筆記", dynasty="北宋", author="宋祁",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0087",
        description="宋祁考釋經史、文字、制度並記日常見聞的筆記。",
        topics=("classics", "philology", "history"), tags=("宋祁", "宋代筆記", "考據"),
    ),
    Book(
        id="dongyuanlu", repo="KR3j0088", title="東原錄", dynasty="北宋", author="龔鼎臣",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0088",
        description="考論經史詩文、禮制與北宋朝廷掌故的雜家筆記。",
        topics=("classics", "history", "literature"), tags=("宋代筆記", "掌故", "龔鼎臣"),
    ),
    Book(
        id="wangshitanlu", repo="KR3j0089", title="王氏談錄", dynasty="北宋", author="王欽臣輯",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0089",
        description="王欽臣記錄其父王洙言論，涉及治學、書法、名物與處世。",
        topics=("classics", "thought", "literature"), tags=("王洙", "王欽臣", "宋代筆記"),
    ),
    Book(
        id="zhushi", repo="KR3j0090", title="麈史", dynasty="北宋", author="王得臣",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0090",
        description="記錄朝野見聞、經史考辨、人物言行與社會風俗。",
        topics=("classics", "history", "literature"), tags=("宋代筆記", "掌故", "王得臣"),
    ),
    Book(
        id="jianghuaiyirenlu", repo="KR3l0115", title="江淮異人錄", dynasty="北宋", author="吳淑",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0115",
        description="記述唐代江淮地區道術奇士與異能人物的志人志怪集。",
        topics=("classics", "literature"), tags=("志怪", "江淮", "吳淑"),
    ),
    Book(
        id="maotingkehua", repo="KR3l0116", title="茅亭客話", dynasty="北宋", author="黃休復",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0116",
        description="記錄五代宋初蜀地逸事、道釋人物與地方風俗。",
        topics=("classics", "history", "literature"), tags=("蜀地", "宋代筆記", "黃休復"),
    ),
    Book(
        id="kuoyizhi", repo="KR3l0117", title="括異志", dynasty="北宋", author="張師正",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0117",
        description="彙錄北宋及前代神異傳聞、人物異事與民間故事。",
        topics=("classics", "literature"), tags=("志怪", "異聞", "張師正"),
    ),
    Book(
        id="fenmengujinleishi", repo="KR3l0119", title="分門古今類事", dynasty="南宋", author="佚名",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0119",
        description="按帝王、夢兆、相兆、卜兆等門類彙編古今徵應故事。",
        topics=("classics", "literature", "history"), tags=("志怪", "類編", "徵應"),
    ),
    Book(
        id="taozhuxinlu", repo="KR3l0120", title="陶朱新錄", dynasty="南宋", author="馬純",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0120",
        description="記述宋代人物軼聞、社會風俗與神異故事的筆記。",
        topics=("classics", "literature", "history"), tags=("宋代筆記", "軼聞", "馬純"),
    ),
    Book(
        id="kuichezhi", repo="KR3l0121", title="睽車志", dynasty="南宋", author="郭彖",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0121",
        description="記錄宋代鬼怪神異、民間傳聞與善惡報應故事。",
        topics=("classics", "literature"), tags=("志怪", "宋代小說", "郭彖"),
    ),
    Book(
        id="yijianzhi", repo="KR3l0122", title="夷堅志", dynasty="南宋", author="洪邁",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0122",
        description="洪邁志怪小說集，此底本為《四庫全書》所收五十卷本。",
        topics=("classics", "literature", "history"), tags=("志怪", "宋代社會", "洪邁"),
    ),
    Book(
        id="chucijizhu", repo="KR4a0004", title="楚辭集注", dynasty="南宋", author="朱熹",
        category="ji", subcategory="chuci", source="https://github.com/kanripo/KR4a0004",
        description="朱熹注釋楚辭篇章，並以義理、訓詁與文意相互發明。",
        topics=("classics", "literature", "philology"), tags=("楚辭", "朱熹", "集注"),
    ),
    Book(
        id="lisaoquantu", repo="KR4a0006", title="欽定補繪蕭雲從離騷全圖", dynasty="清", author="蕭雲從原繪；門應兆等奉敕補繪",
        category="ji", subcategory="chuci", source="https://github.com/kanripo/KR4a0006",
        description="底本所收《離騷》圖目、題識與相關辭句；本站保存文字而不含圖像。",
        topics=("classics", "literature"), tags=("離騷", "圖繪題識", "蕭雲從"),
    ),
    Book(
        id="luochengji", repo="KR4c0006", title="駱丞集", dynasty="唐", author="駱賓王",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0006",
        description="駱賓王詩文別集，兼收駢文、書檄、頌贊與各體詩作。",
        topics=("classics", "literature"), tags=("駱賓王", "初唐", "別集"),
    ),
    Book(
        id="jiujiajizhudushi", repo="KR4c0015", title="九家集注杜詩", dynasty="南宋", author="郭知達輯",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0015",
        description="彙集九家注說箋釋杜甫詩篇的宋代杜詩注本。",
        topics=("classics", "literature", "philology"), tags=("杜甫", "杜詩注", "郭知達"),
    ),
    Book(
        id="tanghuangfuranshiji", repo="KR4c0016", title="唐皇甫冉詩集", dynasty="唐", author="皇甫冉",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0016",
        description="皇甫冉詩集，多寫山水行旅、酬赠送別與亂後感懷。",
        topics=("classics", "literature"), tags=("皇甫冉", "唐詩", "詩集"),
    ),
    Book(
        id="buzhudushi", repo="KR4c0017", title="補注杜詩", dynasty="南宋", author="黃希、黃鶴補注",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0017",
        description="黃希、黃鶴父子編年補注杜甫詩作，考訂時地與典故。",
        topics=("classics", "literature", "philology"), tags=("杜甫", "杜詩注", "黃鶴"),
    ),
    Book(
        id="dushijun", repo="KR4c0019", title="杜詩攟", dynasty="明", author="唐元竑",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0019",
        description="唐元竑摘取杜詩句義加以箋解，兼辨歷代注家得失。",
        topics=("classics", "literature"), tags=("杜甫", "杜詩學", "唐元竑"),
    ),
    Book(
        id="dushixiangzhu", repo="KR4c0020", title="杜詩詳註", dynasty="清", author="仇兆鰲",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0020",
        description="編次杜詩並詳注典故、時地與詩意，廣采歷代評注。",
        topics=("classics", "literature", "philology"), tags=("杜甫", "杜詩注", "仇兆鰲"),
    ),
    Book(
        id="xuxixiaobentangwangyouchengji", repo="KR4c0021", title="須溪先生校本唐王右丞集", dynasty="唐", author="王維撰；劉辰翁評點",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0021",
        description="王維詩文別集的劉辰翁評點本，兼存作品與須溪評語。",
        topics=("classics", "literature"), tags=("王維", "劉辰翁", "評點"),
    ),
    Book(
        id="pilingji", repo="KR4c0034", title="毘陵集", dynasty="唐", author="獨孤及",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0034",
        description="獨孤及詩文別集，保存碑誌、序記、書表與各體詩篇。",
        topics=("classics", "literature"), tags=("獨孤及", "唐代古文", "別集"),
    ),
    Book(
        id="qiankaogongji", repo="KR4c0037", title="錢考功集", dynasty="唐", author="錢起",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0037",
        description="錢起詩集，以五言近體、山水酬唱與送別之作見長。",
        topics=("classics", "literature"), tags=("錢起", "大曆詩風", "唐詩"),
    ),
    Book(
        id="tangluxuangongji", repo="KR4c0039", title="唐陸宣公集", dynasty="唐", author="陸贄",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0039",
        description="陸贄詩文別集，以奏議、制誥與政論文章最為著稱。",
        topics=("classics", "literature", "history"), tags=("陸贄", "奏議", "唐代文章"),
    ),
    Book(
        id="quanzaizhiwenji", repo="KR4c0041", title="權載之文集", dynasty="唐", author="權德輿",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0041",
        description="權德輿詩文別集，兼收制誥、奏議、碑誌、序記與詩作。",
        topics=("classics", "literature", "history"), tags=("權德輿", "唐代文章", "別集"),
    ),
    Book(
        id="hanjijuzheng", repo="KR4c0042", title="韓集舉正", dynasty="南宋", author="方崧卿",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0042",
        description="方崧卿校勘韓愈文集，羅列版本異文並辨析文字是非。",
        topics=("classics", "literature", "philology"), tags=("韓愈", "校勘", "方崧卿"),
    ),
    Book(
        id="yuanbenhanjikaoyi", repo="KR4c0043", title="原本韓集考異", dynasty="南宋", author="朱熹",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0043",
        description="朱熹考訂韓愈文集異文與注說，辨析文字及文義。",
        topics=("classics", "literature", "philology"), tags=("韓愈", "考異", "朱熹"),
    ),
    Book(
        id="hanjidiankan", repo="KR4c0047", title="韓集點勘", dynasty="清", author="陳景雲",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0047",
        description="陳景雲點勘韓愈文集，考辨文字、史實與注釋疑誤。",
        topics=("classics", "literature", "philology"), tags=("韓愈", "校勘", "陳景雲"),
    ),
    Book(
        id="lvheshuwenji", repo="KR4c0052", title="呂和叔文集", dynasty="唐", author="呂溫",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0052",
        description="呂溫詩文別集，保存政論、書表、碑誌、序記與詩篇。",
        topics=("classics", "literature", "history"), tags=("呂溫", "唐代文章", "別集"),
    ),
    Book(
        id="huangfuchizhengwenji", repo="KR4c0054", title="皇甫持正文集", dynasty="唐", author="皇甫湜",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0054",
        description="皇甫湜文集，兼收論說、書序、碑銘與祭文等古體文章。",
        topics=("classics", "literature"), tags=("皇甫湜", "唐代古文", "別集"),
    ),
    Book(
        id="liwen", repo="KR4c0055", title="李文", dynasty="唐", author="李翱",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0055",
        description="李翱詩文別集，保存論學文章、書啟、雜著與行旅記錄。",
        topics=("classics", "literature", "thought"), tags=("李翱", "唐代古文", "別集"),
    ),
    Book(
        id="ouyangxingzhouwenji", repo="KR4c0056", title="歐陽行周文集", dynasty="唐", author="歐陽詹",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0056",
        description="歐陽詹詩文別集，兼收賦、序、記、書啟與各體詩作。",
        topics=("classics", "literature"), tags=("歐陽詹", "唐代文章", "別集"),
    ),
    Book(
        id="tangjialangxianchangjiangji", repo="KR4c0059", title="唐賈浪仙長江集", dynasty="唐", author="賈島",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0059",
        description="賈島詩集，以苦寒瘦硬的詩風書寫山林、羈旅與酬贈。",
        topics=("classics", "literature"), tags=("賈島", "唐詩", "詩集"),
    ),
    Book(
        id="wenxuanzhu", repo="KR4h0002", title="文選註", dynasty="南朝梁", author="蕭統輯；唐李善注",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0002",
        description="《文選》李善注本，詳釋入選詩文的典故、字義與史事。",
        topics=("classics", "literature", "philology"), tags=("文選", "李善", "總集"),
    ),
    Book(
        id="liuchenzhuwenxuan", repo="KR4h0003", title="六臣註文選", dynasty="南朝梁", author="蕭統輯；唐李善等注",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0003",
        description="合刊李善與五臣注的《文選》注本，保存不同訓釋與評解。",
        topics=("classics", "literature", "philology"), tags=("文選", "六臣注", "總集"),
    ),
    Book(
        id="wenxuanyanbaoxieshiping", repo="KR4h0004", title="文選顏鮑謝詩評", dynasty="元", author="方回",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0004",
        description="方回選評《文選》所收顏延之、鮑照、謝靈運等詩作。",
        topics=("classics", "literature"), tags=("文選", "詩歌批評", "方回"),
    ),
    Book(
        id="yutaixinyongkaoyi", repo="KR4h0006", title="玉臺新詠考異", dynasty="清", author="紀容舒",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0006",
        description="紀容舒考訂《玉臺新詠》版本異文、詩題與字句疑義。",
        topics=("classics", "literature", "philology"), tags=("玉臺新詠", "校勘", "紀容舒"),
    ),
    Book(
        id="gaoshisanyanshiji", repo="KR4h0007", title="高氏三宴詩集", dynasty="唐", author="高正臣輯",
        category="ji", subcategory="zongji", source="https://github.com/kanripo/KR4h0007",
        description="彙錄高氏三次宴集唱和詩，並附相關唐代詩人作品。",
        topics=("classics", "literature"), tags=("唐詩", "唱和", "高正臣"),
    ),
    Book(
        id="liujingaolun", repo="KR1g0011", title="六經奧論", dynasty="南宋", author="舊題鄭樵",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0011",
        description="分論六經天文、地理、制度與義理的經學著作，底本舊題鄭樵撰。",
        topics=("classics", "thought"), tags=("六經", "經學", "舊題鄭樵"),
    ),
    Book(
        id="mingbenpaizijiujingzhiyin", repo="KR1g0012", title="明本排字九經直音", dynasty="宋", author="佚名",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0012",
        description="以直音標注九經字音，兼采《經典釋文》及宋儒音讀。",
        topics=("classics", "philology"), tags=("九經", "直音", "音韻"),
    ),
    Book(
        id="jingshuo", repo="KR1g0013", title="經說", dynasty="元", author="熊朋來",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0013",
        description="熊朋來論說諸經義理與禮制，並考辨歷代經師異說。",
        topics=("classics", "thought"), tags=("經學", "禮學", "熊朋來"),
    ),
    Book(
        id="shiyijingwendui", repo="KR1g0014", title="十一經問對", dynasty="元", author="何異孫",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0014",
        description="仿問答體辨析十一經疑義，兼論注疏與宋儒經說。",
        topics=("classics", "thought"), tags=("十一經", "問答", "何異孫"),
    ),
    Book(
        id="wujinglice", repo="KR1g0015", title="五經蠡測", dynasty="明", author="蔣悌生",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0015",
        description="蔣悌生研讀五經的心得，逐條評議程朱及歷代經說。",
        topics=("classics", "thought"), tags=("五經", "經學", "蔣悌生"),
    ),
    Book(
        id="jianduanlu", repo="KR1g0016", title="簡端錄", dynasty="明", author="邵寶",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0016",
        description="邵寶讀經札記，涵蓋易、書、詩、春秋、禮記與四書。",
        topics=("classics", "thought"), tags=("經學", "札記", "邵寶"),
    ),
    Book(
        id="wujingjiyi", repo="KR1g0017", title="五經稽疑", dynasty="明", author="朱睦㮮",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0017",
        description="參考五經疑義的歷代異說，徵引群籍並斷以己見。",
        topics=("classics", "philology"), tags=("五經", "考據", "朱睦㮮"),
    ),
    Book(
        id="jingdianjiyi", repo="KR1g0018", title="經典稽疑", dynasty="明", author="陳耀文",
        category="jing", subcategory="xiaoxue", source="https://github.com/kanripo/KR1g0018",
        description="輯錄漢唐以來不同於宋儒的經說，保存四書五經古訓。",
        topics=("classics", "philology"), tags=("經學", "古訓", "陳耀文"),
    ),
    Book(
        id="dixue", repo="KR3a0021", title="帝學", dynasty="北宋", author="范祖禹",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0021",
        description="范祖禹輯錄古代帝王治學與治國言行，闡明帝王為學之道。",
        topics=("classics", "thought", "history"), tags=("帝學", "治道", "范祖禹"),
    ),
    Book(
        id="ruzhibian", repo="KR3a0022", title="儒志編", dynasty="北宋", author="王開祖",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0022",
        description="王開祖論述心性、修養、經義與儒者志業的理學著作。",
        topics=("classics", "thought"), tags=("儒學", "理學", "王開祖"),
    ),
    Book(
        id="taijitushuoshujie", repo="KR3a0023", title="太極圖說述解", dynasty="明", author="曹端",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0023",
        description="曹端疏解周敦頤《太極圖說》，闡釋太極、陰陽與五行之義。",
        topics=("classics", "thought"), tags=("太極圖說", "理學", "曹端"),
    ),
    Book(
        id="ximingshujie", repo="KR3a0024", title="西銘述解", dynasty="明", author="曹端",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0024",
        description="曹端注解張載《西銘》，發明民胞物與與仁孝義理。",
        topics=("classics", "thought"), tags=("西銘", "理學", "曹端"),
    ),
    Book(
        id="tongshushujie", repo="KR3a0025", title="通書述解", dynasty="明", author="曹端",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0025",
        description="曹端疏通周敦頤《通書》文義，闡釋誠、靜與聖學工夫。",
        topics=("classics", "thought"), tags=("通書", "理學", "曹端"),
    ),
    Book(
        id="zhangziquanshu", repo="KR3a0026", title="張子全書", dynasty="北宋", author="張載",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0026",
        description="彙編張載《正蒙》《經學理窟》《易說》及語錄、文集等著作。",
        topics=("classics", "thought"), tags=("張載", "關學", "理學"),
    ),
    Book(
        id="zhangziyulu", repo="KR3a0027", title="張子語録", dynasty="北宋", author="張載",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0027",
        description="記錄張載論學言語，涉及太虛、心性、禮制與為學方法。",
        topics=("classics", "thought"), tags=("張載", "語錄", "關學"),
    ),
    Book(
        id="zhujiezhengmeng", repo="KR3a0028", title="注解正蒙", dynasty="清", author="李光地",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0028",
        description="李光地注解張載《正蒙》，疏通義理並辨析先儒異說。",
        topics=("classics", "thought"), tags=("正蒙", "李光地", "理學"),
    ),
    Book(
        id="zhengmengchuyi", repo="KR3a0029", title="正蒙初義", dynasty="清", author="王植",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0029",
        description="彙集程朱及明清諸家《正蒙》注說，並附王植按語與考訂。",
        topics=("classics", "thought"), tags=("正蒙", "王植", "理學"),
    ),
    Book(
        id="erchengyishu", repo="KR3a0030", title="二程遺書", dynasty="北宋", author="程顥、程頤撰；朱熹編定",
        category="zi", subcategory="rujia", source="https://github.com/kanripo/KR3a0030",
        description="朱熹編定二程門人所記語錄，集中保存程顥、程頤理學思想。",
        topics=("classics", "thought"), tags=("二程", "語錄", "理學"),
    ),
    Book(
        id="yilinhuikao", repo="KR3j0071", title="藝林彙考", dynasty="清", author="沈自南",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0071",
        description="分棟宇、服飾、飲食、稱號、植物五篇，彙考名物制度與典籍記載。",
        topics=("classics", "philology", "history"), tags=("名物", "考據", "沈自南"),
    ),
    Book(
        id="qianqiuzhaji", repo="KR3j0072", title="潛邱劄記", dynasty="清", author="閻若璩",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0072",
        description="閻若璩考辨經史、地理、文字與古書疑義的學術札記。",
        topics=("classics", "philology", "history"), tags=("考據", "經史", "閻若璩"),
    ),
    Book(
        id="zhanyuanzhaji", repo="KR3j0073", title="湛園札記", dynasty="清", author="姜宸英",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0073",
        description="姜宸英考論經史、制度、詩文與書畫的讀書札記。",
        topics=("classics", "philology", "literature"), tags=("札記", "考據", "姜宸英"),
    ),
    Book(
        id="baitianzazhu", repo="KR3j0074", title="白田雜著", dynasty="清", author="王懋竑",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0074",
        description="王懋竑考證辨論之作，尤以朱子著作、年譜與書札考訂為重。",
        topics=("classics", "philology", "thought"), tags=("朱子學", "考據", "王懋竑"),
    ),
    Book(
        id="qiaoxiangxiaoji", repo="KR3j0075", title="樵香小記", dynasty="清", author="何琇",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0075",
        description="何琇考證經義、文字與音韻的筆記，共一百二十條。",
        topics=("classics", "philology"), tags=("經義", "文字音韻", "何琇"),
    ),
    Book(
        id="yimendushuji", repo="KR3j0076", title="義門讀書記", dynasty="清", author="何焯",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0076",
        description="何焯批校群書的讀書札記，涉及經史、別集、總集與版本文字。",
        topics=("classics", "philology", "literature"), tags=("讀書札記", "校勘", "何焯"),
    ),
    Book(
        id="guanchengshuoji", repo="KR3j0077", title="管城碩記", dynasty="清", author="徐文靖",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0077",
        description="徐文靖考辨經史諸子、詩文名物與訓詁疑義的學術筆記。",
        topics=("classics", "philology", "history"), tags=("考據", "經史", "徐文靖"),
    ),
    Book(
        id="dingezalu", repo="KR3j0078", title="訂譌襍錄", dynasty="清", author="胡鳴玉",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0078",
        description="考訂古書聲音、文字與詞義訛誤，廣采諸家說部並附己見。",
        topics=("classics", "philology"), tags=("訂訛", "文字音韻", "胡鳴玉"),
    ),
    Book(
        id="shixiaobian", repo="KR3j0079", title="識小編", dynasty="清", author="董豐垣",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0079",
        description="董豐垣考論禮制為主的二十四篇札記，兼及經史疑義。",
        topics=("classics", "thought"), tags=("禮制", "考據", "董豐垣"),
    ),
    Book(
        id="chouchibiji", repo="KR3j0093", title="仇池筆記", dynasty="北宋", author="蘇軾",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0093",
        description="輯錄蘇軾雜記、考辨與談諧文字，保存宋代文人見聞。",
        topics=("classics", "literature", "history"), tags=("蘇軾", "宋代筆記", "雜記"),
    ),
    Book(
        id="henghuangxinlun", repo="KR3j0095", title="珩璜新論", dynasty="北宋", author="孔平仲",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0095",
        description="孔平仲考辨經史、制度、人物與詩文舊說的雜學筆記。",
        topics=("classics", "history", "literature"), tags=("考據", "宋代筆記", "孔平仲"),
    ),
    Book(
        id="chaoshikeyu", repo="KR3j0096", title="晁氏客語", dynasty="北宋", author="晁說之",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0096",
        description="晁說之記錄談論與見聞，兼及經義、史事和人物品評。",
        topics=("classics", "thought", "literature"), tags=("晁說之", "宋代筆記", "談錄"),
    ),
    Book(
        id="shiyoutanji", repo="KR3j0097", title="師友談記", dynasty="北宋", author="李廌",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0097",
        description="李廌記述蘇軾、黃庭堅等師友言論與文壇交往的筆記。",
        topics=("classics", "literature", "history"), tags=("師友", "宋代文壇", "李廌"),
    ),
    Book(
        id="yanggongbilu", repo="KR3j0098", title="楊公筆錄", dynasty="北宋", author="楊彥齡",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0098",
        description="楊彥齡雜論經義、字音字義並記仕宦見聞的宋代筆記。",
        topics=("classics", "philology", "history"), tags=("經義", "宋代筆記", "楊彥齡"),
    ),
    Book(
        id="lvshizaji", repo="KR3j0099", title="呂氏雜記", dynasty="北宋", author="呂希哲",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0099",
        description="呂希哲記錄經學心得、師友言論與北宋人物舊聞。",
        topics=("classics", "thought", "history"), tags=("呂希哲", "宋代筆記", "理學"),
    ),
    Book(
        id="lengzhaiyehua", repo="KR3j0100", title="冷齋夜話", dynasty="北宋", author="惠洪",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0100",
        description="惠洪記述詩歌本事、文人軼事與禪林見聞的詩話筆記。",
        topics=("classics", "literature", "religion"), tags=("詩話", "惠洪", "宋代筆記"),
    ),
    Book(
        id="quweijiuwen", repo="KR3j0101", title="曲洧舊聞", dynasty="南宋", author="朱弁",
        category="zi", subcategory="zajia", source="https://github.com/kanripo/KR3j0101",
        description="朱弁追記北宋人物言行、朝廷掌故與詩文軼事。",
        topics=("classics", "history", "literature"), tags=("北宋掌故", "朱弁", "宋代筆記"),
    ),
    Book(
        id="qiandinglu", repo="KR3l0107", title="前定錄", dynasty="唐", author="鍾輅",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0107",
        description="鍾輅輯錄命運前定的唐代人物故事，底本並收續錄。",
        topics=("classics", "literature"), tags=("唐代小說", "前定", "鍾輅"),
    ),
    Book(
        id="guiyuancongtan", repo="KR3l0108", title="桂苑叢談", dynasty="唐", author="馮翊子",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0108",
        description="記錄唐代鬼神怪異與瑣聞，後附史遺雜事。",
        topics=("classics", "literature", "history"), tags=("唐代小說", "異聞", "馮翊子"),
    ),
    Book(
        id="judanlu", repo="KR3l0109", title="劇談錄", dynasty="唐", author="康駢",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0109",
        description="康駢記述唐代士人交遊、詩文本事與神異傳聞的筆記小說。",
        topics=("classics", "literature", "history"), tags=("唐代小說", "軼聞", "康駢"),
    ),
    Book(
        id="qingyilu", repo="KR3l0127", title="清異錄", dynasty="北宋", author="陶穀",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0127",
        description="分門記載五代宋初名物、風俗、飲食與奇聞異事。",
        topics=("classics", "literature", "history"), tags=("名物", "風俗", "陶穀"),
    ),
    Book(
        id="xubowuzhi", repo="KR3l0128", title="續博物志", dynasty="南宋", author="李石",
        category="zi", subcategory="xiaoshuo", source="https://github.com/kanripo/KR3l0128",
        description="承續《博物志》體例，考記山川、名物、方技與古今異聞。",
        topics=("classics", "literature", "history"), tags=("博物", "異聞", "李石"),
    ),
    Book(
        id="jiangshoujuyuanchiji", repo="KR4c0063", title="絳守居園池記", dynasty="唐", author="樊宗師撰；元趙仁舉等注",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0063",
        description="樊宗師任絳州刺史時所作園池記，附趙仁舉、吳師道、許謙三家注。",
        topics=("classics", "literature", "philology"), tags=("樊宗師", "園池記", "三家注"),
    ),
    Book(
        id="wangsimaji", repo="KR4c0064", title="王司馬集", dynasty="唐", author="王建",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0064",
        description="王建詩集，兼收宮詞、樂府、酬贈與羈旅行役之作。",
        topics=("classics", "literature"), tags=("王建", "宮詞", "唐詩"),
    ),
    Book(
        id="shenxiaxianwenji", repo="KR4c0065", title="沈下賢文集", dynasty="唐", author="沈亞之",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0065",
        description="沈亞之詩文別集，保存傳奇、書序、碑誌、辭賦與詩篇。",
        topics=("classics", "literature"), tags=("沈亞之", "唐代文章", "別集"),
    ),
    Book(
        id="zhuixiyouji", repo="KR4c0066", title="追昔遊集", dynasty="唐", author="李紳",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0066",
        description="李紳追憶平生行跡與仕宦交遊的詩集，並附序文。",
        topics=("classics", "literature", "history"), tags=("李紳", "唐詩", "追昔遊"),
    ),
    Book(
        id="baorongshiji", repo="KR4c0071", title="鮑溶詩集", dynasty="唐", author="鮑溶",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0071",
        description="鮑溶詩集，以樂府、古風、山水羈旅與送別酬贈為主。",
        topics=("classics", "literature"), tags=("鮑溶", "唐詩", "詩集"),
    ),
    Book(
        id="fanchuanwenji", repo="KR4c0072", title="樊川文集", dynasty="唐", author="杜牧",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0072",
        description="杜牧詩文別集，兼收政論、書啟、碑誌、序記與各體詩作。",
        topics=("classics", "literature", "history"), tags=("杜牧", "樊川", "別集"),
    ),
    Book(
        id="yaoshaojianshiji", repo="KR4c0073", title="姚少監詩集", dynasty="唐", author="姚合",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0073",
        description="姚合詩集，多寫山居閒適、官署生活與友人酬唱。",
        topics=("classics", "literature"), tags=("姚合", "唐詩", "詩集"),
    ),
    Book(
        id="dingmaoshiji", repo="KR4c0079", title="丁卯詩集", dynasty="唐", author="許渾",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0079",
        description="許渾詩集，以登臨懷古、山水行旅與送別酬贈之作見長。",
        topics=("classics", "literature"), tags=("許渾", "丁卯集", "唐詩"),
    ),
    Book(
        id="tangliutuiji", repo="KR4c0080", title="唐劉蛻集", dynasty="唐", author="劉蛻",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0080",
        description="劉蛻詩文別集，保存論說、書啟、碑銘、雜著與詩作。",
        topics=("classics", "literature"), tags=("劉蛻", "唐代古文", "別集"),
    ),
    Book(
        id="liyueshiji", repo="KR4c0082", title="梨嶽詩集", dynasty="唐", author="李頻",
        category="ji", subcategory="bieji", source="https://github.com/kanripo/KR4c0082",
        description="李頻詩集，多寫山水行旅、送別酬贈，底本附錄碑記詩序。",
        topics=("classics", "literature"), tags=("李頻", "梨嶽", "唐詩"),
    ),
)


@dataclass(frozen=True)
class TocItem:
    path: str
    title: str
    anchor: str | None
    is_volume: bool = False


@dataclass
class ReadmeData:
    paths: list[str]
    toc: list[TocItem]
    volumes: list[TocItem]


@dataclass(frozen=True)
class FetchTask:
    book_id: str
    repo: str
    path: str

    @property
    def url(self) -> str:
        return f"{RAW_ROOT}/{self.repo}/master/{self.path}"


@dataclass
class FileResult:
    path: str
    pieces: list[tuple[str, list[str]]]


@dataclass
class PreparedBook:
    manifest: dict
    frontmatter: dict
    volumes: list[dict]
    file_count: int
    section_count: int
    character_count: int


class BatchFailure(Exception):
    def __init__(self, errors: list[str]):
        super().__init__(f"{len(errors)} 項失敗")
        self.errors = errors


def read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def write_json(path: Path, data: dict, *, pretty: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2 if pretty else None,
                   separators=None if pretty else (",", ":")) + "\n",
        encoding="utf-8",
    )


def clean_toc_title(value: str) -> str:
    return PB_RE.sub("", value).replace("¶", "").strip()


def parse_readme(text: str, book: Book) -> ReadmeData:
    toc: list[TocItem] = []
    volumes: list[TocItem] = []
    seen: set[tuple[str, str, str | None, bool]] = set()
    in_volume_section = False
    for line in text.splitlines():
        heading = HEADING_RE.match(line.strip())
        if heading and len(heading.group(1)) == 1:
            in_volume_section = heading.group(2).strip() == "卷"
        for match in ORG_LINK_RE.finditer(line):
            target, raw_title = match.groups()
            path, separator, anchor = target.partition("::")
            if "/" in path or "\\" in path:
                continue
            if not re.fullmatch(re.escape(book.repo) + r"_\d+\.txt", path):
                continue
            title = clean_toc_title(raw_title)
            if not title:
                raise ValueError(f"{book.id} 的 Readme.org 有空目次標題：{path}")
            item = TocItem(path, title, anchor if separator else None, in_volume_section)
            key = (item.path, item.title, item.anchor, item.is_volume)
            if key in seen:
                continue
            seen.add(key)
            (volumes if item.is_volume else toc).append(item)
    paths = list(dict.fromkeys(item.path for item in toc))
    paths.extend(path for path in (item.path for item in volumes) if path not in paths)
    if not paths:
        raise ValueError(f"{book.id} 的 Readme.org 未找到本倉庫頂層 KR*.txt 目次")
    if not toc:
        raise ValueError(f"{book.id} 的 Readme.org 未找到目次（只有卷文件連結）")
    return ReadmeData(paths=paths, toc=toc, volumes=volumes)


class Downloader:
    def __init__(self, cache_dir: Path, timeout: float):
        self.cache_dir = cache_dir
        self.timeout = timeout

    def fetch(self, task: FetchTask) -> Path:
        target = self.cache_dir / task.repo / task.path
        if target.is_file() and target.stat().st_size:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        last_error = "未知錯誤"
        for attempt in range(3):
            request = urllib.request.Request(
                task.url, headers={"User-Agent": "guji-library-kanripo-importer/1.0"},
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = response.read()
                if not data:
                    raise ValueError("伺服器返回空文件")
                temporary = target.with_name(f".{target.name}.{time.time_ns()}.tmp")
                try:
                    temporary.write_bytes(data)
                    temporary.replace(target)
                finally:
                    if temporary.exists():
                        temporary.unlink()
                return target
            except urllib.error.HTTPError as error:
                last_error = f"HTTP {error.code} {error.reason}"
                if error.code not in {429, 500, 502, 503, 504}:
                    break
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
                last_error = str(error)
            if attempt < 2:
                time.sleep(0.5 * (2 ** attempt))
        raise RuntimeError(f"{task.url}：{last_error}")


def title_candidates(item: TocItem) -> list[str]:
    title = item.title
    if item.is_volume:
        title = re.sub(r"\s+\d+$", "", title)
    candidates = [title]
    shortened = re.split(r"＋|夾註【", title, maxsplit=1)[0].strip()
    if shortened and shortened != title:
        candidates.append(shortened)
    for candidate in list(candidates):
        parts = candidate.split(maxsplit=1)
        if len(parts) == 2:
            candidates.append(parts[1])
    return candidates


def normalize_for_match(value: str) -> str:
    value = PB_RE.sub("", value).replace("¶", "")
    value = re.sub(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]", "", value)
    value = re.sub(r"^\s*\*+\s*", "", value)
    value = re.sub(r"\s+", "", value)
    return (value.replace("〈", "《").replace("〉", "》")
            .replace("◥", "").replace("◣", "").replace("．", "")
            .replace("錄", "録").replace("明", "眀"))


def marker_line(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith(":PROPERTIES:") or stripped == ":END:":
        return None
    return stripped


def has_single_extra_character(longer: str, shorter: str) -> bool:
    if len(shorter) < 6 or len(longer) != len(shorter) + 1:
        return False
    for index, (left, right) in enumerate(zip(longer, shorter)):
        if left != right:
            return longer[index + 1:] == shorter[index:]
    return True


def line_matches_title(line: str, item: TocItem, *, loose: bool = False, near: bool = False) -> bool:
    marker = marker_line(line)
    if marker is None:
        return False
    normalized_line = normalize_for_match(marker)
    line_without_title_marks = normalized_line.replace("《", "").replace("》", "")
    code_match = CODE_RE.match(item.title)
    if code_match:
        code = code_match.group(1)
        return re.search(r"(?<![\d.])" + re.escape(code) + r"(?!\d|\.\d)", marker) is not None
    for candidate in title_candidates(item):
        normalized_candidate = normalize_for_match(candidate)
        candidate_without_title_marks = normalized_candidate.replace("《", "").replace("》", "")
        if normalized_line == normalized_candidate:
            return True
        if normalized_line.strip("《》") == normalized_candidate.strip("《》"):
            return True
        if line_without_title_marks == candidate_without_title_marks:
            return True
        if near and has_single_extra_character(line_without_title_marks, candidate_without_title_marks):
            return True
        if loose and normalized_candidate and normalized_candidate in normalized_line:
            return True
    return False


def locate_toc_markers(lines: list[str], items: list[TocItem], context: str) -> list[tuple[int, TocItem]]:
    markers: list[tuple[int, TocItem]] = []
    start = 0
    for item in items:
        found = None
        for index in range(start, len(lines)):
            if line_matches_title(lines[index], item):
                found = index
                break
        if found is None and item.anchor:
            anchor_pattern = re.compile(r"<pb:[^>]*_" + re.escape(item.anchor) + r">")
            anchor = next((index for index in range(start, len(lines)) if anchor_pattern.search(lines[index])), None)
            if anchor is not None:
                for index in range(anchor, min(anchor + 25, len(lines))):
                    if line_matches_title(lines[index], item, loose=True):
                        found = index
                        break
                if found is None and normalize_for_match(item.title).endswith("提要"):
                    nearby = range(max(start, anchor - 25), min(anchor + 26, len(lines)))
                    summaries = [index for index in nearby if "等謹案" in normalize_for_match(lines[index])]
                    if summaries:
                        found = min(summaries, key=lambda index: abs(index - anchor))
                if found is None:
                    found = anchor
        if found is None:
            found = next((index for index in range(start, len(lines))
                          if line_matches_title(lines[index], item, near=True)), None)
        if found is None:
            raise ValueError(f"{context} 找不到目次標題對應的正文行：{item.title}")
        markers.append((found, item))
        start = found + 1
    return markers


def smart_join(parts: list[str]) -> str:
    result = ""
    for part in parts:
        if result and result[-1].isascii() and result[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            result += " "
        result += part
    return result


def clean_lines(lines: list[str]) -> list[str]:
    paragraphs: list[str] = []
    buffer: list[str] = []
    in_properties = False
    comment_level: int | None = None

    def flush() -> None:
        if buffer:
            paragraph = smart_join(buffer).strip()
            if paragraph:
                paragraphs.append(paragraph)
            buffer.clear()

    for raw_line in lines:
        stripped = raw_line.strip()
        heading = HEADING_RE.match(stripped)
        if comment_level is not None:
            if heading and len(heading.group(1)) <= comment_level:
                comment_level = None
            else:
                continue
        if heading and re.match(r"COMMENT(?:\s|$)", heading.group(2)):
            comment_level = len(heading.group(1))
            flush()
            continue
        if stripped == ":PROPERTIES:":
            flush()
            in_properties = True
            continue
        if in_properties:
            if stripped == ":END:":
                in_properties = False
            continue
        if not stripped:
            flush()
            continue
        if stripped.startswith("#") or NO_NUMBER_RE.fullmatch(stripped):
            continue
        without_pages = PB_RE.sub("", raw_line)
        content = without_pages.replace("¶", "").strip()
        if not content:
            if "<pb:" not in raw_line:
                flush()
            continue
        if NO_NUMBER_RE.fullmatch(content):
            continue
        if heading:
            flush()
            heading_text = HEADING_RE.match(content)
            content = heading_text.group(2).strip() if heading_text else content
            content = ORG_TARGET_RE.sub("", content).strip()
            if content:
                paragraphs.append(content)
            continue
        content = ORG_TARGET_RE.sub("", content).strip()
        if content:
            buffer.append(content)
    flush()
    return paragraphs


def compact_characters(paragraphs: list[str]) -> str:
    return re.sub(r"\s+", "", "".join(paragraphs))


def split_source(raw: str, toc: list[TocItem], volumes: list[TocItem], context: str) -> list[tuple[str, list[str]]]:
    lines = raw.splitlines()
    if len(toc) == 1 and not volumes:
        paragraphs = clean_lines(lines)
        if not paragraphs:
            raise ValueError(f"{context} 清洗後沒有正文")
        return [(toc[0].title, paragraphs)]

    markers = locate_toc_markers(lines, toc, context)
    volume_markers = locate_toc_markers(lines, volumes, context) if volumes else []
    occupied = {index for index, _ in markers}
    markers.extend((index, item) for index, item in volume_markers if index not in occupied)
    markers.sort(key=lambda pair: pair[0])
    if not markers:
        raise ValueError(f"{context} 沒有可用的目次切分點")

    boundaries = [index for index, _ in markers] + [len(lines)]
    pieces: list[tuple[str, list[str]]] = []
    for position, (_, item) in enumerate(markers):
        start = boundaries[position]
        end = boundaries[position + 1]
        pieces.append((item.title, clean_lines(lines[start:end])))
    if boundaries[0] > 0:
        first_title, first_paragraphs = pieces[0]
        pieces[0] = (first_title, clean_lines(lines[:boundaries[0]]) + first_paragraphs)

    expected = compact_characters(clean_lines(lines))
    actual = compact_characters([p for _, paragraphs in pieces for p in paragraphs])
    if expected != actual:
        raise ValueError(f"{context} 目次切分前後文字不一致，已中止")
    if not actual:
        raise ValueError(f"{context} 清洗後沒有正文")
    empty_titles = [title for title, paragraphs in pieces if not paragraphs]
    if empty_titles:
        raise ValueError(f"{context} 有空章節：{'、'.join(empty_titles)}")
    return pieces


def source_note(book: Book) -> str:
    return f"正文取自 Kanripo {book.repo}（{book.source}）的 Readme.org 目次及 KR*.txt 原始文件；{SOURCE_NOTE}"


def make_frontmatter(book: Book) -> dict:
    url = html.escape(book.source, quote=True)
    repo = html.escape(book.repo)
    note = html.escape(SOURCE_NOTE)
    return {
        "schemaVersion": 1,
        "sections": [{
            "id": "source",
            "title": "底本與在線分編說明",
            "navTitle": "底本說明",
            "html": (
                '\n<div class="eyebrow">底　本</div>\n'
                '<h2 class="ptitle">底本與在線分編說明</h2>\n'
                f'<div class="psub">Kanripo · {repo}</div>\n'
                '<div class="prose">\n'
                f'<p>本書文字取自 <a href="{url}">Kanripo {repo}</a> 的 Readme.org 目次及 KR*.txt 原始文件，保留目次順序與原文件全部正文。</p>\n'
                '<p>整理時僅移除 Org 元數據、頁碼標記、段落符號與編輯注釋行，並依目次標題切分同文件內的篇章；未作內容概括或補寫。</p>\n'
                f'<p>每 {FILES_PER_VOLUME} 個原始文件合成一個「在線分編」，僅供網站閱讀與檢索，不對應原書卷次。</p>\n'
                f'<p>{note}</p>\n'
                '</div>\n'
            ),
        }],
    }


def prepare_book(book: Book, readme: ReadmeData, cache_dir: Path) -> PreparedBook:
    files: list[FileResult] = []
    character_count = 0
    for path in readme.paths:
        context = f"{book.id}/{path}"
        try:
            raw = read_utf8(cache_dir / book.repo / path)
        except (OSError, UnicodeError) as error:
            raise ValueError(f"無法讀取 {context}：{error}") from error
        toc = [item for item in readme.toc if item.path == path]
        volumes = [item for item in readme.volumes if item.path == path]
        pieces = split_source(raw, toc, volumes, context)
        character_count += sum(len(p) for _, paragraphs in pieces for p in paragraphs)
        files.append(FileResult(path=path, pieces=pieces))

    if not files or character_count == 0:
        raise ValueError(f"{book.id} 沒有可生成書目的正文")
    order = 10 + BOOKS.index(book)
    book_dir = f"data/books/{book.id}"
    manifest = {
        "schemaVersion": 1,
        "id": book.id,
        "title": book.title,
        "dynasty": book.dynasty,
        "author": book.author,
        "category": book.category,
        "subcategory": book.subcategory,
        "topics": list(book.topics),
        "tags": list(book.tags),
        "description": book.description,
        "edition": f"Kanripo {book.repo} 數字文本",
        "sourceUrl": book.source,
        "sourceRepository": book.repo,
        "sourceNote": source_note(book),
        "language": "zh-Hant",
        "layout": "prose",
        "featured": False,
        "order": order,
        "coverGlyph": book.title[0],
        "frontmatter": f"{book_dir}/frontmatter.json",
        "searchIndex": f"{book_dir}/search-index.json",
        "sectionLabel": "目",
        "entryLabel": "條",
        "volumes": [],
    }
    output_volumes: list[dict] = []
    section_number = 0
    for volume_number, offset in enumerate(range(0, len(files), FILES_PER_VOLUME), start=1):
        file_group = files[offset:offset + FILES_PER_VOLUME]
        volume_id = f"vol-{volume_number:02d}"
        first_file = offset + 1
        last_file = offset + len(file_group)
        title = f"在線分編 {volume_number:02d}（原目次文件第 {first_file}–{last_file} 個）"
        description = f"本站依 Readme.org 目次順序，每 {FILES_PER_VOLUME} 個原始文件合編；此分編不是原書卷次。"
        volume = {
            "schemaVersion": 1,
            "id": volume_id,
            "title": title,
            "description": description,
            "sections": [],
        }
        descriptor = {
            "id": volume_id,
            "title": title,
            "file": f"{book_dir}/volumes/{volume_id}.json",
            "sections": [],
        }
        for source_file in file_group:
            for section_title, paragraphs in source_file.pieces:
                section_number += 1
                section_id = f"sec-{section_number:05d}"
                volume["sections"].append({
                    "id": section_id,
                    "title": section_title,
                    "sourceFile": source_file.path,
                    "paragraphs": paragraphs,
                    "entries": [],
                })
                descriptor["sections"].append({
                    "id": section_id,
                    "title": section_title,
                    "entryCount": 0,
                })
        if not volume["sections"]:
            raise ValueError(f"{book.id} 的 {volume_id} 為空")
        output_volumes.append(volume)
        manifest["volumes"].append(descriptor)

    manifest["stats"] = {
        "volumes": len(output_volumes),
        "sections": section_number,
        "entries": 0,
        "commentaries": 0,
        "variants": 0,
        "sectionLabel": "目",
    }
    return PreparedBook(
        manifest=manifest,
        frontmatter=make_frontmatter(book),
        volumes=output_volumes,
        file_count=len(files),
        section_count=section_number,
        character_count=character_count,
    )


def validate_configuration(selected: list[Book]) -> None:
    if len({book.id for book in BOOKS}) != len(BOOKS):
        raise ValueError("書目配置存在重複 ID")
    if len({book.repo for book in BOOKS}) != len(BOOKS):
        raise ValueError("書目配置存在重複 repo ID")
    taxonomy = json.loads((ROOT / "data" / "taxonomy.json").read_text(encoding="utf-8"))
    categories = {category["id"]: category for category in taxonomy["categories"]}
    topic_ids = {topic["id"] for topic in taxonomy["topics"]}
    for book in selected:
        if not ID_RE.fullmatch(book.id) or not REPO_RE.fullmatch(book.repo):
            raise ValueError(f"書號或 Kanripo repo ID 格式錯誤：{book.id}/{book.repo}")
        expected_source = f"https://github.com/kanripo/{book.repo}"
        if book.source != expected_source:
            raise ValueError(f"{book.id} 的來源 URL 與 repo ID 不一致")
        category = categories.get(book.category)
        if category is None or book.subcategory not in {item["id"] for item in category["subcategories"]}:
            raise ValueError(f"{book.id} 的部類配置無效")
        if not set(book.topics) <= topic_ids:
            raise ValueError(f"{book.id} 使用了未知專題")


def collect_download_errors(futures, task_by_future) -> list[str]:
    errors = []
    for future in as_completed(futures):
        task = task_by_future[future]
        try:
            future.result()
        except Exception as error:
            errors.append(f"{task.book_id}/{task.path}：{error}")
    return errors


def stage_book(book: Book, prepared: PreparedBook, stage_books: Path) -> None:
    destination = stage_books / book.id
    write_json(destination / "manifest.json", prepared.manifest, pretty=True)
    write_json(destination / "frontmatter.json", prepared.frontmatter, pretty=True)
    for volume in prepared.volumes:
        write_json(destination / "volumes" / f"{volume['id']}.json", volume)


def commit_books(selected: list[Book], staged_books: Path, output_root: Path, backup_root: Path) -> None:
    installed: list[tuple[Path, Path]] = []
    try:
        for book in selected:
            source = staged_books / book.id
            destination = output_root / book.id
            backup = backup_root / book.id
            if destination.is_symlink():
                raise OSError(f"目標書目是符號連結，拒絕替換：{destination}")
            if destination.exists():
                if not destination.is_dir():
                    raise OSError(f"目標書目不是目錄：{destination}")
                destination.replace(backup)
            try:
                source.replace(destination)
            except Exception:
                if backup.exists():
                    backup.replace(destination)
                raise
            installed.append((destination, backup))
    except Exception:
        for destination, backup in reversed(installed):
            if destination.is_dir():
                shutil.rmtree(destination)
            elif destination.exists():
                destination.unlink()
            if backup.exists():
                backup.replace(destination)
        raise


def select_books(values: list[str] | None) -> list[Book]:
    if not values:
        return list(BOOKS)
    requested = [value.strip() for group in values for value in group.split(",") if value.strip()]
    known = {key: book for book in BOOKS for key in (book.id, book.repo)}
    unknown = [value for value in requested if value not in known]
    if unknown:
        raise ValueError(f"未知書目或 repo ID：{', '.join(unknown)}")
    chosen = {known[value].id for value in requested}
    return [book for book in BOOKS if book.id in chosen]


def run(args: argparse.Namespace) -> None:
    selected = select_books(args.only)
    if args.list:
        for book in selected:
            print(f"{book.id}\t{book.repo}\t{book.title}\t{book.category}/{book.subcategory}\t{book.source}")
        print(f"共 {len(selected)} 種已核驗書目。")
        return
    if args.workers < 1:
        raise ValueError("--workers 必須大於 0")
    if args.timeout <= 0:
        raise ValueError("--timeout 必須大於 0")
    validate_configuration(selected)
    cache_dir = args.cache_dir.resolve()
    output_root = args.output_root.resolve()
    downloader = Downloader(cache_dir, args.timeout)

    print(f"第一步：下載並解析 {len(selected)} 部書的 Readme.org")
    readmes: dict[str, ReadmeData] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {}
        for book in selected:
            task = FetchTask(book.id, book.repo, "Readme.org")
            futures[executor.submit(downloader.fetch, task)] = task
        errors = collect_download_errors(futures, futures)
    if errors:
        raise BatchFailure(sorted(errors))
    for book in selected:
        try:
            readmes[book.id] = parse_readme(read_utf8(cache_dir / book.repo / "Readme.org"), book)
        except (OSError, UnicodeError, ValueError) as error:
            errors.append(f"{book.id}/Readme.org：{error}")
    if errors:
        raise BatchFailure(sorted(errors))

    tasks: dict[tuple[str, str], FetchTask] = {}
    for book in selected:
        for path in readmes[book.id].paths:
            key = (book.id, path)
            tasks[key] = FetchTask(book.id, book.repo, path)
    file_total = sum(len(readmes[book.id].paths) for book in selected)
    print(f"第二步：並發下載 {file_total} 個原始文本（緩存：{cache_dir}）")
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(downloader.fetch, task): task for task in tasks.values()}
        errors = collect_download_errors(futures, futures)
    if errors:
        raise BatchFailure(sorted(errors))

    output_root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".kanripo-stage-", dir=output_root.parent) as temporary:
        stage_root = Path(temporary)
        staged_books = stage_root / "books"
        staged_books.mkdir()
        prepared_reports = []
        errors = []
        for book in selected:
            try:
                prepared = prepare_book(book, readmes[book.id], cache_dir)
                stage_book(book, prepared, staged_books)
                prepared_reports.append((book, prepared))
            except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as error:
                errors.append(f"{book.id}：{error}")
        if errors:
            raise BatchFailure(sorted(errors))

        output_root.mkdir(parents=True, exist_ok=True)
        backup_root = stage_root / "backups"
        backup_root.mkdir()
        commit_books(selected, staged_books, output_root, backup_root)

    for book, prepared in prepared_reports:
        print(f"✓ {book.title}（{book.repo}）：{prepared.file_count} 個原始文件，"
              f"{prepared.section_count} 目，{prepared.character_count} 字")
    print(f"完成 {len(selected)} 部書，輸出：{output_root}")
    print("請繼續運行 python tools/build.py 生成書目與全文檢索索引。")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", help="只導入指定書號或 repo ID；可重複或用逗號分隔")
    parser.add_argument("--output-root", type=Path, default=ROOT / "data" / "books",
                        help="書目輸出目錄（預設：data/books）")
    parser.add_argument("--cache-dir", type=Path,
                        default=Path(tempfile.gettempdir()) / "guji-kanripo-cache",
                        help="原始文件緩存目錄（預設位於系統臨時目錄）")
    parser.add_argument("--workers", type=int, default=8, help="並發下載數（預設：8）")
    parser.add_argument("--timeout", type=float, default=45, help="單次請求超時秒數（預設：45）")
    parser.add_argument("--list", action="store_true", help="只列出已核驗書目，不下載或寫入")
    return parser


def main() -> None:
    try:
        run(make_parser().parse_args())
    except BatchFailure as error:
        print(f"導入中止，共 {len(error.errors)} 項失敗；未替換任何目標書目：", file=sys.stderr)
        for message in error.errors:
            print(f"  - {message}", file=sys.stderr)
        raise SystemExit(1)
    except (ValueError, OSError, json.JSONDecodeError) as error:
        print(f"導入失敗：{error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
