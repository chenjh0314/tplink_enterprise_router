# TP-Link 企业级路由器集成（Home Assistant）

本地轮询（local polling）接入 TP-Link 企业级路由器 Web 管理接口，无需云端账号。以实测的 **TL-R479GPE-AC / TL-R5005P-AC** 为基准，适用于使用同一套 Web 固件接口（`POST /` 登录取 `stok`，`POST /stok=<stok>/ds` 调用 JSON-RPC）的机型。

包含传感器、Wi-Fi / PoE 开关、PoE 端口重新上电按钮、设备追踪、系统日志事件，以及中文界面。

---

## 目录结构（HACS 手动安装用）

```
.
├── custom_components/
│   └── tplink_enterprise_router/
│       ├── __init__.py
│       ├── manifest.json
│       ├── const.py
│       ├── client.py            # 登录/请求/会话恢复
│       ├── config_flow.py       # 添加集成表单
│       ├── options_flow.py      # 选项页
│       ├── coordinator.py       # 数据协调器
│       ├── sensor.py            # 传感器
│       ├── switch.py            # 轮询 / Wi-Fi / PoE 开关
│       ├── button.py            # 按钮
│       ├── device_tracker.py    # 客户端设备追踪
│       ├── syslog_tracker.py    # 日志事件解析
│       └── translations/
│           ├── en.json
│           └── zh-Hans.json
└── README.md
```

---

## 功能一览

### 传感器
| 类别 | 实体 |
|---|---|
| 客户端 | 无线客户端总数、有线客户端总数、客户端总数（均带主机列表等属性） |
| 性能 | CPU 使用率（%）、内存使用率（%） |
| WAN | WAN 总数、每个 WAN 口状态（`WAN1 状态` / `WAN2 状态` …，按设备实际 WAN 口动态生成） |
| AP | AP 总数、在线数、离线数（带列表属性） |
| 端口 | PoE 端口数；每个端口的链路状态、PoE 使能状态、实时上传/下载速率（KB/s）、累计上传/下载字节数（带链路速率、双工、IP、单播/组播/广播包等属性） |

> 端口类实体只在固件提供 `ports` 数据时生成；老固件没有该模块时不会创建、也不会报错。

### 开关
- **轮询状态**：关闭后协调器保留最后一次的数据，不再请求路由器。关闭期间仍可通过“刷新数据”按钮或开关操作触发单次更新。
- **WiFi {SSID}**：每个 SSID 一个开关，按 `serv_id` 数字顺序排列，显示名统一以 `WiFi` 开头，便于排序。
- **PoE port {N}**：仅对支持 PoE 的端口生成；开关操作后主动刷新状态。

### 按钮
- 刷新数据、重启路由、重启 AP、重启 AP 和路由
- 打开/关闭所有 AP 指示灯
- 每个 PoE 端口一个“PoE端口N重新上电”

### 设备追踪（可选）
在配置中启用“创建客户端实体”后，为路由器识别到的客户端生成 `device_tracker` 实体，区分有线/无线，并记录 IP、MAC、主机名、信号等信息。可配置“不稳定客户端检测次数/时间”，用于识别频繁掉线的设备。

### 系统日志事件（可选）
- `enable_syslog_notify_event`：监听 HA 事件总线上名为 `syslog_event`（默认 `syslog_receiver_message`）的日志事件，解析无线客户端连接/断开/漫游、DHCP 分配、Web 登录等。
- `enable_syslog_poll_event`：每次轮询时主动拉取路由器 syslog（`get_syslog`）。解析失败只记录 debug 日志，不会让传感器不可用。
- `enable_dedicated_event` / `enable_universal_event`：控制事件是独立分发还是合并分发。

---

## 安装

### 方式一：手动安装
1. 把 `custom_components/tplink_enterprise_router/` 整个文件夹复制到 HA 配置目录的 `custom_components/` 下：
   ```
   /config/custom_components/tplink_enterprise_router/
   ```
2. 重启 Home Assistant。
3. 进入 **设置 → 设备与服务 → 添加集成**，搜索 **TP-Link Enterprise Router**。

### 方式二：HACS
1. HACS → 集成 → 右上角菜单 → **自定义存储库**。
2. 填入本仓库 URL，类别选择 **Integration**。
3. 在 HACS 中下载/更新后重启 HA，再按上面步骤添加集成。

依赖：`requests>=2.25.1`（HA 环境通常已具备，首次加载会自动安装）。

---

## 配置

### 添加集成时的表单
| 字段 | 说明 | 默认值 |
|---|---|---|
| 实例名称 | 在 HA 中显示的条目名称 | `TP Link Enterprise Router` |
| 登陆地址 | 含协议的完整地址，如 `http://192.168.0.1` | `http://192.168.0.1` |
| 账号 | 路由器管理账号 | — |
| 密码 | 明文密码或已从浏览器 F12 复制的 15 位混淆串，均可 | — |
| 更新间隔 | 轮询秒数 | `30` |
| Unique ID | 多路由实例请勿重复 | `default` |
| 创建客户端实体 | 是否启用 device_tracker | 关闭 |
| 不稳定客户端检测次数 / 时间 | 判定客户端不稳定的阈值 | `5` / `120` |
| 启用日志通知事件 / 日志轮询事件 | 见上文 | 关闭 |
| 监听事件名称 | syslog 事件总线名称 | `syslog_receiver_message` |
| 使用合并事件 / 独立事件 | 事件分发方式 | 合并开启 / 独立关闭 |

登录表单会在创建条目前先验证账号密码：失败时显示 `登录失败：账号或密码错误` 或 `登录失败：无法连接到路由器，请检查主机地址和网络`，并**保留已填写内容**，不会清空重填。

### 选项页
添加完成后，点集成条目上的齿轮可修改全部参数（含地址、账号、密码、轮询间隔、事件开关）。保存后写回 `data` 与 `options` 并立即重载集成，不需要重启 HA。

---

## 密码说明

TP-Link Web 页面在登录前会用固定的 `securityEncode` 算法把密码转成 15 位字符串。本集成内置同一算法：

- 直接填写你在路由器上设置的**明文密码**即可，提交时自动混淆；
- 也兼容粘贴浏览器开发者工具里看到的 15 位混淆串（自动识别，不会二次混淆）；
- 日志和异常信息中的密码会被替换为 `<hidden>`，不会明文落盘。

---

## 会话与稳定性设计

- 登录前先 `GET /` 建立会话 Cookie，部分固件缺少这一步会拒绝登录 POST。
- 所有请求超时 **5 秒**（连接 5 秒），避免设备卡住时拖垮 HA。
- 路由返回 `error_code = -40401`（stok 过期）时，**最多重新登录一次、重试一次**。旧版本曾无限递归导致路由器被请求洪泛、整台设备卡死，此版已改为有界恢复。
- 连接类异常（断连、重置、OSError 等）同样只做一次重登重试，之后抛 `SessionLostError`，由协调器再恢复一次。
- 协调器捕获 `SessionLostError` 后清空 token → 重新认证 → 重新取状态，实体自动恢复。
- 关闭轮询时协调器返回**缓存状态**而不是 `None`，避免实体变空白；重新打开轮询时会丢弃旧 stok，强制重新登录。
- syslog 轮询包裹在 `try/except` 中，单条异常日志不影响整体数据刷新。

---

## 常见问题

**Q：添加集成时提示登录失败，但浏览器能登录？**
A：确认地址带 `http://`，账号是管理账号；密码填明文即可。若浏览器同时登录了管理页面，部分固件会踢掉其它会话，退出浏览器再试。

**Q：实体显示 `unavailable` 或全部为 0？**
A：先看 设置 → 系统 → 日志 中 `custom_components.tplink_enterprise_router` 的报错。多数是会话被浏览器抢占或固件接口变化；可先关闭浏览器管理页，再点“刷新数据”。

**Q：WAN 状态不更新或多个 WAN 显示同一个值？**
A：已从实现上修复（`_wan_value(key)` 每次从实时状态按 key 查找，而不是在初始化时捕获循环变量）。若仍异常，请提供固件型号与日志。

**Q：速率单位是什么？**
A：路由器固件返回的是 KB/s，实体单位即为 `kB/s`；累计流量字段单位为字节。

**Q：如何提交问题？**
A：在 Issue 中附上：路由器型号、固件版本、HA 版本、复现步骤，以及开启以下日志后的相关片段：
```yaml
logger:
  logs:
    custom_components.tplink_enterprise_router: debug
```

---

## 免责声明

本项目为非官方实现，通过路由器 Web 管理接口通信，不保证适用于所有固件版本。修改路由器配置（Wi-Fi、PoE、重启）前请确认设备用途，避免影响在网用户。
