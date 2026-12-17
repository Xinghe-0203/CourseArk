"""离线统计课舟的日志特征。只输出固定标签和计数，不输出任何原文、文件名或路径。"""

import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_MARKERS = {
    "dns": ("域名解析异常", r"getaddrinfo|name resolution|无法解析学习通域名|DNS 失败"),
    "tls_eof": ("TLS 连接中断", r"SSLEOFError|EOF occurred in violation of protocol|UNEXPECTED_EOF_WHILE_READING|TLS 安全连接中断"),
    "reset": ("远端重置连接", r"ConnectionResetError|WinError 10054|远程主机重置了连接|连接被重置"),
    "timeout": ("连接或读取超时", r"ConnectTimeout|ReadTimeout|timed out|请求超时|读取超时|连接超时"),
    "http_403": ("HTTP 403", r"(?:HTTP|状态码|status(?:_code)?)\D{0,8}403(?!\d)|(?<!\d)403(?!\d).{0,12}(?:拒绝|冷却|拦截|反爬)"),
    "http_429": ("HTTP 429", r"(?:HTTP|状态码|status(?:_code)?)\D{0,8}429(?!\d)"),
    "cooldown": ("等待冷却", r"反爬虫冷却中"),
    "empty_questions": ("题目内容为空", r"平台没有返回题目内容|接口与详情页都没有解析到题目"),
    "verification": ("需要人工验证", r"需要人机验证|平台要求(?:安全|人工)验证|请完成验证"),
    "traceback": ("Python 堆栈开头", r"Traceback \(most recent call last\)"),
}
PATTERNS = {key: re.compile(pattern, re.IGNORECASE) for key, (_, pattern) in _MARKERS.items()}


def scan(directory: Path) -> dict:
    """逐行扫描当前目录，不跟随日志文件的链接。一次命中只为该类增加一行。"""
    lines, files, failed, total = Counter(), Counter(), 0, 0
    scanned = 0
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(".log"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    hits = Counter()
                    count = 0
                    with open(entry.path, encoding="utf-8-sig", errors="replace") as stream:
                        for line in stream:
                            count += 1
                            for key, rule in PATTERNS.items():
                                if rule.search(line):
                                    hits[key] += 1
                    lines.update(hits)
                    files.update(hits.keys())
                    total += count
                    scanned += 1
                except OSError:
                    failed += 1
    except OSError:
        failed += 1
    return {
        "files": scanned, "lines": total, "read_errors": failed,
        "markers": {key: {"files": files[key], "lines": lines[key]} for key in PATTERNS},
    }


def sources(directories: list[Path]):
    if directories:
        return [(f"input-{i}", directory) for i, directory in enumerate(directories, 1)]
    custom = os.environ.get("AUTOCXWEBUI_DATA_DIR", "").strip()
    if custom:
        return [("configured", Path(custom) / "logs")]
    candidates = [("project", ROOT / "data" / "logs")]
    if os.environ.get("APPDATA"):
        candidates.append(("desktop", Path(os.environ["APPDATA"]) / "AutoCxWebUI" / "logs"))
    return [(label, path) for label, path in candidates if path.is_dir()]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", type=Path, action="append", default=[], help="日志目录，可重复指定")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    args = parser.parse_args(argv)
    reports = {}
    seen = set()
    for label, directory in sources(args.logs):
        key = os.path.normcase(os.path.abspath(directory))
        if key not in seen:
            reports[label] = scan(directory)
            seen.add(key)
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        print("同一故障可能在多行出现，各类可重叠。以下为命中行数和涉及文件数。")
        if not reports:
            print("未发现日志目录，可用 --logs 指定。")
        for name, report in reports.items():
            print(f"\n[{name}] 共 {report['files']} 份日志、{report['lines']} 行，读取错误 {report['read_errors']} 次")
            for key, stats in report["markers"].items():
                if stats["lines"]:
                    print(f"  {_MARKERS[key][0]}    {stats['lines']} 行 / {stats['files']} 份")
    return int(not reports or any(report["read_errors"] for report in reports.values()))


if __name__ == "__main__":
    raise SystemExit(main())
