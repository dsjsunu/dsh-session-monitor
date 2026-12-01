#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""向会话看板自报当前阶段（比看板根据工具调用推断的准）。

问题：看板只能从工具调用推测"在做哪类事"，推不出"候选已发、等验收"这种业务阶段；
修改时间：2026-12-01

会话跑在 DSH 里时会带 DSH_SESSION_ID 环境变量，直接拿它当键，不用猜是哪个会话。

用法（在会话里执行）：
  python scripts/report_stage.py --stage "验证中" --note "跑 issue_fix_gate"
  python scripts/report_stage.py --stage "候选已发" --note "787EN v5，等人工验收"
  python scripts/report_stage.py --clear
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8771/api/report"
VOCABULARY = ["调查", "归因", "方案待确认", "修复中", "验证中", "候选已发", "待人工验收", "已合入", "阻塞"]


def main() -> int:
    parser = argparse.ArgumentParser(description="向会话看板自报当前阶段")
    parser.add_argument("--stage", default="", help="阶段；常用词表见 --list")
    parser.add_argument("--note", default="", help="一句话说明在等谁、等什么")
    parser.add_argument("--url", default=os.environ.get("SESSION_MONITOR_URL", DEFAULT_URL))
    parser.add_argument("--session-id", default=os.environ.get("DSH_SESSION_ID", ""))
    parser.add_argument("--clear", action="store_true", help="清掉自报阶段")
    parser.add_argument("--list", action="store_true", help="列出常用阶段词")
    args = parser.parse_args()

    if args.list:
        print(" / ".join(VOCABULARY))
        return 0

    if not args.session_id:
        print("找不到会话 id：需要在 DSH 会话里运行，或显式传 --session-id", file=sys.stderr)
        return 2
    if not args.clear and not args.stage:
        print("要么给 --stage，要么用 --clear", file=sys.stderr)
        return 2

    payload = json.dumps({
        "session_id": args.session_id,
        "stage": "" if args.clear else args.stage,
        "note": args.note,
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(args.url, data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError) as exc:
        print(f"看板没在跑（{args.url}）：{exc}", file=sys.stderr)
        return 1
    print(json.dumps({"ok": body.get("ok"), "session_id": args.session_id,
                      "stage": "" if args.clear else args.stage}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
