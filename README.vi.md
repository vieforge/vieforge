<p align="right">
  <a href="README.md">English</a> | <strong>Tiếng Việt</strong> | <a href="README.ja.md">日本語</a>
</p>

# VieForge

**Code trước — Local LLM thứ hai — Cloud sau cùng.**

[![VieForge CI](https://github.com/vieforge/vieforge/actions/workflows/ci.yml/badge.svg)](https://github.com/vieforge/vieforge/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/vieforge.svg)](https://pypi.org/project/vieforge/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Core: 100% Stdlib](https://img.shields.io/badge/Core-100%25%20Python%20Stdlib-brightgreen.svg)](LEGAL_AND_COMPLIANCE.md)
[![Crafted in Vietnam](https://img.shields.io/badge/Crafted%20in-Vietnam%20%F0%9F%87%BB%F0%9F%87%B3-da251d.svg)](README.vi.md)
[![Website: vieforge.dev](https://img.shields.io/badge/Website-vieforge.dev-2563eb.svg)](https://vieforge.dev)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-vieforge-vieforge-77475acb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-vieforge-vieforge-77475acb)


<p align="center">
  <a href="https://vieforge.dev/?lang=vi">
    <img src="website/assets/og-card.png" alt="VieForge — Kiến trúc AI Agent Lai 3 Tầng" width="760" />
  </a>
</p>

<p align="center">
  <img src="website/assets/vieforge-demo.gif" alt="Demo trực quan VieForge — Benchmark 0.3 giây, đo Extension Bridge & VieForge Lens" width="760" />
</p>

Biến mọi máy tính cá nhân thành **khung bảo vệ và nén chi phí thực thi cho AI Agent** (có điểm dừng SQLite WAL, khóa trần chi tiêu USD, bảo vệ card 8 GB VRAM đa dự án). VieForge cắt **91% log lỗi CI/test rác** bằng Python thuần (`8,3 ms`), nối tiếp khi rớt mạng không mất tiền chạy lại, và đẩy các lô phân loại/trích xuất ngắn dưới `4K` ngữ cảnh xuống AI cục bộ (**đo sống giảm `97,4%` token Cloud** trên lô 30 tài liệu `qwen3:8b`; giảm thực tế **`30%–65%`** token thừa trong phiên lập trình hằng ngày — **vẫn giữ AI Cloud làm việc thiết kế & lập trình phức tạp**). Xây dựng theo chuẩn mở **MCP** + **Agent Skill (`SKILL.md` / `AGENTS.md`)** cho **Antigravity, Claude Code, Cursor, Codeium/Windsurf, Cline, VS Code Copilot và Codex CLI**.

---

## Cài đặt cho người mới (Chỉ cần nhắn 1 câu cho AI Agent)

Bạn không cần biết Git, Python hay MCP. Mở **Antigravity, Claude Code, Cursor, Windsurf hoặc Codex CLI** và dán đúng 1 câu sau:

> *"Hãy tải repo `https://github.com/vieforge/vieforge`, đọc file `AGENT_INSTALL.md`, chạy `python scripts/quick_setup.py`, rồi giải thích kết quả và bảng tiết kiệm (Savings Receipt) bằng tiếng Việt dễ hiểu giúp tôi."*

AI Agent sẽ tự kiểm tra phần cứng máy bạn, cài Skill cho IDE, sinh sẵn file cấu hình MCP đúng đường dẫn tuyệt đối và chạy thử demo `$0`.

---

## Kiến trúc Lai 3 Tầng

```mermaid
flowchart LR
    U["Người dùng / Nhiều dự án song song"] --> T1["Tầng 1: Não Cloud\n(Antigravity / Claude / Cursor / Codex)\nKiến trúc, Review, Cổng duyệt"]
    T1 -- "Lệnh MCP / JSON gọn" --> T2["Tầng 2: Xương sống Local ($0)\nPython + SQLite WAL Checkpoints\nOllama Local LLM (Quản lý Lease VRAM)"]
    T2 -- "Bản tóm tắt đã nén (-85% đến -95%)" --> T1
    T2 -- "Chuyển giao theo từng giai đoạn" --> T3["Tầng 3: Cơ bắp Tách biệt\nSubprocess GPU (Khóa độc quyền)\nhoặc API trả phí (--dry-run + Trần USD)"]
    T3 -- "Sổ chi phí & Trạng thái" --> T2
```

| Tầng | Thành phần thực thi | Trách nhiệm chính | Chi phí mục tiêu |
| :--- | :--- | :--- | :---: |
| **Tầng 1 (Não)** | Cloud Agent (Antigravity / Claude / Cursor / Windsurf / Codex) | Thiết kế kiến trúc, schema, sửa code, cổng duyệt (Approval Gates), gỡ lỗi gốc | Quota Cloud |
| **Tầng 2 (Xương sống)** | Python thuần + SQLite WAL + Local LLM (Ollama / OpenAI-compat) | Lưu checkpoint từng item, chống chạy trùng SHA-256, xử lý hàng loạt & nén log | **`$0.00`** |
| **Tầng 3 (Cơ bắp)** | Subprocess GPU tách biệt / API trả phí có trần | Tác vụ GPU nặng hoặc API trả phí bị khóa bởi `--dry-run`, `MAX_RETRY <= 2`, `MAX_JOB_USD`, `DAILY_USD_CAP` | **`$0` hoặc Có trần** |

---

## Chạy thử trong 5 phút (`$0`, không cần cài thư viện ngoài)

```bash
# Cách 1: Cài toàn cục lên PATH (khuyên dùng để hook Claude Code / Cursor chạy mọi thư mục)
uv tool install vieforge    # hoặc: pipx install vieforge
# Nếu dùng kèm MCP Server, cài đúng gói [mcp] trong cùng môi trường:
#   uv tool install "vieforge[mcp]"  (hoặc cập nhật: uv tool install --force "vieforge[mcp]")
#   pipx inject vieforge mcp         (nếu đã cài bằng pipx)
#   pip install -U "vieforge[mcp]"   (nếu cài trong môi trường ảo dự án)
vieforge setup

# Cách 2: Clone repo
git clone https://github.com/vieforge/vieforge.git
cd vieforge
python scripts/quick_setup.py

# Hoặc tự chạy các demo offline (chạy được ngay cả khi chưa cài Ollama nhờ --mock-llm):
python examples/01_batch_doc_processor/run_demo.py --dry-run
python examples/01_batch_doc_processor/run_demo.py --reset --mock-llm --simulate-interrupt-after 2
python examples/01_batch_doc_processor/run_demo.py --mock-llm
python examples/03_ci_log_triage/run_ci_triage.py --mock-llm --reset
```

---

## Số Liệu Đo Thật Không Giả Lập (`RTX 3060 Ti 8 GB` + `Ollama 0.40.19`)

Chúng tôi tách bạch rõ **đo sống trên phần cứng thật** và **mô phỏng kiểm chứng nhanh (`--mock-llm`)** để bạn thấy chính xác AI cục bộ 7B–8B làm được tới đâu và không làm được gì:

```bash
# Tự chạy đo sống trên GPU/Ollama máy của bạn (không giả lập):
python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30
```

| Bài đo sống (Không giả lập) | Thành phần chạy | Thời gian & Tốc độ thật | Độ chính xác thật | Tác động Token Cloud |
| :--- | :--- | :---: | :---: | :---: |
| **Nén log CI/Pytest 389 dòng** | Python thuần (`output_trimmer.py`, 0 AI) | **`8,3 ms`** | Giữ nguyên dòng `FAILED`/`ERROR` | `11.150 -> 998` (**`-91,0%`**, `11,2x`) |
| **Lô 30 tài liệu trích xuất JSON (`4K ctx`)** | `qwen3:8b` sống (`think=false`) | **`19,9s`** (`0,65s/bài`, **`69,3 tok/s`**) | **`30/30` (100%)** đúng JSON & dữ liệu | `8.794 -> 227` (**`-97,4%`**, `38,7x`) |
| **Kiểm chứng thực tế — Tự viết CLI ngắn** | `qwen3:8b` sống (`think=false`, `4K ctx`) | `4,3s` (`69,3 tok/s`) | **`3/4` test** *(sót 1 trường hợp biên)* | **KHÔNG dùng 8B thay Cloud để code** |
| **Kiểm chứng thực tế — Ngữ cảnh Agent nặng** | `qwen3:8b` sống (`18K ctx`, tràn `8% CPU`) | `>5 phút` (**tụt còn `19–20 tok/s`**) | Dễ lỗi logic & viết test sai | **Giữ bài code >8K trên AI Cloud** |

### 4 Cấp độ Sử dụng (`L0`–`L3`) — Kỳ vọng Đúng Thực Tế
*Báo cáo đo sống đầy đủ và giới hạn phần cứng: [docs/REAL_WORLD_SAVINGS_BENCHMARK.md](docs/REAL_WORLD_SAVINGS_BENCHMARK.md).*

| Cấp độ | Phân khúc người dùng | Lưu lượng | Mức tiết kiệm thực tế | Cấu hình khuyến nghị |
| :--- | :--- | :---: | :---: | :--- |
| **L0 — Cơ bản** | Hỏi đáp nhanh, sửa 1 tệp | `< 5` mục/phiên | **`0%`** *(dưới điểm hòa vốn `1.039` token)* | Gọi thẳng Cloud Agent |
| **L1 — Dev cá nhân / Code hằng ngày** | Gỡ lỗi, đọc log CI, tác vụ nhỏ | `5–50` mục/ngày | **`30%–65%`** khi code · **`80%–91%`** nén log CI | `pip install vieforge && vieforge setup` |
| **L2 — Power Dev / Xử lý lô ngắn** | Máy đa dự án, lô trích xuất `<4K` | `51–500` mục/ngày | **`70%–92%`** lô lặp (`30%–65%` khi code) | `batch_session()` + SQLite Cache + `exclusive_gpu` |
| **L3 — Xử lý lô lớn & CI đa kho** | Trích xuất theo mẫu cố định, CI nhiều repo | `500+` mục/ngày | **`85%–97%`** riêng cho lô lặp & nén log | `compose.yml` non-root + `PolicyGuard` + OTel `gen_ai.*` |

---

## Bảng Kiểm Chứng Nhanh 30 Giây (1 Lệnh Duy Nhất, Không Cần GPU)

Chạy thẳng bộ đo thuần Python chuẩn tại gốc kho (đo thật tốc độ nén log 10.000 dòng, nối tiếp SQLite WAL 1.000 mục, che bí mật tổng hợp, kèm mô phỏng toán học token minh bạch dùng giả lập LLM cục bộ cho phần lô):

```bash
python benchmarks/run_benchmarks.py
```

Hoặc gọi trực tiếp bộ mô phỏng nhanh (`0,3 giây`):

```bash
python scripts/benchmark_token_savings.py
```

*Tài liệu kèm theo:* [5 Nguyên Lý Vàng](docs/FIVE_PRINCIPLES.md) | [Kịch bản demo terminal 45 giây](docs/DEMO_SCRIPT_45S.md) | [benchmarks/README.md](benchmarks/README.md).

| Kịch bản kiểm chứng | Chế độ chạy | Không dùng VieForge | Dùng VieForge (Cloud) | Giảm | Tiết kiệm |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Chi phí nền 1 lần mỗi phiên (`SKILL.md` 412 + `AGENTS.md` 307 + MCP 320) | Đo thật | 0 | 1,039 | — | Tính 1 lần |
| Phân loại & trích xuất JSON lô 100 tài liệu | `StateDB` thật + mock LLM | 23,662 | 200 | **118.3x** | **-99.2%** *(lô lặp)* |
| Nén log CI / Pytest + Traceback lỗi dài 389 dòng | **100% thật** `output_trimmer` | 11,150 | 998 | **11.2x** | **-91.0%** |
| Lô 50 mục sập ở 30/50 + nối tiếp Checkpoint SQLite | SQLite WAL thật + đẩy lô *(riêng Cloud-only cứu `37,5%`)* | 17,920 | 457 | **39.2x** | **-97.4%** |
| **TỔNG THỰC CHI (đã cộng 1,039 token nền)** | Mô phỏng gộp lô + CI | **52,732** | **2,694** | **19.6x** | **-94.9%** |

> **Minh bạch điểm hòa vốn:** VieForge hoàn vốn 1,039 token nền chỉ sau **1 lần nén log lỗi** hoặc **3–5 mục xử lý lô**.
>
> **Phạm vi đo & Cơ chế chống ảo giác số liệu (`core/telemetry.py`):** Đồng hồ VieForge *chỉ đo* phần khối lượng đi qua công cụ/cầu nối của VieForge. Lịch sử chat gửi lặp của IDE chủ, lệnh gọi trực tiếp ngoài VieForge và token suy luận ẩn trên máy chủ (chế độ High/Thinking) không thể đọc trực tiếp từ máy cục bộ và luôn được `verify_telemetry_integrity()` gắn cờ cảnh báo minh bạch để tránh ảo tưởng số liệu. Với câu hỏi chat ngắn 1–2 lượt, không cần bật VieForge.

---

## An toàn Đa nhiệm Đa dự án (Chạy 3+ dự án song song)

Khi mở đồng thời nhiều dự án trên Antigravity / Claude Code trên cùng một máy tính, `core/concurrency.py` bảo vệ tài nguyên bằng khóa file cấp OS (`msvcrt` / `fcntl`, 100% Python stdlib):
- **Quản lý Lease VRAM Ollama (`OllamaLeaseManager`):** Giữ model nóng suốt batch và chỉ xả VRAM (`keep_alive=0`) khi **dự án cuối cùng** kết thúc (tự dọn PID đã tắt).
- **Xếp hàng GPU Tầng 3 (`exclusive_gpu_lock`):** Tránh 2–3 dự án cùng tràn vào card 8 GB VRAM gây OOM.
- **Ghi sổ chi phí nguyên tử (`daily_spend.json`):** Khóa liên tiến trình + `os.replace`, không bao giờ mất dữ liệu chi tiêu.

---

## Kiểm chứng Đa nền tảng 3 OS & Hỗ trợ Local LLM Mở rộng

Mọi bản phát hành được kiểm định tự động trên **Ubuntu Linux, macOS và Windows** qua [Cổng Chất lượng Đối chiếu Chéo 2 Trục](docs/CROSS_OS_QUALITY_GATE.md) (cài wheel sạch ngoài repo, test khóa đa tiến trình thật `fcntl`/`msvcrt`, đo tốc độ `StateDB` & `output_trimmer`, và so sánh chéo kết quả 3 OS):

```bash
uv run --extra dev pytest -v
uv run python scripts/audit_step.py --step verify
uv run python scripts/verify_cross_os.py run --step local_check --out data/os_report_local.json
```

- **Tương thích Local LLM linh hoạt:** Hỗ trợ **Ollama** nguyên bản (`:11434` + tự xả VRAM `keep_alive=0`) và tự nhận diện máy chủ chuẩn **OpenAI-compatible** (**LM Studio** `:1234/v1`, **llama.cpp** `:8080/v1`, **vLLM** `:8000/v1`) qua `TIERFORGE_LLM_BASE_URL` / `TIERFORGE_LLM_API_STYLE=auto`.
- **Tách namespace checkpoint (`scoped_job_id`):** Các dự án dùng chung SQLite WAL không bao giờ đụng `job_id`.
- **Cầu nối Web AI ngoài IDE (`Browser Bridge v2` — Tùy chọn nâng cao / Opt-in):** Đường mặc định an toàn cho 90% người dùng là **Python thuần + Ollama/LM Studio cục bộ + API chính chủ có trần USD**. Nếu muốn đẩy các bài phân tích dài sang Web AI cá nhân (`vieforge bridge serve` / `vieforge browser login`), lưu ý Chrome 136+ yêu cầu hồ sơ tách biệt (`--user-data-dir` hoặc bật thủ công `chrome://inspect/#remote-debugging` trên Chrome 144+) và tiện ích MV3 hiện nạp dạng *Load unpacked* (chỉ dùng cho tác vụ đơn lẻ có người giám sát, không chạy tự động tần suất cao trên tài khoản cá nhân chính).

---

## Ranh Giới Open-Core Sạch Sẽ (Lõi Miễn Phí MIT vs Gói Trả Phí)
- **Lõi MIT (Miễn phí vĩnh viễn — Chính kho này):** Bộ máy điều phối 3 tầng (`core/`, **100% MIT chuẩn OSI**, `0` thư viện ngoài, gói PyPI ký chứng thực **SLSA**, phí nền chỉ `1.039` token thay vì phình `150k+` MCP — sạch bản quyền thương mại so với công cụ khóa `BUSL-1.1`/`SUL`). Đủ checkpoint SQLite WAL, khóa đa tiến trình liên HĐH, bộ nén log + che `15` họ khóa mật, bộ đo 1 lệnh [`benchmarks/`](benchmarks/README.md), chuẩn Linux Foundation AAIF (`MCP` + `AGENTS.md` + `SKILL.md`) và [5 Nguyên Lý Vàng](docs/FIVE_PRINCIPLES.md).
- **VieForge Operating Kit (`$49` Sáng Lập / `$79` Chuẩn · `$199` Nhóm — Mua đứt + 12 tháng cập nhật, kho kín tách rời, 0% phụ phí token / BYOK):** Bổ sung **Buồng Lái Tối (`Dark Cockpit`)** quản trị đa dự án xuyên Claude Code/Cursor/Codex/Ollama, **Dây Kéo Khẩn (`Phanh Cửa 1 Chiều`)** chặn thao tác ghi không hoàn tác chờ duyệt người, và **VieQA** kiểm định sớm cắt mệt mỏi duyệt mã. **Không trộn mã thương mại kín vào kho MIT công khai** — chỉ giữ đặc tả giao diện sạch tại [docs/OPEN_CORE_COCKPIT_CONTRACT.md](docs/OPEN_CORE_COCKPIT_CONTRACT.md) và [config/cockpit.config.example.json](config/cockpit.config.example.json). [Đặt gạch quyền sớm →](https://vieforge.dev/#open-core)
- **Thiết lập đồng hành cho Đội/Agency (`$299` Gói khởi điểm) & Doanh nghiệp (Tự vận hành / Tách mạng):** Triển khai trực tiếp hàng rào an toàn cho đội dev ([vieforge.dev/#open-core](https://vieforge.dev/#open-core)) và kiến trúc doanh nghiệp tại [docs/ENTERPRISE_ARCHITECTURE.md](docs/ENTERPRISE_ARCHITECTURE.md).

## Cam kết Pháp lý, Bảo mật & Không can thiệp Hệ điều hành
- **100% MIT & Python Stdlib (`core/`):** Được kiểm tra tự động bởi `python -m core.license_audit`, chặn tuyệt đối `BUSL-1.1`, `AGPL-3.0`, `CC-BY-NC`.
- **Zero OS-Mutation:** Không bao giờ sửa Registry Windows, dịch vụ hệ thống, mạng/IPv6 hay pagefile.
- **Tài liệu chi tiết:** Xem [README.md](README.md) (bản tiếng Anh đầy đủ), [LEGAL_AND_COMPLIANCE.md](LEGAL_AND_COMPLIANCE.md), và [SECURITY.md](SECURITY.md).
- **Website & Liên hệ:** [https://vieforge.dev](https://vieforge.dev) | `hello@vieforge.dev` | Bảo mật: `security@vieforge.dev`
- **Ủng hộ dự án:** VieForge hoàn toàn miễn phí vĩnh viễn theo giấy phép **MIT**. Nếu công cụ giúp bạn tiết kiệm đáng kể chi phí Cloud API, bạn có thể [mời tác giả một ly cà phê trên Ko-fi](https://ko-fi.com/aivieforge) để tiếp sức duy trì máy trạm test local.
- **Lưu ý Thương hiệu (Trademark):** Mã nguồn được phát hành theo giấy phép **MIT**, nhưng tên thương hiệu và nhận diện **VieForge** thuộc quyền sở hữu của **VieForge Contributors** (các bản fork cần sử dụng tên khác).
