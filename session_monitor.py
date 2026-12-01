#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""会话状态监控：看每个 AI 窗口在干什么、进行到哪一步。

问题：同时开多个会话干活，只能靠来回切窗口判断进度；改到一半的、跑后台任务的、
      已经交付的混在一起，分不清谁卡住了。修改时间：2026-12-01

做法：只读解析 DSH 的会话日志（~/.dsh/sessions/*/<id>/session.v4.jsonl.zstd），
      提取标题、项目、回合、工具调用、后台任务和交付物，汇总成一个自动刷新的看板。

只读，不改任何会话文件；只监听 127.0.0.1。

用法：
  python scripts/session_monitor.py [--port 8771] [--hours 24]
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import zstandard
except ImportError:  # pragma: no cover
    zstandard = None

SESSION_ROOT = Path(os.environ.get("USERPROFILE") or Path.home()) / ".dsh" / "sessions"
STAGE_PATH = Path(__file__).resolve().parent / "stages.json"
CACHE: dict[str, dict] = {}
CACHE_LOCK = threading.Lock()


def now_ms() -> int:
    return int(time.time() * 1000)


def project_name(cwd: str) -> str:
    if not cwd:
        return "—"
    parts = Path(cwd).parts
    return parts[-1] if parts else cwd


def short(text: str, limit: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


PHASE_RANK = {"验收 / 合入": 5, "交付": 5, "渲染 / 发布": 4, "验证": 3, "改文件": 2,
              "派活": 2, "查看 / 检索": 1, "跑命令": 1}


def phase_from_recent(recent: list) -> tuple[str, str, str]:
    """最近 8 次调用里挑信息量最大的一个，避免整屏都是“跑命令”。"""
    best = ("", "", -1)
    for tool, args in recent or []:
        phase = phase_of(tool, args)
        rank = PHASE_RANK.get(phase, 1)
        if rank > best[2]:
            best = (phase, tool, rank)
    if best[2] < 0:
        return "", "", ""
    return best[0], best[1], best[2]


def phase_of(tool: str, arguments: str) -> str:
    """从最后一次工具调用推测当前在做哪类事。只是推测，界面上标了「推测」。"""
    blob = f"{tool} {arguments}".lower()
    if any(k in blob for k in ("acceptance_gate", "promote_worktree", "deploy")):
        return "验收 / 合入"
    if any(k in blob for k in ("resource_scheduler", "publish", "render", "fop", "saxon", "make_sample_fixture")):
        return "渲染 / 发布"
    if any(k in blob for k in ("unittest", "pytest", "verify", "gate", "test_")):
        return "验证"
    if tool in ("edit", "write"):
        return "改文件"
    if tool in ("read", "grep", "glob", "webfetch", "web_fetch"):
        return "查看 / 检索"
    if tool in ("subagent", "subagent_fork"):
        return "派活"
    if tool == "present":
        return "交付"
    if tool in ("pwsh", "bash"):
        return "跑命令"
    return tool or "—"


def parse_session(path: Path) -> dict:
    """单次顺序解析：日志是只追加的 JSONL，一遍走完就够。"""
    summary = {
        "id": path.parent.name, "path": str(path), "title": "", "cwd": "", "origin": "session",
        "agent": "", "created": 0, "last": 0, "turns": 0, "steps": 0, "open_turn": False,
        "last_tool": "", "last_args": "", "recent": [], "tools": {}, "jobs_open": [], "jobs_total": 0,
        "deliverables": [], "first_user": "", "end_reason": "",
    }
    if zstandard is None:
        return summary
    try:
        with path.open("rb") as fh, zstandard.ZstdDecompressor().stream_reader(fh) as reader:
            data = reader.read().decode("utf-8", "replace")
    except Exception:
        return summary

    for line in data.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        kind = obj.get("type")
        stamp = obj.get("time") or obj.get("createdAt") or 0
        if stamp:
            summary["last"] = max(summary["last"], int(stamp))
        if kind == "session":
            summary["cwd"] = obj.get("cwd") or ""
            summary["created"] = int(obj.get("createdAt") or 0)
            summary["origin"] = obj.get("origin") or "session"
        elif kind == "subagent/descriptor":
            data_obj = obj.get("data") or {}
            summary["agent"] = data_obj.get("label") or ""
            summary["origin"] = data_obj.get("provider") or summary["origin"]
        elif kind == "session/title":
            summary["title"] = (obj.get("data") or {}).get("title") or summary["title"]
        elif kind == "user/message":
            if not summary["first_user"]:
                for block in (obj.get("data") or {}).get("content") or []:
                    if block.get("type") == "text":
                        summary["first_user"] = block.get("text") or ""
                        break
        elif kind == "turn/start":
            summary["turns"] += 1
            summary["open_turn"] = True
        elif kind == "turn/end":
            summary["open_turn"] = False
            summary["end_reason"] = ((obj.get("data") or {}).get("reason") or {}).get("kind", "")
        elif kind == "step/start":
            summary["steps"] += 1
        elif kind == "tool/call":
            data_obj = obj.get("data") or {}
            name = data_obj.get("name") or ""
            summary["last_tool"] = name
            summary["last_args"] = str(data_obj.get("arguments") or "")
            summary["recent"].append((name, summary["last_args"]))
            summary["recent"] = summary["recent"][-8:]
            summary["tools"][name] = summary["tools"].get(name, 0) + 1
        elif kind == "job/registered":
            job_id = (obj.get("data") or {}).get("jobId")
            if job_id and job_id not in summary["jobs_open"]:
                summary["jobs_open"].append(job_id)
                summary["jobs_total"] += 1
        elif kind == "job/settled":
            job_id = (obj.get("data") or {}).get("jobId")
            if job_id in summary["jobs_open"]:
                summary["jobs_open"].remove(job_id)
        elif kind == "deliverables/presented":
            for item in (obj.get("data") or {}).get("files") or []:
                name = Path(str(item.get("path", ""))).name
                if name and name not in summary["deliverables"]:
                    summary["deliverables"].append(name)
    return summary


def scan(hours: int) -> list[dict]:
    if not SESSION_ROOT.is_dir():
        return []
    cutoff = time.time() - hours * 3600
    rows = []
    for path in SESSION_ROOT.glob("*/*/session.v4.jsonl.zstd"):
        try:
            stat = path.stat()
        except OSError:
            continue
        # 只解析最近改动过的会话：186 个会话全量解压要十几秒，没必要
        if stat.st_mtime < cutoff:
            continue
        key = str(path)
        with CACHE_LOCK:
            cached = CACHE.get(key)
            if cached and cached["mtime"] == stat.st_mtime and cached["size"] == stat.st_size:
                rows.append(cached["data"])
                continue
        data = parse_session(path)
        data["mtime"] = stat.st_mtime
        data["size"] = stat.st_size
        with CACHE_LOCK:
            CACHE[key] = {"mtime": stat.st_mtime, "size": stat.st_size, "data": data}
        rows.append(data)
    return rows


def load_stages() -> dict:
    try:
        return json.loads(STAGE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_stage(payload: dict) -> None:
    stages = load_stages()
    stages[payload["session_id"]] = {
        "stage": str(payload.get("stage", ""))[:40],
        "note": str(payload.get("note", ""))[:120],
        "at": int(time.time() * 1000),
    }
    STAGE_PATH.write_text(json.dumps(stages, ensure_ascii=False, indent=2), encoding="utf-8")


def snapshot(hours: int) -> dict:
    sessions = scan(hours)
    stages = load_stages()
    stamp = now_ms()
    items = []
    for data in sessions:
        idle_s = max(0, (stamp - data["last"]) / 1000) if data["last"] else None
        # 被杀掉的会话会留下没有 turn/end 的回合；10 分钟没动静就不算在跑
        fresh = idle_s is not None and idle_s < 600
        running = (data["open_turn"] and fresh) or bool(data["jobs_open"])
        stale = data["open_turn"] and not fresh
        phase, phase_tool, _ = phase_from_recent(data.get("recent") or [])
        if not phase:
            phase, phase_tool = phase_of(data["last_tool"], data["last_args"]), data["last_tool"]
        items.append({
            "id": data["id"],
            "title": short(data["title"] or data["first_user"] or "(无标题)", 60),
            "project": project_name(data["cwd"]),
            "cwd": data["cwd"],
            "origin": data["origin"],
            "agent": data["agent"],
            "running": running,
            "open_turn": data["open_turn"],
            "jobs_open": len(data["jobs_open"]),
            "jobs_total": data["jobs_total"],
            "turns": data["turns"],
            "steps": data["steps"],
            "phase": phase,
            "last_tool": phase_tool or data["last_tool"],
            "stale": stale,
            "last_args": short(data["last_args"], 80),
            "idle_s": int(idle_s) if idle_s is not None else None,
            "turns_total": data["turns"],
            "deliverables": data["deliverables"][-3:],
            "deliverable_count": len(data["deliverables"]),
            "end_reason": data["end_reason"],
            "reported": None,
        })
        claimed = stages.get(data["id"])
        if claimed and claimed.get("stage"):
            items[-1]["reported"] = {
                "stage": claimed["stage"],
                "note": claimed.get("note", ""),
                "age_s": max(0, int((stamp - int(claimed.get("at", 0))) / 1000)),
            }
    def order(row):
        if row["running"]:
            return (0, row["idle_s"] or 0)
        if row["stale"]:
            return (2, row["idle_s"] or 0)
        return (1, row["idle_s"] or 0)
    items.sort(key=order)
    return {
        "time": datetime.now().strftime("%H:%M:%S"),
        "hours": hours,
        "total": len(items),
        "running": sum(1 for row in items if row["running"]),
        "jobs": sum(row["jobs_open"] for row in items),
        "sessions": items,
    }


CSS = """
  :root{
    --paper:#f1efea; --paper-2:#e8e5de; --ink:#0a0a0b;
    --body:#2c2b2c; --helper:#68625a;
    --line:#b7b5b2; --line-subtle:#d1cfcb;
    --accent-soft:#d8d2c6; --rust:#7a3f22; --green:#3d6b4f;
    --serif:'Source Serif 4','Noto Serif SC','Songti SC','STSong',Georgia,serif;
    --display:'Playfair Display','Noto Serif SC','Songti SC',serif;
    --sans:'Noto Sans SC','PingFang SC','Microsoft YaHei',system-ui,sans-serif;
    --mono:'IBM Plex Mono',ui-monospace,'SF Mono',Menlo,monospace;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--paper);color:var(--body);font-family:var(--sans);
    font-size:14px;line-height:1.55;-webkit-font-smoothing:antialiased}
  .wrap{max-width:1180px;margin:0 auto;padding:56px 28px 80px}
  header{display:flex;align-items:flex-end;justify-content:space-between;
    padding-bottom:14px;border-bottom:3px double var(--line);margin-bottom:30px}
  .eyebrow{font-family:var(--mono);font-size:9.5px;letter-spacing:.34em;text-transform:uppercase;
    color:var(--helper)}
  h1{font-family:var(--display);font-size:31px;font-weight:600;margin:10px 0 0;color:var(--ink)}
  .stamp{font-family:var(--mono);font-size:11px;color:var(--helper);font-variant-numeric:tabular-nums}
  .tally{display:flex;gap:34px;margin-bottom:36px;flex-wrap:wrap}
  .tally div{min-width:96px}
  .tally .n{font-family:var(--display);font-size:38px;line-height:1;color:var(--ink);
    font-variant-numeric:tabular-nums}
  .tally .k{font-family:var(--mono);font-size:9.5px;letter-spacing:.22em;text-transform:uppercase;
    color:var(--helper);margin-top:7px}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:0 48px}
  .item{padding:18px 0;border-bottom:1px solid var(--line-subtle)}
  .top{display:flex;align-items:baseline;gap:10px;margin-bottom:6px}
  .dot{width:7px;height:7px;border-radius:50%;flex:0 0 auto;background:var(--line)}
  .dot.on{background:var(--green);box-shadow:0 0 0 3px rgba(61,107,79,.14)}
  .dot.job{background:var(--rust);box-shadow:0 0 0 3px rgba(122,63,34,.14)}
  .dot.stale{background:transparent;border:1px solid var(--helper)}
  .proj{font-family:var(--mono);font-size:9.5px;letter-spacing:.16em;text-transform:uppercase;
    color:var(--helper)}
  .title{font-family:var(--serif);font-size:15.5px;font-weight:600;color:var(--ink);
    margin:2px 0 8px;line-height:1.4}
  .line{font-size:12.5px;color:var(--body);display:flex;gap:8px;align-items:baseline}
  .line .lbl{font-family:var(--mono);font-size:9.5px;letter-spacing:.14em;text-transform:uppercase;
    color:var(--helper);flex:0 0 auto;width:44px}
  .phase{color:var(--ink);font-weight:600}
  .tool{font-family:var(--mono);font-size:11px;color:var(--helper);word-break:break-all}
  .meta{display:flex;gap:14px;margin-top:9px;font-family:var(--mono);font-size:10px;
    color:var(--helper);flex-wrap:wrap;font-variant-numeric:tabular-nums}
  .meta b{color:var(--ink);font-weight:600}
  .deliv{margin-top:8px;font-size:11.5px;color:var(--green);font-family:var(--mono)}
  .empty{color:var(--helper);font-style:italic;font-family:var(--serif);padding:20px 0}
  .filters{display:flex;gap:8px;align-items:center;margin:-18px 0 26px;flex-wrap:wrap}
  .chip{font:inherit;font-size:12px;padding:4px 13px;border:1px solid var(--line);
    background:transparent;color:var(--helper);border-radius:999px;cursor:pointer}
  .chip.active{background:var(--ink);border-color:var(--ink);color:var(--paper)}
  .chip:hover:not(.active){border-color:var(--helper);color:var(--ink)}
  #q{flex:1;min-width:160px;max-width:260px;font:inherit;font-size:12.5px;padding:5px 10px;
    border:1px solid var(--line);background:transparent;color:var(--ink);border-radius:3px}
  #q::placeholder{color:var(--helper)}
  .tag{font-family:var(--mono);font-size:9px;letter-spacing:.1em;color:var(--green);
    border:1px solid #b9cdbf;border-radius:2px;padding:1px 5px;margin-left:6px;white-space:nowrap}
  footer{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);
    color:var(--helper);font-size:11.5px;display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap}
  .legend{display:flex;gap:18px;font-size:11px;color:var(--helper);align-items:center}
  .legend i{width:7px;height:7px;border-radius:50%;display:inline-block;margin-right:6px;vertical-align:1px}
"""

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>会话状态</title>
<style>__CSS__</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <div class="eyebrow">Sessions · Live</div>
      <h1>谁在干活，干到哪儿了</h1>
    </div>
    <div class="stamp" id="stamp">连接中…</div>
  </header>

  <section class="tally">
    <div><div class="n" id="t-total">—</div><div class="k">会话</div></div>
    <div><div class="n" id="t-running">—</div><div class="k">在跑</div></div>
    <div><div class="n" id="t-jobs">—</div><div class="k">后台任务</div></div>
  </section>

  <div class="filters">
    <button class="chip active" data-filter="all">全部</button>
    <button class="chip" data-filter="running">在跑</button>
    <button class="chip" data-filter="waiting">等待输入</button>
    <button class="chip" data-filter="stale">未收尾</button>
    <input id="q" placeholder="搜索标题或项目">
  </div>

  <div class="grid" id="grid"><div class="empty">读取中…</div></div>

  <footer>
    <div class="legend">
      <span><i style="background:#3d6b4f"></i>正在跑</span>
      <span><i style="background:#7a3f22"></i>后台任务未收</span>
      <span><i style="background:#b7b5b2"></i>等待输入</span>
    </div>
    <span>阶段是推测值，依据是最近几次工具调用；只读会话日志，不改任何文件。 · <a href="http://127.0.0.1:8770/" style="color:inherit">内存看板 →</a></span>
  </footer>
</div>

<script>
const $ = (id) => document.getElementById(id);

function ago(seconds) {
  if (seconds === null) return '—';
  if (seconds < 60) return seconds + ' 秒';
  if (seconds < 3600) return Math.floor(seconds / 60) + ' 分钟';
  if (seconds < 86400) return Math.floor(seconds / 3600) + ' 小时';
  return Math.floor(seconds / 86400) + ' 天';
}

let LAST = null;
let FILTER = 'all';
let QUERY = '';

function matches(s) {
  if (FILTER === 'running' && !s.running) return false;
  if (FILTER === 'waiting' && (s.running || s.stale)) return false;
  if (FILTER === 'stale' && !s.stale) return false;
  if (QUERY) {
    const hay = (s.title + ' ' + s.project + ' ' + (s.reported ? s.reported.stage : s.phase)).toLowerCase();
    if (!hay.includes(QUERY)) return false;
  }
  return true;
}

function render(data) {
  LAST = data;
  $('stamp').textContent = '刷新 ' + data.time;
  $('t-total').textContent = data.total;
  $('t-running').textContent = data.running;
  $('t-jobs').textContent = data.jobs;
  const visible = (data.sessions || []).filter(matches);
  if (!visible.length) {
    $('grid').innerHTML = '<div class="empty">没有符合条件的会话。</div>';
    return;
  }
  $('grid').innerHTML = visible.map((s) => {
    const cls = s.running ? (s.open_turn ? 'on' : 'job') : (s.stale ? 'stale' : '');
    const state = s.running
      ? (s.open_turn ? '正在跑' : '后台 ' + s.jobs_open + ' 个任务')
      : (s.stale ? '未收尾' : '等待输入');
    const deliv = s.deliverable_count
      ? `<div class="deliv">交付 ${s.deliverable_count} 件：${s.deliverables.map(d => d.length > 18 ? d.slice(0, 17) + '…' : d).join('、')}</div>` : '';
    return `<div class="item">
      <div class="top"><span class="dot ${cls}"></span>
        <span class="proj">${s.project}</span>
        <span class="proj">· ${state}</span></div>
      <div class="title">${s.title}</div>
      <div class="line"><span class="lbl">当前</span>
        <span>${s.reported
          ? `<span class="phase">${s.reported.stage}</span><span class="tag">自报 ${ago(s.reported.age_s)}前</span>`
          : `<span class="phase">${s.phase}</span> <span class="tool">${s.last_tool || ''}</span>`}</span></div>
      <div class="meta">
        <span>空闲 <b>${ago(s.idle_s)}</b></span>
        <span>回合 <b>${s.turns}</b></span>
        <span>步骤 <b>${s.steps}</b></span>
        ${s.jobs_total ? `<span>后台累计 <b>${s.jobs_total}</b></span>` : ''}
      </div>
      ${deliv}
    </div>`;
  }).join('');
}

async function tick() {
  try {
    const res = await fetch('/api/sessions', { cache: 'no-store' });
    render(await res.json());
  } catch (e) {
    $('stamp').textContent = '连接断开，重试中…';
  }
}
document.querySelectorAll('.chip').forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll('.chip').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    FILTER = btn.dataset.filter;
    if (LAST) render(LAST);
  };
});
$('q').oninput = (e) => { QUERY = e.target.value.trim().toLowerCase(); if (LAST) render(LAST); };

tick();
setInterval(tick, 3000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    hours = 24

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.path.startswith("/api/report"):
            self._send(404, b"{}", "application/json")
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = {}
        if not payload.get("session_id"):
            self._send(400, json.dumps({"ok": False, "error": "session_id required"}).encode(),
                       "application/json; charset=utf-8")
            return
        save_stage(payload)
        body = json.dumps({"ok": True, "session_id": payload["session_id"]}, ensure_ascii=False)
        self._send(200, body.encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if self.path.startswith("/api/sessions"):
            body = json.dumps(snapshot(self.hours), ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
            return
        page = PAGE.replace("__CSS__", CSS)
        self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="会话状态监控")
    parser.add_argument("--port", type=int, default=8771)
    parser.add_argument("--hours", type=int, default=24, help="只看最近 N 小时有活动的会话")
    args = parser.parse_args()
    if zstandard is None:
        print("需要 zstandard：pip install zstandard", flush=True)

    Handler.hours = args.hours
    port = args.port
    for _ in range(6):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            port += 1
    else:
        print("找不到可用端口", flush=True)
        return 1
    print(f"会话看板: http://127.0.0.1:{port}/  (Ctrl+C 退出)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
