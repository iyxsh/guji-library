#!/usr/bin/env python3
"""批量導入 chinese-poetry 開放 JSON 數據；僅使用 Python 標準庫。

用法：python tools/import_chinese_poetry.py [--only 書號,書號]
源文件緩存在系統臨時目錄，不會進入 Pages 倉庫。
"""
from __future__ import annotations

import argparse
import html
import json
import tempfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = "https://github.com/chinese-poetry/chinese-poetry"
RAW_ROOT = "https://raw.githubusercontent.com/chinese-poetry/chinese-poetry/master/"
CACHE = Path(tempfile.gettempdir()) / "guji-library-sources" / "chinese-poetry"
SOURCE_NOTE = (
    "文本據 chinese-poetry/chinese-poetry 開放數據導入（MIT）；原項目註明數據來源於互聯網。"
    "本站僅作結構化與呈現，未逐字校勘，引用請核對通行本。"
)


def B(id, title, dynasty, author, category, subcategory, topics, tags, description, path, kind, **extra):
    return dict(id=id, title=title, dynasty=dynasty, author=author, category=category,
                subcategory=subcategory, topics=topics, tags=tags, description=description,
                path=path, kind=kind, **extra)


BOOKS = [
    B("daxue", "大學", "先秦", "舊題曾子", "jing", "sishu", ["classics", "thought"], ["四書", "儒家"], "《禮記》篇目，後列入四書，闡明明德、親民、止於至善與修齊治平之序。", "四书五经/daxue.json", "simple"),
    B("zhongyong", "中庸", "先秦", "舊題子思", "jing", "sishu", ["classics", "thought"], ["四書", "儒家"], "《禮記》篇目，後列入四書，論中和、誠明與君子之道。", "四书五经/zhongyong.json", "simple"),
    B("mengzi", "孟子", "戰國", "孟軻及其弟子", "jing", "sishu", ["classics", "thought"], ["四書", "儒家"], "記錄孟子言行與政治、倫理思想，為儒家重要經典。", "四书五经/mengzi.json", "simple"),
    B("lunyu", "論語", "春秋戰國", "孔子弟子及再傳弟子", "jing", "sishu", ["classics", "thought"], ["四書", "儒家"], "記錄孔子及其弟子言行，分篇輯錄為儒家經典。", "论语/lunyu.json", "simple"),
    B("shijing", "詩經", "先秦", "佚名", "jing", "shi", ["classics", "literature"], ["詩歌", "五經"], "中國最早的詩歌總集，依風、雅、頌及所屬部分編排。", "诗经/shijing.json", "shijing", presentation="poetry"),
    B("chuci", "楚辭", "戰國至漢", "屈原等", "ji", "chuci", ["classics", "literature"], ["楚辭", "詩歌"], "以屈原作品為核心的楚地詩歌總集，保留源數據篇目順序。", "楚辞/chuci.json", "flat_poems", presentation="poetry"),
    B("sanzijing", "三字經", "南宋", "舊題王應麟", "zi", "mengxue", ["classics", "education"], ["蒙學", "三字句"], "傳統蒙學讀本，以三字句概述倫理、歷史與學習次第。", "蒙学/sanzijing-traditional.json", "simple"),
    B("baijiaxing", "百家姓", "北宋", "佚名", "zi", "mengxue", ["classics", "education"], ["蒙學", "姓氏"], "傳統姓氏蒙學讀本，依源數據保留原文及句讀。", "蒙学/baijiaxing.json", "simple"),
    B("qianziwen", "千字文", "南朝梁", "周興嗣", "zi", "mengxue", ["classics", "education"], ["蒙學", "韻文"], "以一千個不重複漢字編成的四字韻語蒙學讀本。", "蒙学/qianziwen.json", "simple"),
    B("dizigui", "弟子規", "清", "李毓秀", "zi", "mengxue", ["classics", "education"], ["蒙學", "修身"], "以三字韻語講述孝悌、謹信、愛眾與學文等行為規範。", "蒙学/dizigui.json", "flat_sections"),
    B("shenglvqimeng", "聲律啟蒙", "清", "車萬育", "zi", "mengxue", ["classics", "education", "literature"], ["蒙學", "聲律", "對仗"], "按韻編排的聲律對仗蒙學讀本，供習作詩文者誦習。", "蒙学/shenglvqimeng.json", "nested_prose"),
    B("zhuzijiaxun", "朱子家訓", "清", "朱柏廬", "zi", "mengxue", ["classics", "education"], ["家訓", "修身"], "以簡明語句講述持家、修身與處世規範的家訓著作。", "蒙学/zhuzijiaxun.json", "simple"),
    B("zengguangxianwen", "增廣賢文", "明清", "佚名", "zi", "mengxue", ["classics", "education"], ["蒙學", "格言"], "彙集格言諺語的蒙學讀本，內容涉及處世、修身與人情。", "蒙学/zengguangxianwen.json", "nested_prose"),
    B("youxueqionglin", "幼學瓊林", "明", "程登吉", "zi", "mengxue", ["classics", "education"], ["蒙學", "類書", "駢文"], "以駢語介紹天文、地輿、人事與典章知識的蒙學讀本。", "蒙学/youxueqionglin.json", "nested_prose"),
    B("wenzimengqiu", "文字蒙求", "清", "王筠", "jing", "xiaoxue", ["classics", "philology", "education"], ["小學", "文字學", "蒙學"], "面向初學者的文字學著作，辨析字形與造字條理。", "蒙学/wenzimengqiu.json", "nested_prose"),
    B("qianjiashi", "千家詩", "宋", "舊題劉克莊", "ji", "zongji", ["classics", "literature", "education"], ["詩歌總集", "蒙學"], "流傳廣泛的唐宋詩歌選本，按源數據詩體分組呈現。", "蒙学/qianjiashi.json", "grouped_poems", presentation="poetry"),
    B("tangshisanbaishou", "唐詩三百首", "清", "蘅塘退士 編", "ji", "zongji", ["classics", "literature", "education"], ["唐詩", "詩歌總集"], "清代編選的唐詩選本，按詩體分組，附作者與詩句。", "蒙学/tangshisanbaishou.json", "grouped_poems", presentation="poetry"),
    B("guwenguanzhi", "古文觀止", "清", "吳楚材、吳調侯 編", "ji", "zongji", ["classics", "literature", "education"], ["古文", "散文總集"], "清代編選的古代散文選本，依原書卷次與篇目呈現。", "蒙学/guwenguanzhi.json", "nested_anthology"),
    B("caocao", "曹操詩集", "東漢", "曹操", "ji", "bieji", ["literature"], ["建安文學", "別集"], "輯錄曹操現存詩作，保留源數據篇名與詩句。", "曹操诗集/caocao.json", "flat_poems", presentation="poetry"),
    B("nalanxingde", "納蘭性德詩集", "清", "納蘭性德", "ji", "bieji", ["literature"], ["清代詩詞", "別集"], "輯錄納蘭性德詩詞作品，保留源數據篇目與注釋。", "纳兰性德/纳兰性德诗集.json", "flat_poems", presentation="poetry"),
    B("youmengying", "幽夢影", "清", "張潮", "zi", "zajia", ["literature", "thought"], ["清言", "隨筆"], "清代清言隨筆，逐則呈現正文及源數據所附評語。", "幽梦影/youmengying.json", "youmengying"),
    B("huajianji", "花間集", "後蜀", "趙崇祚 編", "ji", "zongji", ["classics", "literature"], ["詞集", "五代"], "現存较早的文人詞總集，依原數據卷次收錄詞作及注釋。", [f"五代诗词/huajianji/huajianji-{name}.json" for name in ["0-preface", *[f"{i}-juan" for i in range(1, 10)], "x-juan"]], "multi_poems", presentation="poetry"),
    B("nantangerzhu", "南唐二主詞", "南唐", "李璟、李煜", "ji", "bieji", ["classics", "literature"], ["詞集", "南唐"], "輯錄南唐中主李璟、後主李煜詞作，附源數據注釋。", "五代诗词/nantang/poetrys.json", "flat_poems", presentation="poetry"),
    B("quantangshi", "全唐詩", "清", "曹寅、彭定求等 編", "ji", "zongji", ["classics", "literature"], ["唐詩", "大型總集"], "唐代詩歌總集。本站按源數據文件順序每千首在線分編，分編不作原書卷次。", [f"全唐诗/poet.tang.{i}.json" for i in range(0, 58000, 1000)], "anthology", presentation="poetry"),
    B("quansongci", "全宋詞", "現代編纂", "唐圭璋 編", "ji", "zongji", ["classics", "literature"], ["宋詞", "大型總集"], "宋代詞作總集。本站按源數據文件順序每千首在線分編，分編不作原書卷次。", [f"宋词/ci.song.{i}.json" for i in range(0, 22000, 1000)], "anthology", presentation="poetry"),
    B("yuanqu", "元曲", "元", "元代曲家", "ji", "ciqu", ["classics", "literature"], ["元曲", "大型總集"], "輯錄元代散曲與劇曲曲文。本站按源數據順序每千首在線分編，分編不作原書卷次。", "元曲/yuanqu.json", "anthology", presentation="poetry"),
]


def clean(value) -> str:
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def paragraphs(node):
    for key in ("paragraphs", "content", "para"):
        value = node.get(key) if isinstance(node, dict) else None
        if isinstance(value, str):
            return [clean(value)] if clean(value) else []
        if isinstance(value, list) and all(not isinstance(item, (dict, list)) for item in value):
            return [clean(item) for item in value if clean(item)]
    return []


def children(node):
    value = node.get("content") if isinstance(node, dict) else None
    return value if isinstance(value, list) and value and all(isinstance(item, dict) for item in value) else []


def node_title(node, fallback="正文"):
    for key in ("title", "chapter", "type", "rhythmic", "section"):
        if node.get(key):
            return clean(node[key])
    return fallback


def make_entry(node, fallback):
    title = node_title(node, fallback)
    entry = {"title": title, "paragraphs": paragraphs(node), "meta": []}
    for key in ("author", "rhythmic", "type"):
        if node.get(key) and clean(node[key]) != title:
            entry["meta"].append({"text": clean(node[key]), "kind": "author" if key == "author" else ""})
    notes = node.get("notes", node.get("comment", []))
    if isinstance(notes, str):
        notes = [notes]
    if notes:
        entry["notes"] = [{"kind": "source-note", "text": clean(note)} for note in notes if clean(note)]
    if not entry["meta"]:
        entry.pop("meta")
    if not entry["paragraphs"]:
        raise ValueError(f"條目沒有正文：{title}")
    return entry


def normalize_yuanqu(node):
    title = clean(node.get("title", ""))
    if "・" in title:
        label, first_line = title.split("・", 1)
    elif title.startswith("(") and ")" in title:
        label, first_line = title[1:].split(")", 1)
    else:
        return node
    if not first_line.strip():
        return node
    return {**node, "title": label.strip() or "曲文", "paragraphs": [first_line.strip(), *node.get("paragraphs", [])]}


class Builder:
    def __init__(self, config):
        self.config = config
        self.book_dir = ROOT / "data" / "books" / config["id"]
        self.volumes = []
        self.entry_count = 0
        self.skipped_empty = 0

    def volume(self, title, raw_sections):
        number = len(self.volumes) + 1
        volume_id = f"vol-{number:03d}"
        sections = []
        descriptors = []
        for section_number, raw in enumerate(raw_sections, 1):
            if not raw.get("paragraphs") and not raw.get("entries"):
                raise ValueError(f"{self.config['id']} {title} / {raw['title']} 是空章節")
            section = {"id": f"sec-{number:03d}-{section_number:03d}", "title": raw["title"]}
            if raw.get("glyph"):
                section["glyph"] = raw["glyph"]
            if raw.get("paragraphs"):
                section["paragraphs"] = raw["paragraphs"]
            entries = raw.get("entries", [])
            if entries:
                normalized = []
                for entry in entries:
                    self.entry_count += 1
                    normalized.append({"id": f"p{self.entry_count:07d}", **entry})
                section["entries"] = normalized
            sections.append(section)
            descriptors.append({"id": section["id"], "title": section["title"], "entryCount": len(entries)})
        if not sections:
            raise ValueError(f"{self.config['id']} {title} 沒有章節")
        volume = {"schemaVersion": 1, "id": volume_id, "title": title, "sections": sections}
        self.volumes.append((volume, descriptors))

    def chunked_poem_sections(self, poems, size=100):
        complete = []
        for node in poems:
            if node.get("paragraphs") == [] and not node.get("content") and not node.get("para"):
                self.skipped_empty += 1
            else:
                complete.append(node)
        poems = complete
        result = []
        for start in range(0, len(poems), size):
            entries = [make_entry(node, f"作品 {start + i + 1}") for i, node in enumerate(poems[start:start + size])]
            result.append({"title": f"作品 {start + 1}–{start + len(entries)}", "entries": entries})
        if not result:
            raise ValueError(f"{self.config['id']} 沒有詩文條目")
        return result

    def finish(self, datasets):
        kind = self.config["kind"]
        if kind == "simple":
            data = datasets[0]
            nodes = data if isinstance(data, list) else [data]
            self.volume("全書", [{"title": node_title(node, f"第 {i + 1} 篇"), "paragraphs": paragraphs(node)} for i, node in enumerate(nodes)])
        elif kind == "flat_poems":
            poems = datasets[0]
            self.volume("全書", self.chunked_poem_sections(poems))
        elif kind == "flat_sections":
            self.volume("全書", [{"title": node_title(node), "paragraphs": paragraphs(node)} for node in children(datasets[0])])
        elif kind == "shijing":
            groups = {}
            for poem in datasets[0]:
                groups.setdefault(clean(poem.get("chapter", "其他")), {}).setdefault(clean(poem.get("section", "未分部分")), []).append(poem)
            for group, sections in groups.items():
                self.volume(group, [{"title": section, "entries": [make_entry(poem, f"詩 {i + 1}") for i, poem in enumerate(poems)]} for section, poems in sections.items()])
        elif kind in {"nested_prose", "nested_anthology"}:
            root = datasets[0]
            tops = children(root)
            if not tops:
                raise ValueError(f"{self.config['id']} 找不到分卷內容")
            for top in tops:
                title = node_title(top, f"卷 {len(self.volumes) + 1}")
                branches = children(top)
                if kind == "nested_anthology":
                    self.volume(title, [{"title": "篇目", "entries": [make_entry(node, f"第 {i + 1} 篇") for i, node in enumerate(branches)]}])
                else:
                    if paragraphs(top):
                        sections = [{"title": title, "paragraphs": paragraphs(top)}]
                    else:
                        sections = [{"title": node_title(branch), "paragraphs": paragraphs(branch)} for branch in branches]
                    self.volume(title, sections)
        elif kind == "grouped_poems":
            sections = []
            for top in children(datasets[0]):
                entries = []
                for i, node in enumerate(children(top)):
                    nested = node.get("paragraphs", [])
                    if nested and all(isinstance(part, dict) for part in nested):
                        parent_title = node_title(node, f"詩 {i + 1}")
                        for part_number, part in enumerate(nested, 1):
                            part_title = part.get("subchapter") or part.get("title") or f"第 {part_number} 章"
                            entries.append(make_entry({**node, **part, "title": f"{parent_title}·{part_title}"}, parent_title))
                    else:
                        entries.append(make_entry(node, f"詩 {i + 1}"))
                sections.append({"title": node_title(top), "entries": entries})
            self.volume("全書", sections)
        elif kind == "youmengying":
            nodes = datasets[0]
            entries = []
            for i, node in enumerate(nodes, 1):
                normalized = make_entry({"title": f"第 {i} 則", "paragraphs": [node["content"]], "notes": node.get("comment", [])}, f"第 {i} 則")
                entries.append(normalized)
            sections = [{"title": f"第 {start + 1}–{min(start + 50, len(entries))} 則", "entries": entries[start:start + 50]} for start in range(0, len(entries), 50)]
            self.volume("全書", sections)
        elif kind in {"multi_poems", "anthology"}:
            for index, poems in enumerate(datasets):
                if isinstance(poems, dict):
                    poems = [poems]
                if self.config["id"] == "yuanqu":
                    poems = [normalize_yuanqu(node) for node in poems]
                if kind == "multi_poems":
                    title = "序" if index == 0 else f"卷 {index}"
                else:
                    start = index * 1000 + 1
                    title = f"在線分編 {index + 1:03d}（作品 {start}–{start + len(poems) - 1}）"
                self.volume(title, self.chunked_poem_sections(poems))
        else:
            raise ValueError(f"未知導入類型：{kind}")
        if not self.volumes:
            raise ValueError(f"{self.config['id']} 沒有生成卷次")
        self.write(datasets[0])

    def write(self, source_data):
        book_dir = self.book_dir
        book_dir.mkdir(parents=True, exist_ok=True)
        expected_files = {f"{volume['id']}.json" for volume, _ in self.volumes}
        for stale in (book_dir / "volumes").glob("vol-*.json"):
            if stale.name not in expected_files:
                stale.unlink()
        descriptors = []
        for volume, section_descriptors in self.volumes:
            path = book_dir / "volumes" / f"{volume['id']}.json"
            write_json(path, volume)
            descriptors.append({"id": volume["id"], "title": volume["title"], "file": path.relative_to(ROOT).as_posix(), "sections": section_descriptors})
        config = self.config
        abstract = source_data.get("abstract", "") if isinstance(source_data, dict) else ""
        if isinstance(abstract, list):
            abstract = "".join(clean(item) for item in abstract)
        long_description = clean(abstract) or config["description"]
        preface = source_data.get("preface", "") if isinstance(source_data, dict) else ""
        preface_parts = preface if isinstance(preface, list) else [preface]
        preface_html = ""
        if any(clean(part) for part in preface_parts):
            preface_html = '<div class="prose"><h3>原序</h3>' + "".join(f"<p>{html.escape(clean(part))}</p>" for part in preface_parts if clean(part)) + "</div>"
        source_url = f"{SOURCE_ROOT}/tree/master/{urllib.parse.quote(str(config['path'][0] if isinstance(config['path'], list) else config['path']).split('/')[0])}"
        manifest = {
            "schemaVersion": 1, "id": config["id"], "title": config["title"],
            "dynasty": config["dynasty"], "author": config["author"],
            "category": config["category"], "subcategory": config["subcategory"],
            "topics": config["topics"], "tags": config["tags"],
            "description": config["description"], "longDescription": long_description,
            "edition": "chinese-poetry 開放 JSON 整理本", "sourceNote": SOURCE_NOTE,
            "sourceUrl": source_url, "language": "zh-Hant", "layout": "prose",
            "presentation": config.get("presentation", "prose"),
            "featured": False, "order": 100 + BOOKS.index(config), "coverGlyph": config["title"][0],
            "sectionLabel": "篇", "entryLabel": "首" if config.get("presentation") == "poetry" else "條",
            "frontmatter": f"data/books/{config['id']}/frontmatter.json",
            "searchIndex": f"data/books/{config['id']}/search-index.json",
            "volumes": descriptors, "downloads": [],
        }
        if self.skipped_empty:
            manifest["excludedEmptyRecords"] = self.skipped_empty
        write_json(book_dir / "manifest.json", manifest, pretty=True)
        section_count = sum(len(item["sections"]) for item in descriptors)
        empty_record_html = f"<p>源數據中 {self.skipped_empty} 條無正文記錄未收錄。</p>" if self.skipped_empty else ""
        front_html = f'''<div class="eyebrow">入藏說明</div>
<h2 class="ptitle">本書與數據來源</h2>
<div class="psub">{html.escape(config['dynasty'])} · {html.escape(config['author'])}</div>
<div class="prose"><p class="lead">{html.escape(long_description)}</p><p>{html.escape(SOURCE_NOTE)}</p>{empty_record_html}<p class="noind">部類：{html.escape(config['category'])} / {html.escape(config['subcategory'])}　標籤：{html.escape('、'.join(config['tags']))}</p><p class="noind"><a class="text-link" href="{html.escape(source_url)}" target="_blank" rel="noopener">查看原始數據目錄 ↗</a></p></div>
<div class="facts"><div class="fact"><b>{len(descriptors)}</b><span>在線分卷</span></div><div class="fact"><b>{section_count}</b><span>章節分組</span></div><div class="fact"><b>{self.entry_count}</b><span>正文條目</span></div><div class="fact"><b>{len(config['path']) if isinstance(config['path'], list) else 1}</b><span>源數據文件</span></div></div>{preface_html}'''
        write_json(book_dir / "frontmatter.json", {"schemaVersion": 1, "sections": [{"id": "intro", "title": "入藏說明", "navTitle": "導言", "html": front_html}]}, pretty=True)
        skipped = f" / 排除 {self.skipped_empty} 條空記錄" if self.skipped_empty else ""
        print(f"✓ {config['title']}：{len(descriptors)} 卷 / {section_count} 篇 / {self.entry_count} 條{skipped}")


def write_json(path, data, pretty=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2 if pretty else None,
                               separators=None if pretty else (",", ":")) + "\n", encoding="utf-8")


def fetch(path):
    target = CACHE / path
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        url = RAW_ROOT + urllib.parse.quote(path)
        request = urllib.request.Request(url, headers={"User-Agent": "guji-library-importer/1.0"})
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = response.read()
        target.write_bytes(payload)
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"源文件不是有效 UTF-8 JSON：{path}：{error}") from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="只導入指定書號，以逗號分隔")
    args = parser.parse_args()
    selected = set(args.only.split(",")) if args.only else None
    books = [book for book in BOOKS if not selected or book["id"] in selected]
    if selected and len(books) != len(selected):
        raise SystemExit(f"未知書號：{sorted(selected - {book['id'] for book in books})}")
    paths = sorted({path for book in books for path in (book["path"] if isinstance(book["path"], list) else [book["path"]])})
    print(f"準備 {len(books)} 種典籍、{len(paths)} 個源文件。")
    datasets = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for index, (path, data) in enumerate(zip(paths, pool.map(fetch, paths)), 1):
            datasets[path] = data
            if index % 10 == 0 or index == len(paths):
                print(f"下載與解析 {index}/{len(paths)}")
    for book in books:
        book_paths = book["path"] if isinstance(book["path"], list) else [book["path"]]
        Builder(book).finish([datasets[path] for path in book_paths])
    print(f"完成 {len(books)} 種；請運行 python tools/build.py 全量核驗。")


if __name__ == "__main__":
    main()
