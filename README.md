# dsh-session-monitor

DSH 多会话状态看板：同时开很多 AI 窗口时，一眼看出谁在跑、卡在哪一步、交付了什么。

![会话状态](assets/session-board.png)

## 它读什么

只读 DSH 自己的会话日志：`~/.dsh/sessions/<项目>/<会话id>/session.v4.jsonl.zstd`。
里面本来就记着标题、回合、每次工具调用、后台任务和交付物——不装探针，也不要求会话配合。

解析方式是 zstd 流式解压后逐行读 JSONL，只取需要的字段；按 `(mtime, size)` 缓存，
默认只看最近 24 小时有改动的会话（全量解压 186 个会话要十几秒，没必要）。

## 它显示什么

| 字段 | 来源 |
| --- | --- |
| 标题 / 项目 | `session/title`、`session.cwd` |
| 状态圆点 | 有未结束的回合且 10 分钟内有动静 = 正在跑；有未回收的后台任务 = 后台；否则等待输入 |
| 当前 | 自报阶段（优先）或从最近 8 次工具调用推测 |
| 空闲 / 回合 / 步骤 / 后台累计 | 从日志里数出来的 |
| 交付 N 件 | `deliverables/presented` |

**阶段分两种**：看板自己推的（标记为推测），和会话主动报的（绿色「自报」标签）。
推测只能看出「在改文件/在跑验证」这一层；要精确到「候选已发，等验收」，用自报。

## 快速开始

```bash
pip install zstandard
python session_monitor.py          # http://127.0.0.1:8771/
python workbench.py                # http://127.0.0.1:8772/ 两个标签合成一页
```

工作台用 iframe 嵌「会话状态」和「内存看板」，两个子页面仍可独立打开。
内存看板在另一个项目：[resource-scheduler](https://github.com/dsjsunu/resource-scheduler)。

## 自报阶段

会话跑在 DSH 里时带 `DSH_SESSION_ID` 环境变量，直接拿它当键：

```bash
python report_stage.py --stage "验证中" --note "跑 issue_fix_gate"
python report_stage.py --stage "候选已发" --note "787EN v5，等人工验收"
python report_stage.py --clear
```

自报写进 `stages.json`，看板按会话 id 合并；比推测优先，并显示自报的时间。

![工作台](assets/workbench.png)

## 筛选

顶部四个胶囊（全部 / 在跑 / 等待输入 / 未收尾）加一个搜索框，按标题、项目、当前阶段过滤。

## 限制

1. **被杀掉的会话会留下没有 `turn/end` 的回合**，看起来像一直在跑；所以加了 10 分钟阈值，超过就标「未收尾」，不计入在跑数。
2. 阶段推测只看最近 8 次工具调用，不是语义理解；要准就自报。
3. 只监听 `127.0.0.1`，只读会话文件，不写任何会话内容（自报只写自己的 `stages.json`）。
4. 只在 Windows + DSH 4.x 会话格式上验证过；`session.v4` 格式变了要跟着改解析。

MIT License
