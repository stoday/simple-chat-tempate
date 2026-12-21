# CentOS 7.9 Legacy GPU 部署相容性研究

> 索引更新 2026-12-21 14:15（台北時間）｜整理基準 HeranChat **v1.9.3**（`3f5998b`）
>
> 歷史研究。相容性與套件版本沿用原研究日期。實際操作見[部署指南](CENTOS_GPU_DOCKER_DEPLOYMENT.md)，升級前先看[索引遷移](CHROMADB_MIGRATION.md)。

> 研究日期：2026-09-10  
> 適用範圍：全新 CentOS Linux 7.9.2009、Linux 3.10、x86_64，部署本 repo 的 Docker Compose 應用、獨立 Ollama 容器及 NVIDIA GPU。  
> 性質：依第一方文件與 repo 靜態檢查得出的 legacy 可行性評估，不等同於已在一台全新 CentOS 7 主機完成端到端驗證。

## 結論先行

**有條件可做，但不應視為 2026 年仍受完整支援的標準部署。** CentOS 7 已於 2024-06-30 EOL；現行 Docker Engine、NVIDIA Container Toolkit 與 NVIDIA 驅動安裝指南也已不把 CentOS 7 列為主要受支援平台。因此，若目標是「可維護、持續取得安全更新、能直接跟隨 latest」，結論是 **NO-GO：應先升級作業系統**。

若因硬體或既有環境限制必須重建，則可以把它當作一套**凍結版本、離線可回復、逐關卡驗證的 legacy appliance**。建議基線如下：

| 元件 | Legacy 基線 | 判定 |
|---|---:|---|
| CentOS | 7.9.2009 Vault | 可取得，但 EOL、無安全更新 |
| Kernel | `3.10.0-1160.*.el7.x86_64`，以實際 `uname -r` 為準 | 必須有完全相符的 `kernel-devel` / `kernel-headers` |
| Docker CE | `26.1.4-1.el7` | Docker 官方 EL7 repo 中最後一版；套件存在不代表 2026 年受支援 |
| Docker CLI | `26.1.4-1.el7` | 同上 |
| containerd.io | `1.6.33-3.1.el7` | Docker 官方 EL7 repo 中最後一版 |
| Buildx plugin | `0.14.1-1.el7` | Docker 官方 EL7 repo 中最後一版 |
| Compose plugin | `2.27.1-1.el7` | Docker 官方 EL7 repo 中最後一版；應使用 `docker compose` |
| NVIDIA driver | `550.90.12` | 當時官方 release notes 明列 CentOS/RHEL 7.9；是否適用仍取決於 GPU 型號 |
| NVIDIA Container Toolkit | 既有成功主機的精確版本；否則以 `1.14.6-1` 全套同版作候選 | `1.14.6` 是最後一份明列 CentOS 7 的官方支援矩陣；與 Docker 26 的組合仍須實測 |
| Ollama | **不可用 `latest` 當部署規格** | 先在目標硬體驗證，再記錄 image digest 並 `docker save` |
| App images | **不可只依目前浮動 Dockerfile 重建** | 在受支援的新系統預建、測試、釘 digest，再搬到 CentOS 7 較可靠 |

整體最重要的硬性關卡是：

1. Docker data-root 的 backing filesystem 必須支援 `overlay2`；XFS 必須是 `ftype=1`。
2. GPU compute capability、550 driver 與欲固定的 Ollama image 必須形成一組實測可用的組合。
3. NVIDIA driver 編譯所用的 `kernel-devel` 必須與**正在執行的 kernel 完全一致**。
4. 必須驗證 SELinux Enforcing 下 repo 的 bind mount 可讀寫；目前 Compose 的 `:rw` 沒有 `:Z`。
5. 必須在保存離線 artifacts 前完成真正的 build、啟動、GPU 推論、資料持久化與重開機測試。

## 證據標籤

- **已確認**：官方來源直接陳述，或 repo 目前檔案可直接觀察。
- **推論**：由官方相容性原則與 repo 組合推得，仍需目標機實測。
- **未知**：缺少目標主機、GPU 型號或已成功環境的精確 artifacts，現在不能誠實保證。

## 1. CentOS 7 EOL 與 Vault

### 已確認

- CentOS Linux 7 已在 **2024-06-30** 結束生命週期，EOL 後不再發布更新。
- 7.9.2009 的 Base、Updates、Extras 已封存到 CentOS Vault。
- Vault 頁面明確警告封存內容**不再更新，也不會收到安全更新**。

官方來源：

- [CentOS 官方：CentOS Linux 7 EOL 日期](https://blog.centos.org/2023/04/end-dates-are-coming-for-centos-stream-8-and-centos-linux-7/)
- [CentOS Vault 7.9.2009 Base](https://vault.centos.org/7.9.2009/os/x86_64/)
- [CentOS Vault 7.9.2009 Updates](https://vault.centos.org/7.9.2009/updates/x86_64/)
- [CentOS Vault 7.9.2009 Extras](https://vault.centos.org/7.9.2009/extras/x86_64/)

### 建議

不要再依賴已失效的 mirrorlist，也不要把第三方下載來的 `.repo` 檔直接覆蓋系統設定。應新增明確、可稽核的 Vault repo，保留 CentOS GPG 驗證，例如：

```ini
[centos7-vault-base]
name=CentOS-7.9.2009 - Base
baseurl=https://vault.centos.org/7.9.2009/os/$basearch/
enabled=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7

[centos7-vault-updates]
name=CentOS-7.9.2009 - Updates
baseurl=https://vault.centos.org/7.9.2009/updates/$basearch/
enabled=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7

[centos7-vault-extras]
name=CentOS-7.9.2009 - Extras
baseurl=https://vault.centos.org/7.9.2009/extras/$basearch/
enabled=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7
```

先封存原 repo 設定、停用舊的 Base/Updates/Extras，再啟用上述 repo。正式重建最好使用內部唯讀 mirror 或已校驗的 RPM bundle，避免每次重建都受 Vault、舊 CA/TLS 與外部網路狀態影響。

### Go / No-Go

- **GO**：Vault 或內部 mirror 可用、GPG 驗證成功、系統時間正確。
- **NO-GO**：只能用 `sslverify=0`、`gpgcheck=0` 或來路不明的 repo 才能繼續。
- **NO-GO（正式環境）**：組織要求有受支援 OS 或持續安全修補，但仍堅持 CentOS 7。

## 2. Docker CE、Compose 與儲存驅動

### 已確認

Docker 現行 CentOS 安裝頁只列 maintained 的 CentOS Stream 9/10。另一方面，Docker 官方 EL7 package index 仍保留一組停止更新的套件；截至研究日，EL7 最後版本為：

```text
docker-ce                 26.1.4-1.el7
docker-ce-cli             26.1.4-1.el7
containerd.io             1.6.33-3.1.el7
docker-buildx-plugin      0.14.1-1.el7
docker-compose-plugin     2.27.1-1.el7
```

官方來源：

- [Docker Engine：目前支援的 CentOS 安裝對象](https://docs.docker.com/engine/install/centos/)
- [Docker 官方 CentOS 7 stable RPM index](https://download.docker.com/linux/centos/7/x86_64/stable/Packages/)

**判讀：套件仍可下載，不等於 Docker 在 2026 年仍支援 CentOS 7。** 不應使用 convenience script，也不應讓 yum 自由挑選未來版本；要保存完整 RPM 與雜湊並鎖版。

### `overlay2` 是硬性條件

Docker 官方文件對 RHEL/CentOS 的 `overlay2` 條件是 kernel 至少 `3.10.0-514`；如果 backing filesystem 是 XFS，必須啟用 `d_type=true`，也就是 `ftype=1`。同時，Docker 已在 Engine 24 移除 legacy `overlay`，並在 Engine 25 移除 `devicemapper`。

官方來源：

- [Docker：OverlayFS storage driver prerequisites](https://docs.docker.com/engine/storage/drivers/overlayfs-driver/)
- [Docker：Deprecated and removed features](https://docs.docker.com/engine/deprecated/)
- [Docker static binaries：kernel 3.10 與 cgroupfs 最低需求](https://docs.docker.com/engine/install/binaries/)

安裝 Docker 前檢查：

```bash
sudo mkdir -p /var/lib/docker
findmnt -T /var/lib/docker -o TARGET,SOURCE,FSTYPE,OPTIONS

# 只有 FSTYPE=xfs 時執行；輸出必須含 ftype=1
sudo xfs_info "$(findmnt -T /var/lib/docker -n -o TARGET)" | grep 'ftype=1'
```

安裝後再確認：

```bash
sudo docker info --format 'driver={{.Driver}} backing={{.BackingFilesystem}} d_type={{.DriverStatus}}'
sudo docker version
sudo docker compose version
```

### Go / No-Go

- **GO**：kernel 至少 `3.10.0-514`，Docker 顯示 `overlay2`；XFS 顯示 `Supports d_type: true`。
- **NO-GO**：Docker data-root 位於 XFS `ftype=0`。須先另建 ext4 或 XFS `ftype=1` filesystem 並把 `/var/lib/docker` 放上去；不能靠切回已移除的 driver 解決。
- **NO-GO**：無法取得上述精確 EL7 RPM、GPG metadata 與 checksum，卻仍要靠浮動 repo 重建。

## 3. NVIDIA driver 與 Container Toolkit

### Driver：550.90.12 是可考證的 legacy 錨點

NVIDIA 550.90.12 Data Center Driver release notes 明列支援 RHEL/CentOS 7.y（至 7.9）。這與既有命令紀錄使用的版本一致。現行 driver guide 已不再把 RHEL/CentOS 7 當作主要支援對象，因此這只能當作「當時驗證過」的 legacy 組合，不能推論今天仍獲 OS 安全維護。

官方來源：

- [NVIDIA Data Center Driver 550.90.12 release notes](https://docs.nvidia.com/datacenter/tesla/tesla-release-notes-550-90-12/index.html)
- [NVIDIA 550.90.12 Linux runfile](https://us.download.nvidia.com/tesla/550.90.12/NVIDIA-Linux-x86_64-550.90.12.run)
- [NVIDIA：driver 安裝前 kernel headers/devel 必須匹配](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/latest/pre-installation-actions.html)
- [NVIDIA：選擇安裝方式](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/choose-an-installation-method.html)
- [NVIDIA：proprietary/open kernel module 與 GPU 世代限制](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/kernel-modules.html)

### Container Toolkit：不要裝 current/latest

NVIDIA Container Toolkit 1.14.6 的官方支援矩陣仍明列 CentOS 7 x86_64。現行支援矩陣只列 CentOS 8、RHEL 8/9/10 等平台，並說較舊發行版也許能運作但不在測試範圍。release notes 顯示後續版本移除了 CentOS 7 專用 image。因此 legacy 基線應固定在 `1.14.6-1`，四個 RPM 使用相同版號：

```text
libnvidia-container1-1.14.6-1
libnvidia-container-tools-1.14.6-1
nvidia-container-toolkit-base-1.14.6-1
nvidia-container-toolkit-1.14.6-1
```

截至研究日，這些 RPM 仍可由 NVIDIA 官方 stable RPM repository metadata 解析取得；但應立即下載保存，不能假設 repo 永久保留。

官方來源：

- [NVIDIA Container Toolkit 1.14.6：supported platforms](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/1.14.6/supported-platforms.html)
- [NVIDIA Container Toolkit：現行 supported platforms](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/supported-platforms.html)
- [NVIDIA Container Toolkit release notes](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/release-notes.html)
- [NVIDIA 官方 stable RPM repository](https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo)
- [NVIDIA 官方 RPM repository metadata](https://nvidia.github.io/libnvidia-container/stable/rpm/x86_64/repodata/repomd.xml)

安裝後依官方方式接入 Docker：

```bash
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo docker run --rm --gpus all ubuntu nvidia-smi
```

最後一行是 Ollama 官方 troubleshooting 建議的容器 GPU smoke test。正式離線驗證時，應把 `ubuntu` 換成已保存的 digest，而非浮動 tag。

### Go / No-Go

- **GO**：host `nvidia-smi` 正常；GPU 型號、UUID、compute capability 已記錄；容器內 `nvidia-smi` 正常。
- **GO**：toolkit 四個套件都是 `1.14.6-1`，`docker info` 可看到 NVIDIA runtime，且 `--gpus all` 實測成功。
- **NO-GO**：`kernel-devel-$(uname -r)` 無法取得或與 running kernel 不一致。
- **NO-GO**：Nouveau 與 NVIDIA module 衝突，或 driver 安裝後重開機仍無法讓 host `nvidia-smi` 正常。
- **NO-GO**：只驗證 `nvidia-smi`，卻沒有用實際 Ollama image 和實際模型完成一次 GPU 推論。

## 4. CentOS 7 主機需要哪些 C/C++／kernel 套件

### 已確認的用途邊界

本 repo 的應用程式是在 container 內建置：backend 來自 `python:3.11-slim`，frontend build 來自 `node:20-alpine`。因此 host **不需要**為應用程式本身安裝 Python、Node、CMake 或完整 C++ 開發環境。

Host 上的 C/C++ 與 kernel 開發套件，主要用途是編譯 NVIDIA kernel module。最小集合建議為：

```bash
sudo yum install -y \
  gcc gcc-c++ make binutils \
  elfutils-libelf-devel \
  "kernel-devel-$(uname -r)" \
  "kernel-headers-$(uname -r)"
```

管理與診斷工具另裝：

```bash
sudo yum install -y \
  yum-utils pciutils curl ca-certificates tar gzip
```

重點順序：

1. 先從固定 Vault/mirror 更新到選定 kernel。
2. 重開機。
3. 確認 `uname -r`。
4. 再安裝完全相符的 `kernel-devel` / `kernel-headers`。
5. 最後才安裝 NVIDIA driver。

```bash
uname -r
rpm -q "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)"
readlink -f /lib/modules/"$(uname -r)"/build
```

另一個容易混淆的地方是 Python native extension。現在 [`Dockerfile`](../Dockerfile) 只安裝 `unixodbc` runtime，沒有 `gcc/g++`、`python3-dev` 或 `unixodbc-dev`；這代表目前 build 仰賴 resolver 選到已有 binary wheel 的套件。由於 [`backend/requirements.txt`](../backend/requirements.txt) 中仍有未 pin 或範圍式版本，未來若某個 dependency 只能從 source build，失敗會發生在 **backend image 內**。此時應固定完整 wheel set，或新增 multi-stage builder 安裝 `build-essential`、`g++`、`unixodbc-dev`，再只把 runtime artifacts 帶入最終 image；在 CentOS host 安裝更多 C++ 套件不會補到 container 裡。

### 不應列為無條件必要

- `Development Tools` 整個 yum group：過大；上面的明確套件足夠作為起點。
- `cmake`：repo host build 不需要；只有另行編譯原生專案時才需要。
- `zstd`：如果 Ollama 完全在 container 中執行，host 不需要為 Ollama 安裝它。
- `dkms`：只有選擇 DKMS 管理 driver 時才需要；CentOS 7 Base/Vault 不一定直接提供，可能牽涉 EPEL。runfile 模式可不用 DKMS，但未來變更 kernel 時必須重裝 driver。

## 5. Ollama、GPU 世代與 driver 的交叉限制

### 已確認

Ollama 目前的 GPU 文件列出：

- NVIDIA compute capability **5.0 以上**且 driver **550 以上**。
- compute capability **5.0 至 6.2** 的舊 GPU 需要 driver **570 以上**。

另一方面，550.90.12 release notes 明列 CentOS 7.9；570.86.15 release notes 的支援 OS 清單已不含 CentOS 7。

官方來源：

- [Ollama 官方 NVIDIA GPU 支援條件](https://github.com/ollama/ollama/blob/main/docs/gpu.mdx)
- [NVIDIA driver 550.90.12 支援矩陣](https://docs.nvidia.com/datacenter/tesla/tesla-release-notes-550-90-12/index.html)
- [NVIDIA driver 570.86.15 支援矩陣](https://docs.nvidia.com/datacenter/tesla/tesla-release-notes-570-86-15/index.html)
- [Ollama 官方 Docker 執行方式](https://docs.ollama.com/docker)
- [Ollama 官方 troubleshooting](https://docs.ollama.com/troubleshooting)

### 推論與關卡

- GPU compute capability **7.0 以上**：driver 550 符合目前 Ollama 的最低 driver 條件，但仍須用欲凍結的 Ollama image 實測。
- GPU compute capability **5.0 至 6.2**：目前找不到「現行 Ollama + CentOS 7」的官方受支援組合；Ollama 要 570，而 570 的 NVIDIA OS matrix 不列 CentOS 7。
- 因此，若是 5.0–6.2 GPU，**支援性判定為 NO-GO**。只有兩條 best-effort 路線：升級 OS/driver，或從既有成功主機封存一個較舊、已實測的 Ollama image；後者仍屬 unsupported legacy，不能把「可能啟動」寫成保證。

先查 GPU，不能從歷史命令猜：

```bash
nvidia-smi --query-gpu=name,uuid,driver_version,memory.total --format=csv
```

compute capability 必須依該 GPU 的 NVIDIA 官方產品資料或 CUDA GPU 清單確認。

## 6. 舊 kernel 與目前 Docker images 的風險

### 已確認

Container 共用 host kernel；container 裡較新的 glibc、程式與工具可能呼叫舊 kernel 沒有的 syscall。Red Hat 的 container compatibility 說明也強調：較新的 userspace 放到較舊 host 上，可能一開始能啟動，之後才在特定功能失敗。

Docker 曾為 `clone3` 等 syscall 加入 seccomp fallback，降低一類新 glibc／舊 kernel 問題，但這不能證明所有 Debian/Alpine/Ubuntu image 都能在 CentOS 7 kernel 3.10 正常運作。

官方來源：

- [Red Hat：container compatibility matrix 與共用 kernel 原則](https://access.redhat.com/support/policy/rhel-container-compatibility)
- [Docker Engine 20.10 release notes：`clone3` seccomp fallback、host-gateway](https://docs.docker.com/engine/release-notes/20.10/)
- [Ollama 現行 Dockerfile：最終 runtime 目前以 Ubuntu 24.04 為基底](https://github.com/ollama/ollama/blob/main/Dockerfile)

### Repo 實際風險

目前 repo 使用：

- [`Dockerfile`](../Dockerfile)：`python:3.11-slim`，build 時動態抓 Debian 版本對應的 Microsoft repo、`msodbcsql18`、PyPI 套件。
- [`Dockerfile.frontend`](../Dockerfile.frontend)：`node:20-alpine` build、`nginx:1.27-alpine` runtime。
- [`backend/requirements.txt`](../backend/requirements.txt)：Akasha 已固定為 `akasha-terminal[light]==1.8.4`，Uvicorn 固定為 `0.31.1`；`httpx>=0.28.1,<1.0`、`pyodbc` 與其他間接依賴仍未完全 pin。
- Ollama 歷史命令使用 `ollama/ollama:latest`。

以上 tag 都會漂移。Docker 官方明確指出 image tag 是 mutable，若要可重現應 pin digest。

官方來源：

- [Docker build best practices：pin base image digest](https://docs.docker.com/build/building/best-practices/)

### 推論

- 在 CentOS 7 上直接重新 `docker compose build --pull`，未來可能得到與今天完全不同的 Debian、Alpine、Python wheels、Microsoft ODBC、npm 或 Ollama runtime。
- 即使 image 在現代 CI build 成功，也只證明 userspace 建置成功，**沒有**證明它能在 CentOS 7 kernel 3.10 上跑所有路徑。
- 因此要把「現代 builder 預建」和「CentOS 7 runtime E2E」兩個驗證分開，兩者缺一不可。

## 7. Repo/Compose 額外漏項

### 7.1 SELinux bind mount

[`docker-compose.yml`](../docker-compose.yml) 將：

```text
./backend/Knowledge/optimized_prompt_full.txt
```

以 `:rw` bind mount 到 backend，但沒有 `:Z`/SELinux relabel。CentOS 7 若為 `Enforcing`，container 可能看到 permission denied，即使一般 Unix 權限看起來正確。Docker Compose 官方文件支援在 bind mount 使用 `z`/`Z`。

官方來源：[Docker Compose services：volume `z` / `Z` SELinux options](https://docs.docker.com/reference/compose-file/services/)

建議為這台單一服務的 private mount 使用 `:rw,Z`，或在 legacy override compose 中設定等價的 `bind.selinux: Z`，並在 Enforcing 狀態實測讀寫。不要以永久關閉 SELinux 作為安裝步驟。

### 7.2 Ollama 網路可達性與曝露面

Compose backend 使用 `host.docker.internal:host-gateway`，因此 separate Ollama container 必須讓 backend 能到達 `11434`。Docker 20.10 已支援 host-gateway；Docker 26.1.4 符合此功能需求。

但 `-p 11434:11434` 也可能把 Ollama API 暴露到主機外部介面。必須用 host firewall、上游 security group 或改成共同的 private Docker network，確保只有 app backend 能連入；不可只因「沒有公開文件連結」就認為 API 不可被外部存取。

### 7.3 沒有 Compose healthcheck

目前 backend/frontend service 沒有 healthcheck。`docker compose ps` 顯示 `running` 只能證明 process 未退出，不能證明：

- frontend `/` 正常；
- nginx `/api` proxy 正常；
- backend 可存取 SQLite、uploads、RAG 與 prompt bind mount；
- backend 可連 Ollama；
- 實際模型使用 GPU 完成推論。

正式 runbook 要有 HTTP 與功能 smoke tests，不能停在 container status。

### 7.4 資料、模型與 secrets

- `simplechat_data:/app/data` 保存 SQLite、uploads、RAG 等狀態；不要執行 `docker compose down -v`。
- Ollama 必須使用 named volume 保存 `/root/.ollama`，否則模型會隨 container 刪除。
- `.env` 必須由管理者在目標機建立，權限至少 `chmod 600 .env`；不得寫入 image、離線 bundle 清單或操作輸出。
- `docker compose config` 可能展開環境內容；可在本機驗證，但不要把完整輸出貼到 issue、聊天或 log artifact。

## 8. 建議的可重現策略

### 首選：把 CentOS 7 當 runtime，不當 builder

1. 在受支援的現代 Linux builder/CI 上，對 backend 與 frontend 執行 clean build。
2. 以實際測試選定 base image、app image、Ollama image；全部記錄 repository digest。
3. 保存 OCI/Docker image tar 與 SHA-256。
4. 在隔離的 CentOS 7 staging host 用 `docker load` 載入，不執行 `--pull`。
5. 完成下面的 E2E 關卡後，才把同一批 artifacts 搬到正式機。

這能減少 CentOS 7 上的 TLS、PyPI/npm/Microsoft repo 與 build tool 漂移，但仍無法取代 kernel/GPU runtime 測試。

### 必須封存的 bundle

```text
manifest.txt
sha256sums.txt

rpm/centos7-vault/              # 所需 OS RPM 與 metadata
rpm/docker-el7/                 # Docker CE/CLI/containerd/buildx/compose 精確版本
rpm/nvidia-toolkit-1.14.6/      # 四個相同版號的 toolkit RPM
driver/NVIDIA-Linux-...run      # 若採 runfile；含官方來源與 checksum

images/backend.tar
images/frontend.tar
images/ollama.tar
images/gpu-smoke-test.tar

model-volume/                   # 經實測的 Ollama named-volume 備份
config/                         # 不含 secrets 的 daemon/compose 範本
tests/                          # 可重跑的 preflight 與 smoke-test 指令
```

`manifest.txt` 至少記錄：

- 建置日期、Git commit、CPU architecture。
- CentOS release、kernel NEVRA、Docker/containerd/Buildx/Compose 版本。
- GPU name/UUID/compute capability、driver 版本、toolkit 四個 RPM 版本。
- 每個 image 的 repo digest 和離線 tar SHA-256。
- Ollama 版本、模型 tag、模型 manifest/volume archive checksum。
- build logs 的位置與 E2E 測試結果；不得含 `.env` 或 token。

### Pin 還不夠的地方

- Base image：把 `python:3.11-slim`、`node:20-alpine`、`nginx:1.27-alpine` 改為經測試 digest。
- Python：產生完整 lock/constraints 或 wheelhouse；目前 `>=` 與未 pin 套件仍會漂移。
- Node：`npm ci` 已利用 lockfile，但 registry tarball 與 base image仍要保存或建立內部 cache。
- Microsoft ODBC：目前 Dockerfile 依 build 當下的 Debian major 動態加 repo；應保存已成功建置的 backend image，或明確鎖 Debian base 與 msodbcsql18 套件版本。
- Ollama model：不要假設 model tag 永久不變；最可靠的是保存已測試的 Ollama data volume 並校驗 archive。

## 9. 分段 Go / No-Go 驗收表

### Gate A：OS 與主機

```bash
cat /etc/centos-release
uname -r
uname -m
timedatectl status
getenforce
free -h
df -hT
lspci -nn | grep -i nvidia
```

- **GO**：CentOS 7.9.2009、x86_64、時間/DNS/TLS 正常；CPU/RAM/disk/VRAM 有明確容量預算。
- **未知**：目前沒有目標 GPU 型號，也沒有以實際 context/model 測得的 RAM/VRAM 峰值；不能只憑模型檔案大小保證容量。
- **NO-GO**：需要受支援 OS、安全修補或 vendor support。

### Gate B：Filesystem 與 Docker

- 精確 EL7 RPM 安裝成功並鎖版。
- `docker info` 顯示 `overlay2`，XFS 必須 `d_type=true`。
- `docker compose version` 為 `2.27.1`；不得退回舊 `docker-compose` Python binary。
- `docker run --rm hello-world` 成功（正式離線驗證時使用已保存 image digest）。
- 重開機後 Docker 自動啟動。

任何一項失敗即 **NO-GO**。

### Gate C：Host NVIDIA driver

- matching kernel headers/devel、compiler 與 driver 安裝成功。
- 重開機後 `nvidia-smi` 正常且 driver 為預期版本。
- GPU compute capability 與 Ollama/driver 限制相容。

任何一項失敗即 **NO-GO**。

### Gate D：Container GPU 與 Ollama

```bash
sudo docker run --rm --gpus all ubuntu nvidia-smi
sudo docker exec ollama ollama ps
```

此外必須透過 Ollama API 對**實際模型**完成至少一次推論，並由 `ollama ps`/Ollama log 證明模型實際載入 GPU，而不是 CPU fallback。保存的 image digest 和 model volume 必須與測試者相同。

既有命令紀錄曾拉取 `gemma4:26b`；重建時仍要以 `ollama list`、實際模型 manifest、磁碟用量和一次完整推論重新驗證，不能把同名 tag 當成內容永遠不變。

只通過 `nvidia-smi`、模型下載成功或 container 顯示 Up，都還不是 GO。

### Gate E：Repo 應用

1. `docker compose config --quiet` 成功；不可把完整含 secrets 的 config 輸出外流。
2. 若在目標機 build，`docker compose build --no-cache` 必須成功；若使用離線 image，確認 Compose 沒有重新 pull/build。
3. `docker compose up -d` 後，frontend HTTP `/` 成功。
4. `/api` 路徑經 nginx 到 backend 成功。
5. backend 可透過 `host.docker.internal:11434` 到 Ollama。
6. `pyodbc` import 與實際目標資料來源連線分開驗證。
7. SELinux Enforcing 下 prompt bind mount 可讀寫。
8. 建立一筆測試 conversation/upload/RAG 狀態，重啟 Compose 後仍存在。
9. 重新開機後 Docker、Ollama、app 都恢復，且再次完成 GPU 推論。

任何功能只靠 log 推測、沒有 HTTP/資料/GPU 的實際結果，都只能標成 **未知**，不能宣告部署成功。

## 10. 最終判定

### 可以接受的情境

- 這是一台隔離或受嚴格網路控管的 legacy appliance。
- 組織明確接受 CentOS 7 EOL 與 vendor support 缺口。
- 有一台相同硬體的 staging host 完成所有 gates。
- 已保存全部 RPM、driver、images、model volume、checksum 與不含 secrets 的設定。
- 有遷移到受支援 OS 的期限與 owner。

### 應直接改升級 OS 的情境

- 公網暴露、處理敏感資料、或要求持續安全更新。
- GPU 需要 Ollama 現行版要求的 570+ driver，而 CentOS 7 不在該 driver 官方 OS matrix。
- `/var/lib/docker` 無法提供 `overlay2` 所需 filesystem。
- 無法取得 matching kernel-devel/headers。
- 無法凍結 artifacts，仍必須仰賴 `latest`、浮動套件或每次從 Internet 現場重建。
- 沒有條件做完整 staging E2E 與 reboot test。

在上述任何情況下，繼續補更多 yum 套件不會解決根本相容性與可維護性問題。
