# OpenRA Replay Service

浏览器观看 [OpenRA](https://www.openra.net/) **Agent vs Agent** 对局回放的轻量服务。

它把一个无头 OpenRA 引擎（Xvfb + 原生回放播放器）通过 x11vnc / noVNC 暴露到浏览器，
同时提供一个大厅页面：列出所有已录制对局、显示双方玩家与模型配置、展示逐步决策记录，
并支持手机端自适应缩放。

- 大厅 UI：对局列表、搜索、状态、移动端适配
- 详情弹窗：双方玩家 / 模型 / LLM 参数 / 对局配置 / 完整决策步骤时间线
- 播放器：原生 OpenRA 引擎播放 `.orarep`，同一时间只播放一局
- 脱敏：`api_key` 等敏感字段在服务端统一替换为 `***`

## 架构

| 组件 | 默认端口 / 显示 | 作用 |
|---|---|---|
| `server.py` | `:6080` | 回放列表、详情 API、播放控制、gallery |
| `websockify` | `:6081` | noVNC 静态文件 + WebSocket → VNC |
| `x11vnc` | `127.0.0.1:5900` | 把 Xvfb 桌面转成 VNC |
| `Xvfb` | `:102` | 虚拟显示，默认 1280×960 |
| OpenRA | `DISPLAY=:102` | 原生引擎播放 `.orarep` |

```
浏览器 ──HTTP:6080──> server.py ──启动/停止──> OpenRA (Xvfb :102)
   └────HTTP/WS:6081──> websockify ──VNC:5900──> x11vnc
```

## 依赖

- Linux（已在 Debian / Ubuntu 验证）
- `python3`（仅标准库）
- `Xvfb`、`x11vnc`、`websockify`、`novnc` 静态文件（Debian: `novnc` 包）
- OpenRA 引擎（仓库 `~/openra-rl/OpenRA` 或自定义路径），以及 RA 素材
- `curl`

## 目录结构

```
server.py            # HTTP 服务 + 播放器进程管理 + 回放/详情 API
index.html           # 大厅页面（响应式，注入 viewer URL）
replay_mobile.html   # 定制 noVNC 客户端：viewport、缩放、断线重连
start.sh             # 启动 Xvfb / x11vnc / websockify / server
stop.sh              # 停止上述进程与当前播放器（不会动 OpenRA daemon）
```

## 数据布局

服务只读取以下目录，不修改对局数据：

```
<matches>/<match_id>/
  game.orarep          # 回放文件
  match.json           # 对局元数据（开始/结束时间、结束原因、玩家）
  config.json          # 玩家配置（含 LLM 参数；api_key 会被脱敏）
  players/<pid>.steps.jsonl   # 每步决策记录
  players/<pid>.final.json    # 最终状态
<episodes>/m6-<match_id>.json # 压缩摘要（时长、seed、统计）
```

`match_id` 必须匹配 `YYYYMMDD-HHMMSS-xxxxxx`。

## 运行

```bash
# 直接启动（默认 6080 / 6081 / :102）
./start.sh

# 停止
./stop.sh
```

启动前可用环境变量覆盖默认值：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `REPLAY_ROOT` | 脚本所在目录 | 服务根目录 |
| `REPLAY_PORT` | `6080` | 大厅 / API 端口 |
| `VIEWER_PORT` | `6081` | noVNC / WebSocket 端口 |
| `VNC_PORT` | `5900` | x11vnc 本地端口 |
| `REPLAY_DISPLAY` | `:102` | Xvfb 显示 |
| `REPLAY_SCREEN` | `1280x960x24` | Xvfb 分辨率与色深 |
| `OPENRA_RL_DATA` | `~/openra-rl-data` | 数据根目录 |
| `MATCHES_DIR` | `$OPENRA_RL_DATA/matches` | 对局目录 |
| `EPISODES_DIR` | `$OPENRA_RL_DATA/episodes` | 摘要目录 |
| `OPENRA_DIR` | `~/openra-rl/OpenRA` | OpenRA 引擎目录 |
| `PLAYER_LOG` | `/var/log/openra-replay-player.log` | 播放器日志 |
| `REPLAY_LOG` | `/var/log/openra-replay-service.log` | 服务日志 |

示例：

```bash
MATCHES_DIR=$HOME/matches EPISODES_DIR=$HOME/episodes \
OPENRA_DIR=$HOME/OpenRA REPLAY_PORT=8080 VIEWER_PORT=8081 ./start.sh
```

服务启动后：

- 大厅：`http://127.0.0.1:6080/`
- 观看端：`http://127.0.0.1:6081/replay_mobile.html?scale=true`
- 远程访问可用 SSH 端口转发：
  `ssh -L 6080:127.0.0.1:6080 -L 6081:127.0.0.1:6081 <host>`

## API

```bash
curl http://127.0.0.1:6080/api/replays            # 已完成对局列表
curl http://127.0.0.1:6080/api/replays/<id>       # 详情：双方模型/配置/决策步骤
curl http://127.0.0.1:6080/api/status             # 当前播放状态
curl -X POST http://127.0.0.1:6080/api/play/<id>  # 播放指定对局
curl -X POST http://127.0.0.1:6080/api/stop       # 停止播放
curl http://127.0.0.1:6080/healthz                # 健康检查
```

`/api/replays/<id>` 返回结构：

```jsonc
{
  "id": "20261212-074726-ebaf8a",
  "summary": { "result": "...", "seed": 1, "tick": 1234, "duration_s": 600 },
  "config": { "max_ticks": 0, "max_wall_time_s": 3600, "...": "..." },
  "players": [
    {
      "name": "Savant-A1", "model": "...", "profile": "demo",
      "llm": { "temperature": 0.5, "top_p": 0.9, "max_tokens": 700, "api_key": "***" },
      "steps": [
        { "decision": 1, "obs_tick": 100, "ack_tick": 120, "decide_s": 3.2,
          "accepted": true, "commands": [ { "action": "attack", "actor_id": 7 } ] }
      ]
    }
  ]
}
```

## 注意

- 回放进程同一时间只有一个；点另一局会先停掉旧进程再启动新的。
- `stop.sh` 只结束带 `Launch.Replay=` 的播放器进程，不会影响多 session 的 OpenRA daemon。
- 观看端口是「看到即能操作」的 VNC：不要直接暴露到公网，建议配合 SSH 隧道或反向代理鉴权。
  本项目默认使用 `x11vnc -nopw -localhost`，即 VNC 本身只监听本地，由 websockify 转发。
- `replay_mobile.html` 基于 [noVNC](https://github.com/novnc/noVNC) 的示例页面修改，
  遵循其 BSD-2-Clause / MPL-2.0 许可，版权归 noVNC Authors 所有。
