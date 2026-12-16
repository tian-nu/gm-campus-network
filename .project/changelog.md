# 变更日志

## 2026-12-16 — v3.0.1 修复版

v3.0.0 发布后学校又改了一次 SSO 登录页，加上几个长期潜伏的资源与延迟问题，
一起修掉。全部改动都在实机上验证过（3 次真实断网重连 + 6 小时挂机观察）。

### 修复

- **SSO 登录页改版导致重连 100% 失败**（阻断性）：学校把登录页换成
  Nova 框架，原来的 ASP.NET `__RequestVerificationToken` 字段整个没了，
  代码里 `_extract_csrf()` 取不到值就返回"页面结构可能变了"，此后任何
  需要重新认证的场景（掉线、换网络、睡眠唤醒）都会失败。
  实测 2026-12-15 一次掉线后连续重试 355 次全部失败，断网持续 4 小时 27 分。

  新页面结构：

  ```html
  <form action="/Admin/User/Login?r=..." method="post" id="cube-login">
    <input type="text"     name="username">
    <input type="hidden"   name="password" id="pwd">   <!-- 提交值写这里 -->
    <input type="checkbox" name="remember" value="true">
    <input type="hidden"   name="pubKey">
    <input type="hidden"   name="pkey">
  </form>
  ```

  改为通用表单解析 `_parse_login_form()`：收集页面上所有 `type=hidden`
  字段，再填入 username/password，不再硬编码某个字段名。同时保留 RSA 分支
  （`_extract_rsa_pubkey` / `_rsa_encrypt`）——页面 JS 会判断
  `pkey_container` 有没有值决定是否加密，实测当前为空即明文提交，
  但万一服务端以后开始下发公钥，能自动切换。

- **掉线最长 5 分钟才发现**：`ReconnectService` 的检测间隔在网络稳定时会
  自适应拉长，上限 `_max_interval = 300` 秒。用户正好在这个窗口里断网时，
  要等满 5 分钟才触发重连（2026-12-16 00:18 实测踩到，用户等不及手动点了登录）。
  上限压到 60 秒、步长 30→15、稳定阈值 10→5；并新增 `wake()`，
  心跳失败时立刻打断等待去检测。实测间隔 50 秒状态下断网，
  **16 秒**完成重连（修复前最坏 300 秒）。

- **GUI 句柄泄漏**：`_check_status_async()` 每 10 秒 `threading.Thread().start()`
  新建一个线程，线程里发 HTTPS 请求 + 起 subprocess（netsh/ipconfig），
  连接资源要等 GC 才回收，实测句柄稳定 **+12/分钟**，挂一天就是一万多。
  改为两个常驻线程（`_status_loop`）复用，网络信息采集也并入同一轮。
  修复后 8 分钟观察句柄恒定在 243，零增长。

- **心跳连接不复用**：`HeartbeatService._worker` 每轮 `requests.get()` 新建
  连接池且不关闭 response，改为复用 `requests.Session` + `with` 上下文。

- **中文系统判断全失效**：netsh 输出在中文系统是「已连接/已断开/已启用/已禁用」，
  代码只判英文 `connected/disconnected`，导致网络名拿不到、WLAN 状态永远
  返回 `DISABLED`（界面误报"WLAN 已关闭"）。抽出
  `CONNECTED_TOKENS` 等常量同时认中英文。

- **白名单永远匹配不上**：注册表取网络名（`NetworkList\Signatures\Unmanaged`）
  那段被 `if not names` 挡住，前面拿到网卡名后就永远轮不到它；且该键默认
  只有管理员能读。改为无条件执行 + 匹配改成包含式（`'以太'` 能匹配 `'以太网'`），
  读不到时降级到网卡名并只提示一次，不再每 10 秒刷一条拒绝访问。

- **日志噪音淹没有用信息**：`netsh`/`ipconfig` 原始输出（含大量换行）
  直接丢进 logger，一条 DEBUG 被拆成几十行。加 `_one_line()` 压成单行并截断。

- **GUI 保存设置丢配置项**：`_on_save_settings` 用界面值直接覆盖整个 config，
  `proxy_account` / `mac_address` / 退避参数等界面上没有的键会被清空。
  改为 `merged = dict(self.config); merged.update(settings)`。

- **保存设置后日志页永久不刷新**：`setup_logging()` 重建 logger 时把 GUI
  handler 摘掉了，之后界面日志区不再更新。保存后重新挂回。

- **日志清理永远失败**：`clean_old_logs` 用 `os.rename` 备份，但当前日志被
  FileHandler 持有，Windows 报 `WinError 32`。改用 `shutil.copy2` + 原地截断。

- **重连完全失效**：`app.py` 的 login lambda 传了 `force=True`，而 v3.0 的
  `login(username, password)` 没有这个参数，每次重连都 `TypeError`。

- **睡眠唤醒监听挂不上**：`SetWindowLongPtrW` / `GetWindowLongPtrW` /
  `CallWindowProcW` 没声明 `argtypes`/`restype`，64 位下指针被截断成 32 位，
  抛 `OverflowError: int too long to convert`。补全声明，`LRESULT` 用 `c_ssize_t`。

- **假 IP / 假 MAC 兜底**：`get_ip_address()` 拿不到时返回 `10.0.0.1`、
  `get_mac_address()` 返回 `00:00:00:00:00:00`，会被拿去认证（认到别人头上
  或直接被拒）。改为返回空串，并在 `_device()` 里对空 MAC 抛 `AuthError`。

- **route 解析取错字段**：`_get_primary_adapter` 取 `parts[3]` 拿到的是
  metric 而非 IP（日志里表现为 `网卡: 25`），`_get_default_gateway` 会抓到
  Radmin VPN 的 `26.x`。改为按 metric 最小挑默认路由。

- **daemon 密码过期后无限重试**：`cmd_daemon` 没有 `PASSWORD_EXPIRED_MARK`
  判断，密码过期后按退避无限重试。加上判断，命中后停止重试并提示改密。

- **代理警告误报**：只要发现系统代理就弹"开着代理登录可能导致账号被封禁30分钟"，
  但认证请求实际都设了 `trust_env=False` + `proxies=None` 强制直连，
  开着 Clash 完全不影响登录。改为只在**环境变量代理**时提示（那种才可能
  混进请求），系统代理和本地端口降为 DEBUG 日志。

### 新增

- **GitHub Actions CI**（`.github/workflows/ci.yml`）：
  - `test`：Windows × Python 3.10/3.11/3.12/3.13 矩阵跑 122 项测试
  - `lint`：`compileall` 全量语法检查
  - `build`：打 `v*` tag 时自动用 PyInstaller 打包 exe 并上传 artifact

- **`ReconnectService.wake()`**：外部可打断等待，立刻做一次网络检测。

### 其他

- `README.md` 的 Python 版本声明 3.8+ 改为 3.10+（代码用了 `dict[str, object]`
  和类体上的 `X | None`，3.10 以下跑不了）。
- `requirements.txt` 补上 `pyinstaller`（`build_exe.py` 需要）。
- `.gitignore` 补 `*.log.*`（日志轮转产物 `campus_net.log.20261215` 之前会漏进版本库）。
- `WINDOW_TITLE` 改为从 `__version__` 拼接，发版不用改两处。

### 已知限制

- 读取网络配置文件（宿舍 SSID）需要管理员权限。普通权限下白名单只能比对
  网卡名（`以太网` / `WLAN`），比对不了 `GM-living` 这类网络名。
  需要按 SSID 判断时以管理员身份运行。

## 2026-11-16 — v3.0 适配新认证系统

学校把整套认证系统换掉了，旧协议全部失效，认证层整体重写。界面、托盘、
心跳/重连框架沿用 v1.1.0。

| | 旧（v2.x） | 新（v3.0） |
|---|---|---|
| 认证网关 | 华为 AC Portal `10.10.21.129` | Panabit RAAS `xskd.gzittc.edu.cn` |
| 认证协议 | `portalScript.do` + CAS 表单 | JSON API + 统一身份认证 OAuth |
| 单点登录 | `cas.gzittc.com` | `oauth.gzittc.edu.cn` |

### 新增
- **`core/crypto.py`**：纯 Python 实现的 AES-128-ECB + ZeroPadding，
  对应服务端 `pa_aes_encode()`。零依赖，避开 pycryptodome 的安装问题，
  已用 NIST FIPS-197 向量验证。
- **统一身份认证 SSO 登录**：`/sso/authorize` → SSO 表单 POST → 回调 `code`
  → `/oauth/query_user_info` 换认证。SSO 登录页没有验证码，可全自动。
- **认证后复核**：接口返回 `code:0` 不算成功，必须 `/auth/info` 查到 `online=true`，
  避免"接口说成功其实没通"。
- **代拨账号自动选择**：返回 `code=2/7` 时按配置或优先电信挑一个账号再认证。
- **命令行模式**：`--daemon` / `--once` / `--status` / `--setup`，
  无界面常驻适合开机自启。
- **`tools/autostart.py`**：免提权开机自启，往启动文件夹放一个 VBS，
  用 `pythonw` 静默拉起 `main.py --daemon`。
- **网络白名单 / 代理检测 / WLAN 提示** 在 CLI 模式下也生效。

### 修复
- **虚拟网卡抢主链路**：机器上有 Radmin VPN 时，旧的 `uuid.getnode()` 和
  "连 114.114.114.114 看源地址"会抓到 `26.142.177.124` / `172.31.16.1`，
  拿这些 IP 去认证必然失败。改为读默认路由表按 **metric 最小** 匹配物理网卡
  （有线 25 vs Radmin 9257），并排除 `tap/tun/vEthernet/WSL` 等虚拟网卡。
- **`_run_subprocess` 解码非幂等**：同一结果对象被二次处理时 `str.decode`
  抛 `AttributeError`，导致 netsh 输出被静默丢弃、网络名返回空集。
  抽出 `_decode_output()`，已是 `str` 直接返回。

### 已知限制
- 账号有 **2 台设备上限**。认证日志证明 11 次"新设备上线"全部与旧设备下线
  同秒发生——所以被挤掉后必须重新认证，程序已能自动恢复（实测 5 秒内）。

### 发布前修复（2026-11-16，随 v3.0.0 一起发）
- **密码过期检测静默失效**（v3.0 引入的回归）：`core/network.py` 靠
  `"密码已过期" in message` 判断，但重写后的认证器从不产出这个字符串，
  于是密码过期后守护进程不停机，按 30 秒退避无限重试，日志只刷"可能账号
  或密码错误"。现在认证器统一产出 `Constants.PASSWORD_EXPIRED_MARK`，
  并把 SSO 过期提示页（此前被误判成"账号或密码错误"）单独识别。
- **打包脚本不可用**：`build_exe.py` 硬编码 `.venv`，仓库里没有该目录，
  直接 `exit(1)`。改为有 `.venv` 用 `.venv`、没有就用当前解释器，
  并补上 `pystray` / `Pillow` 依赖检查与 `pystray._win32` 隐藏导入。
- **GUI 测试抖动**：每个测试类各自 `Tk()` / `destroy()`，同一进程反复创建
  Tcl 解释器，Windows 上随机报 `TclError: Can't find a usable init.tcl`
  （每次随机挂 0~2 个与功能无关的用例）。改为会话级共享一个隐藏根窗口。
- **`test_append_log`**：`append_log()` 有 200ms 防抖，测试不跑事件循环就断言，
  永远读到空文本。测试改为让防抖回调真正执行。

## 2026-06-09

### 新增
- **密码过期检测**：CAS 返回修改密码页面时，提示"密码已过期（校园网每3个月需更换密码），请手动访问认证平台修改密码后重新登录"
- **重连服务密码过期处理**：密码过期时停止自动重试，登录成功后自动重置
- **WLAN 状态提示**：首页显示 WLAN 未连接/WLAN 已关闭的提示
- `WlanStatus` 枚举和 `get_wlan_status()` 方法

### 修复
- **自启动配置丢失**：`ConfigManager.__init__` 改为自动计算绝对路径，PyInstaller exe 使用 `sys.executable` 所在目录
- **设备名不同步**：`_update_status_ui()` 中新增异步更新 IP/MAC/设备名
- **代理提示文本**：去掉多余的"登录"二字

### 项目管理
- 建立 `.project/` 目录体系，迁移所有管理文件
- `AI必看.md`、`CLAUDE.md`、`RELEASE_NOTES.md` 等迁移至 `.project/`
- `.gitignore` 更新：`*.html`、`_*.py` 通配

## 2026-05-23

### v1.0 发布 — 10 项修复 + 3 项新功能

修复：启动白屏、保存卡死、首次登录慢、CMD闪现、Canvas不对齐、netsh乱码、网络名返回空、网络检测误判、托盘颜色固定、托盘模式无法重连

新增：网络白名单、登录页显示网名、登录进度反馈

## 2026-03-22

### 初始版本 v1.0.0 发布
