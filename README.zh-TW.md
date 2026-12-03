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
[![version](https://img.shields.io/badge/version-v1.8.1-2EA44F?style=flat)](https://github.com/shenhui027-arch/avelis/releases/tag/v1.8.1)

[功能亮點](#功能亮點) · [最近更新](#最近更新) · [截圖](#截圖) · [支援的資料庫](#支援的資料庫) · [快速開始](#快速開始) · [文件](#文件) · [路線圖](#路線圖) · [參與貢獻](CONTRIBUTING.md) · [安全](SECURITY.md) · [更新日誌](CHANGELOG.md)

</div>

Avelis 用自然語言回答關於業務資料的問題，並說清每個數從哪來：每個答案都帶來源表、口徑、版本和權限依據。上游表或檢視表變化後，Avelis 知道哪些口徑和答案受影響，並由後端阻止受影響的口徑繼續被使用，直到有人複核。

![分析會話：結論優先的報告、原因排序、證據欄與模型欄](docs/images/zh-TW/analysis.png)

> [!NOTE]
> Avelis v1.3.0 已發布，變更見[更新日誌](CHANGELOG.md)。介面與文件都提供簡體中文、繁體中文與英文。

## 寫在前面

Avelis 以 [Apache License 2.0](LICENSE) 開源。你可以放心地把它用在商業專案裡，也可以隨意修改、二次開發，不用問我，也不用付費，只需按授權保留版權和授權聲明。

如果它真的幫到了你，我不需要任何回報。要是你想表達一點謝意，可以在支付寶公益裡，為山區和困難家庭的孩子捐一份營養午餐。

AI 讓我們這些開發者先嚐到了技術進步的甜頭。我希望這份紅利能換一種方式，傳到那些還接觸不到 AI 的普通孩子身邊。

## 功能亮點

- **血緣來自資料庫本身**：用唯讀帳號採集中繼資料，按物理 ID 識別同一物件；解析檢視表、外部表與匯入的 SQL / Python / Shell 程式碼與 dbt `manifest.json`，得到表級與欄位級血緣；解析不了的片段由模型提出候選，人工確認。
- **資產檔案**：每張表一頁，集中展示上下游流向、在用口徑、近期提問、結構變化與欄位級來源；欄位的加工說明由模型起草、負責人確認，來源變化後自動標記為待重新確認。
- **口徑治理**：指標與版本狀態機、發布檢查、複核與跨域批准；關聯路徑與粒度校驗，防止關聯放大。
- **變更管理**：上游結構變化 → 影響分析 → 複核；變更歸因到執行它的資料庫使用者；歷史只追加並封入雜湊鏈，可檢索、可匯出。
- **有依據的問數**：LangGraph 代理理解問題並多輪追問；模型只提交結構化意圖，SQL 由已發布口徑確定性生成、校驗，執行前核對來源結構，再用唯讀帳號執行。回答附帶不依賴模型的要點（合計、變化、最高最低、集中度）與模型解讀，自動出圖並可切換 23 種圖（含面積、柱線雙軸、帕累托、瀑布、熱力、散點、百分比堆疊、漏斗、矩形樹圖、桑基圖、啞鈴圖、雷達圖、儀表圖、日曆熱力圖），圖表隨卡片大小自適應，結果表格帶儲存格條形、漲跌標記與合計列；問「為什麼」時同一入口轉為多步分析。
- **分析代理**：多步分析「為什麼變了、什麼關係、該怎麼做」；取數只走受治理查詢，報告中的數字逐個核驗，結論分事實、計算、推斷、建議；報告可匯出 PDF / HTML / Markdown，分析可儲存為排程任務。分析過程按時間線逐條展示推理與工具呼叫，執行中即時顯示模型的推理文字。
- **對話確認與經驗學習**：模型發現的疑問與使用者確認，沉澱為受治理的經驗，供後續問數與分析使用。
- **技能市場**：按公開的 [Agent Skills](https://agentskills.io) 規範上傳技能包，管理員審核後上架，每位使用者自行啟用；問數與分析按問題自動選用已啟用的技能，也可以在輸入框用「+」或「/」明確引用。技能包裡的腳本只儲存，不執行。
- **模型可替換**：在頁面設定 DeepSeek、OpenAI、Anthropic、通義千問或任意 OpenAI 相容介面，按用途指定模型；未設定時使用規則匹配的示範模型，並在答案中標明。
- **安全與合規**：OIDC 單一登入、雙因素驗證與個人存取權杖，登入防暴力破解；資料來源 TLS、欄位遮罩與列級權限；稽核日誌記錄來源與匯出並可驗真雜湊鏈；結構化日誌與 Prometheus 指標。

## 最近更新

| 版本 | 新增 |
|---|---|
| **v1.8.1** | 修復：採集接管遇鎖不再直接失敗；MCP 委派可用請求鍵重試而不重複分析；業務域「各自保留」兩條都核准後才一起生效；看板重新整理綁定內容版本，探索卡片不再讀到重新整理前的舊快取；兩層樹圖匯出畫出全部子項 |
| **v1.8.0** | 萬表規模與多副本高可用：歷史雜湊鏈分為 16 個分片，核驗與保留期清理改為串流、分批執行；採集只寫有變化的資產，校驗碼與身分對應只重算受影響的部分，目錄檢索走 trigram 索引；背景作業帶租約，worker 多槽執行，行程結束後由其他 worker 接手；分析進度跨副本即時推送；技能包可存放在 S3 相容物件儲存；新增系統狀態頁與 Kubernetes Helm Chart |
| **v1.7.0** | 圖表、表格與看板升級：新增百分比堆疊、堆疊面積、漏斗、矩形樹圖、桑基圖、啞鈴圖、雷達圖、儀表圖、日曆熱力圖與帶走勢的關鍵數字，圖表隨卡片尺寸自適應，結果表格加條件格式與合計列；看板畫布四邊縮放、欄位參考線與版面元件；AI 依目標生成看板並直接儲存、依排程重新整理；探索查詢可固定為卡片，每位讀者以本人權限重放；重新整理設最小間隔，開啟中的看板自動更新 |
| **v1.6.0** | 共享看板：問數回答或分析中受治理的資料集可固定為看板卡片（圖表、關鍵數字、表格、文字），在 12 欄畫布上拖曳、調整大小自由排版，版本紀錄與還原、複製；分享給使用者或業務域，每位讀者依自己的權限取數，看不到口徑的卡片只顯示佔位；依排程或手動重新整理，重新整理完成事件可投遞到通知訂閱；MCP 新增看板工具 |
| **v1.5.0** | 經驗重複與衝突裁決：經驗庫找出重複或說法不同的經驗，由人合併、各自保留並寫明適用條件、保留一條或不處理，業務域經驗的裁決經另一位維護人核准後生效；經驗新增適用條件，分析召回時一併提供給模型；定時報告投遞：定時任務可選擇管理員開放的通知訂閱，執行完成、失敗或暫停時投遞只含狀態與連結的報告就緒事件，站內通知不再包含報告摘要 |
| **v1.4.0** | MCP 雙模式：外部 AI 工具可檢索資產、標準查詢與業務經驗，並在治理校驗下執行唯讀探索查詢（上下文模式），或把整次分析交給 Avelis、查詢進度、回答確認並取回報告（委派模式）；管理員可分別開關兩種模式；修正探索查詢在 PostgreSQL 以外的資料來源上帶 `IS NOT NULL` 被拒 |
| **v1.3.0** | 分析依據可查：確認分析依據時可檢視每項引用的表或口徑、所在資料來源與找到它的方式；分析過程記錄組裝進上下文的內容，查詢步驟直接顯示返回列數與是否截斷；標準查詢支援 CSV 批次匯入為草稿、複核後上架；修復回答澄清後分析依據未等待確認 |
| **v1.2.2** | 修復：模型提交的報告參數格式有誤、自動修復把結構拆錯時，不再接受修壞的結果（先前問數報告標題可能被截斷），改為回傳出錯位置並讓模型重新提交 |
| **v1.2.1** | 修復：Trino 檢視表依建立時的預設綱要解析未寫綱要的表，無法確定時不解析並給出警告；Trino 含連字號等字元的表名可通過執行前核對；TiDB 採集檢查記憶體上限策略；「加入採集範圍並採集」範圍與任務同一交易提交；血緣表格「選中路徑」只列實際走過的欄位關係；徽章預覽保證每種至少一條。部署指南新增離線升級的映像檢查 |
| **v1.2.0** | 新增 TiDB、Trino、Spark SQL 資料來源（採集中繼資料、檢視欄位級血緣、唯讀問數與執行前核對），Hive 支援唯讀問數與探索查詢；問數與探索查詢統一拒絕讀寫伺服器檔案或執行程式碼的寫法；免口令認證的資料來源查詢帳號可不填；沒有已發布口徑時問數可直接探索查詢 |
| **v1.1.1** | 血緣增強：連線依計算、聚合、篩選、關聯鍵、分組顯示類型徽章；匯入血緣支援 dbt `manifest.json`，未匹配的來源表可一鍵加入採集範圍；新增血緣體檢（規則檢查與 AI 複核）。採集與測試連線失敗時先顯示翻譯後的說明，再附驅動程式原文 |
| **v1.1.0** | 安全與企業能力：Cookie 登入、OIDC 單一登入、雙因素驗證、個人存取權杖、防暴力破解與重新設計的登入頁；問數與分析支援多個模型供應商、即時推送、費用統計與配額，新增已核驗查詢庫與業務域共享經驗；資料來源 TLS、欄位遮罩、列級權限、稽核驗真與 Prometheus 指標；血緣頁新增追溯工具列（方向、深度、只看兩端）與表格檢視（匯出 CSV）|
| **v1.0.11** | 技能市場：按 Agent Skills 規範上傳技能包，管理員審核上架，個人自行啟用；取數問答與歸因分析自動選用技能，輸入框可用「+」或「/」引用。分析過程改為逐條時間線：執行中顯示轉圈與即時推理文字，每段推理、每次工具呼叫都可單獨展開 |
| **v1.0.10** | 介面稽核修正：深色主題對比度、窄螢幕版面與無障礙；分頁列與摺疊面板統一為同一套元件；改寫按鈕統一為「編輯」，新增按鈕依物件區分；載入與錯誤狀態補齊重試 |
| **v1.0.9** | 介面表達調整：資產檔案頁的標題、按鈕與說明狀態改為書面表達，複製表名改為表名後的圖示；工作臺「最近變更」拆為獨立卡片；模型上下文視窗可帶 k、M 單位填寫；全站空狀態與分析報告文案統一 |
| **v1.0.8** | 資產檔案頁：每張表一頁，集中展示上下游流向、在用口徑、近期提問、結構變化、欄位來源與產出方式；欄位說明由模型起草、負責人確認。問數回答新增要點與模型解讀，問數入口統一到分析頁；新增面積、柱線雙軸、帕累托、瀑布、熱力、散點六種圖表。設計系統 v5 與新登入頁；「指紋」更名為「校驗碼」，資料庫引擎顯示全稱 |
| **v1.0.7** | 登入頁修正：頁首與主體收進置中的內容寬度，寬螢幕上標題、產品示意與登入卡成為一組，不再被拉到螢幕兩端 |
| **v1.0.6** | 介面重新設計：柔光工作台（淺色為主、深色同等），去掉漸層、輝光與冗餘說明文字，補充說明收進 ⓘ 提示；引入 Motion，選取塊滑動、頁面切換與浮層開合有過渡；問數首頁與工作台重新排版；字型隨映像打包，執行期不再下載 |
| **v1.0.5** | 篩選取值對齊：使用者說的「華東區」這類取值，確定性地對到維度成員或業務維度表（別名由業務方在自己的維度表裡維護、經關聯路徑登記），對不上時追問候選、可直接點選；資產搜尋支援組合關鍵字與載入更多；修正並行投遞在輪尾誤計重試 |
| **v1.0.4** | 用對話改圖：續問裡說「畫成圓餅圖」「標出最高點」「突出華東」即可改圖，不重新取數；圖上標註極值點、平均線與醒目顯示，匯出同步；Webhook 並行投遞，發件匣依保留期清理；資產選擇與目錄檢索依需查詢，大型目錄不再整表載入 |
| **v1.0.3** | 圖表能力升級：問數回答自動出圖（趨勢、排名、構成、對比、指標卡、分圖），可切換候選圖與表格、下載 PNG；分析報告正文插圖，PDF / HTML 匯出依同一份圖表規格繪圖；數值依量綱顯示（百分比、萬 / 億、單位）；模型可透過 chart 工具選圖並給出結論式圖題 |
| **v1.0.2** | MCP 服務：Claude、Cursor 等 AI 工具經 OAuth 授權後，依受治理的口徑與血緣查數；治理事件與 Webhook：口徑發布、採集失敗、結構變化等 14 種事件推送到訂閱位址；口徑與 Apache Ossie 語意模型雙向互通；口徑語意提示（適用說明、同義詞、範例問法）；部署開箱即用，預設管理員 admin / 123456，登入頁可直接改密碼 |
| **v1.0.1** | MySQL 完整引擎（檢視表欄位級血緣、唯讀問數）；MySQL、SQL Server、Oracle、StarRocks 的 DDL 變更歸因到資料庫使用者 |
| **v1.0.0** | 首個公開版本：中繼資料採集與欄位級血緣、口徑治理與變更管理、有依據的智慧問數、分析智慧體 |

完整變更見[更新日誌](CHANGELOG.md)，下載見 [Releases](https://github.com/shenhui027-arch/avelis/releases)。

## 截圖

| 資料集主檢視表 | 工作台 |
|---|---|
| ![資料集在主區域開啟：圖表、明細、換時間重跑](docs/images/zh-TW/analysis-dataset.png) | ![工作台：採集、血緣、變更、口徑、問數概況](docs/images/zh-TW/workbench.png) |
| **血緣** | **目錄** |
| ![血緣：選中表與檢查器](docs/images/zh-TW/lineage.png) | ![指標詳情：版本、表示式、維度與發布檢查](docs/images/zh-TW/catalog.png) |
| **問數回答** | **深色主題** |
| ![問數回答：確定性要點、模型解讀與熱力圖](docs/images/zh-TW/ask-answer.png) | ![深色主題的分析會話](docs/images/zh-TW/analysis-dark.png) |
| **資產檔案** | **欄位血緣** |
| ![資產檔案：從哪些表來、這張表、被誰用，以及活躍口徑、近期提問、結構變化](docs/images/zh-TW/asset-dossier.png) | ![每個欄位的來源、加工類型與一句說明，模型起草、負責人確認，表示式收起](docs/images/zh-TW/asset-dossier-fields.png) |
| **技能市場** | **分析過程** |
| ![技能市場：技能卡片、啟用開關與上傳入口](docs/images/zh-TW/skills.png) | ![分析過程時間線：每段推理、每次工具呼叫各佔一行，可單獨展開](docs/images/zh-TW/analysis-process.png) |

更多頁面（問數首頁、引用技能、報告的「待查明」、匯出、個人經驗、設定、登入頁）見[介面導覽](docs/product-tour.zh-TW.md)。

## 支援的資料庫

每種資料庫是一個引擎配接器。版本是本地示範環境中實際測試過的版本。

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

StarRocks 還能把外部表與 JDBC Catalog 追溯到背後的 MySQL 表。MySQL 支援檢視表欄位級血緣、唯讀問數與執行前核對；變更歸因需綁定 DDL 稽核表，例如已開啟表輸出的 `mysql.general_log`。實測該日誌也記錄執行失敗的 DDL，紀錄僅作候選證據，需與採集到的結構變化相互印證。MySQL 與 StarRocks 未綁定稽核表時，歸因狀態均為 `unsupported`，原因明確提示「未綁定稽核表」。

2026-11-01 的 DDL 實機驗證仍有邊界：SQL Server 示範實例時區偏移為 0，本地時間轉換 UTC 與跨日光節約時間未實機驗證；Oracle 使用自建統一稽核原則（CREATE / ALTER / DROP TABLE、CREATE / DROP VIEW、COMMENT、RENAME、TRUNCATE TABLE）與 `AUDIT_VIEWER`，無紀錄且無原則的 `not_enabled` 分支未實機驗證；StarRocks FE 時區為 UTC，非 UTC 換算未實機驗證，AuditLoader 剛安裝後的幾十秒內可能未記錄陳述式，此時歸因為未匹配。TiDB 借用 MySQL 方言；TiDB 的唯讀交易只有空實作，問數的唯讀依賴 SQL 校驗與唯讀帳號；DDL 作業記錄不含執行使用者，暫不支援變更歸因。Hive 沒有唯讀工作階段，問數的唯讀依賴 SQL 校驗與只有 SELECT 權限的查詢帳號；逾時由 Avelis 到期取消。Spark SQL 經 Spark Thrift Server 接入，檢視表定義按建立檢視表時的目前庫補全庫名。Trino 一個資料來源對應一個 Catalog，跨 Catalog 引用的表記為未採集來源。只接入 [SQLGlot](https://github.com/tobymao/sqlglot) 支援的引擎，或協定與 SQL 相容已支援引擎的資料庫，詳情見[引擎核驗紀錄](docs/engines/README.md)與 [ADR 0004](docs/decisions/0004-engine-adapters.md)（簡體中文）。

## 快速開始

前置條件：Docker Engine 24+ 與 Compose v2.24+（或 Docker Desktop）。

```bash
git clone https://github.com/shenhui027-arch/avelis.git
cd avelis/deploy/docker
cp avelis.example.toml avelis.toml
```

編輯 `avelis.toml`，填寫三個必填項：`[security] secret`、`[database] password`、`[redis] password`。初始管理員密碼可留空。然後啟動：

```bash
docker compose up -d --build
docker compose ps
```

等 `app` 顯示 `healthy` 後，瀏覽器開啟 `http://<伺服器 IP>:8080`。初始密碼未設定或留空時，用預設 `admin` / `123456` 登入，不強制改密，請登入後在介面修改密碼；明確設定了初始密碼時，用該密碼登入並按提示改密。

這套編排包含應用（介面 + 前端）、worker、PostgreSQL 與 Redis（Valkey），資料儲存在 Docker 資料卷。接下來在 **設定 → 資料來源** 新增資料來源，在 **設定 → 模型設定** 設定模型。使用外部資料庫、反向代理與 HTTPS、不用 Docker 部署、升級與備份，見[部署指南](docs/deployment.zh-TW.md)。

## 架構

```mermaid
flowchart LR
  UI[瀏覽器] -->|同一埠| APP
  subgraph Avelis
    APP[app：FastAPI 介面 /api<br/>+ 前端 React SPA]
    W[worker：採集、排程任務]
  end
  APP --> PG[(PostgreSQL 中繼資料庫)]
  W --> PG
  APP --> RD[(Redis / Valkey)]
  W --> RD
  APP -->|唯讀帳號| DB[(被治理的資料庫)]
  W -->|採集帳號| DB
  APP -->|問題、中繼資料與查詢結果（可關閉）| LLM[[模型服務]]
```

- **後端** `backend/`：Python 3.12、FastAPI、SQLAlchemy + Alembic、SQLGlot、LangGraph。
- **前端** `frontend/`：React、Vite、TypeScript，只透過 `/api` 存取後端，型別由 OpenAPI 生成。
- **儲存**：中繼資料庫只支援 PostgreSQL；Redis 用於任務喚醒、快取、鎖與權杖吊銷。
- **部署**：生產模式下後端同時託管建置好的前端，一個埠即可存取；worker 用同一映像的獨立程序執行。

詳見[架構與治理說明](docs/architecture.zh-TW.md)與[架構決策記錄](docs/decisions/)（簡體中文）。

## 設定

部署使用一份帶中文註釋的 TOML 設定檔 [`deploy/docker/avelis.example.toml`](deploy/docker/avelis.example.toml)（複製為 `avelis.toml`）。必填項：

| 設定 | 說明 |
|---|---|
| `[security] secret` | 主金鑰（至少 16 個字元），加密資料來源密碼與模型金鑰、簽發登入權杖；上線後不要更換 |
| `[database] password` | PostgreSQL 中繼資料庫密碼；使用外部庫時同時填 host、port、name、user |
| `[redis] password` | Redis 密碼 |

`[bootstrap] initial_admin_password` 選填，留空使用預設密碼 `123456`，不校驗強度、不強制改密，請登入後在介面修改。明確填寫時須為 12–128 個字元、不包含使用者名稱、至少 4 種不同字元，首次登入強制改密。使用者名稱預設為 `admin`，可透過 `initial_admin_username` 修改；已有啟用的管理員時跳過，不修改已有帳號。

自動遷移與首個管理員初始化預設開啟，即使未寫 `[bootstrap]` 區段也會執行。MCP 同樣預設開啟，可直接使用 **設定 → MCP 接入**；未設定 `AVELIS_PUBLIC_URL` 時依本次請求的 scheme、Host 與 ASGI `root_path` 推導對外地址。反向代理後請正確設定 `AVELIS_FORWARDED_ALLOW_IPS` 並保留 Host，或直接設定 `AVELIS_PUBLIC_URL`；不需要 MCP 時可設 `AVELIS_MCP_ENABLED=false`。分析的中繼資料圖證據發現與證據解釋也預設開啟（仍屬實驗特性），沒有模型或中繼資料圖時跳過額外證據；可分別用 `AVELIS_ANALYSIS_RETRIEVAL=false`、`AVELIS_ANALYSIS_INVESTIGATION=false` 關閉。

優先順序：環境變數 `AVELIS_*` > `.env` 檔案 > 設定檔 > 內建預設值；密碼也可以從檔案讀取（`password_file` / `AVELIS_*_FILE`）。啟動時校驗設定，出錯會指出哪一項、怎麼改。全部設定項見[設定參考](docs/configuration.zh-TW.md)。

## 開發

```bash
# 後端：http://127.0.0.1:8000，介面文件 /api/docs
cd backend
uv sync
uv run python -m avelis.bootstrap migrate
uv run uvicorn avelis.api.app:app --port 8000
uv run python -m avelis.jobs          # worker，另開一個終端

# 前端：http://127.0.0.1:5173，/api 代理到 8000
cd frontend
pnpm install
pnpm dev
```

本地示範環境（StarRocks、MySQL、PostgreSQL、Valkey 與合成資料）、示範帳號、單元測試與一條命令復現驗收，見[開發指南](docs/development.zh-TW.md)。

## 文件

| 讀者 | 文件 |
|---|---|
| 使用者 | [介面導覽](docs/product-tour.zh-TW.md) |
| 維運 | [部署指南](docs/deployment.zh-TW.md) · [設定參考](docs/configuration.zh-TW.md) |
| 開發者 | [開發指南](docs/development.zh-TW.md) · [架構與治理說明](docs/architecture.zh-TW.md) · [開發路線圖](docs/roadmap.zh-TW.md) · [文件規範](docs/documentation-guide.zh-TW.md) |
| 設計決策 | [架構決策記錄](docs/decisions/)（簡體中文） |

完整索引見 [docs/README.md](docs/README.zh-TW.md)。

## 路線圖

驗證安全、介面與無障礙、代理能力、資料合規與可觀測性四個階段已隨 v1.1.0 發布。接下來計劃的方向（不承諾日期），詳情與邊界約束見[開發路線圖](docs/roadmap.zh-TW.md)：

- **M5 前的產品階段**（依序）：v1.3 證據發現與冷啟動（依據鏈路、歷史 SQL 批次匯入已核驗查詢庫、複雜試點數倉上的一輪評測）→ v1.4 MCP 雙模式（上下文檢索與受治理唯讀查詢、整次分析委派）→ v1.5 經驗去重與衝突裁決、定時報告經通用 Webhook 投遞 → v1.6 共享看板（卡片、分享、複製、版本與定時重新整理）。
- **大規模擴充與高可用（M5，最後）**：分片雜湊鏈與串流清理、萬表級增量採集與全文索引、多副本並行 worker 與跨副本 SSE、物件儲存與 Helm 部署。
- **持續方向**：更多引擎的外部 Catalog 與物化檢視表；問數表達能力（衍生指標巢狀、按週 / 月時間粒度、佔比）。

版本變化見[更新日誌](CHANGELOG.md)。

## 參與貢獻

歡迎參與。請先閱讀[貢獻指南](CONTRIBUTING.md)並遵守[行為準則](CODE_OF_CONDUCT.md)。安全漏洞請按[安全策略](SECURITY.md)私下報告，不要開公開 issue。

## 授權

Avelis 採用 [Apache License 2.0](LICENSE) 開源授權。
