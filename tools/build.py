#!/usr/bin/env python3
"""核驗所有館藏，生成首頁書目及每書全文檢索索引（僅使用 Python 標準庫）。"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data, *, pretty: bool = False) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2 if pretty else None,
                   separators=None if pretty else (",", ":")) + "\n",
        encoding="utf-8",
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def safe_relative(path: str, label: str) -> Path:
    value = Path(path)
    require(not value.is_absolute() and ".." not in value.parts, f"{label}必須是站內相對路徑：{path}")
    target = ROOT / value
    require(target.is_file(), f"{label}不存在：{path}")
    return target


def searchable_text(entry: dict) -> str:
    parts = list(entry.get("paragraphs", []))
    for variant in entry.get("variants", []):
        parts.extend((variant.get("glyph", ""), variant.get("text", "")))
    parts.extend(note.get("text", "") for note in entry.get("notes", []))
    for item in entry.get("commentary", []):
        parts.extend((item.get("source", ""), item.get("text", "")))
    return "\n".join(part for part in parts if part)


def build_book(manifest_path: Path, taxonomy: dict) -> tuple[dict, dict]:
    manifest = load(manifest_path)
    book_id = manifest.get("id", "")
    require(ID_PATTERN.fullmatch(book_id), f"書號格式錯誤：{book_id}")
    require(manifest_path.parent.name == book_id, f"書號與目錄名不一致：{book_id}")
    for field in ("title", "dynasty", "author", "description", "category", "subcategory", "layout"):
        require(manifest.get(field), f"{book_id} 缺少字段：{field}")
    require(manifest["layout"] in {"dictionary", "prose"}, f"{book_id} 的 layout 只可为 dictionary 或 prose")

    category = next((item for item in taxonomy["categories"] if item["id"] == manifest["category"]), None)
    require(category is not None, f"{book_id} 使用未知部類：{manifest['category']}")
    require(any(item["id"] == manifest["subcategory"] for item in category["subcategories"]),
            f"{book_id} 的子類不屬於{category['name']}：{manifest['subcategory']}")
    topic_ids = {item["id"] for item in taxonomy["topics"]}
    require(set(manifest.get("topics", [])) <= topic_ids, f"{book_id} 使用未知專題")
    require(manifest.get("volumes"), f"{book_id} 尚未配置卷次")

    frontmatter_path = safe_relative(manifest.get("frontmatter", ""), f"{book_id} 卷前文件")
    frontmatter = load(frontmatter_path)
    front_ids = [section.get("id") for section in frontmatter.get("sections", [])]
    require(front_ids and len(front_ids) == len(set(front_ids)), f"{book_id} 卷前目錄為空或 ID 重複")
    for section in frontmatter["sections"]:
        require(section.get("title") and section.get("html"), f"{book_id} 卷前 {section.get('id')} 缺少標題或內容")
        require(not re.search(r"<(?:script|iframe|object)\b", section["html"], re.I),
                f"{book_id} 卷前 {section['id']} 含不允許的嵌入標籤")

    stats = {
        "volumes": len(manifest["volumes"]),
        "sections": 0,
        "entries": 0,
        "commentaries": 0,
        "variants": 0,
        "sectionLabel": manifest.get("sectionLabel", "章"),
        "entryLabel": manifest.get("entryLabel", "條"),
    }
    search_rows = []
    seen_volumes = set()
    seen_entries = set()
    seen_sections = set()

    for descriptor in manifest["volumes"]:
        volume_id = descriptor.get("id", "")
        require(volume_id and volume_id not in seen_volumes, f"{book_id} 卷次 ID 為空或重複：{volume_id}")
        seen_volumes.add(volume_id)
        volume_path = safe_relative(descriptor.get("file", ""), f"{book_id} {volume_id} 卷文件")
        volume = load(volume_path)
        require(volume.get("id") == volume_id and volume.get("title") == descriptor.get("title"),
                f"{book_id} {volume_id} 的描述與正文文件不一致")
        require(volume.get("sections"), f"{book_id} {volume_id} 沒有章節")
        require(len(volume["sections"]) == len(descriptor.get("sections", [])),
                f"{book_id} {volume_id} 目錄章節數不一致")
        stats["sections"] += len(volume["sections"])

        for section, section_descriptor in zip(volume["sections"], descriptor["sections"]):
            section_id = section.get("id", "")
            require(section_id and section_id not in seen_sections, f"{book_id} 章節 ID 為空或重複：{section_id}")
            seen_sections.add(section_id)
            require(section.get("title"), f"{book_id} {section_id} 缺少章節標題")
            require(section_id == section_descriptor.get("id") and section["title"] == section_descriptor.get("title"),
                    f"{book_id} {volume_id} 的 {section_id} 目錄描述不一致")
            entries = section.get("entries", [])
            require(section.get("paragraphs") or entries, f"{book_id} {section_id} 是空章節")
            require(len(entries) == section_descriptor.get("entryCount"), f"{book_id} {section_id} 條目統計不一致")
            stats["entries"] += len(entries)
            location = f"{volume['title']} · {section['title']}"
            if section.get("paragraphs"):
                search_rows.append([
                    section_id, volume_id, section_id, section["title"], "", location,
                    "\n".join(section["paragraphs"]),
                ])

            for entry in entries:
                entry_id = entry.get("id", "")
                require(entry_id and entry_id not in seen_entries, f"{book_id} 條目 ID 為空或重複：{entry_id}")
                seen_entries.add(entry_id)
                require(entry.get("title"), f"{book_id} {entry_id} 缺少標題或字頭")
                require(entry.get("paragraphs"), f"{book_id} {entry_id} 缺少正文")
                if entry.get("commentary"):
                    stats["commentaries"] += 1
                stats["variants"] += len(entry.get("variants", []))
                pinyin = " ".join(item["text"] for item in entry.get("meta", []) if item.get("kind") == "pinyin")
                search_rows.append([
                    entry_id, volume_id, section_id, entry["title"], pinyin, location,
                    searchable_text(entry),
                ])

    for download in manifest.get("downloads", []):
        safe_relative(download.get("file", ""), f"{book_id} 下載文件")
    index_relative = manifest.get("searchIndex", f"data/books/{book_id}/search-index.json")
    index_value = Path(index_relative)
    require(not index_value.is_absolute() and ".." not in index_value.parts, f"{book_id} 檢索索引路徑不安全")
    index_path = ROOT / index_value
    require(index_path.parent == manifest_path.parent, f"{book_id} 檢索索引應與 manifest.json 同目錄")
    write_json(index_path, {"schemaVersion": 1, "book": book_id, "entries": search_rows})
    manifest["stats"] = stats
    write_json(manifest_path, manifest, pretty=True)

    summary = {key: value for key, value in manifest.items() if key != "volumes"}
    summary["manifest"] = manifest_path.relative_to(ROOT).as_posix()
    print(f"✓ {manifest['title']}：{stats['volumes']} 卷 / {stats['sections']} {stats['sectionLabel']} / "
          f"{stats['entries']} 條目 / {stats['commentaries']} 條附注")
    return summary, stats


def main() -> None:
    taxonomy_path = DATA / "taxonomy.json"
    taxonomy = load(taxonomy_path)
    category_ids = [item["id"] for item in taxonomy.get("categories", [])]
    require(len(category_ids) == len(set(category_ids)), "部類 ID 重複")
    for category in taxonomy["categories"]:
        sub_ids = [item["id"] for item in category.get("subcategories", [])]
        require(len(sub_ids) == len(set(sub_ids)), f"{category['name']}子類 ID 重複")

    manifests = sorted((DATA / "books").glob("*/manifest.json"))
    require(manifests, "尚未發現任何館藏")
    books = []
    for manifest_path in manifests:
        summary, _ = build_book(manifest_path, taxonomy)
        books.append(summary)
    require(len({book["id"] for book in books}) == len(books), "不同館藏使用了相同書號")
    books.sort(key=lambda book: (not book.get("featured", False), book.get("order", 9999), book["id"]))
    catalog = {
        "schemaVersion": 1,
        "site": taxonomy["site"],
        "categories": taxonomy["categories"],
        "topics": taxonomy["topics"],
        "books": books,
    }
    write_json(DATA / "catalog.json", catalog, pretty=True)
    print(f"書目構建完成，共 {len(books)} 部典籍。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"構建失敗：{error}", file=sys.stderr)
        raise SystemExit(1)
