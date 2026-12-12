# OpenRA Agent vs Agent · Replay Service

在浏览器里观看 **OpenRA LLM vs LLM 对局**的回放，并查看双方玩家的模型、配置和逐步决策。

一个无头的原生 OpenRA 引擎通过 Xvfb + x11vnc + noVNC 暴露到浏览器；外面套一层轻量
Python 服务，负责列出对局、展示详情、控制播放器。配套的 `janitor/` 脚本负责跑对局和
把原始数据压缩成 episode 记录。

```
浏览器 ──HTTP:6080──> server.py ──启动/停止──> OpenRA 回放播放器 (Xvfb :102)
   └────HTTP/WS:6081──> websockify ──VNC:5900──> x11vnc
```

## 功能

- 对局大厅：列表、搜索、状态、移动端自适应
- 详情弹窗：双方玩家 / 模型 / LLM 参数 / 对局配置 / 逐步决策时间线
- 原生引擎回放：同一时间播放一局，切换时自动停掉旧进程
- API key 在服务端统一脱敏为 `***`
- 观看端针对手机优化：viewport、自适应缩放、横屏全屏、断线重连

## 仓库结构

```
service/     回放服务（Python stdlib + noVNC）
  server.py           HTTP 服务、回放列表/详情 API、播放器进程管理
  index.html          大厅页面
  replay_mobile.html  定制 noVNC 客户端（基于 noVNC 示例，BSD-2-Clause）
  start.sh / stop.sh  Xvfb + x11vnc + websockify + server 的启停
janitor/     对局运行与数据整理脚本
  night_batch.py      跑 N 局 agent-vs-agent，压缩成 episodes/*.json
  run_forever.sh      无人值守循环：每局 1 小时上限，跑完自动下一局
  daemon.sh           OpenRA 多 session gRPC daemon (:9999)
  consolidate.py      清洗 + 分片分析 + playbook/report
  setup.sh / serve.sh 环境与单机 server
```

## 快速开始

```bash
# 1. 回放服务（需要已有对局数据）
cd service
MATCHES_DIR=$HOME/matches EPISODES_DIR=$HOME/episodes OPENRA_DIR=$HOME/OpenRA ./start.sh
# 大厅 http://127.0.0.1:6080/
# 观看 http://127.0.0.1:6081/replay_mobile.html?scale=true

# 2. 跑新对局（需要 OpenRA-RL 环境）
cd ../janitor
cp configs/smoke.example.yaml configs/smoke.yaml   # 填入你的 api_key
./daemon.sh
./run_forever.sh
```

远程访问建议用 SSH 端口转发：

```bash
ssh -L 6080:127.0.0.1:6080 -L 6081:127.0.0.1:6081 <host>
```

详细配置、API 和依赖见 [`service/README.md`](service/README.md) 与
[`janitor/README.md`](janitor/README.md)。

## 数据布局

服务只读以下目录：

```
<matches>/<match_id>/
  game.orarep                 回放
  match.json                  对局元数据
  config.json                 玩家配置（api_key 会被脱敏）
  players/<pid>.steps.jsonl   每步决策
  players/<pid>.final.json    最终状态
<episodes>/m6-<match_id>.json 压缩摘要
```

## 注意

- 观看端口是「看到即能操作」的 VNC。默认 `x11vnc -nopw -localhost`，只监听本地，
  由 websockify 转发；**不要**直接把 VNC 暴露到公网而不加鉴权。
- `stop.sh` 只结束带 `Launch.Replay=` 的播放器进程，不会动 OpenRA daemon。
- 不要提交 `configs/smoke.yaml`、`.env`、`matches/`、`episodes/`：仓库的
  `.gitignore` 已经排除它们。
- `replay_mobile.html` 基于 [noVNC](https://github.com/novnc/noVNC) 示例修改，
  遵循其 BSD-2-Clause / MPL-2.0 许可，版权归 noVNC Authors。
