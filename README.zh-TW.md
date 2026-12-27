<div align="center">

<img src="frontend/public/favicon.svg" alt="" width="72" height="72">

# Avelis

[English](README.en.md) | [简体中文](README.md) | 繁體中文

**有依據的智慧問數與分析，建立在血緣、口徑治理與變更管理之上。**

[![CI](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml/badge.svg)](https://github.com/shenhui027-arch/avelis/actions/workflows/ci.yml)
[![license](https://img.shields.io/badge/license-Apache--2.0-0A7BBB?style=flat)](LICENSE)
[![backend](https://img.shields.io/badge/backend-Python%203.12%20%C2%B7%20FastAPI-3776AB?style=flat&logo=python&logoColor=white)](backend/pyproject.toml)
[![frontend](https://img.shields.io/badge/frontend-React%2019%20%C2%B7%20TypeScript-2F74C0?style=flat&logo=react&logoColor=white)](frontend/package.json)
[![agent](https://img.shields.io/badge/agent-LangGraph-1C3C3C?style=flat&logo=langchain&logoColor=white)](docs/architecture.zh-TW.md)
[![SQL](https://img.shields.io/badge/SQL-SQLGlot%20%C2%B7%2011%20engines-6E56CF?style=flat)](#%E6%94%AF%E6%8F%B4%E7%9A%84%E8%B3%87%E6%96%99%E5%BA%AB)
[![deploy](https://img.shields.io/badge/deploy-Docker%20%C2%B7%20Compose%20%C2%B7%20Helm-2496ED?style=flat&logo=docker&logoColor=white)](docs/deployment.zh-TW.md)
[![version](https://img.shields.io/badge/version-v1.13.0-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)

[快速開始](#快速開始) · [功能](#功能) · [截圖](#截圖) · [資料庫](#支援的資料庫) · [架構](#架構) · [開發](#開發) · [文件](#文件) · [版本](#版本) · [路線圖](#路線圖)

</div>

Avelis 用自然語言查詢與分析業務資料。受治理的回答可追溯至來源表、SQL、指標版本和查詢時的權限依據。分析助理透過 Google A2UI 呈現互動結果，可將能重新查詢的元件固定到共享看板。上游結構變更時，Avelis 會追蹤受影響的指標並發起複核。

![銷售營運看板顯示 11 月銷售額、付款訂單數、六個地區的占比與每日趨勢](docs/images/zh-TW/sales.jpg)

> [!NOTE]
> **[v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0)** · 2026-12-27
> 分析結果可在生成時預覽，選取圖表資料後可繼續向下鑽取或匯出目前結果。新建本機帳號首次登入須變更密碼，登出或續期後的工作階段撤銷紀錄會寫入中繼資料庫。升級前請閱讀[遷移說明](docs/deployment.zh-TW.md#8-升級)。 [更新日誌](CHANGELOG.md)

## 寫在前面

Avelis 以 [Apache License 2.0](LICENSE) 開源。你可以放心地把它用在商業專案裡，也可以隨意修改、二次開發，不用問我，也不用付費，只需按授權保留版權和授權聲明。

如果它真的幫到了你，我不需要任何回報。要是你想表達一點謝意，可以在支付寶公益裡，為山區和困難家庭的孩子捐一份營養午餐。

AI 讓我們這些開發者先嚐到了技術進步的甜頭。我希望這份紅利能換一種方式，傳到那些還接觸不到 AI 的普通孩子身邊。

## 功能

### 治理底座

- **血緣來自資料庫本身**：用唯讀帳號採集中繼資料，按物理 ID 識別同一物件；解析檢視表、外部表與匯入的 SQL / Python / Shell 程式碼與 dbt `manifest.json`，得到表級與欄位級血緣；解析不了的片段由模型提出候選，人工確認。
- **資產檔案**：每張表一頁，集中展示上下游流向、在用口徑、近期提問、結構變化與欄位級來源；欄位的加工說明由模型起草、負責人確認，來源變化後自動標記為待重新確認。
- **口徑治理**：指標與版本狀態機、發布檢查、複核與跨域批准；關聯路徑與粒度校驗，防止關聯放大。
- **變更管理**：上游結構變化 → 影響分析 → 複核；變更歸因到執行它的資料庫使用者；歷史只追加並封入雜湊鏈，可檢索、可匯出。

### 問數與分析

- **有依據的問數**：LangGraph 代理理解問題並多輪追問；模型只提交結構化意圖，SQL 由已發布口徑確定性生成、校驗，執行前核對來源結構，再用唯讀帳號執行。回答附帶不依賴模型的要點與模型解讀，依結果推薦合適的圖表。支援 29 種圖表與指標檢視，包括圓餅圖、環圈圖與直方圖，結果表格帶條件格式與合計列；問「為什麼」時同一入口轉為多步分析。
- **分析代理**。針對「為什麼變了、有哪些關聯」進行多步分析。優先使用受治理指標，探索查詢依目前使用者權限執行並標註依據。報告逐項驗證數字，提供來源與工具呼叫紀錄，可匯出 PDF、HTML 或 Markdown，也可儲存為排程任務。
- **生成式介面**。模型可呼叫 `show_ui`，從既有資料集中選擇圖表、排名、兩列比較、明細表或關鍵數字。頁面使用 Google A2UI 官方 React 渲染器，支援切換圖種、排序、比較與檢視資料依據。
- **經驗學習與裁決**：模型發現的疑問經使用者確認，沉澱為受治理的經驗，供後續問數與分析使用；重複或說法不一的經驗由人合併、各自保留並寫明適用條件，或保留一條，業務域經驗經另一位維護人批准後生效。
- **技能市場**：按公開的 [Agent Skills](https://agentskills.io) 規範上傳技能包，管理員審核後上架，每位使用者自行啟用；問數與分析按問題自動選用已啟用的技能，也可以在輸入框用「+」或「/」明確引用。技能包裡的腳本只儲存，不執行。

### 協作與整合

- **共享看板**。從銷售經營或製造生產範本開始，依日期和成員連動查詢。變更集可定位受影響的卡片，讀者也能從卡片查閱複核進度。從問數或分析固定可重新查詢的資料。一次固定 `show_ui` 結果會建立多張獨立卡片，可分別設定、拖曳、調整大小，或與其他查詢混排。看板支援版本還原、排程重新整理與 AI 生成，可分享給使用者或業務域。每位讀者依自己的權限查詢資料。
- **MCP 雙模式**：Claude、Cursor 等 AI 工具經 OAuth 授權後，可檢索資產、口徑與經驗並執行受治理的唯讀查詢，也可以把整次分析委派給 Avelis，查詢進度、回答確認並取回報告。
- **事件與投遞**：口徑發布、採集失敗、結構變化、看板重新整理、定時報告就緒等治理事件推送到 Webhook 訂閱，按訂閱並行投遞、失敗重試。
- **模型可替換**：在頁面設定 DeepSeek、OpenAI、Anthropic、通義千問或任意 OpenAI 相容介面，按用途指定模型，帶費用統計與配額；未設定時使用規則匹配的示範模型，並在答案中標明。

### 安全與規模

- **安全與合規**：OIDC 單一登入、雙因素驗證與個人存取權杖，登入防暴力破解；資料來源 TLS、欄位遮罩與列級權限；稽核日誌記錄來源與匯出並可驗真雜湊鏈；結構化日誌與 Prometheus 指標。
- **萬表規模與高可用**：採集只寫有變化的資產，目錄檢索走 trigram 索引，歷史雜湊鏈分片儲存、串流核驗；背景作業帶租約，多個 worker 並行執行、程序退出後互相接管，分析進度跨副本即時推送；提供 Kubernetes Helm Chart，技能包可存放在 S3 相容物件儲存。

## 截圖

以下畫面取自 Avelis v1.13.0，使用示範資料。分析範例重播已儲存的查詢與工具呼叫。[瀏覽全部 38 個畫面](docs/product-tour.zh-TW.md)

### 從提問到看板

**12 月 1 日至 3 日，哪個地區的銷售額占比最高？** 三個地區的銷售額合計 365 元，華南以 150 元居首，占 41.1%。在[分析報告](docs/images/zh-TW/analysis.png)中開啟 D1，即可核對三個地區的[原始查詢結果](docs/images/zh-TW/analysis-dataset.png)。

| 地區銷售占比 | 固定到看板 |
| --- | --- |
| ![圓餅圖與排名顯示華南、華東、華北的銷售額與占比](docs/images/zh-TW/show-ui-composition.jpg) | ![地區銷售看板上的圓餅圖、排名、資料列比較與明細表](docs/images/zh-TW/show-ui-dashboard.jpg) |
| 對照[每日趨勢](docs/images/zh-TW/ask-answer.png)，或檢視產生圖表時傳給 `show_ui` 的[引數](docs/images/zh-TW/show-ui-tool-call.jpg)。 | 將結果固定為四張卡片，分別[調整版面](docs/images/zh-TW/show-ui-dashboard-edit.jpg)或[依銷售額排序](docs/images/zh-TW/show-ui-dashboard-detail.jpg)。 |

### 日常營運與資料治理

| 製造生產 | 銷售連動 |
| --- | --- |
| ![六條產線的產量排名、每日總產量與綜合良率](docs/images/zh-TW/manufacturing.jpg) | ![在環形圖中選取華東後，銷售額與趨勢兩張卡片同步更新](docs/images/zh-TW/dashboard.png) |
| 11 月 21 日產量降至當月最低。選取一條產線，檢視它的每日趨勢。 | 選取華東後，對照該地區的銷售額與趨勢。明細表保留六個地區，方便比較。 |
| **指標定義** | **欄位血緣** |
| ![銷售額指標的版本、來源資料表、計算運算式與時間欄位](docs/images/zh-TW/metric-detail.png) | ![從訂單資料表到下游檢視表的資料表與欄位連線](docs/images/zh-TW/lineage.png) |
| 檢視銷售額的計算方式與允許的維度。 | 從訂單資料表出發，追蹤[四個最終去向](docs/images/zh-TW/lineage-trace.png)。 |
| **業務日曆** | **工作臺** |
| ![業務日曆中的週末、假日選擇器與補班日](docs/images/zh-TW/calendar.png) | ![工作臺中的採集進度、血緣、待辦與負責的指標](docs/images/zh-TW/workbench.png) |
| 逐日選取假日，也可[批次輸入日期](docs/images/zh-TW/settings-calendar.png)。 | 檢查資料來源最近一次採集，查看哪些指標需要處理。 |

**手機版** · [選擇比較期間](docs/images/zh-TW/analysis-time-mobile.jpg) · [檢視占比與排名](docs/images/zh-TW/show-ui-mobile.jpg) · [對話失效後重新提問](docs/images/zh-TW/conversation-recovery-mobile.jpg)

## 支援的資料庫

表中列出在本機示範環境驗證過的業務資料來源引擎版本。Avelis 本身的中繼資料庫使用 PostgreSQL。

| 資料庫 | 測試版本 | 採集中繼資料 | 檢視表血緣 | 問數查詢 | 執行前核對 | 變更歸因到使用者 |
|---|---|:---:|:---:|:---:|:---:|:---:|
| StarRocks | 3.5.14 + AuditLoader 4.2.2 | ✓ | ✓ | ✓ | ✓ | [✓（2026-11-01 實機驗證，須綁定稽核表）](docs/engines/starrocks.md#ddl-变更归因auditloader) |
| PostgreSQL | 18 | ✓ | ✓ | ✓ | ✓ | ✓ |
| ClickHouse | 26.8 | ✓ | ✓ | ✓ | ✓ | ✓ |
| SQL Server | 2022 | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 實機驗證，需啟用預設追蹤） |
| Oracle | 23ai Free | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 實機驗證，需啟用統一稽核原則） |
| Apache Doris | 4.1 | ✓ | ✓ | ✓ | ✓ | ✓ |
| Apache Hive | 4.1 + Tez | ✓ | ✓ | ✓ | ✓ | |
| MySQL | 8.4.10 | ✓ | ✓ | ✓ | ✓ | ✓（2026-11-01 實機驗證，需綁定稽核表） |
| TiDB | 8.5.4 | ✓ | ✓ | ✓ | ✓ | |
| Trino | 482 | ✓ | ✓ | ✓ | ✓ | |
| Spark SQL | 4.0.1 | ✓ | ✓ | ✓ | ✓ | |

只接入 [SQLGlot](https://github.com/tobymao/sqlglot) 支援的引擎，或協定與 SQL 相容已支援引擎的資料庫，詳情見[引擎核驗紀錄](docs/engines/README.md)與 [ADR 0004](docs/decisions/0004-engine-adapters.md)（簡體中文）。

<details>
<summary>各引擎的說明與驗證邊界</summary>

StarRocks 還能把外部表與 JDBC Catalog 追溯到背後的 MySQL 表。MySQL 支援檢視表欄位級血緣、唯讀問數與執行前核對；變更歸因需綁定 DDL 稽核表，例如已開啟表輸出的 `mysql.general_log`。實測該日誌也記錄執行失敗的 DDL，紀錄僅作候選證據，需與採集到的結構變化相互印證。MySQL 與 StarRocks 未綁定稽核表時，歸因狀態均為 `unsupported`，原因明確提示「未綁定稽核表」。

2026-11-01 的 DDL 實機驗證仍有邊界：SQL Server 示範實例時區偏移為 0，本地時間轉換 UTC 與跨日光節約時間未實機驗證；Oracle 使用自建統一稽核原則（CREATE / ALTER / DROP TABLE、CREATE / DROP VIEW、COMMENT、RENAME、TRUNCATE TABLE）與 `AUDIT_VIEWER`，無紀錄且無原則的 `not_enabled` 分支未實機驗證；StarRocks FE 時區為 UTC，非 UTC 換算未實機驗證，AuditLoader 剛安裝後的幾十秒內可能未記錄陳述式，此時歸因為未匹配。

TiDB 借用 MySQL 方言；TiDB 的唯讀交易只有空實作，問數的唯讀依賴 SQL 校驗與唯讀帳號；DDL 作業記錄不含執行使用者，暫不支援變更歸因。Hive 沒有唯讀工作階段，問數的唯讀依賴 SQL 校驗與只有 SELECT 權限的查詢帳號；逾時由 Avelis 到期取消。Spark SQL 經 Spark Thrift Server 接入，檢視表定義按建立檢視表時的目前庫補全庫名。Trino 一個資料來源對應一個 Catalog，跨 Catalog 引用的表記為未採集來源。

</details>

## 快速開始

需要 Docker Engine 24+ 與 Compose v2.24+，也可以使用 Docker Desktop。以下命令使用預設分支 `main`。若要安裝最新正式版，請在複製設定檔前執行 `git checkout v1.13.0`。

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

在 `avelis.toml` 填寫 `[security] secret`、`[database] password` 和 `[redis] password`。部署時在 `[bootstrap] initial_admin_password` 設定初始管理員密碼，再啟動服務。

```bash
docker compose up -d --build
docker compose ps
```

等 `app` 顯示 `healthy` 後，在本機開啟 `http://localhost:8080`，或將 `localhost` 換成伺服器位址。使用 `admin` 和你設定的初始密碼登入，並按提示修改密碼。本機示範若未設定初始密碼，可使用 `admin` / `123456` 登入，再於介面修改密碼。

這套編排包含應用（介面 + 前端）、worker、PostgreSQL 與 Redis（Valkey），資料儲存在 Docker 資料卷。接下來在 **設定 → 資料來源** 新增資料來源，在 **設定 → 模型設定** 設定模型。使用外部資料庫、反向代理與 HTTPS、不用 Docker 部署、升級與備份，見[部署指南](docs/deployment.zh-TW.md)；在 Kubernetes 上多副本部署見 [Helm Chart 說明](docs/deploy-kubernetes.md)（簡體中文）。

## 架構

```mermaid
flowchart LR
  UI[瀏覽器 · React 與 A2UI] -->|同一埠| APP
  MCP[AI 工具] -->|MCP · OAuth| APP
  subgraph Avelis
    APP[app × N：FastAPI 介面 /api 與 MCP<br/>+ 前端 React SPA]
    W[worker × N：採集、重新整理、排程任務]
  end
  APP --> PG[(PostgreSQL 中繼資料庫)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -.->|技能包，選用| S3[(S3 相容物件儲存)]
  APP -->|唯讀帳號| DB[(被治理的資料庫)]
  W -->|採集帳號| DB
  APP -->|問題、中繼資料與查詢結果（可關閉）| LLM[[模型服務]]
```

- **後端** `backend/`：Python 3.12、FastAPI、SQLAlchemy + Alembic、SQLGlot、LangGraph。
- **前端** `frontend/` 使用 React、Vite 和 TypeScript，透過 `/api` 存取後端，型別由 OpenAPI 生成。Google A2UI 在瀏覽器內渲染結果，Avelis 負責查詢、重新整理與權限。
- **看板契約**。每張卡片透過 `presentation` 儲存元件及設定。遷移 `0040`、`0041` 轉換歷史展示定義和組合卡片。遷移 `0042` 補齊歷史網格座標並轉換已儲存的 AI 看板草稿。 [共享看板架構紀錄（簡體中文）](docs/decisions/0025-shared-dashboards.md)
- **儲存**：中繼資料庫只支援 PostgreSQL；Redis 用於任務喚醒、快取、鎖與權杖吊銷；技能包預設存本地卷，也可存 S3 相容物件儲存。
- **部署**：生產模式下後端同時託管建置好的前端，一個埠即可存取；worker 用同一映像的獨立程序執行，app 與 worker 都可以多副本執行。

詳見[架構與治理說明](docs/architecture.zh-TW.md)與[架構決策記錄](docs/decisions/)（簡體中文）。

## 設定

部署使用一份帶中文註釋的 TOML 設定檔 [`deploy/docker/avelis.example.toml`](deploy/docker/avelis.example.toml)（複製為 `avelis.toml`）。必填項：

| 設定 | 說明 |
|---|---|
| `[security] secret` | 主金鑰（至少 16 個字元），加密資料來源密碼與模型金鑰、簽發登入權杖；上線後不要更換 |
| `[database] password` | PostgreSQL 中繼資料庫密碼；使用外部庫時同時填 host、port、name、user |
| `[redis] password` | Redis 密碼 |

`[bootstrap] initial_admin_password` 選填，留空使用預設密碼 `123456`。新建的本機帳號首次登入必須變更密碼。明確填寫時須為 12–128 個字元、不包含使用者名稱、至少 4 種不同字元。使用者名稱預設為 `admin`，可透過 `initial_admin_username` 修改；已有啟用的管理員時跳過，不修改已有帳號。

自動遷移與首個管理員初始化預設開啟，即使未寫 `[bootstrap]` 區段也會執行。MCP 同樣預設開啟，可直接使用 **設定 → MCP 接入**；未設定 `AVELIS_PUBLIC_URL` 時依本次請求的 scheme、Host 與 ASGI `root_path` 推導對外地址。反向代理後請正確設定 `AVELIS_FORWARDED_ALLOW_IPS` 並保留 Host，或直接設定 `AVELIS_PUBLIC_URL`；不需要 MCP 時可設 `AVELIS_MCP_ENABLED=false`。分析的中繼資料圖證據發現與證據解釋也預設開啟（仍屬實驗特性），沒有模型或中繼資料圖時跳過額外證據；可分別用 `AVELIS_ANALYSIS_RETRIEVAL=false`、`AVELIS_ANALYSIS_INVESTIGATION=false` 關閉。

優先順序：環境變數 `AVELIS_*` > `.env` 檔案 > 設定檔 > 內建預設值；密碼也可以從檔案讀取（`password_file` / `AVELIS_*_FILE`）。啟動時校驗設定，出錯會指出哪一項、怎麼改。全部設定項見[設定參考](docs/configuration.zh-TW.md)。

## 開發

需要 uv、Python 3.12、Node.js 24、pnpm 11，以及已設定的 PostgreSQL 與 Valkey。依開發指南設定本機環境後，從儲存庫根目錄分別開啟三個終端機。

```bash
# 終端機 1：後端 API，連接埠 8000
cd backend
uv sync --frozen
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000

# 終端機 2：背景 worker
cd backend
uv run python -m avelis.jobs

# 終端機 3：前端，連接埠 5173，/api 代理至 8000
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

本地示範環境（StarRocks、MySQL、PostgreSQL、Valkey 與合成資料）、示範帳號、單元測試與一條命令復現驗收，見[開發指南](docs/development.zh-TW.md)。

## 文件

| 讀者 | 文件 |
|---|---|
| 使用者 | [介面導覽](docs/product-tour.zh-TW.md) |
| 維運 | [部署指南](docs/deployment.zh-TW.md) · [Kubernetes 部署](docs/deploy-kubernetes.md)（簡體中文） · [設定參考](docs/configuration.zh-TW.md) · [可觀測性](docs/observability.zh-TW.md) |
| 整合 | [治理事件與 Webhook](docs/events.zh-TW.md) · [MCP 接入](docs/product-tour.zh-TW.md#mcp-接入) · [共享看板（簡體中文）](docs/decisions/0025-shared-dashboards.md) |
| 開發者 | [開發指南](docs/development.zh-TW.md) · [架構與治理說明](docs/architecture.zh-TW.md) · [開發路線圖](docs/roadmap.zh-TW.md) · [文件規範](docs/documentation-guide.zh-TW.md) |
| 設計決策 | [架構決策記錄](docs/decisions/)（簡體中文） |

完整索引見 [docs/README.md](docs/README.zh-TW.md)。

## 版本

版本號連至正式發布說明。從 `main` 建置也會包含尚未發布的變更，詳見[更新日誌](CHANGELOG.md)。

| 系列 | 主題 | 版本 |
|---|---|---|
| 1.13 | 串流分析預覽與選取範圍鑽取、獨立操作回執、首次登入改密、工作階段撤銷紀錄與四引擎整合測試 | [v1.13.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.13.0) |
| 1.12 | AG-UI 雙向宿主協同、MCP Apps 跨宿主分發、26 元件單源 Catalog 與 SpecStream、兩級按需 Skill 路由、5 平台 IM 卡片與統一 HTML 報告 | [v1.12.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.12.0) |
| 1.11 | 石墨・鈷靛 v6 元件庫、統一 AI 對話、23 元件受治理智慧介面與三層資料治理中心 | [v1.11.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.11.0) |
| 1.10 | 銷售與製造看板、篩選連動、按日下鑽和變更追溯 | [v1.10.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.10.0) |
| 1.9 | 問數表達能力、Google A2UI、獨立看板卡片與行動版改進 | [v1.9.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.1) · [v1.9.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.9.0) |
| 1.8 | 萬表規模與多副本高可用 | [v1.8.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.3) · [v1.8.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.2) · [v1.8.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1) · [v1.8.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.0) |
| 1.7 | 圖表、表格與看板升級 | [v1.7.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.7.0) |
| 1.6 | 共享看板 | [v1.6.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.6.0) |
| 1.5 | 經驗裁決與報告投遞 | [v1.5.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.5.0) |
| 1.4 | MCP 雙模式 | [v1.4.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.4.0) |
| 1.3 | 分析依據可查 | [v1.3.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.3.0) |
| 1.2 | TiDB、Trino、Spark SQL | [v1.2.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.2) · [v1.2.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.1) · [v1.2.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.2.0) |
| 1.1 | 安全與企業能力、血緣增強 | [v1.1.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.1) · [v1.1.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.1.0) |
| 1.0 | 首個公開版本及後續完善 | [v1.0.11](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.11) · [v1.0.10](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.10) · [v1.0.9](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.9) · [v1.0.8](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.8) · [v1.0.7](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.7) · [v1.0.6](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.6) · [v1.0.5](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.5) · [v1.0.4](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.4) · [v1.0.3](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.3) · [v1.0.2](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.2) · [v1.0.1](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.1) · [v1.0.0](https://github.com/shenhui027-arch/avelis/releases/tag/v1.0.0) |

## 路線圖

M1–M5 已完成，涵蓋驗證安全、介面與無障礙、代理能力、資料合規及高可用。v1.9.0 擴充問數的時間分組、占比和衍生指標能力，v1.9.1 加入 Google A2UI 與可獨立編排的看板元件。v1.10.0 支援從變更集定位看板卡片，也能從問數結果按日下鑽。v1.11.0 完成商業級設計系統與元件庫升級、統一 AI 對話與全域助理抽屜、23 元件受治理智慧介面及三層資料治理中心。v1.12.0 引入 AG-UI 雙向宿主脈絡與 6 個白名單前端工具、MCP Apps 跨宿主互動分發、單源 26 元件 Catalog 與 SpecStream 增量協定、兩級按需 Skill 路由載入及 5 平台 IM 互動卡片編譯器。v1.13.0 補齊串流預覽、選取範圍鑽取與結果匯出，並將操作回執與工作階段撤銷紀錄寫入中繼資料庫。 [開發路線圖](docs/roadmap.zh-TW.md)

- **更多引擎的外部 Catalog 與物化檢視表**：持續擴充跨引擎外部表與物化檢視表的中繼資料採集和血緣解析。

## 參與貢獻

歡迎參與。請先閱讀[貢獻指南](CONTRIBUTING.md)並遵守[行為準則](CODE_OF_CONDUCT.md)。安全漏洞請按[安全策略](SECURITY.md)私下報告，不要開公開 issue。

## 授權

Avelis 採用 [Apache License 2.0](LICENSE) 開源授權。
