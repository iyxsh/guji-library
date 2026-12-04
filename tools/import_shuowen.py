#!/usr/bin/env python3
"""將既有《說文解字》單文件電子書遷移為分卷 JSON。

用法：python tools/import_shuowen.py [來源 HTML]
依賴：beautifulsoup4、lxml。遷移後再運行 python tools/build.py。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
BOOK_DIR = ROOT / "data" / "books" / "shuowen"


def text(node) -> str:
    return node.get_text("", strip=True) if node else ""


def write_json(path: Path, data, *, pretty: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2 if pretty else None,
                   separators=None if pretty else (",", ":")) + "\n",
        encoding="utf-8",
    )


def parse_entry(node) -> dict:
    body = node.select_one(".entrybody")
    entry = {
        "id": node["id"],
        "title": text(node.select_one(".glyph")),
        "meta": [
            {
                "text": text(chip),
                **({"kind": "fanqie"} if "fanqie" in chip.get("class", []) else {}),
                **({"kind": "pinyin"} if "pinyin" in chip.get("class", []) else {}),
            }
            for chip in node.select(".meta .chip")
        ],
        "paragraphs": [text(p) for p in body.find_all("p", class_="def", recursive=False)],
    }

    variants = []
    for item in node.select(".variants .vitem"):
        glyph = text(item.find("b"))
        value = text(item)
        variants.append({"glyph": glyph, "text": value[len(glyph):] if glyph and value.startswith(glyph) else value})
    if variants:
        entry["variants"] = variants

    notes = []
    for note in body.find_all("p", class_="note", recursive=False):
        classes = note.get("class", [])
        notes.append({
            "kind": "xuan" if "xuan" in classes else "kai" if "kai" in classes else "",
            "text": text(note),
        })
    if notes:
        entry["notes"] = notes

    commentary = [
        {"source": text(item.select_one(".duan-src")), "text": text(item.select_one(".duan-note"))}
        for item in node.select(".duan-item")
    ]
    if commentary:
        entry["commentary"] = commentary
    return entry


def main() -> None:
    source = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "downloads" / "shuowen" / "shuowen.html"
    if not source.exists():
        raise SystemExit(f"找不到來源文件：{source}")

    soup = BeautifulSoup(source.read_text(encoding="utf-8"), "lxml")
    volumes = soup.select("section.volume")
    entries = soup.select(".entry")
    radicals = soup.select(".radgroup")
    if (len(volumes), len(radicals), len(entries)) != (14, 540, 9833):
        raise SystemExit(f"來源結構與預期不符：{len(volumes)} 卷、{len(radicals)} 部首、{len(entries)} 條")

    front_sections = []
    for section_id, nav_title in (("intro", "導言"), ("check", "校記"), ("xu", "說文解字敘與進表")):
        section = soup.find("section", id=section_id)
        if not section:
            raise SystemExit(f"缺少卷前部分：{section_id}")
        title_node = section.select_one("h2")
        front_sections.append({
            "id": section_id,
            "title": text(title_node),
            "navTitle": nav_title,
            "html": section.decode_contents(),
        })
    write_json(BOOK_DIR / "frontmatter.json", {"schemaVersion": 1, "sections": front_sections}, pretty=True)

    manifest_path = BOOK_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["sectionLabel"] = "部"
    manifest["entryLabel"] = "字"
    manifest["commentaryTitle"] = "段玉裁《說文解字注》"
    manifest["volumes"] = []
    seen_entries = set()

    for volume_node in volumes:
        volume_id = volume_node["id"]
        volume = {
            "schemaVersion": 1,
            "id": volume_id,
            "title": text(volume_node.select_one(".volhead h2")),
            "sections": [],
        }
        descriptor = {
            "id": volume_id,
            "title": volume["title"],
            "file": f"data/books/shuowen/volumes/{volume_id}.json",
            "sections": [],
        }
        for group in volume_node.select(".radgroup"):
            section = {
                "id": group["id"],
                "title": text(group.select_one(".radname")),
                "glyph": text(group.select_one(".radglyph")),
                "entries": [parse_entry(entry) for entry in group.select(".entries > .entry")],
            }
            for entry in section["entries"]:
                if entry["id"] in seen_entries:
                    raise SystemExit(f"重複條目 ID：{entry['id']}")
                seen_entries.add(entry["id"])
            volume["sections"].append(section)
            descriptor["sections"].append({
                "id": section["id"],
                "title": section["title"],
                "glyph": section["glyph"],
                "entryCount": len(section["entries"]),
            })
        write_json(BOOK_DIR / "volumes" / f"{volume_id}.json", volume)
        manifest["volumes"].append(descriptor)

    if len(seen_entries) != 9833:
        raise SystemExit(f"唯一條目數異常：{len(seen_entries)}")
    write_json(manifest_path, manifest, pretty=True)
    print(f"遷移完成：{len(volumes)} 卷，{len(radicals)} 部首，{len(seen_entries)} 條。")
    print("請繼續運行：python tools/build.py")


if __name__ == "__main__":
    main()
