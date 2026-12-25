# 45-Second Faceless Terminal Demo Script — VieForge

A clean, no-face, no-voiceover-required terminal recording script built for **README GIFs, Show HN, X, Reddit, and YouTube Shorts**. Record at `1920x1080` (16:9) or crop to `1080x1920` (9:16), dark terminal theme, 16–18 pt monospace font, clean empty working directory.

## Pre-Recording Checklist (Zero Leaks)
- Hide taskbar notifications, personal usernames, and local drive letters (set prompt to `$ ` or `vieforge$ `).
- Confirm zero API keys, emails, or private repository names appear in shell history.
- Run once before recording to ensure Python 3.10+ is active and terminal width is `>= 100` columns.

---

## Shot-by-Shot Timeline (45 Seconds Exact)

| Time | Command Typed on Screen | On-Screen Caption (Short, English) | What Viewer Sees |
| :--- | :--- | :--- | :--- |
| **00–06s** | *(Show raw noisy test scroll, or run a brief verbose command)* | **Stop paying frontier tokens for terminal noise.** | Wall of repetitive `PASSED` lines & ANSI spam. |
| **06–13s** | `git clone https://github.com/vieforge/vieforge && cd vieforge` | **100% Python stdlib. Zero runtime deps. MIT.** | Clean repo checkout; optional highlight of `dependencies = []` in `pyproject.toml`. |
| **13–24s** | `python benchmarks/run_benchmarks.py` | **One command. 30-second self-verification.** | Finishes in `< 2 s`: prints 10,000-line trim ms, 1,000-item SQLite crash/resume (`0` dupes), secret redaction pass, and `52,732 -> 2,694` (`-94.9% / 19.6x`) table. |
| **24–33s** | `python examples/01_batch_doc_processor/run_demo.py --reset --mock-llm --simulate-interrupt-after 2` | **Crash at 2/5. Zero lost progress.** | Clean simulated interrupt exiting after item 2 with checkpoint persisted in SQLite WAL. |
| **33–40s** | `python examples/01_batch_doc_processor/run_demo.py --mock-llm` | **Resume from item 3. $0 re-spend.** | Skips completed items and prints the **Savings Receipt** (`5` processed, `$0.0000` actual cost, `-95.0%` context trimmed). |
| **40–45s** | *(Static closing card)* | **Code First. Local LLM Second. Cloud Last.** | Text card: `1,039-token overhead · Breaks even after 1 CI log · MIT Core · Optional Operating Kit (vieforge.dev)`. |

## Optional Caption-Free Closing Line (Plain Text)

```text
VieForge — MIT Core (100% Python stdlib)
Run it yourself: python benchmarks/run_benchmarks.py
Docs: docs/FIVE_PRINCIPLES.md | vieforge.dev
```

## Recording Notes
- Keep cursor idle for `1.5s` on the benchmark table and `1.5s` on the Savings Receipt so viewers can pause and read real numbers.
- Do **not** cut or speed up the benchmark execution — its speed is part of the proof.
- Avoid claiming local 8B models replace frontier Cloud coding models; state the honest break-even (`1,039` tokens one-time overhead).
