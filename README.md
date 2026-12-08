# Pulse Console

轻量的设备指标监控 + 远程音量控制。

- **客户端**：Rust，托盘常驻，每 10 秒向服务端上报一次系统指标，接收音量指令
- **服务端**：Python（Flask + SQLite），提供 Web 控制台与设备接口

![控制台](docs/preview-dashboard.png)

---

## 一、能力边界

这个工具只做两件事，刻意不做更多：

| 做 | 不做 |
|---|---|
| 上报 CPU、内存、磁盘占用、运行时长、主机名、系统版本 | 不上报窗口标题、进程列表、键盘输入、屏幕内容 |
| 读取当前主音量、设置音量、静音 | 不做循环覆盖，用户随时可在系统音量里改回去 |

客户端在托盘里可见，菜单可随时"暂停上报"或"退出"，不注册开机自启、不装服务、不加载驱动。
被监控机器上的人随时能看见它在运行、随时能停。

---

## 二、结构

```
PulseConsole/
├── server/                  Python 服务端
│   ├── app/
│   │   ├── main.py          入口，--init 生成口令与注册令牌
│   │   ├── server.py        路由：控制台接口 + 客户端接口
│   │   ├── store.py         SQLite：设备、指标、指令、审计
│   │   ├── security.py      口令哈希、会话、限速、令牌哈希
│   │   ├── config.py        配置读写
│   │   └── web/             登录页 + 控制台（原生 JS）
│   ├── tests/               12 个接口测试
│   ├── run.py
│   └── requirements.txt
├── client/                   Rust 客户端
│   ├── src/
│   │   ├── main.rs          子命令、上报循环、指令执行
│   │   ├── api.rs           HTTP 协议
│   │   ├── metrics.rs       sysinfo 指标采集
│   │   ├── volume.rs        Core Audio / 模拟实现
│   │   ├── tray.rs          托盘与消息循环
│   │   └── config.rs        配置读写
│   ├── build.bat / build.sh
│   └── Cargo.toml
└── .github/workflows/build.yml
```

---

## 三、快速开始

### 1. 启动服务端

```bash
cd server
pip install -r requirements.txt
python run.py --init
```

`--init` 会打印一次性的控制台口令和注册令牌：

```
========================================================
控制台口令 : xxxxxxxx
注册令牌   : yyyyyyyyyyyyyyyy
配置文件   : /root/.local/share/PulseConsole/config.json
========================================================
```

然后正式启动：

```bash
python run.py          # 默认 0.0.0.0:25250
```

浏览器打开 `http://127.0.0.1:25250/`，用口令登录。

### 2. 注册客户端

在要监控的机器上：

```bash
pulse-client enroll --server http://192.168.1.10:25250 --token yyyyyyyyyyyyyyyy --name 办公机
pulse-client run
```

`run` 之后托盘出现图标，菜单里有"暂停上报"和"退出"。

也可以后台无托盘运行（适合服务器）：

```bash
pulse-client run --headless
```

### 3. 查看

控制台左侧选中设备，右侧显示实时指标、2 分钟曲线、音量卡片与指令记录。
拖动滑块点"应用音量"，指令会在客户端下一次上报时下发（最长 10 秒）。

---

## 四、协议

客户端 → 服务端，`Authorization: Bearer <device_token>`。

| 接口 | 说明 |
|---|---|
| `POST /api/agent/enroll` | 用注册令牌换设备 ID 与设备令牌，令牌只存 SHA-256 |
| `POST /api/agent/report` | 上报指标，响应体里带回待执行指令 |
| `POST /api/agent/ack` | 回报指令执行结果 |

上报体：

```json
{
  "hostname": "PC-01",
  "os": "Windows 11 Pro",
  "arch": "x86_64",
  "agent": "0.1.0",
  "metrics": {
    "cpu": 23.5,
    "mem_used": 8589934592, "mem_total": 17179869184,
    "disk_used": 214748364800, "disk_total": 536870912000,
    "uptime": 90061
  },
  "volume": { "level": 42, "muted": false, "available": true }
}
```

服务端只会下发两种指令，其它类型在客户端被拒绝：

```json
{"id": 7, "type": "volume.set",  "payload": {"level": 30}}
{"id": 8, "type": "volume.mute", "payload": {"muted": true}}
```

---

## 五、构建

### 客户端

Windows（需要 Rust 与 MSVC 工具链）：

```bat
client\build.bat
```

产物 `dist\pulse-client.exe`。Linux/macOS 用 `client/build.sh`。

只装了 mingw 的环境可以改用 GNU 目标：

```bat
cargo build --release --target x86_64-pc-windows-gnu
```

### 服务端

```bash
cd server
pip install -r requirements.txt
python run.py
```

想打成单文件（可选）：

```bash
pip install pyinstaller
pyinstaller --onefile --name pulse-server run.py
```

---

## 六、部署与安全

默认监听 `0.0.0.0:25250`。放到公网必须前面套 HTTPS，否则控制台口令和设备令牌都是明文过网。

```nginx
server {
    listen 443 ssl;
    server_name pulse.example.com;

    ssl_certificate     /etc/letsencrypt/live/pulse.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/pulse.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:25250;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

反代之后把 `config.json` 的 `behind_https_proxy` 改成 `true`，会话 Cookie 才会带 `Secure`，
限速也才会按 `X-Forwarded-For` 的真实 IP 计算。

已实现的安全措施：

- 控制台口令只存 bcrypt 哈希；设备令牌只存 SHA-256
- 会话为内存随机 Token，HttpOnly + SameSite=Lax，进程重启即失效
- 登录失败 6 次 / 10 分钟按 IP 封禁
- 写操作校验 `Origin`，请求体限制 64 KB
- 设备令牌与设备绑定，一个令牌只能写自己那台设备的数据
- 所有登录、下发、注册动作写审计表，控制台可查

需要注意：

- `--init` 打印的口令只出现一次，请立即保存；重置换口令用 `python run.py --set-password "新口令"`
- 注册令牌泄露等于允许任意机器接入，可用 `python run.py --rotate-token` 重置
- 控制台默认按 IP 不限来源；需要收紧就配 `allowed_ips`（精确 IP 列表）

---

## 七、配置项

`%LOCALAPPDATA%\PulseConsole\config.json`（Windows）
或 `/root/.local/share/PulseConsole/config.json`（Linux）

| 键 | 默认 | 说明 |
|---|---|---|
| `host` / `port` | `0.0.0.0` / `25250` | 监听地址 |
| `password_hash` | 空 | 控制台口令哈希 |
| `enroll_token` | 空 | 设备注册令牌 |
| `report_interval` | `10` | 期望上报间隔（秒），会下发给客户端 |
| `offline_after` | `30` | 超过多少秒无上报判定离线 |
| `behind_https_proxy` | `false` | 反代后置为 true |
| `session_ttl_minutes` | `720` | 会话有效期 |
| `allowed_ips` | `[]` | 空表示不限制 |

客户端配置在 `%APPDATA%\PulseClient\config.json`，由 `enroll` 自动写入。

---

## 八、测试

```bash
cd server
pip install pytest
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests -q
```

覆盖：登录鉴权与限速、注册令牌校验、指标落库与历史、指令入队与一次性下发、
指令参数校验、执行回执、登出失效。客户端用 `cargo test` 与 `cargo clippy` 检查。
