# 云终末地多账号自动登录轮换工具

在 Windows 上用本机 Edge（或 Chrome）自动完成下面这套循环：

> 打开 `cg.163.com` → 用账号密码登录 → 在站内启动《明日方舟：终末地》（官服）云游戏 → 等自动登录进入游戏 → 停留一段时间 → 退出游戏 → 换下一个账号 → 循环

支持**多个账号**、**定时开始**、**随时停止**、**随时跳过当前账号**。每个账号有独立的浏览器资料目录，登录态会保存，下次直接复用，不必每次输密码。

---

## 1. 运行环境

- Windows 10 / 11
- Python 3.10+（已在 3.13 上测试）
- Microsoft Edge（系统自带）或 Chrome
- Python 依赖：

```bash
pip install -r requirements.txt
```

`requirements.txt` 包含：

| 包 | 用途 |
| --- | --- |
| `playwright` | 驱动本机 Edge / Chrome 打开 cg.163.com（用系统里的浏览器，不需要另外下载 Chromium） |
| `rapidocr-onnxruntime` | 识别云游戏画面上的文字（「点击任意位置继续」「获得奖励」、活动弹窗、游戏主界面等），没有它也能跑，但进入游戏阶段会退化成按固定时间盲点 |

## 2. 配置账号

把 `accounts.example.json` 复制一份改名为 `accounts.json` 再编辑（数组，可以放多个账号）：

```bash
copy accounts.example.json accounts.json      # Windows 命令提示符
# 或 cp accounts.example.json accounts.json   # Git Bash / PowerShell
```

```json
[
  {
    "name": "账号A",
    "phone": "13800000000",
    "password": "你的密码",
    "enabled": true
  },
  {
    "name": "账号B",
    "phone": "13900000000",
    "password": "另一个密码",
    "enabled": true,
    "stay_seconds": 90
  }
]
```

| 字段 | 说明 |
| --- | --- |
| `name` | 显示名；日志、`status`、`--only` 用这个名字 |
| `phone` | 11 位手机号（网易云游戏登录用） |
| `password` | 登录密码 |
| `enabled` | 填 `false` 可临时停用这个账号 |
| `stay_seconds` | 可选；覆盖 `config.json` 的 `stay_seconds`，这个账号进入游戏后单独停留这么多秒 |
| `game_title` | 可选；这个账号启动哪个游戏（cg.163.com 搜索页里的完整标题），不填就用 `config.json` 的 `game_title`（默认官服）。B 服填 `明日方舟：终末地（B服）` |

例如某个账号要开《明日方舟：终末地（B服）》（搜索「终末地」结果列表靠下/右下方的「秒玩」卡片），在它自己的条目里加 `game_title` 就行，其它账号继续用默认的官服：

```json
{
  "name": "B服账号",
  "phone": "13700000000",
  "password": "你的密码",
  "enabled": true,
  "game_title": "明日方舟：终末地（B服）"
}
```

## 3. 配置（可选）

`config.json` 里不放心的项可以删掉用默认值，所有项都有默认值：

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `game_title` | `明日方舟：终末地（官服）` | 默认启动的游戏在 cg.163.com 搜索页里的完整标题（搜索「终末地」后第一个结果的标题）；账号里可用同名字段单独覆盖 |
| `stay_seconds` | `30` | 进入游戏后停留多少秒再退出换号 |
| `random_taps_min` / `random_taps_max` | `3` / `6` | 进入游戏后随机点击游戏画面的次数范围（每下之间随机等 1~5 秒） |
| `enter_timeout_seconds` | `900` | 点击启动后等待进入游戏（串流出现游戏画面）的最长秒数 |
| `loading_wait_seconds` | `240` | 检测到加载画面时，每轮等待多少秒后再点屏幕检查 |
| `loading_taps` | `3` | 每轮加载等待结束后点几次屏幕（用来推进「点击任意位置继续」等画面） |
| `login_timeout_seconds` | `240` | 提交登录后等待登录结果的最长时间 |
| `manual_timeout_seconds` | `300` | 出现滑块/验证码等需要人工处理时，最多等多少秒（`0` = 不等，直接判失败） |
| `rate_limit_cooldown_seconds` | `300` | 网易提示「操作频繁」后等多久重试登录（秒） |
| `login_rate_limit_retries` | `2` | 「操作频繁」时的重试次数 |
| `rate_limit_round_cooldown_seconds` | `900` | 一整轮里所有账号都被限流时，隔多久再开始下一轮（秒） |
| `headless` | `false` | `true` = 后台运行不显示窗口；**建议保持 `false`**，遇到验证码可以在窗口里手动点一下 |
| `browser_channel` | `msedge` | `msedge` / `chrome` / 留空（用 Playwright 自带 Chromium） |
| `viewport_width` / `viewport_height` | `1440` / `900` | 浏览器视口大小（OCR 点击坐标按视口比例换算，改了也能用） |
| `cycle_delay_seconds` | `5` | 两个账号之间的间隔秒数 |
| `retries_per_account` | `1` | 单个账号失败后的重试次数 |
| `loop_accounts` | `true` | 多轮重试开关：`true` = 本轮失败的账号在后续轮次继续尝试（已成功的账号下一轮跳过），最多 `max_cycles` 轮；`false` = 只跑一轮 |
| `max_cycles` | `4` | 最多执行几轮（所有账号都成功后提前结束） |
| `start_at` | `null` | 默认定时开始时间，如 `"23:30"` 或 `"2026-01-01 08:00"`；`null` 表示立即开始 |
| `stop_file` | `STOP` | 停止标志文件名 |
| `skip_file` | `SKIP` | 跳过当前账号的标志文件名 |

## 4. 使用

### 立即开始

```bash
python main.py run
```

或者双击 `run.bat`。

### 定时开始

```bash
python main.py run --at "23:30"              # 今天 23:30；如果已经过了就顺延到明天
python main.py run --at "2026-01-01 08:00"   # 指定日期时间
python main.py run --at "23:30" --once       # 到点后所有账号只跑一轮就退出
```

等待期间可以随时停止；到达时间后自动开始。

### 随时停止

任意一种都行：

- 在运行的窗口里按 `Ctrl+C`，或输入 `quit` 回车
- 另开一个终端执行 `python main.py stop`，或双击 `stop.bat`
- 在项目目录手动建一个名为 `STOP` 的空文件

1 秒内生效：如果正在游戏中，会先尝试退出云游戏会话，再关闭浏览器；状态写成 `stopped`。

### 随时跳过当前账号

某个账号卡住或暂时不想跑时，可以让它跳过、直接换下一个账号。任意一种都行：

- 在运行的**控制台窗口里输入 `skip` 后按回车**（输入 `quit` 回车 = 停止整个运行）
- 另开一个终端执行 `python main.py skip`，或双击 `skip.bat`
- 在项目目录手动建一个名为 `SKIP` 的空文件

被跳过的账号本次不计成功，日志和 `status` 里记为「用户手动跳过」；如果开着多轮（`loop_accounts`），下一轮还会再尝试它。跳过动作也会先尽量退出云游戏会话再换号。

### 查看状态

```bash
python main.py status
```

显示：是在等定时、正在跑哪个账号、进行到哪一步（打开页面 / 登录 / 启动 / 等待进入 / 停留 / 退出）、每个账号的成功失败次数。

### 常用参数

```bash
python main.py run --only 账号A 账号B      # 只跑指定账号（名字或手机号都可以）
python main.py run --stay 90               # 临时改进入游戏后的停留秒数
python main.py run --once                  # 所有账号只跑一轮
python main.py run --cycles 2              # 最多执行 2 轮（默认 4 轮；已成功的账号后续轮次跳过）
python main.py run --show                  # 显示浏览器窗口（覆盖 config 的 headless）
python main.py run --headless              # 后台运行（覆盖 config）
```

## 5. 每个账号执行什么

1. 用这个账号专属的浏览器目录打开 `https://cg.163.com/#/search?key=终末地`，关掉首页广告弹窗；
2. 检查登录态：`localStorage` 里有 `NCG-token` 就直接复用；没有就走登录：
   - 点该账号对应游戏卡片（默认《明日方舟：终末地（官服）》；填了 `game_title` 的账号就是对应版本，比如 B 服是《明日方舟：终末地（B服）》）的「秒玩」→ 弹出登录框
   - 填手机号 → 点「密码登录」→ 填密码 → 点「登录」
   - 首次登录会弹用户协议确认：点「同意」→ 再点一次「登录」
   - 等 `NCG-token` 出现（如果弹出滑块等安全验证，窗口里会提示，手动完成后自动继续）；
3. 登录成功后点「秒玩」启动云终末地（首次会弹「请选择服务器」，点「马上游玩」）；
4. 页面跳到 `run.html` 云游戏页面、串流视频开始播放后，关闭「云玩打卡」弹窗；
5. 用 OCR 看游戏画面自动点掉遮挡：
   - 「点击任意位置继续」→ 点画面中间
   - 加载画面（NOW LOADING / LOADING / 正在加载资源 / TIPS 加载提示等，OCR 误读也能模糊识别）→ 等 `loading_wait_seconds`（默认 240 秒）→ 点屏幕 `loading_taps`（默认 3）下 → 再检查，如此往复直到画面不再有 loading
   - 「获得奖励」→ 点底部确认 ✓
   - 「限时签到 / 馈赠活动」等游戏内活动弹窗 → 有「一键领取 / 领取」先点它，再点右上角 × 关闭
   - 出现游戏主界面（画面文字稳定，且隔几秒复核一帧确认不是加载页）→ 认为已进入游戏；如果画面持续变化且无 loading 特征，也判定已进入
6. 在游戏画面内随机位置点击若干下（默认随机 3~6 下，每下之间随机等 1~5 秒；点击位置在 x 15%–85%、y 15%–78%，避开顶/底状态条和边缘按钮）；随机点击完成后，再找画面上出现的「一键领取 / 领取」按钮点掉（最多连点 3 个）；
7. 停留 `stay_seconds` 秒（默认 30 秒；或这个账号自己的 `stay_seconds`）；
8. 按 `Esc` 唤出云游戏菜单 → 点「退出游戏」→ 「直接退出」（如果随机点击打开了游戏内面板，会多按几次 `Esc`）；
9. 关闭这个账号的浏览器 → 等 `cycle_delay_seconds` → 换下一个账号。

说明：

- 每个账号在 `profiles/<账号>/` 下有独立的浏览器资料目录，互不干扰；登录态也保存在里面。
- 想让某个账号重新登录，删掉 `profiles/` 下它对应的目录即可（下次运行会重新走登录流程）。
- 如果进入游戏后画面文字实在识别不出来，超过 `enter_timeout_seconds` 会算这个账号本轮失败并换下一个，截图会留在 `logs/screens/<账号>/` 方便排查。

## 6. 日志与文件

| 路径 | 内容 |
| --- | --- |
| `logs/run-*.log` | 每次运行的完整日志（按启动时间命名） |
| `logs/screens/<账号>/` | 进入游戏每一步的截图、出错截图、OCR 用的临时图 |
| `state/status.json` | 当前状态（`python main.py status` 读的就是它） |
| `profiles/<账号>/` | 各账号的浏览器资料（登录态、Cookie） |

## 7. 项目结构

```text
autologin/
├─ main.py                  命令行入口（run / skip / stop / status）
├─ config.json              配置（可不改，都有默认值）
├─ accounts.example.json    账号模板（复制为 accounts.json 再填）
├─ accounts.json            真实账号（已在 .gitignore 中，不会被提交）
├─ requirements.txt         Python 依赖
├─ run.bat / stop.bat / skip.bat   双击运行 / 双击停止 / 双击跳过当前账号
├─ README.md
└─ autologin/
   ├─ config.py             配置与账号加载
   ├─ flow.py               单账号流程：登录 → 启动 → 进入 → 停留 → 退出
   ├─ runner.py             多账号轮换、定时开始、随时停止、随时跳过
   ├─ screen.py             RapidOCR 画面文字识别
   ├─ state.py              state/status.json 读写
   └─ logging_setup.py      日志（控制台 + logs/run-*.log）
```

以下内容只在本机、不会被 git 跟踪：`accounts.json`、`profiles/`（登录态）、`logs/`、`state/`、`STOP`、`.workbuddy/`、`MaaEnd-2/`（本地参考用的第三方仓库）。

## 8. 常见问题

**Q：出现滑块 / 短信验证码怎么办？**
保持 `headless: false`（默认）。浏览器窗口会停在验证界面，终端日志会提示「请在浏览器窗口中手动完成」；在窗口里点完验证，程序会自动继续。如果等超过 `manual_timeout_seconds` 会判失败。
短信验证码（万一是要手机验证码而不是密码）无法自动处理，会跳过这个账号并在日志里写明。

**Q：日志里提示「操作频繁，请稍后再试」？**
这是网易云游戏对「密码登录」前置检查接口的频率限制（按出口 IP，短时间内多次调用会触发，恢复常常要等约 1 小时 / 整点）。程序会自动按 `rate_limit_cooldown_seconds` 等一轮再试；仍被限流会跳过这个账号继续下一个，整轮都失败时会再等 `rate_limit_round_cooldown_seconds` 后重来。
已登录过的账号会复用 `profiles/` 里的登录态，不会再调这个接口。**大批量首次登录多个新账号时容易触发，建议第一次先让每个账号登录成功一遍。**

**Q：想后台运行 / 不显示窗口？**
`config.json` 里设 `"headless": true` 或命令加 `--headless`。但这样遇到验证码无法人工处理会直接判失败。

**Q：怎么让某个账号多停留一会？**
在 `accounts.json` 里给那个账号加 `"stay_seconds": 120`。

**Q：进入游戏后停留时间是做什么的？**
就是你要求的「进入游戏后再停留固定时长」：进入游戏主界面后开始计时，到时间就退出换号。

## 9. 注意事项

- 请只用于你本人有权使用的账号；频繁登录或异常操作可能触发网易云游戏的风控（验证码、限流等）。
- 工具只是把页面上的手动操作自动化，不会绕过登录验证、实名认证或付费。云游戏按平台规则消耗免费时长/排队。
- 本机需要能正常访问 `cg.163.com`，并且装了 Microsoft Edge 或 Chrome。
- 不要同时开两个本工具实例操作同一批账号。
- `accounts.json` 里是明文密码，注意不要把这个文件分享给别人；`profiles/` 里有登录态，同理。

## 10. 免责声明

本项目仅供学习自动化技术、以及管理本人账号使用。使用本项目即表示你确认：你对自己填入的每个账号都有合法使用权，并自行承担因使用本工具产生的一切后果（包括但不限于账号风控、限流、云游戏时长消耗等）。作者不对因使用本工具造成的任何损失负责。

## 11. 许可证

[MIT License](LICENSE) © 2027 XFF-ayaka

## 附：参考

- 思路参考了同类的《明日方舟：终末地》自动化项目 MaaEnd（工作区里的 `MaaEnd-2/` 是它的源码，仅作本地参考，不在本仓库内，见 `.gitignore`）：例如每个账号各自保存登录态、识别官网页面「开始游戏 / 排队 / 启动中」等状态。
- 本工具不依赖 MaaEnd 的构建产物，独立使用 Python + Playwright + RapidOCR 实现。
