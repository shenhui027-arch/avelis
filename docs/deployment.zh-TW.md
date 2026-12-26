# 部署指南

[English](deployment.en.md) | [简体中文](deployment.md) | 繁體中文

本文說明如何把 Avelis 部署為一個可存取的服務：Docker Compose 一鍵部署、單容器執行、使用外部 PostgreSQL / Redis、不用 Docker 部署，以及升級、備份與排障。全部設定項見 [configuration.md](configuration.zh-TW.md)。

> 本文的部署編排（`deploy/docker/`，Compose 專案名 `avelis`）與本地開發用的示範環境（`deploy/demo/`，專案名 `avelis-demo`）相互獨立：專案名、網路、資料卷都不同，部署不會重建或刪除示範容器。

## 1. 部署形態

```mermaid
flowchart LR
  B[瀏覽器] -->|http://IP:埠| APP
  subgraph Compose[Compose 專案 avelis]
    CFG[config<br/>一次性：校驗 avelis.toml]
    APP[app<br/>API + 前端靜態資源<br/>單埠]
    W[worker<br/>採集、定時分析、清理]
    PG[(postgres<br/>中繼資料庫)]
    RD[(redis<br/>Valkey)]
  end
  CFG -.密碼.-> PG
  CFG -.密碼.-> RD
  APP --> PG
  APP --> RD
  W --> PG
  W --> RD
  APP -->|唯讀帳號| SRC[(被治理的資料庫)]
  W -->|採集帳號| SRC
```

- **config**：一次性容器。校驗 `avelis.toml`，有錯誤就列印中文說明並退出（其餘服務不會啟動）；通過後把中繼資料庫與 Redis 的密碼交給內建的 postgres、redis 服務，所以密碼只需要在 `avelis.toml` 裡寫一次。
- **app**：`python -m avelis.server`。同一埠提供 `/api`（介面，文件在 `/api/docs`）與建置好的前端（其他路徑回退到 `index.html`，由前端路由處理）。啟動時自動遷移中繼資料庫、建立首個管理員。
- **worker**：`python -m avelis.jobs`。執行採集任務、定時採集與定時分析、超期歷史清理。與 app 同一映像、同一設定，單獨一個容器。
- **postgres**：中繼資料庫（只支援 PostgreSQL，也存放問數代理的會話狀態）。
- **redis**：Redis 協議服務（映像為 Valkey 8），用於任務喚醒、快取、鎖、權杖吊銷，以及分析執行中的即時過程（推理文字與正在執行的工具，僅用於顯示，自動過期）。

映像由儲存庫根目錄的多階段 `Dockerfile` 建置：pnpm 建置前端 → uv 按鎖檔案安裝後端依賴 → 執行映像（Python 3.12，非 root 使用者 `avelis`，UID 10001，帶健康檢查與中文字型）。

部署目錄 `deploy/docker/` 裡的檔案：

| 檔案 | 用途 |
|---|---|
| `avelis.example.toml` | 設定樣例（帶中文註釋）。複製為 `avelis.toml` 後填寫 |
| `compose.yaml` | 編排：config、app、worker、postgres、redis |
| `compose.external.yaml` | 疊加檔案：使用外部 PostgreSQL / Redis 時停用內建服務 |
| `.env.example` | 可選的編排引數（對外埠、映像名），不含應用設定 |

## 2. 用 Docker Compose 部署

### 2.1 前置條件

- Docker Engine 24+ 與 Compose v2.24+（Docker Desktop 亦可）。
- 記憶體：應用與 worker 合計約 1 GB，PostgreSQL 與 Redis 另計。
- 能從伺服器存取被治理的資料庫（採集帳號、唯讀查詢帳號）與模型服務（如使用真實模型）。

### 2.2 複製設定樣例

```bash
cd deploy/docker
cp avelis.example.toml avelis.toml
```

### 2.3 填寫設定

用文字編輯器開啟 `avelis.toml`，填寫標為【必填】的 3 項（生成隨機值：`openssl rand -hex 32`）：

| 設定 | 說明 |
|---|---|
| `[security] secret` | 主金鑰，至少 16 個字元。加密資料來源密碼、模型金鑰並簽發登入權杖。**上線後不要更換**，否則已儲存的密碼與金鑰無法解密 |
| `[database] password` | 中繼資料庫密碼。使用內建 postgres 時，它首次啟動就用這個密碼初始化 |
| `[redis] password` | Redis 密碼。使用內建 redis 時，它用這個密碼啟動 |

`[bootstrap] initial_admin_password` 選填：未設定或留空時，首個管理員預設使用 `admin` / `123456`。新建的本機帳號首次登入必須變更密碼。明確填寫時須為 12–128 個字元、不包含使用者名稱、至少 4 種不同字元。使用者名稱可透過 `initial_admin_username` 修改。

`bootstrap.auto_migrate` 與 `bootstrap.auto_init_admin` 預設均為 `true`，不寫 `[bootstrap]` 區段也會自動遷移並初始化管理員。MCP 預設開啟，部署後可直接使用「設定 → MCP 接入」及 `/mcp`、`/oauth/*`、`/.well-known/*`，無須設定 `AVELIS_MCP_ENABLED=true` 或先填寫對外地址。未設定 `AVELIS_PUBLIC_URL` 時，後端用請求經 uvicorn 處理後的 scheme、Host 與 ASGI `root_path` 推導 issuer 和資源地址；在完整授權與存取流程中保持同一主機名稱。若不需要 MCP，可明確設定 `AVELIS_MCP_ENABLED=false`。

其餘各項（業務時區、登入時長、查詢超時與行數上限、分析預算、日誌級別、是否自動遷移等）都有預設值，按需修改。`avelis.toml` 含密碼，請限制讀取權限，並確保容器使用者（UID 10001）能讀到：

```bash
chmod 640 avelis.toml && sudo chgrp 10001 avelis.toml    # Linux；Docker Desktop 不需要
```

改埠（預設 8080）時，複製 `.env.example` 為 `.env` 並修改 `AVELIS_HTTP_PORT`。

### 2.4 啟動

```bash
docker compose up -d --build
docker compose ps
```

首次啟動會建置映像（約數分鐘，需要聯網下載依賴；建置機要經代理上網時，先單獨建置：`docker compose build --build-arg HTTP_PROXY=http://代理:埠 --build-arg HTTPS_PROXY=http://代理:埠`，代理只用於建置，不會寫進映像，再執行 `docker compose up -d`）。啟動順序：config 校驗設定 → postgres、redis 就緒 → app 遷移中繼資料庫、建立首個管理員、開始監聽 → 就緒檢查 `/api/health/ready` 通過後 app 變為 `healthy` → 啟動 worker。

設定有誤時 `docker compose up` 會提示 config 服務失敗，用下面的命令檢視哪一項、怎麼改：

```bash
docker compose logs config
```

### 2.5 瀏覽器存取

編排預設只監聽 `127.0.0.1`，在伺服器本機瀏覽器開啟 `http://127.0.0.1:8080`。未設定初始密碼時，用預設 `admin` / `123456` 登入後在介面修改密碼；明確設定了初始密碼時，用該密碼登入並按提示改密。從其他機器存取時，先修改預設管理員密碼，再在 `.env` 把 `AVELIS_BIND_ADDRESS` 設為 `0.0.0.0` 或具體網卡地址，存取 `http://<伺服器 IP>:8080`；生產環境建議放在 HTTPS 反向代理之後。之後在介面裡依次：設定模型（設定 → 模型設定）→ 登記資料來源並採集 → 建業務域與使用者 → 發布口徑。

### 2.6 常用操作

```bash
docker compose logs -f app worker                                  # 檢視日誌
docker compose run --rm app python -m avelis.config check          # 檢視生效設定（密碼脫敏）
docker compose exec app python -m avelis.bootstrap migrate         # 全新安裝時手動遷移，既有站點見第 8 節
docker compose exec app python -m avelis.bootstrap init-admin      # 手動建立首個管理員
docker compose exec app python -m avelis.bootstrap verify-history  # 核驗變更留存的雜湊鏈
docker compose down                                                # 停止（保留資料卷）
```

修改 `avelis.toml` 後，用 `docker compose up -d --force-recreate` 讓設定生效：它會重新執行 config 校驗並重建全部容器（資料保留在資料卷）。只執行 `docker compose up -d` 不會重建已在執行的容器，新設定不生效。

- **改 Redis 密碼**：直接改 `[redis] password` 後執行上面的命令即可（redis 隨之用新密碼重啟）。
- **改中繼資料庫密碼**：內建 postgres 只在首次初始化時讀取密碼。先在庫裡改：`docker compose exec postgres psql -U avelis -d avelis -c "ALTER USER avelis PASSWORD '新密碼'"`，再改 `[database] password` 並執行上面的命令。
- **不要改 `[security] secret`**：已儲存的資料來源密碼與模型金鑰都用它加密。

### 2.7 存取被治理的資料庫

資料來源的主機地址是從**容器內部**連線的：

- 資料庫在其他伺服器上：直接填它的主機名或 IP。
- 資料庫在部署 Avelis 的同一臺機器上：填 `host.docker.internal`（Compose 已為 Linux 配好 `host-gateway` 對映；Docker Desktop 自帶）。不要填 `127.0.0.1`，那是容器自己。
- 資料庫也在 Docker 裡：可以把它所在的網路加到 `app` 與 `worker`（Compose 覆蓋檔案裡的 `networks`），再用服務名存取。

## 3. 使用外部 PostgreSQL / Redis

1. 在外部 PostgreSQL 建好庫與帳號（帳號需要能在該庫建表與模式；代理會話狀態存放在模式 `avelis_agent`）。
2. 在 `avelis.toml` 的 `[database]`、`[redis]` 填外部服務的地址、埠、帳號、密碼（以及 `sslmode`、`ssl`）。
3. 疊加 `compose.external.yaml` 啟動，內建的 postgres、redis 不再啟動：

   ```bash
   docker compose -f compose.yaml -f compose.external.yaml up -d --build
   ```

   也可以在 `.env` 寫 `COMPOSE_FILE=compose.yaml:compose.external.yaml`（Windows 用分號），之後照常 `docker compose up -d`。只有一個用外部服務時，刪掉 `compose.external.yaml` 裡另一個服務的設定。

## 4. 單容器執行

已有外部 PostgreSQL 與 Redis 時，可以只執行映像：

```bash
docker build -t avelis:1.13.0 .                       # 在儲存庫根目錄建置
docker run -d --name avelis -p 8080:8000 \
  -v "$PWD/avelis.toml:/etc/avelis/avelis.toml:ro" \
  -v avelis-skills:/var/lib/avelis/skills \
  avelis:1.13.0
docker run -d --name avelis-worker --no-healthcheck \
  -v "$PWD/avelis.toml:/etc/avelis/avelis.toml:ro" \
  -v avelis-skills:/var/lib/avelis/skills \
  avelis:1.13.0 python -m avelis.jobs
```

映像預設讀取 `/etc/avelis/avelis.toml`；映像自帶的健康檢查針對 API，worker 容器用 `--no-healthcheck` 關閉。`[database]`、`[redis]` 寫外部服務的地址；`[bootstrap] auto_migrate`、`auto_init_admin` 預設均為 `true`，可省略。也可以不掛載設定檔，全部用 `-e AVELIS_*` 環境變數傳入。
技能套件儲存在 `[skills] dir`（預設為 `/var/lib/avelis/skills`）。Compose 將具名磁碟區 `skills` 同時掛載到 `app` 與 `worker`。多執行個體部署時，所有 app 和 worker 都須共用同一個儲存目錄，並具備讀寫權限。變更儲存路徑時，掛載位置也須一併調整。

## 5. 反向代理與 HTTPS

生產環境建議在前面放一個反向代理（Nginx、Caddy、雲負載均衡）終止 HTTPS，並保持 `AVELIS_BIND_ADDRESS` 的預設值 `127.0.0.1` 只讓本機代理存取。登入失敗限流按「帳號 + 來源地址」計數；MCP 未設定對外地址時還要使用正確的外部 scheme 與 Host。代理須保留 Host（含埠），傳遞 `X-Forwarded-For` 與 `X-Forwarded-Proto`，並把代理地址寫進 `avelis.toml` 的 `[server] forwarded_allow_ips`（或 `AVELIS_FORWARDED_ALLOW_IPS`，只寫可信代理，`"*"` 表示全部信任）。`python -m avelis.server` 預設將代理標頭處理放在 ASGI 應用內，以在 `X-Forwarded-For` 生效前保留直連代理對端 IP 給 Forward Auth 驗證；若脫離 `avelis.server` 直接啟動 `uvicorn`，請加上 `--no-proxy-headers` 或為 Forward Auth 設定 `X-Forwarded-Auth-Secret`。也可直接把 `[server] public_url`（`AVELIS_PUBLIC_URL`）設為使用者實際存取的地址（如 `https://avelis.example.com`）。後端不額外信任 `X-Forwarded-Host` 等轉送標頭；使用路徑前綴時須正確設定 ASGI `root_path` 並讓代理保留相應公開路徑。

Nginx 示例（同步分析介面最長等待約 7 分鐘，讀超時要留足）：

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 600s;
    client_max_body_size 10m;
}
```

## 6. 不用 Docker 部署

適用於已有 Python 3.12、Node.js 24 與 pnpm 的伺服器。直接在伺服器安裝還需準備 [Pillow 建置相依套件](development.zh-TW.md#前置條件)。

```bash
# 1. 建置前端
cd frontend
pnpm install --frozen-lockfile
pnpm build                                   # 產物在 frontend/dist

# 2. 安裝後端
cd ../backend
uv sync --frozen --no-dev

# 3. 設定：複製樣例並填寫，另外取消註釋 [server] 的 host、port、frontend_dir
cp ../deploy/docker/avelis.example.toml /etc/avelis/avelis.toml
#    [server] host = "0.0.0.0"、port = 8000、frontend_dir = "frontend/dist"
#    [database] / [redis] 填實際地址

# 4. 檢查設定並啟動（/etc/avelis/avelis.toml 會被自動讀取；其他位置用 AVELIS_CONFIG 指定）
uv run python -m avelis.config check
uv run python -m avelis.server               # API + 前端，單埠；按設定自動遷移與建立管理員
uv run python -m avelis.jobs                 # worker，另起一個程序
```

兩個程序建議交給 systemd 或其他程序管理器託管並設定自動重啟。

## 7. 離線交付（伺服器不能存取外網）

> 既有站點請先參閱第 7.1 與第 8 節。完成停寫與備份後，才能啟動新映像。

映像是自包含的：前端建置產物、全部 Python 依賴、中文字型與 tiktoken 編碼表都在建置時裝進映像，執行映像裡沒有 uv / pnpm，啟動與執行時不會下載任何依賴。伺服器不能存取外網時，在能聯網的機器上建置並匯出映像，拷到伺服器匯入：

```bash
# 聯網機器（儲存庫根目錄）
docker build -t avelis:1.13.0 .
docker pull postgres:18-alpine
docker pull valkey/valkey:8-alpine
docker save avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine | gzip > avelis-1.13.0-images.tar.gz   # 約 260 MB

# 伺服器（把映像包與 deploy/docker 目錄拷過去）
docker load -i avelis-1.13.0-images.tar.gz
cd deploy/docker
cp avelis.example.toml avelis.toml   # 填寫
docker compose up -d --no-build --pull never
```

`--no-build --pull never` 保證只使用已匯入的映像，缺映像時直接報錯，而不會嘗試聯網。使用外部 PostgreSQL 或 Redis 時，歸檔只需包含實際啟用的映像，不必打包已停用的內建依賴。

**架構與跨平台打包**：最簡單的做法是在與目標伺服器相同 CPU 架構的機器上建置並打包。若必須在其他架構的宿主機上跨平台打包（例如在 arm64 機器上為 x86_64 伺服器出包），應用映像建置與所有啟用的內建依賴拉取都必須明確指定**同一個**目標平台，避免出現 `amd64` 應用混配 `arm64` 資料庫或快取的混合歸檔：

```bash
# 跨平台打包範例（目標伺服器為 linux/amd64）
docker build --platform=linux/amd64 -t avelis:1.13.0 .
docker pull --platform=linux/amd64 postgres:18-alpine
docker pull --platform=linux/amd64 valkey/valkey:8-alpine

# 打包前在乾淨的目標架構映像庫中核對每個待匯出映像的架構，確認全部一致後再用一般 docker save 匯出（無須依賴較新 Docker API 的 docker save --platform）
for img in avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine; do
  docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$img"
done
docker save avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine | gzip > avelis-1.13.0-images.tar.gz
```

### 7.1 離線升級既有站點

**既有站點先依第 8 節安排維護。** 第 7 節的整套服務啟動命令僅用於全新安裝。跨版本建置時，請為每個提交使用獨立的映像標籤，並保留舊映像與其 ID。

既有站點保留原本的 `deploy/docker` 目錄與 `.env` 時，Compose 優先使用 `.env` 裡非空的 `AVELIS_IMAGE`。早期版本的範例（如 v1.0.11）把它寫死成當時的版本號，匯入新映像不會改變這一項：舊映像還在本機時，服務會繼續用舊映像啟動，健康檢查照樣通過；舊映像已刪除時則因缺映像而報錯。停機前、啟動後各檢查一次：

```bash
cd deploy/docker
# 停機前：在與正式啟動相同的目錄、環境和參數下，列出實際要用的映像
docker compose config --images
# 結果裡的 avelis 映像應與本次匯入的版本一致（如 avelis:1.13.0）。不一致時只改 .env 裡的 AVELIS_IMAGE 這一行
# （或刪掉它，使用 Compose 的預設值），不要用範例覆蓋整個 .env 或 avelis.toml

# 依第 8 節完成停寫、備份、遷移與分批啟動後，再執行下列檢查
# 啟動後：核對 app 與 worker 實際執行的映像 ID，應與匯入的映像相同
docker compose ps --format '{{.Service}} {{.Image}}'
docker image inspect --format '{{.Id}}' avelis:1.13.0
docker inspect --format '{{.Name}} {{.Image}}' $(docker compose ps -q app worker)
```

最後在介面上手動採集一個資料來源，確認 worker 能領取並執行任務。

## 8. 升級

**跨越 0040 時必須安排維護時段，禁止新舊程序混用。** 0040 將所有看板歷史版本中卡片最上層的 `kind` 和 `preference` 移入 `presentation`。v1.9.0 的 worker 重新整理看板時仍會讀取 `card["kind"]`，遷移後領取的任務會失敗。Compose 的啟動相依設定與遷移鎖均不會停止已在執行的舊 worker。Kubernetes 部署請依[專用步驟](deploy-kubernetes.md)操作。

| 建置版本 | Alembic head | 從上一列升級的變更 |
|---|---|---|
| v1.9.0 | `0039_analysis_request_key` | 舊版卡片格式 |
| v1.9.1 | `0041_dashboard_widgets` | 經過 `0040_dashboard_surfaces`，再拆分多元件卡片 |
| v1.10.0–v1.12.0 | `0042_dashboard_presentation` | 補齊歷史卡片座標，轉換分析檢查點 |
| v1.13.0 | `0044_session_revocations` | 透過 `0043_client_action_receipts` 新增操作回執，再儲存工作階段撤銷紀錄 |

從 v1.12.0（0042）升級至 v1.13.0 會依序執行 0043、0044。從 0039 或 0041 可直接遷移至目標版本，無須啟動中間版本。升級前請從目前的修訂版在隔離環境演練遷移與還原，並核對目標映像的摘要與遷移檔案。同名的 `avelis:1.13.0` 映像可能來自不同建置。

**升級至 `0044_session_revocations`。** 0043 新增用戶端操作回執。0044 在中繼資料庫新增 `session_revocation`，僅儲存登出或續期時吊銷的憑證編號與 UTC 到期時間，worker 分批清理到期紀錄。依下文停寫、備份並遷移後，再啟動新版 app 和 worker。升級前僅存在 Redis 的吊銷紀錄不會回填，請保留原有快取，直到相關憑證全部到期。驗收時以測試帳號續期一次，確認舊憑證回傳 401，新憑證仍可存取。

回復舊版會捨棄吊銷紀錄。只要仍有未到期的紀錄，0044 就會拒絕降級。請保持停寫，待紀錄到期後再降級，避免已登出的工作階段重新取得存取權。

### 8.1 停寫與排空任務

1. 保存舊映像、設定、主金鑰與排程設定，備妥目標映像。關閉外部流量（含 API 與 MCP），保留維運管道。暫停外部觸發器與定時採集、分析、看板重新整理，等候處理中的請求完成。內建排程隨 worker 執行，關閉入口後仍可能有任務進入佇列。
2. 保留舊 worker 處理既有任務。在中繼資料庫執行下列唯讀查詢，記錄版本，等候第二個查詢傳回零筆。Redis 佇列長度與彙總心跳均無法證明任務已排空。

   ```sql
   SELECT version_num FROM alembic_version;
   SELECT id, kind, status, worker_id, lease_until FROM job WHERE status IN ('queued', 'running');
   ```

3. 停止連線至該資料庫的所有舊 app 和 worker（含其他主機上的執行個體、手動啟動的程序與副本），並暫停可能重新啟動它們的程序管理器。在 `deploy/docker` 執行下列命令，確認沒有舊執行個體仍在運作，再執行上面的 SQL 查詢。若仍有任務或舊程序，先暫停升級，在原版本上查明原因並排空任務。確認停寫後，依第 9 節製作成對備份。

   ```bash
   docker compose stop app worker
   docker compose ps --all app worker
   ```

### 8.2 遷移與恢復服務

保持 PostgreSQL 和 Redis 可用。將 `.env` 的 `AVELIS_IMAGE` 指向準備好的目標映像，在 `avelis.toml` 的 `[bootstrap]` 下設定 `auto_migrate = false`，由一次性容器執行遷移。使用外部服務時沿用第 3 節的疊加參數。每一步成功後再繼續，若失敗則保持停寫並依第 9 節還原。

```bash
docker compose config --images
docker compose run --rm --no-deps --pull never app python -m avelis.bootstrap migrate
# 確認 alembic_version 與目標 head 一致後，再啟動 app
docker compose up -d --no-deps --no-build --pull never --force-recreate --wait app
curl -fsS http://127.0.0.1:8080/api/health/ready
```

使用實際的監聽位址與連接埠檢查，等候 HTTP 200，並確認 `current` 和 `head` 均等於預期版本。此端點只在關閉自動遷移時傳回版本。確認 app 映像 ID 正確且舊程序均已退出後，再啟動 worker。

```bash
docker compose up -d --no-deps --no-build --pull never --force-recreate worker
```

依第 7.1 節核對所有執行個體的映像 ID。管理員透過 `GET /api/system/status` 檢視活躍的 worker。請在測試副本上確認升級前的看板與新建的看板都能開啟、重新整理及還原歷史版本，並核對版面配置與資料。若保留 `auto_migrate = false`，後續升級也須手動執行遷移。

即使部分卡片失敗，重新整理任務仍可能傳回 `job.status = succeeded`。請手動重新整理含資料卡片的測試看板，將下方 `<job_id>` 換成重新整理端點傳回的任務 ID。確認 `worker_id` 屬於新版執行個體、兩個狀態均為 `succeeded`、`cards_total` 大於零且 `cards_failed` 為零，再恢復排程與流量。

```sql
SELECT worker_id, status, result->>'status' AS refresh_status,
       result->>'cards_total' AS cards_total, result->>'cards_failed' AS cards_failed
FROM job WHERE kind = 'dashboard_refresh' AND id = '<job_id>';
```

## 9. 備份與恢復

**升級失敗時，請勿只切回舊映像或直接將資料庫降版。** 0039 無法表示部分新版配置，0040 的降版可能被拒絕。還原會捨棄備份後的寫入，請先保留失敗時的狀態與日誌。

停寫後，同批備份完整的 PostgreSQL 中繼資料庫（含 `avelis_agent`）、技能磁碟區（含隱藏的 `.versions`）與設定（`avelis.toml`、`.env`）。使用物件儲存時，請為整個技能前綴建立快照，包含 `versions/` 與 `published/`。妥善保存原有的 `[security] secret`，以便解密已儲存的密碼。記錄映像 ID、資料庫版本與備份編號，並在隔離環境驗證備份能否還原。

只有確認資料庫已回到遷移 `0026` 之前且技能資料表均已不存在時，才可將舊技能磁碟區移出使用路徑，並另行保留整個磁碟區。

```bash
# 內建 PostgreSQL 備份範例，請將檔案儲存在本批備份專用的受保護目錄
docker compose exec -T postgres pg_dump -U avelis -d avelis -Fc > avelis.dump
```

還原時保持入口與排程關閉，停止所有新舊 app、worker 和遷移程序。將資料庫備份還原至空的資料庫，將技能備份還原至空磁碟區或獨立前綴。以下範例假設已備妥名為 `avelis_restore` 的空資料庫。

```bash
docker compose exec -T postgres pg_restore -U avelis -d avelis_restore --exit-on-error < avelis.dump
```

還原至新的 Compose 具名磁碟區時，請在 Compose 設定中將 app 和 worker 的技能掛載都指向該磁碟區。只修改 `[skills] dir` 不會切換磁碟區。

核對原資料庫版本與技能檔案後，還原舊設定與金鑰，指向已還原的資料庫和技能儲存空間，固定原映像並關閉自動遷移。略過遷移命令，依第 8.2 節的順序重建 app，核對版本後再重建 worker。確認舊看板資料、歷史版本、技能與任務都運作正常後，再恢復排程與流量。

## 10. 排障

| 現象 | 排查 |
|---|---|
| `docker compose up` 報 `bind source path does not exist: …avelis.toml` | 還沒有複製設定樣例，執行 `cp avelis.example.toml avelis.toml` |
| `service "config" didn't complete successfully` | 設定有誤：`docker compose logs config` 列出每一項問題與修改方法 |
| app 一直不是 `healthy` | `docker compose logs app`；`/api/health/ready` 會給出中繼資料庫或 Redis 哪一項不通 |
| 登入頁能開啟但沒有管理員 | 查看 app 日誌：檢查 `auto_init_admin` 是否啟用、明確設定的初始密碼是否合規、是否有同名使用者衝突或中繼資料庫錯誤。修正後執行 `docker compose exec app python -m avelis.bootstrap init-admin`；初始密碼留空時使用預設 `123456` |
| 內建 postgres 報密碼錯誤 | 內建 postgres 只在**首次**初始化時使用密碼；之後改了 `[database] password`，需要先在庫裡 `ALTER USER avelis PASSWORD '…'` |
| 採集或問數連不上資料庫 | 資料來源地址是從容器裡連線的，見 2.7 |
| 更換 `secret` 後資料來源報密碼錯誤 | 已儲存的密碼無法用新金鑰解密：換回原金鑰，或在資料來源詳情裡重新填寫密碼 |
