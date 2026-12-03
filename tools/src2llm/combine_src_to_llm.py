#!/usr/bin/env python3
import os
import sys
import hashlib
import argparse
import json
from datetime import datetime
from collections import Counter

DEFAULT_EXTS = {
    ".c", ".h", ".cpp", ".hpp", ".cc", ".cxx",
    ".cs", ".py", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".kt", ".kts", ".go", ".rs", ".rb",
    ".php", ".swift", ".m", ".mm", ".scala",
    ".sh", ".bash", ".ps1", ".sql", ".html", ".css", ".scss",
    ".svg", ".bat", ".cmd", ".md",
    ".json", ".jsonc", ".json5", ".geojson", ".ndjson",
}

DEFAULT_FILENAMES = {
    "go.mod",
    "go.sum",
}

EXCLUDE_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "bin", "obj",
    "__pycache__", ".venv", "venv", "env", "dist", "build",
    "target", ".idea", ".vs", ".vscode", "coverage", ".pytest_cache",
    ".mypy_cache", ".gradle", ".next", ".nuxt",
}

LANG_BY_EXT = {
    ".c": "C", ".h": "C/C++ Header", ".cpp": "C++", ".hpp": "C++ Header",
    ".cc": "C++", ".cxx": "C++", ".cs": "C#", ".py": "Python",
    ".js": "JavaScript", ".jsx": "JavaScript (React)", ".ts": "TypeScript",
    ".tsx": "TypeScript (React)", ".java": "Java", ".kt": "Kotlin",
    ".kts": "Kotlin Script", ".go": "Go", ".rs": "Rust", ".rb": "Ruby",
    ".php": "PHP", ".swift": "Swift", ".m": "Objective-C",
    ".mm": "Objective-C++", ".scala": "Scala", ".sh": "Shell",
    ".bash": "Bash", ".ps1": "PowerShell", ".sql": "SQL",
    ".html": "HTML", ".css": "CSS", ".scss": "SCSS",
    ".svg": "SVG",
    ".bat": "Batch",
    ".cmd": "Batch",
    ".md": "Markdown",
    ".json": "JSON",
    ".jsonc": "JSON with Comments",
    ".json5": "JSON5",
    ".geojson": "GeoJSON",
    ".ndjson": "NDJSON",
}

LANG_BY_FILENAME = {
    "go.mod": "Go Module",
    "go.sum": "Go Checksum",
}

ESCAPE_MAP = {
    "</file>": "&lt;/file&gt;",
    "<file ": "&lt;file ",
}

CDATA_END = "]]>"
CDATA_SPLIT = "]]]]><![CDATA[>"

JSON_PRETTY_EXTS = {".json"}


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(root: str, exts: set[str], filenames: set[str]):
    for dirpath, dirnames, filenames_ in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames_):
            low = name.lower()
            if low in filenames:
                yield os.path.join(dirpath, name)
            elif os.path.splitext(name)[1].lower() in exts:
                yield os.path.join(dirpath, name)


def escape_for_llm(text: str) -> str:
    for k, v in ESCAPE_MAP.items():
        text = text.replace(k, v)
    text = text.replace(CDATA_END, CDATA_SPLIT)
    return text


def maybe_pretty_json(text: str, path: str, enabled: bool) -> str:
    if not enabled:
        return text
    if os.path.splitext(path)[1].lower() not in JSON_PRETTY_EXTS:
        return text
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n"
    except Exception:
        return text


def read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception as e:
        return f"[ОШИБКА ЧТЕНИЯ: {e}]"


def add_line_numbers(text: str, width: int = 5) -> str:
    lines = text.splitlines()
    return "\n".join(f"{i:>{width}} | {ln}" for i, ln in enumerate(lines, 1))


def human_size(n: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "Б" else f"{n} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


def main():
    ap = argparse.ArgumentParser(
        description="Объединяет исходники в один файл с метаинформацией для LLM"
    )
    ap.add_argument("src", help="Папка с исходниками")
    ap.add_argument("out", help="Выходной файл")
    ap.add_argument("--ext", nargs="*", default=None,
                    help="Расширения (например: .cs .js). По умолчанию — большой набор.")
    ap.add_argument("--filename", nargs="*", default=None,
                    help="Точные имена файлов для включения (например: go.mod go.sum). "
                         "По умолчанию — go.mod, go.sum.")
    ap.add_argument("--line-numbers", action="store_true",
                    help="Добавлять номера строк к каждому файлу")
    ap.add_argument("--no-hash", action="store_true",
                    help="Не вычислять SHA-256 (быстрее на больших проектах)")
    ap.add_argument("--pretty-json", action="store_true",
                    help="Переформатировать .json (indent=2) для читаемости")
    ap.add_argument("--project-name", default=None,
                    help="Имя проекта для заголовка (по умолчанию — имя папки)")
    args = ap.parse_args()

    root = os.path.abspath(args.src)
    if not os.path.isdir(root):
        sys.exit(f"Ошибка: папка не найдена: {root}")

    exts = {e if e.startswith(".") else "." + e
            for e in (args.ext if args.ext else DEFAULT_EXTS)}
    filenames = {n.lower() for n in (args.filename if args.filename else DEFAULT_FILENAMES)}

    files = sorted(collect_files(root, exts, filenames))
    if not files:
        sys.exit("Не найдено ни одного файла с указанными расширениями/именами.")

    project_name = args.project_name or os.path.basename(root.rstrip(os.sep)) or "project"

    total_bytes = sum(os.path.getsize(f) for f in files)
    ext_counter = Counter(os.path.splitext(f)[1].lower() for f in files)

    languages = Counter()
    for f in files:
        fname = os.path.basename(f).lower()
        if fname in LANG_BY_FILENAME:
            languages[LANG_BY_FILENAME[fname]] += 1
        else:
            languages[LANG_BY_EXT.get(os.path.splitext(f)[1].lower(), "Unknown")] += 1

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with open(args.out, "w", encoding="utf-8", newline="\n") as out:
        out.write("<!--\n")
        out.write("================================================================\n")
        out.write("ИНСТРУКЦИЯ ДЛЯ LLM\n")
        out.write("================================================================\n")
        out.write(
            "Этот файл содержит объединённый исходный код проекта.\n"
            "Каждый файл обёрнут в теги <file> ... </file> и предварён блоком\n"
            "<metadata>...</metadata> со служебной информацией:\n"
            "  - path       — путь относительно корня проекта\n"
            "  - abs_path   — абсолютный путь в исходной файловой системе\n"
            "  - language   — язык программирования\n"
            "  - size_bytes — размер файла\n"
            "  - modified   — дата последнего изменения\n"
            "  - sha256     — хеш содержимого (для проверки целостности)\n"
            "\n"
            "Структура документа:\n"
            "  1. <project_meta>   — общая информация о проекте\n"
            "  2. <toc>            — оглавление со списком всех файлов\n"
            "  3. <file>...</file> — содержимое каждого файла по порядку\n"
            "\n"
            "Используй атрибуты <file path=\"...\"> для ссылок на конкретные файлы\n"
            "в ответах, например: \"в src/main.py, строка 42\".\n"
            "================================================================\n"
            "-->\n\n"
        )

        out.write("<project_meta>\n")
        out.write(f"  <name>{project_name}</name>\n")
        out.write(f"  <root>{root}</root>\n")
        out.write(f"  <generated_at>{now}</generated_at>\n")
        out.write(f"  <file_count>{len(files)}</file_count>\n")
        out.write(f"  <total_size_bytes>{total_bytes}</total_size_bytes>\n")
        out.write(f"  <total_size_human>{human_size(total_bytes)}</total_size_human>\n")
        out.write("  <languages>\n")
        for lang, cnt in sorted(languages.items(), key=lambda x: (-x[1], x[0])):
            out.write(f'    <language name="{lang}" files="{cnt}"/>\n')
        out.write("  </languages>\n")
        out.write("  <extensions>\n")
        for ext, cnt in sorted(ext_counter.items(), key=lambda x: (-x[1], x[0])):
            out.write(f'    <ext name="{ext}" files="{cnt}"/>\n')
        out.write("  </extensions>\n")
        out.write("</project_meta>\n\n")

        out.write("<toc>\n")
        for i, f in enumerate(files, 1):
            rel = os.path.relpath(f, root)
            out.write(f'  <entry index="{i}" path="{rel}"/>\n')
        out.write("</toc>\n\n")

        for i, f in enumerate(files, 1):
            rel = os.path.relpath(f, root)
            st = os.stat(f)
            content = read_text(f)
            content = maybe_pretty_json(content, f, args.pretty_json)
            content = escape_for_llm(content)

            if args.line_numbers:
                content = add_line_numbers(content)

            fname = os.path.basename(f).lower()
            if fname in LANG_BY_FILENAME:
                lang = LANG_BY_FILENAME[fname]
            else:
                lang = LANG_BY_EXT.get(os.path.splitext(f)[1].lower(), "Unknown")

            modified = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            digest = "" if args.no_hash else sha256_of(f)

            out.write(f'<!-- ===== Файл {i}/{len(files)} ===== -->\n')
            out.write(f'<file index="{i}" path="{rel}" language="{lang}">\n')
            out.write("<metadata>\n")
            out.write(f"  <path>{rel}</path>\n")
            out.write(f"  <abs_path>{f}</abs_path>\n")
            out.write(f"  <language>{lang}</language>\n")
            out.write(f"  <size_bytes>{st.st_size}</size_bytes>\n")
            out.write(f"  <size_human>{human_size(st.st_size)}</size_human>\n")
            out.write(f"  <modified>{modified}</modified>\n")
            if digest:
                out.write(f"  <sha256>{digest}</sha256>\n")
            out.write("</metadata>\n")
            out.write("<content><![CDATA[\n")
            out.write(content)
            if not content.endswith("\n"):
                out.write("\n")
            out.write("]]></content>\n")
            out.write("</file>\n\n")

        out.write("<!-- КОНЕЦ ДОКУМЕНТА -->\n")

    print(f"Готово: {args.out}")
    print(f"  файлов:   {len(files)}")
    print(f"  размер:   {human_size(total_bytes)}")
    print(f"  языки:    {', '.join(f'{k} ({v})' for k, v in languages.most_common())}")


if __name__ == "__main__":
    main()