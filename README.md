# AI-Kit

> 用 AI 驱动的实用小工具集合，让重复性工作自动化。

## 功能模块

### 01-7x24h 实时财经快讯

基于 **PyQt6** 的桌面悬浮窗应用，实时抓取新浪财经 7x24 滚动新闻。

- 主窗口：标题栏「新浪快讯」（仅焦点切换 / 搜索 / 立即抓取 / 迷你模式 / 设置 / 关闭）+ 完整更新时间状态 + 虚拟滚动列表 + 「加载更早快讯」按钮条 + 状态栏
- 迷你窗：右下角细长悬浮条，一次只看一条快讯，可一键切到**实盘盯盘**视图；无快讯空态下可直接点击提示文字或右键菜单返回正常模式（9 个品种实时报价 + 折线图，首项为伦敦金现货 `hf_XAU`「伦敦金」，美元/盎司，替代原 COMEX 黄金期货；横向滚动条及其上下容差区专用于滚动，按下并拖动不会带动迷你窗移动）
- **实盘折线详情与停滞提示**：点击任一品种的迷你折线图可在鼠标处弹出紧凑无图标、无关闭按钮的详细图表浮层（价格轴/时间轴、基线、区间高低、悬停点位（十字线滑动时右上角价格与涨跌幅同步显示选中点位数值，离开绘图区恢复最新价）、随新报价实时刷新；窗口固定不动，图表内滚轮放大/缩小（以光标为锚点，放大后即可拖动）、按住图表只在内部左右平移查看历史点位，鼠标移出仅收起详情浮层并返回原来的视图，不关闭迷你窗或主窗口；详情浮层打开时迷你窗的拖窗轮询让位，操作详情图不会带动底层迷你窗）；超过阈值（默认 `max(30s, 3×行情间隔)`）未拿到新报价时，折线转为警告色虚线并标注「停滞」与最后更新时间，新报价到达自动恢复
- **标签展示、多选筛选与焦点筛选**：卡片头部与迷你窗时间行展示上游标签徽章（「焦点」琥珀色高亮）；正常模式卡片列表最顶部提供**标签多选筛选胶囊条**（标签从已加载快讯汇总、按数量降序并在胶囊上显示该标签条数，单行大胶囊可拖动横向滚动条或用滚轮左右移动浏览；点选多个标签按并集仅显示命中对应标签的快讯，点「全部」清空筛选；新快讯出现的新标签及数量变化会实时同步），与焦点筛选叠加生效；默认**只显示焦点快讯**（依据 `tag` 中的「焦点」，上游 `top_value` / `is_focus` 实测恒为 0），可一键切到全部
- 焦点筛选开关：标题栏按钮、迷你窗按钮栏、右键菜单、托盘菜单、设置窗口均可切换，状态自动保存
- 迷你窗位置序号按时间正序编号：最新显示 `N/N`（最大），最旧显示 `1/N`；悬停上下翻页按钮可长按持续连翻
- 迷你窗**顶部一行右侧**悬停浮出「放大（回到正常模式）」与「× 关闭」两个图标（关闭后点托盘图标可重新唤出，也可右键「隐藏悬浮窗」）
- **手动加载更早（需到最后才触发，绝不自动请求）**：
  - 主窗口：滚动到列表最后时，底部整条「加载更早快讯」才出现并可点；未到最后整条隐藏；点击或右键触发后加载中显示「正在加载…」，到达上游最早分页后显示「已到最早快讯」并禁用
  - 迷你模式：底部不再放「更早」按钮；`▲` 本地有更早时正常翻页，翻到**最旧一条**后 `▲` 仍保持可点，再点一次弹出确认框「是否加载更早的快讯？」，选「是」才拉取下一页并跳到新加载的第一条，选「否」停在原位；上游已到最早分页时最旧处 `▲` 禁用；右键「加载更早快讯」同样先确认
  - 主窗口与迷你窗加载到的更早历史互相去重合并；上游历史分页上限约最近 900 条（约 `totalPage` 页）
- 平时按设置透明度淡化，**仅当鼠标悬停在窗口上时**完全不透明（窗口透明度 + 纯色底板双重保证）；鼠标一旦离开即进入透明，焦点不影响透明度；不强制置顶
- 文字与拖动分离：点在正文实际字符上只选字/复制（`Ctrl+A` / `Ctrl+C` 高亮复制），正文空白、时间行、按钮栏空白处按下即可拖动窗口
- 全局热键 `Shift+Space` 显隐；系统托盘驻留；`Ctrl+F` 即时搜索
- 列表**虚拟化**：历史保留条数跟随设置「历史保留条数」（默认 1000，可调至 2000 等更大值，主窗口与迷你窗一致），但同时只渲染十几个控件，滚动不卡
- 状态栏显示连接状态、上次更新时间、新增条数、总数与未读数；**断网会明确提示原因**，不再静默显示"暂无新闻"
- 新快讯从顶部插入时**保持当前阅读位置不跳**
- 每轮默认拉取最新 **50** 条防密集时段漏快讯；更早分页**仅由用户点击触发**（主窗口底部按钮或右键菜单，不随滚动自动加载），后台分页拉取（约 900 条可回溯），去重追加在尾部、不标未读、不跳动当前阅读位置
- 网络层带连接复用、自动重试与指数退避；代理返回异常状态码时自动降级直连；连续失败时自动拉长轮询间隔
- ⚠️ **额外依赖**：`PyQt6`、`keyboard`（见下方依赖说明）
- ⚠️ **平台限制**：`keyboard` 在 macOS 上需要辅助功能权限；Windows 上某些安全软件可能拦截全局热键（被拦截时应用仍可正常启动，只是没有全局热键，状态栏会提示）

**快捷键**

| 按键 | 作用 |
|------|------|
| `Shift+Space` | 全局显示 / 隐藏（可在 `xinlang_news_fetcher.py` 顶部修改） |
| `Ctrl+F` | 打开 / 关闭搜索（输入即搜，回车跳下一个命中） |
| `Ctrl+Shift+F` | 切换「仅焦点快讯 / 全部快讯」（默认仅焦点） |
| `Ctrl+R` | 立即抓取一次 |
| `Ctrl+M` | 进入 / 退出迷你模式 |
| `Ctrl+A` / `Ctrl+C` | 迷你窗全选正文 / 复制选中文字 |
| `Ctrl+,` | 打开设置 |
| `↑` `↓` `PgUp` `PgDn` `Home` `End` | 列表滚动（迷你窗内 `↑`/`↓` 为翻页） |
| `Esc` | 关闭搜索条 |

**本地打包**（仓库中**不包含** `dist/` 构建产物）

```bash
pip install pyinstaller
cd 01-7x24h
pyinstaller XinlangNews.spec
# 产物：01-7x24h/dist/XinlangNews.exe
```

**运行冒烟测试**（完全离线，使用假客户端）

```bash
cd 01-7x24h
python gui_smoke_test.py
```

### 02-Job-Tool 工作评估系统

- **Coze 审核工作流** — 基于 Coze 工作流的自动化内容审核流水线，内置递归 JSON 解析工具（`A_coze_workflow.py`）
- **职位评估 Prompt** — 职位评估提示词模板（`B_prompt_职位评估.md`）
- **Career Agent** — 基于 Coze Agent 的职业规划助手（`C-Agent/`），含 DeepSeek 版本

### 03-Home-Debt 家债管理系统

- 基于 **Vue 3 + Vue Router** 的家债可视化工具，展示当期与往期家债
- 自动按到期日划分当期/往期，计算出资人当前应收本息
- 移动端友好，支持左右滑动切换标签
- 📁 **源码**：`03-Home-Debt/source/`（完整 Vue 项目源码，含 router、views、data）
- 🌐 **在线访问**：https://splendidzheng1.github.io/AI-Kit/03-Home-Debt/

### 04-Leet-Code LeetCode 题解

- LeetCode 算法题解答归档，共 36 题（35 道 TypeScript + 1 道 C++）
- 涵盖树、链表、数组、字符串、动态规划、贪心、图/BFS 等常见题型
- 文件命名格式：`题号.题目名称.语言后缀`（如 `2.两数相加.ts`、`3275.第-k-近障碍物查询.cpp`）

### 05-WeChat-Auto 微信单删检测 / 按名单清理

- 基于 **uiautomator2** 的安卓微信自动化工具（原项目代号 `B-UiAutomation`）
- 用 ¥0.01 转账探测找出疑似单删好友（不输入支付密码），并可按名单批量删除
- 三种模式：`smoke`（连接自检）、`scan`（转账探测生成名单）、`purge`（按名单删除）、`clear`（清空记录）
- ⚠️ **平台限制**：需 Windows + Python 3.10+ + USB 调试的安卓手机；操作涉及真实微信界面与好友关系，请自担风控与误删风险
- ⚠️ **隐私**：`data/`（单删名单、删除结果等）与 `screenshots/` 含个人数据，已加入 `.gitignore` 绝不入库

---

## 快速开始

### 1. 克隆仓库

```bash
git clone https://github.com/splendidzheng1/AI-Kit.git
cd AI-Kit
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 运行工具

**财经快讯监控**

```bash
python 01-7x24h/xinlang_news_fetcher.py
```

**Coze 审核工作流**

```bash
# 先设置环境变量
export COZE_API_TOKEN="your_coze_api_token"
python 02-Job-Tool/A_coze_workflow.py
```

**Career Agent**

```bash
cd 02-Job-Tool/C-Agent
cp .env.example .env   # 填入自己的 API Key
pip install -r requirements.txt
python Agent_Career.py
```

**家债管理系统**

```bash
# 在线访问（构建产物已部署到 GitHub Pages）
# https://splendidzheng1.github.io/AI-Kit/03-Home-Debt/

# 本地开发 / 修改源码：
cd 03-Home-Debt/source
npm install
npm run dev      # 启动开发服务器
npm run build    # 构建到 source/dist，再覆盖到 03-Home-Debt/ 根目录
```

---

## 技术栈

| 类别 | 技术 |
|------|------|
| 后端/脚本 | Python 3.10+ |
| HTTP 请求 | requests（Session + urllib3 Retry） |
| AI 平台 | Coze (cozepy)、OpenAI 兼容接口 |
| 前端可视化 | Vue 3, ECharts 5 |
| 桌面 GUI | PyQt6 |
| 移动端自动化 | uiautomator2, adbutils |
| 算法题解 | TypeScript, C++ |

---

## 项目结构

```
AI-Kit/
├── 01-7x24h/                     # 实时财经快讯（入口 + app/ 包）
│   ├── xinlang_news_fetcher.py   # 入口与兼容门面
│   ├── gui_smoke_test.py         # 冒烟测试（离线）
│   ├── XinlangNews.spec          # PyInstaller 打包配置
│   └── app/
│       ├── theme.py              # 设计令牌 + 全局样式表
│       ├── config.py             # 配置读写与边界校验
│       ├── logging_setup.py      # 滚动日志
│       ├── models.py             # 新闻 / 行情解析（纯函数）
│       ├── net.py                # HTTP 层（连接复用 / 重试 / 退避）
│       ├── workers.py            # 后台抓取线程
│       ├── icons.py              # QPainter 矢量图标
│       ├── widgets/              # 卡片、虚拟列表、标题栏、状态栏
│       └── windows/              # 主窗口 / 迷你窗 / 设置对话框
├── 02-Job-Tool/                  # Coze 审核工作流 + Career Agent
│   ├── A_coze_workflow.py
│   ├── B_prompt_职位评估.md
│   └── C-Agent/
│       ├── Agent_Career.py
│       ├── Agent_Career_Deepseek.py
│       ├── career_input_template.json
│       └── requirements.txt
├── 03-Home-Debt/                 # 家债管理系统
│   ├── index.html                # 构建产物（Pages 访问入口）
│   ├── assets/                   # 构建产物（JS/CSS）
│   └── source/                   # 完整 Vue 3 源码
├── 04-Leet-Code/                 # LeetCode 题解归档（36 题，TS/C++）
├── 05-WeChat-Auto/               # 微信单删检测 / 按名单清理
│   ├── main.py                   # 入口：smoke / scan / purge / clear
│   ├── detector.py               # 转账探测单删逻辑
│   ├── device.py                 # 设备/控件操作封装
│   └── requirements.txt
├── requirements.txt
└── README.md
```

---

## 注意事项

- `COZE_API_TOKEN` 等密钥请通过环境变量传入，**切勿硬编码到代码中**
- 财经快讯脚本仅供个人学习与研究使用，请遵守相关平台的服务条款
- 01-7x24h 运行日志写入 `%LOCALAPPDATA%\AI-Kit\XinlangNews\logs\app.log`（滚动 1MB × 3），排查问题时可查看

## License

[MIT](LICENSE)
