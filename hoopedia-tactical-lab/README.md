# Hoopedia Tactical Lab

**本地优先、商业许可友好的篮球比赛视频战术重建与分析工作台**  
*(Independent Basketball Video Reconstruction, 2D Animated Tactical Board & Layered Tactical Analytics Workstation — Standalone folder isolated from Hoopedia web & production DB)*

> **当前里程碑（已合并至独立目录 `hoopedia-tactical-lab/`）**：
> - **Layer 1（NBA 转播视频 → 零漂移二维动态战术板）已完成并通过 4 座不同配色 NBA 球馆实战验证**（Chase Center 黄、Crypto.com Arena 紫、Madison Square Garden 蓝、TD Garden 绿拼接木地板）：多球馆油漆区+同色底线白线切割自动标定、8 自由度投影 SIFT + 双向 smoothstep 全场快攻甩镜追踪、时空遮挡插补、观众/裁判过滤、严格 `≤5v5` 控员与防串队名单 OCR 绑定。
> - **Layer 2（篮球基础动作识别 + 结构化动作序列）已完成并通过多球馆验证**：投篮飞行锁定（防旁观者劫持）、贴筐扣篮/上篮触发、纯运动学垂直盖帽识别、低于篮筐平面传球剔除、运球防噪防劫持锁、独立出手方式/出手区域解耦、同节延迟比分牌前瞻 + 篮网下落确认、时间顺序结构化动作序列 `ActionStep`（持球/传球/手递手/突破/空切/投篮/扣篮/盖帽/篮板/抢断），自动化回归测试 **40 / 40 全部通过**。
> - **出手人未知**。重新分析集锦后，在“回合动作”点击该标签可跳到出手附近。系统用篮圈作参照，从原始篮球检测中寻找从手边升起、再向篮圈下降的弧线。球在篮圈上停留时，也可用前面的接近动作校正过晚的出手时间。时间取自采样帧。缺少可靠射手轨迹时保留未知，不能据此给球员记出手或区分两分、三分。最近防守距离要求同一帧有射手及五名防守人的实测位置，仍受投影误差影响。
> - **NBA 比赛联动**：[导入 Hoopedia 比赛包、自动切分集锦、按换人重建阵容、运行本地批处理](docs/NBA_INTEGRATION.md)。另见[三场真实比赛验证与局限](docs/NBA_VALIDATION.md)。读取主站缓存通过独立导出命令完成，工作台不直连线上数据库。
> - **集锦遮挡复检**：使用原生篮球检测器重新处理横屏集锦后，在工作台展开“放大复检找到的篮球”，点击时间可在原片查看青色圆圈。T 代表本片段内的轨迹编号。球员位置须有前后观测和服饰证据，补回的位置只用于回放。球的复检在动作识别之后进行，保留已识别的投篮和传球。诊断项 `crop_inferences` 记录额外推理次数，`crop_player_positions` 和 `crop_ball_observations` 记录新增的观测数。复检复用当前检测器，会增加本机计算量，无须定时任务或额外服务。
> - **持球掩护复盘**：[核对持球人、掩护人及两名防守人的动作，查看真实集锦与历史追踪数据的测试结果](docs/SCREEN_READS.md)。

---

## 核心能力总览

1. **真实视频 → 球场 Homography 标定 → 实时同步二维动态战术板（最高优先级）**
   - 支持上传 `MP4 / MOV / MKV / WebM / AVI`，通过 `FFprobe` 自动解析分辨率、FPS、变帧率 (VFR)、编码器、总帧数与 PTS，并自动生成 H.264 浏览器可精准 seek 的代理视频。
   - 严格基于真实检测、ByteTrack + Kalman + 外观 Re-ID 追踪、球场 Homography 标定（使用检测框底部中心双脚接地点，而非框中心）驱动二维动态战术板，绝不使用预设动画冒充识别结果，绝不为未标定或画面外球员虚构坐标。
   - **单一视频主时钟同步**：二维战术板 Canvas 通过 `requestAnimationFrame` 直接读取 HTML5 `<video>.currentTime` 插值渲染，零双定时器漂移。
   - **手动与自动球场标定**：提供左右分屏手动标定界面（4+ 不共线点、可拖动微调、实时重投影误差 px/ft、标准 NBA/FIBA 球场线条实时反投影叠加到原视频画面），以及基于球场木纹与线条的自动标定尝试 + 镜头运动补偿（ORB + RANSAC）。修改球场标定后自动重算二维坐标与下游战术规则，无需重新检测视频。
2. **球队分类、多帧球衣 OCR 与无重检身份修正**
   - 基于上衣区域 CIELAB/HSV 聚类的球队颜色分类 + 裁判/场外观众过滤。
   - 集成 **RapidOCR (`rapidocr-onnxruntime`, Apache-2.0)** 多帧投票球衣号码识别 + 比赛名单匹配（支持手动、JSON 与 CSV 导入）。无法确认时明确展示匿名标签（如 `Blue #A1`），绝不靠跑位猜测真实姓名。
   - 点击任意球员即可绑定真实姓名/号码/球队（无需重跑视频检测），并支持轨迹合并、拆分与 ID 交换修复。
3. **手动战术编辑器（人工修正与原始检测严格分离）**
   - 支持暂停拖动球员/篮球修正坐标、新增/删除目标、绘制跑位箭头/传球箭头、标记掩护、圈出防守漏洞、添加文字注释，以及数据库级 Undo/Redo。
   - 播放条下方的「回合动作」会列出时间和球员。点击动作可暂停并定位到对应画面，同时高亮相关球员。纯战术板模式沿用同一视频时钟。
   - 「攻防配合复盘」将有连续持球、传球和出手证据的动作按球员轨迹串联。支持持球掩护后分球、回传掩护人、持球人直接出手、突破分球、手递手、连续转移和接球投篮。点击角色定位或循环播放整次配合。「回合动作与配合 JSON」可导出角色、姓名、时间、关联动作和距离。
   - 防守距离基于同帧可见球员的场上位置。只有同一名防守人在传球和出手两个时点都稳定地离投手最近时，才会同时列出这两个距离。它们不能单独证明换防、漏防或投篮干扰。
   - 对同一回合重新检测时，系统只对双向重合充分、唯一且球队一致的轨迹保留原 ID 与已确认姓名。匹配失败时，处理结果提示需重新核对的球员。拆分、合并、交换轨迹会同步调整持球、传接球、出手和位置修正，并重新计算本地战术。
   - 在工作台顶部逐回合设置进攻方和方向。任一项选回「待确认」即可解除对应的人工指定，下次处理视频时重新推断。短片、遮挡或跑动不足时，防守阵型可能显示为未知。
   - 拖动、增删球员、修改球的位置或进攻设置后，系统自动在本地重算战术。已审核回合需要重新审核才能计入正式效率统计。单纯绘图不影响审核状态。修改后若要获得新的 Gemini 二审结果，需手动发起。
   - 默认导出修正后的轨迹（`parquet`），另可选择原始轨迹（`raw_parquet`）。`scripts/possession_eval.py` 评分时跳过战术板上的位置和增删修正。
4. **纯本地自研战术解读引擎（零 LLM 离线运行 + 可选 Gemini 二审）**
   - **事件图谱复合规则引擎 + 教练级 NLG 战报（零 API 费用，离线可用）**：基于可配置阈值（`taxonomy/tactical_rules.json`）识别进攻 5 层（阵型 / 体系含 Chicago、Zoom、Pistol、Split、Stagger、Hammer、Spain P&R、Horns Action、Triangle Candidate / 无球掩护 Pin Down·Flare·Back·Cross Screen·Extra Pass·High-Low / Synergy 兼容终结推断 / 出手方式与区域）、防守 5 层（多帧人盯人 vs 联防 vs Box-and-One / 阵型 / 独立分离的绕掩护 `Over/Under` 与挡拆策略 `Drop/Switch/Hedge/Blitz` / 协防轮转含 `Tag the Roller`·`Closeout`·`X-Out Rotation` / 防守失误评估）及球员时序战术角色，直接输出带精确时间戳的分步教练复盘、关键优势来源与针对性攻防调整建议。
   - **本地可训练轻量时空 ML 模型（`local_tactical_ml.py`，scikit-learn BSD-3-Clause）**：自动从 `tracks/*.parquet` 提取 48 维可解释时空几何特征（空间凸包面积、多帧对位稳定度、挡拆纵深差、协防收缩距离等），支持基于人工审核回合一键在本地 CPU 执行分层交叉验证训练与概率校准（Platt/Sigmoid，N≥24），模型越用越准且 100% 本地闭环。
   - **可选 Google Gemini 多模态分析（`google-genai` 官方 SDK）**：默认作为次级可选二审工具，不配置 Key 也能完整运行全部核心流程。未配置 Key 时诚实提示未配置，绝不生成虚假模拟 AI 分析。
   - **Human-in-the-Loop 人工审核**：所有人工修正与审核保存为独立版本，支持追溯与未来模型优化导出。
5. **战术数据库、样本偏差防护与多格式导出**
   - 完整 23 张 SQLAlchemy 数据表（本地 SQLite + 高频轨迹 Parquet；通过 `DATABASE_URL` 一键切换 PostgreSQL），预留 NBA `player_id / team_id / game_id` 与防数据泄漏时间戳（`earliest_prediction_available_at`）。
   - **严格样本偏差隔离**：自动排除重复回放（`is_replay=True`）；集锦（`HIGHLIGHTS`）样本强制展示选择偏差警告，禁止输出正式 PPP / 赛季使用率；仅完整连续比赛且经人工审核的样本可进入正式效率统计。
   - 支持导出：**二维战术板 MP4**、**原视频+战术板左右对比 MP4**、**PNG 截图**、**单回合/整场 JSON**、**坐标 CSV**、**统计 CSV**、**轨迹 Parquet** 与 **Markdown 报告**。

---

## 项目目录结构

```text
hoopedia-tactical-lab/
├── start.sh                       # 一键启动脚本 (dev 双端口或 single 单服务)
├── .env.example                   # 环境变量配置模板（API Key 仅保留在后端）
├── backend/
│   ├── requirements.txt           # 全商业友好依赖清单 (MIT / Apache-2.0 / BSD)
│   └── app/
│       ├── config.py              # 配置管理与硬件加速检测 (CUDA / Apple MPS / CPU)
│       ├── database.py            # SQLAlchemy 2.0 引擎 (SQLite WAL / PostgreSQL)
│       ├── models.py              # 全部 23 张领域数据表
│       ├── schemas.py             # Pydantic 请求与响应模型
│       ├── main.py                # FastAPI 应用与 SPA 静态托管
│       ├── pipeline/              # 独立模块化处理管线
│       │   ├── base.py            # 阶段进度、缓存、取消与模型版本记录
│       │   ├── video_ingest.py    # FFprobe 解析、VFR 检测、安全 FFmpeg 代理转码
│       │   ├── scene_detector.py  # HUD 遮罩镜头切分、比分牌/比赛时间 OCR、回放去重
│       │   ├── court_calibration.py # NBA/FIBA 几何、RF-DETR 关键点 ONNX 标定器、HUD 遮罩自动标定与相机补偿
│       │   ├── detector.py        # DEIM-M-640 & YOLOX-S-800 篮球 10 类 ONNX (Apache-2.0) + COCO/OpenCV 回退
│       │   ├── tracker.py         # ByteTrack + 8维 Kalman + HSV Re-ID + Savitzky-Golay 平滑
│       │   ├── team_classifier.py # 上衣 CIELAB 聚类 + 裁判/场外过滤
│       │   ├── ocr_identity.py    # RapidOCR 多帧球衣号码投票与名单匹配
│       │   ├── ball_tracker.py    # 篮球追踪、持球/传球/投篮状态机（空中估算标记）
│       │   ├── tactical_rules.py  # 可配置 5 层攻防规则引擎与球员角色推断
│       │   ├── gemini_service.py  # 官方 google-genai 多模态服务 + 预算/缓存控制
│       │   ├── orchestrator.py    # 管线调度、单阶段重跑、标定重投影不重检
│       │   ├── exporter.py        # 2D MP4 / 左右对比 MP4 / PNG / JSON / CSV / Parquet 导出
│       │   ├── analytics.py       # Team DNA、Player Profile、回合库检索与偏差防护
│       │   └── evaluation.py      # Section 25 量化验证指标 (mAP/IDF1/HOTA/p95/Macro-F1/Sync)
│       └── routers/               # 7 个模块化 REST API 路由
├── frontend/                      # React + TypeScript + Vite + Tailwind + Canvas 2D + Zustand + Recharts
│   └── src/
│       ├── components/
│       │   ├── TacticalBoardCanvas.tsx  # 60fps 视频时钟同步二维战术板 + 13种 Overlay + 手动编辑器
│       │   ├── CalibrationModal.tsx     # 左右分屏手动标定 + 实时球场线条反投影
│       │   └── UploadVideoModal.tsx     # 上传、来源偏差分类、球队配色与名单导入
│       └── pages/
│           ├── DashboardPage.tsx        # 仪表盘
│           ├── WorkspacePage.tsx        # 视频分析主工作台
│           ├── LibraryPage.tsx          # 回合战术库
│           ├── TeamDnaPage.tsx          # 球队战术 DNA
│           └── PlayerProfilePage.tsx    # 球员战术画像
├── taxonomy/
│   ├── tactical_taxonomy.json     # 完整中英文分层战术分类定义
│   └── tactical_rules.json        # 可配置几何/速度/时长阈值库
├── schemas/
│   └── tactical_analysis.schema.json    # 严格结构化输出 JSON Schema
├── prompts/
│   └── gemini_system_prompt.md    # Gemini 多模态战术分析师系统提示词
├── docs/
│   ├── API.md                     # REST API 与 Hoopedia 集成契约
│   ├── MODEL_LICENSES.md          # 代码、模型权重与数据商业许可证审计
│   └── COST_ESTIMATES.md          # 各阶段运行成本预估与零成本替代方案
├── scripts/
│   ├── init_db.py                 # 数据库初始化脚本
│   ├── download_models.py         # Apache-2.0 篮球专用 DEIM-M-640 / YOLOX-S-800 ONNX 下载器
│   ├── colab_train_court_keypoints.ipynb # 免费 Colab T4 训练 Apache-2.0 RF-DETR 球场关键点 ONNX 笔记本
│   └── generate_demo_video.py     # 含精确真值标定的 Horns 挡拆演示视频生成器
└── tests/                         # 端到端自动化测试套件
```

---

## 快速启动

### 1. 环境准备（首次安装）

要求：Python 3.11+（推荐 3.12）、Node.js 18+、`ffmpeg` 与 `ffprobe`。

```bash
cd hoopedia-tactical-lab

# 1) 创建 Python 虚拟环境并安装后端依赖
uv venv --python 3.12 backend/.venv
uv pip install --python backend/.venv/bin/python -r backend/requirements.txt

# 2) 下载商业友好的篮球专用 ONNX 权重 (DEIM-M-640 + YOLOX-S-800, Apache-2.0 / CC BY 4.0)
backend/.venv/bin/python scripts/download_models.py --variant basketball

# 3) 安装前端依赖
npm --prefix frontend install

# 4) 初始化数据库与配置文件
cp .env.example .env
backend/.venv/bin/python scripts/init_db.py
```

### 2. 一键启动

```bash
# 开发模式（后端 :8010 + 前端热重载 :5175）
./start.sh

# 或单服务生产构建模式（访问 http://127.0.0.1:8010）
./start.sh single
```

### 3. 运行自动化测试

```bash
backend/.venv/bin/pytest -v tests/
```

### 4. 用真实回合评测动作识别

在工作台处理视频后，可选离线标注页或表格。由人先看原片，不看预测，不能把模型结果填成标准答案。按整场比赛留出未参与开发的测试集，覆盖投失、失误和防守成功的回合。集锦只代表剪辑选中的片段。

#### 离线标注页

本地准备一份 `clips.json`。每段有唯一编号，`video` 对应工作台的视频名，`source` 为本地原片路径，可相对清单所在目录填写。起止时间用原片秒数，开始计入、结束不计入。

```json
[{"id":"P01","video":"game.mp4","source":"game.mp4","start":31.2,"end":43.8}]
```

```bash
# 使用本机 FFmpeg 生成静音视频和标注页面
backend/.venv/bin/python scripts/clip_review.py clips.json review.zip

# 在已处理这些原片的工作台保存本轮预测，单独保管
backend/.venv/bin/python scripts/possession_eval.py freeze clips.json baseline.json

# 评测页面导出的人工标注
backend/.venv/bin/python scripts/possession_eval.py score hoopedia-labels.json --baseline baseline.json
```

完整解压后用浏览器打开 `index.html`，空格播放或暂停，左右键在 24 fps 副本上逐帧移动。记录时自动换算到原视频时间。可导出 JSON 并在同一批次导入继续。不要依赖浏览器缓存保存唯一副本。导入备份会替换当前批次的进度。

- 只勾选本段确实核对完整的动作类别。确认没有抢断也要勾选抢断，才能惩罚误报。不确定是否发生的类别不勾选。补记、改动或删除后要重新确认。
- 有球掩护记持球人经过掩护人的时刻。分开填掩护人和持球人的号码，号码看不清就留空。无球掩护不在这项统计内。
- 不传 `--baseline` 则读取当前工作台数据库。快照会核对编号、视频名和时间范围。用同一份标注对比版本时请另存每次报告，避免同名覆盖。
- 打分时从未应用战术板修订的轨迹重新计算有球掩护，按接触时间匹配，排除混合了无球掩护的普通 `screen` 叠加事件。报告列出动作检出、两个角色的正确率和各时刻可用的位置。缺少实测位置不能证明没有防守人。
- 本工具只在本地工作。原片、标注、预测快照和导出文件都请保存在公开仓库外。

#### 表格标注

```bash
backend/.venv/bin/python scripts/possession_eval.py template labels.xlsx --possessions 100
backend/.venv/bin/python scripts/possession_eval.py score labels.xlsx
```

表格支持额外标注球员位置。按表内说明标全投篮、篮板、盖帽、抢断和失误。传球与有球掩护分开确认。旧版表格缺少掩护列时不计这一项。两种输入都输出同名的 `.report.md` 和 `.report.json`。

也可以用[同场 SportVU 坐标离线检查原始追踪](docs/TRACKING_BENCHMARK.md)，定位持球、传球与轨迹切换的疑点。

---

## 商业许可证与合规说明

完整审计见 [docs/MODEL_LICENSES.md](docs/MODEL_LICENSES.md)。  
默认技术栈严格避开 **Ultralytics AGPL-3.0** 与非商用模型权重：
- 篮球目标检测默认采用 **DEIM-D-FINE-M Basketball 640 ONNX (`Apache-2.0`)**（Balanced/High）与 **YOLOX-S Basketball 800 ONNX (`Apache-2.0`)**（Fast），训练数据为 Roboflow `basketball-player-detection-3`（**`CC BY 4.0`**），推理引擎为 **ONNX Runtime (`MIT`)**；
- 可选全自动球场关键点标定支持 **RF-DETR Keypoint (`Apache-2.0`)** + `basketball-court-detection-2`（`CC BY 4.0`），内置免费 Google Colab 一键训练与 ONNX 导出笔记本（`scripts/colab_train_court_keypoints.ipynb`）；
- 多目标追踪为自研纯净 **ByteTrack (`MIT` 算法) + Kalman + CIELAB/HSV Re-ID**；
- 球衣号码与转播比分牌 OCR 采用 **RapidOCR (`Apache-2.0`)**（PP-OCRv4 ONNX）；
- 几何标定与视频渲染采用 **OpenCV (`Apache-2.0`)**；
- Gemini SDK 采用官方 **`google-genai` (`Apache-2.0`)**（默认关闭，需明确配置密钥与云端上传确认）。

---

## 已知技术限制与未来迭代方向

1. **自动球场关键点标定精度**：当前内置的自动标定基于 OpenCV 木纹分割与凸包四边形几何，在强烈反光球场、非常规球场涂装（如 NBA Cup 彩色地板）或剧烈局部特写镜头下可能无法达到置信度门槛（系统此时会诚实返回失败而非伪造坐标，请使用左右分屏 4 点手动标定 + ORB/RANSAC 镜头运动补偿）。未来引入专门在篮球转播图上训练的商业许可关键点检测网络（如 HRNet/RTMPose 关键点模型）可大幅提升全自动标定覆盖率。
2. **篮球高空飞行三维高度与快速模糊**：单目转播摄像机无法仅靠地面 Homography 恢复篮球在空中的三维高度，因此在传球和投篮空中阶段仅提供显式标记为 `is_airborne_estimated=True` 的战术示意路径；极快长传或严重运动模糊帧仍可能漏检，可通过人工编辑器微调。
3. **球衣号码 OCR 在远景广角下的可读性**：当球员高度低于 ~55 像素、背身遮挡或动作模糊时，RapidOCR 召回率下降，此时系统保留匿名标签等待人工一次绑定。
4. **单回合战术判断置信度未校准**：当前规则引擎与 Gemini 返回的 `confidence` 为未校准自评分（`confidence_calibrated=false`），必须在使用 50–100+ 人工标注回合的验证集（`POST /api/evaluation/metrics`）完成评测校准后，才可映射为真实准确率。
5. **暂未包含自动模型微调训练管线与自动跨比赛向量检索集群**：第一版专注高可靠性的本地二维重建、人工审核数据沉淀与结构化导出，所有人工审核版本均已结构化入库，可直接作为未来微调训练集。

### 阵型候选（实验版，rules-v1.4.0）

已有视频需要重新运行球员追踪和本地战术分析。在工作台打开「阵型候选」。点击球员可定位到判定时刻，点击「循环回放」可同步查看视频与二维战术板。旧分析缺少此字段，重新运行后才纳入汇总。

- 进攻观察五外、四外一内、牛角、双高位、低位持球、肘区策应与转换推进。前四种要求五名进攻人持续同框，后三种可依据至少三人的局部轨迹和持球证据判断。牛角站位本身无法证明球队执行了某个牛角战术。
- 防守观察人盯人、2-3 联防、3-2 联防与一盯四联。至少要连续看到五名防守人、四名进攻人及移动反应。人盯人要求五组稳定对位。静态截图、估算补帧和未知进攻方向不能独立支持结论。
- 每侧时间段互斥。初始证据至少三帧，进攻跨度至少 0.39 秒，防守至少 0.59 秒，采样间隔不能超过 0.32 秒。相同人员和角色的重叠判断合并，未覆盖时间保持未知。球员位置取首个满足条件的时间段内的实测样本，统一换算到向右进攻的 94 × 50 英尺球场。强度分由标定质量与规则系数相乘，未经概率校准。
- 球队 DNA 页按回合的攻防球队 ID 汇总当前生效版本，排除重播。仅有 OCR 姓名推测的片段不自动归队。时间覆盖率的分母为已分析片段总时长，包含未知时间。集锦的选择偏差使其无法代表全场使用率、防守效率或胜率。
- 本地结果保存在已有结构化分析的 `formation_analysis`。无需新增数据库表、数据源、云端调用或定时任务。现有球场和轨迹修正会影响下次分析，战术文字复核不会改写阵型证据。

#### 遮挡与轨迹复核

- 追踪器 1.5 会在前后实测点相距不超过 1.05 秒时检查同一帧未分配的球员检测框。要求脚点投影、移动速度、球衣或球裤外观及检测框大小与原轨迹相符，有冲突时放弃匹配。通过的匹配保留原检测框并标记为 `reacquired=true`。可在「二次匹配到的球员位置」点击时间定位。该标记表示找到有图像支持的位置，球员身份仍待核实。
- 复核仅用于回放和位置分析，持球与球衣号码模型继续读取第一轮轨迹。判定攻防方向和比较双方与篮筐的距离时排除插值点及场外位置。纯插值不会被计入 5 对 5 完整帧数。
- 防守从同一起点依次尝试约 0.6、1.0 和 1.4 秒的观察跨度。页面中的「可检查防守的起点」按时间戳去重，相邻窗口可能重叠，不代表独立回合。
- 站位判断可容忍一个时刻一名球员被遮挡。前后必须是同一条轨迹，两端相距不超过 0.45 秒，移动不超过 4 英尺，已有插值与两端连线相差不超过 1.5 英尺。至少三帧完整观察仍须独立支持相同结论。此类候选显示遮挡提示、降低强度，快照仅取完整帧。转换、低位持球和肘区策应仍要求连续实测。

### 局部攻防复盘（实验版，rules-v1.5.0）

已有轨迹可以直接重跑本地战术分析。工作台在有候选的回合显示「局部攻防 · 待复核」。点击时间会定位并高亮相关轨迹，循环会包含前后各 0.8 秒的上下文，范围限于当前回合。未确认姓名显示为 T + 轨迹号。没有候选只说明证据不足。

- `pair_path` 需要持球人在前场经过一名相对静止的队友。至少 3 帧可见两人位置，历时 0.38 到 0.85 秒，持球人移动至少 4 英尺，最近可见控球时双方相距至多 4.5 英尺。首尾必须有控球证据，中间最多允许一次同一人的球轨迹插值。球员位置不使用插值。
- `screen_path` 还要求一名可明确区分的防守人多帧靠近两人。只有前后四人对位通过原有防守规则，才显示可能的应对策略。已有完整掩护的同一动作不再显示局部掩护。
- `two_close` 记录两名防守人同时靠近持球人至少 0.19 秒的片段，不单凭距离判定夹击。`distance_ft` 在此表示这段时间内两名防守人距持球人的最大距离，其他类别表示焦点帧进攻两人间距。
- 进攻方向未知、标定分数低于 0.55 或缺少可靠控球证据时跳过。自动控球要求球观测分数至少 0.55，该分数并非身份正确率。事件边界、超过 0.32 秒的断帧和投影位置突跳会中断判断。缓慢镜头漂移仍可能影响距离。
- 数据保存在结构化结果的 `local_matchups`，独立于正式掩护、球队战术占比和胜率预测。无需数据库迁移、新数据源、额外定时任务或云端推理。

#### 用独立标注评估候选

先看无模型提示的原片，再对每段标记是否完成复核。按视频时间（秒）标出最接近队友或两名防守人同时最靠近持球人的时刻。每次经过队友只选一种路径标签。看不清的片段保留未复核，确认没有动作的片段设为已复核且事件为空。原始输出与标注分开保存。

```json
{"segments":[{"key":"clip-1","start":0,"end":5,"local_matchups":[{"kind":"screen_path","focus":2.2}]}]}
```

```json
{"segments":[{"key":"clip-1","reviewed":true,"events":[{"kind":"screen_path","focus":2.0}]}]}
```

运行 `python scripts/local_matchup_eval.py predictions.json labels.json`。仅评估已复核片段，同一片段和类别内按时间顺序一对一匹配，默认允许相差 0.4 秒（可通过 `--tolerance` 修改）。分母为零时显示 null。这里只评估局部动作检测，不评估防守策略或球员身份。集锦的选择偏差仍然存在。

### 集锦追球与移动镜头（tracker 1.6.0）

已有视频要重跑检测追踪和本地战术分析。自动球场定位在最后输出时再次检查球场线拟合分数。优化器残留的低分初值不再覆盖跟随镜头移动的投影，也不能作为插值端点。两端都有有效拟合且间隔不超过 1 秒时才在它们之间补间。手动标定保持不变。

使用篮球专用检测器处理集锦时，球员附近的橙色色块只能短暂延续最近一次有检测支持的球轨迹，不能单独发起或转移球权。强篮球检测和明确的持球姿态同时出现时可以重新锁定持球人。低位运球需要前后同一人的接球证据，当前帧也必须拍到球，遇到其他球员遮挡、竞争候选或镜头间隔过大时跳过。投篮飞行仍使用原有保护逻辑。

新规则会让部分画面显示球位置未知。比较版本时分别报告直接观测、估算、插值和缺失，不能把高分帧占比当作识别准确率。地板固定特征跨帧投影更稳定也不能证明绝对坐标准确。此更新不需要新模型权重、数据源、数据库迁移或定时任务。
