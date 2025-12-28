#!/usr/bin/env python3
# make_summary.py
# Usage: python make_summary.py --root app --out SUMMARY.json

import os
import sys
import argparse
import json
import ast
import re

DEFAULT_EXTS = ["py","md","json"]
MAX_SIZE = 5 * 1024 * 1024  # 5MB


def is_binary_path(path):
    try:
        with open(path, 'rb') as f:
            chunk = f.read(1024)
            if b'\0' in chunk:
                return True
    except Exception:
        return True
    return False


def mask_sensitive(text):
    # 簡易マスク: private_key 等があれば伏せる
    text = re.sub(r'("?(private_key|client_secret|api_key|password)"?\s*:\s*")[^"]+"', r'\1<MASKED>"', text, flags=re.I)
    text = re.sub(r'(-----BEGIN PRIVATE KEY-----).*?(-----END PRIVATE KEY-----)', r'\1\n<MASKED>\n\2', text, flags=re.S)
    return text


def extract_python_meta(text):
    imports = set()
    funcs = []
    classes = []
    todos = []
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for n in node.names:
                    imports.add(n.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module.split('.')[0])
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                funcs.append(node.name)
            elif isinstance(node, ast.ClassDef):
                classes.append(node.name)
        # TODO/FIXME extraction
        for m in re.finditer(r'#\s*(TODO|FIXME|XXX)\s*:?\s*(.*)', text, flags=re.I):
            todos.append(m.group(0).strip())
    except Exception:
        # フォールバック regexp
        for m in re.finditer(r'^\s*def\s+([A-Za-z_][A-Za-z0-9_]*)', text, flags=re.M):
            funcs.append(m.group(1))
        for m in re.finditer(r'^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)', text, flags=re.M):
            classes.append(m.group(1))
        for m in re.finditer(r'#\s*(TODO|FIXME|XXX)\s*:?\s*(.*)', text, flags=re.I):
            todos.append(m.group(0).strip())
    return sorted(list(imports))[:20], funcs[:50], classes[:50], todos[:20]


def top_level_summary_of_text(text, max_chars=300):
    # docstring search
    m = re.search(r'^\s*(?:#.*\n){0,5}\s*(?:"""|\'\'\')(.{0,%d}?)("""|\'\'\')' % max_chars, text, flags=re.S|re.M)
    if m:
        return m.group(1).strip().splitlines()[0][:max_chars]
    # first comment lines
    for line in text.splitlines()[:8]:
        if line.strip().startswith('#'):
            return line.strip().lstrip('# ').strip()[:max_chars]
    # otherwise first non-empty lines
    lines = [l for l in text.splitlines() if l.strip()]
    if lines:
        t = " ".join(lines[:3])
        return t[:max_chars]
    return ""


def scan_files(root, exts, ignore_dirs):
    results = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        # prune ignore
        dirnames[:] = [d for d in dirnames if d not in ignore_dirs]
        for fn in filenames:
            if any(fn.lower().endswith("." + e.lower()) for e in exts):
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, start=os.getcwd()).replace("\\", "/")
                results.append((full, rel))
    return results


def process_file(path, relpath, args):
    info = {
        "path": relpath,
        "kind": "file",
        "top_level_summary": "",
        "exports": {"functions": [], "classes": [], "variables": []},
        "responsibilities": [],
        "external_deps": [],
        "lines": 0,
        "sample_head": "",
        "todo_tags": [],
        "skipped": False,
        "encoding_error": False
    }
    try:
        size = os.path.getsize(path)
        if size > args.max_size:
            info["skipped"] = True
            info["skip_reason"] = "too_large"
            return info
        if is_binary_path(path):
            info["skipped"] = True
            info["skip_reason"] = "binary"
            return info
        with open(path, "r", encoding="utf-8") as f:
            txt = f.read()
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="latin-1") as f:
                txt = f.read()
            info["encoding_error"] = True
        except Exception as e:
            info["encoding_error"] = True
            info["skipped"] = True
            info["skip_reason"] = "encoding_failed"
            return info
    except Exception as e:
        info["skipped"] = True
        info["skip_reason"] = "open_failed"
        info["error"] = str(e)
        return info

    # mask secrets
    txt_for_sample = mask_sensitive(txt)

    info["lines"] = txt.count("\n") + 1
    # sample head
    head_lines = txt_for_sample.splitlines()[:args.max_head_lines]
    info["sample_head"] = "\n".join(head_lines)

    ext = os.path.splitext(path)[1].lstrip('.').lower()
    if ext == "py":
        imports, funcs, classes, todos = extract_python_meta(txt)
        info["external_deps"] = imports
        info["exports"]["functions"] = funcs
        info["exports"]["classes"] = classes
        info["todo_tags"] = todos
        info["top_level_summary"] = top_level_summary_of_text(txt, args.max_summary_chars) or "(no docstring)"
    else:
        # md/json or others
        info["top_level_summary"] = top_level_summary_of_text(txt, args.max_summary_chars)
        # TODO extraction
        todos = re.findall(r'#\s*(TODO|FIXME|XXX)\s*:?\s*(.*)', txt, flags=re.I)
        info["todo_tags"] = ["# ".join(t) for t in todos][:20]
        # try to parse json keys if json
        if ext == "json":
            try:
                j = json.loads(txt)
                info["external_deps"] = []
                info["top_level_summary"] = "(json file) keys: " + ", ".join(list(j.keys())[:8])
                # mask sample head
                info["sample_head"] = mask_sensitive(info["sample_head"])
            except Exception:
                pass

    return info


def print_pretty_table(entries):
    try:
        import shutil
        w = shutil.get_terminal_size((80,20)).columns
        print("=" * min(w,120))
        print("{:<60} {:>6} {:<20}".format("path", "lines", "exports"))
        print("-" * min(w,120))
        for e in entries:
            exports = []
            if e.get("exports"):
                funcs = e["exports"].get("functions", [])
                classes = e["exports"].get("classes", [])
                exports = (funcs[:2] + classes[:1])
            print("{:<60} {:>6} {:<20}".format(e["path"][:60], e.get("lines",0), ",".join(exports)))
        print("=" * min(w,120))
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", "-r", default=".", help="scan root dir")
    parser.add_argument("--out", "-o", default="SUMMARY.json", help="output json path")
    parser.add_argument("--ext", action='append', help="extensions to include (can repeat)", default=DEFAULT_EXTS)
    parser.add_argument("--max-head-lines", type=int, default=20)
    parser.add_argument("--max-summary-chars", type=int, default=300)
    parser.add_argument("--ignore-dirs", default=".git,__pycache__,venv,node_modules", help="comma separated")
    parser.add_argument("--pretty-table", action="store_true")
    parser.add_argument("--limit-files", type=int, default=0)
    parser.add_argument("--max-size", type=int, default=MAX_SIZE)
    args = parser.parse_args(argv)

    args.ext = [e.strip().lstrip('.') for e in args.ext]
    args.ignore_dirs = set(x.strip() for x in args.ignore_dirs.split(",") if x.strip())
    args.max_head_lines = args.max_head_lines
    args.max_summary_chars = args.max_summary_chars
    args.max_size = args.max_size

    try:
        files = scan_files(args.root, args.ext, args.ignore_dirs)
    except Exception as exc:
        print(f"[ERROR] Failed to scan project: {exc}", file=sys.stderr)
        return 1

    entries = []
    for full, rel in files:
        try:
            ent = process_file(full, rel, args)
            entries.append(ent)
        except Exception as exc:
            print(f"[ERROR] failed processing {rel}: {exc}", file=sys.stderr)

    # sort by lines desc
    entries = sorted(entries, key=lambda x: x.get("lines", 0), reverse=True)
    if args.limit_files and args.limit_files > 0:
        entries = entries[:args.limit_files]

    try:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[ERROR] Failed to write output: {exc}", file=sys.stderr)
        return 1

    if args.pretty_table:
        print_pretty_table(entries)

    return 0


if __name__ == "__main__":
    sys.exit(main())
