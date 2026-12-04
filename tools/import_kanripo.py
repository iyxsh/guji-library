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
