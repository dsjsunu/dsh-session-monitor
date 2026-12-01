#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工作台：一个页面两个标签，内存看板 + 会话状态。

问题：两个看板各开一个端口、各记一个地址，来回切；修改时间：2026-12-01

两个页面本身不改，用 iframe 嵌进来：各自仍可独立打开、独立重启。

用法：
  python workbench.py [--port 8772] [--memory http://127.0.0.1:8770] [--sessions http://127.0.0.1:8771]
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>工作台</title>
<style>
  :root{
    --paper:#f1efea; --ink:#0a0a0b; --helper:#68625a; --line:#b7b5b2; --line-subtle:#d1cfcb;
    --mono:'IBM Plex Mono',ui-monospace,'SF Mono',Menlo,monospace;
    --sans:'Noto Sans SC','PingFang SC','Microsoft YaHei',system-ui,sans-serif;
    --display:'Playfair Display','Noto Serif SC','Songti SC',serif;
  }
  *{box-sizing:border-box}
  html,body{height:100%}
  body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
    display:flex;flex-direction:column}
  nav{display:flex;align-items:center;gap:26px;padding:14px 26px 0;
    border-bottom:3px double var(--line);flex:0 0 auto}
  .brand{font-family:var(--display);font-size:17px;margin-right:8px}
  button{font-family:var(--mono);font-size:10px;letter-spacing:.2em;text-transform:uppercase;
    background:transparent;border:0;border-bottom:2px solid transparent;padding:8px 2px 12px;
    color:var(--helper);cursor:pointer}
  button.active{color:var(--ink);border-bottom-color:var(--ink)}
  .spacer{flex:1}
  .hint{font-family:var(--mono);font-size:10px;color:var(--helper)}
  main{flex:1;min-height:0;position:relative}
  iframe{position:absolute;inset:0;width:100%;height:100%;border:0;background:var(--paper)}
  iframe.hidden{display:none}
</style>
</head>
<body>
<nav>
  <span class="brand">工作台</span>
  <button class="active" data-tab="sessions">会话状态</button>
  <button data-tab="memory">内存看板</button>
  <span class="spacer"></span>
  <span class="hint" id="hint"></span>
</nav>
<main>
  <iframe id="sessions" src="__SESSIONS__" title="会话状态"></iframe>
  <iframe id="memory" class="hidden" src="__MEMORY__" title="内存看板"></iframe>
</main>
<script>
const targets = { sessions: '__SESSIONS__', memory: '__MEMORY__' };
document.querySelectorAll('button[data-tab]').forEach((btn) => {
  btn.onclick = () => {
    document.querySelectorAll('button[data-tab]').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    for (const name of ['sessions', 'memory']) {
      document.getElementById(name).classList.toggle('hidden', name !== btn.dataset.tab);
    }
    document.getElementById('hint').textContent = targets[btn.dataset.tab];
  };
});
document.getElementById('hint').textContent = targets.sessions;
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    memory = "http://127.0.0.1:8770"
    sessions = "http://127.0.0.1:8771"

    def log_message(self, *args):
        pass

    def do_GET(self):
        page = PAGE.replace("__SESSIONS__", self.sessions).replace("__MEMORY__", self.memory)
        body = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main() -> int:
    parser = argparse.ArgumentParser(description="工作台：会话状态 + 内存看板")
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--memory", default="http://127.0.0.1:8770")
    parser.add_argument("--sessions", default="http://127.0.0.1:8771")
    args = parser.parse_args()

    Handler.memory, Handler.sessions = args.memory, args.sessions
    port = args.port
    for _ in range(6):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            port += 1
    else:
        print("找不到可用端口")
        return 1
    print(f"工作台: http://127.0.0.1:{port}/  (Ctrl+C 退出)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
