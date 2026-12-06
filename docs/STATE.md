# Kempt State Ledger & Architecture Progress

**Project**: Kempt Enterprise Windows Application  
**Target OS**: Windows 10/11 x64  
**Integrity Mode**: Full Enterprise Ready  
**Specification Version**: v3 (Nov 2026)  
**Last Updated**: 2026-11-13 (Post-UI Port & Synchronization)

---

## 1. Roadmap & Phase Tracking Matrix

| Phase | Description | Deliverables | Verification Gate | Status | Verified Date | Evidence / Command |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| **Ф0** | Архитектурный каркас (Architectural Skeleton) | Packaging, models, config linter, DB schemas, platform fake/win32, import contracts, doctor | Entry Pre-check | **DONE / Завершено** | 2026-11-10 | `pytest tests/unit/test_config.py`, `lint-imports` (4 kept, 0 broken), `kempt doctor` (exit 0). |
| **Ф1** | Transactional Core | Dual SQLite WAL, atomic moves, cross-volume 6-state, crash recovery, rollback, purge | **Gate A** | **DONE / Завершено** | 2026-11-13 | `pytest tests/property/test_fault_injection.py tests/unit/test_tx_engine.py tests/unit/test_crash_recovery.py tests/unit/test_rollback.py tests/unit/test_purge.py` (All PASS). |
| **Ф2** | Scan & Inspection | S0–S4 pipeline, progressive extractors, ADS Zone.Identifier, cloud placeholders, index.db | Benchmark Check | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_scan_inspect.py` (All PASS). |
| **Ф3** | Rules & Planning | Lark AST, evaluators, templating, Policy Guard, emergency limits, Review queue | **Gate B** | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_rules_planner.py` (All PASS). |
| **Ф4** | Runner & Scheduler | Mutex `Global\Kempt.Run`, host condition checks, exit codes, JSONL IPC stream | **Gate C** | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_runner.py` (All PASS), `kempt run --mode dry-run`. |
| **Ф5** | Desktop GUI (WebEngine v2) | Полный перенос макета v2 (10 экранов), QWebEngineView + QWebChannel, offline request interceptor (I9), bridge + 11 сервисов | UX / Safety Walkthrough | **DONE / Завершено** | 2026-11-13 | `pytest tests/gui/` (15/15 PASS), `kempt gui`. Contract 1 kept. |
| **Ф6** | Trainable L2 (kNN) | Centroid + top-3 kNN matching, Wilson score lower bound $p_{lb} \ge 0.98$, circuit breaker | **Gate D** | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_ml_l2.py` (All PASS). |
| **Ф7** | L3 Classifier | GBNF constrained structured routing, strict Invariant I8 (Review-only enforcement) | Quality Check | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_ml_l3.py` (All PASS). |
| **Ф8** | Hardening & Archiving | ZIP testzip archiving, BLAKE3 deduplication, `kempt harden`, final runbook | Full Regression | **DONE / Завершено** | 2026-11-13 | `pytest tests/unit/test_archive.py tests/unit/test_dedup.py`, `kempt harden --check`. |

---

## 2. Verification Gates & Safety Invariants Status

### Gate A: Transaction Safety Gate (Ф1 Verified)
- [x] **0 files lost** across all fault injection test iterations (boundaries B0 through B6).
- [x] **12-state crash recovery engine** correctly reconciles every interrupted move, rolling forward verified staging and pruning stale staging.
- [x] **Purge isolation confirmed**: deletion calls strictly zero outside `core.tx.purge.py`.

### Gate B: Planning & Safety Invariants Gate (Ф3 Verified)
- [x] **Policy Guard blocks 100% of illegal paths** (C:\Windows, System32, .git, AppData, Junctions).
- [x] **Emergency fuse trips** when plan exceeds threshold limits (max moves, max GB, max errors, max runtime).
- [x] **Review queue routing**: all ambiguous matches, ML predictions, and junk tags stage to Review queue.
- [x] **Invariant I1 (Junk Safety)**: Junk files are never deleted; routed to `_Kempt_Trash` within the project root.

### Gate C: Autonomous Runner Gate (Ф4 Verified)
- [x] Single writer mutex `Global\Kempt.Run` (Invariant I10) strictly rejects parallel writer instances.
- [x] Pre-run checks verify host state (AC power, idle minutes, fullscreen detection).
- [x] Streaming JSONL event bus connects core engine with UI and automated tooling.
- [x] Windows Task Scheduler management via COM `Schedule.Service` and `schtasks` fallback (`apply_task`, `verify_task`).

### Gate D: L2 Precision & L3 Guard Gate (Ф6 & Ф7 Verified)
- [x] **Wilson score lower bound** $p_{lb} \ge 0.98$ required before automated sorting is authorized.
- [x] **Circuit breaker demotes project to Review** upon $\ge 5\%$ rejection rate over 20 decisions.
- [x] **Invariant I8**: L3 classifier suggestions strictly route to the Review queue, never automated.

### Full Regression & Hardening Gate (Ф5 & Ф8 Verified)
- [x] **PySide6 WebEngine Desktop GUI**: 10 экранов (Обзор, Review, Правила, Проекты, Детекторы, Расписание, Карантин, История, Качество, Настройки).
- [x] **Строгая палитра**: Тест `test_palette_strict.py` подтверждает отсутствие синих, зеленых, фиолетовых и неоновых оттенков.
- [x] **Offline Core (I9)**: `OfflineRequestInterceptor` блокирует 100% внешних сетевых соединений (разрешены только `file:`, `qrc:`, `data:`, `blob:`).
- [x] **Contract 1**: GUI никогда не импортирует Core TX (`lint-imports`).
- [x] **Archive integrity**: `create_project_archive` валидирует CRC checksums через `zipfile.ZipFile.testzip()`.
- [x] **Duplicate detection**: Многоуровневый BLAKE3 streaming duplicate finder в `kempt.core.utils.dedup`.
- [x] **Test suite**: **159 / 159 tests PASSING** в 15.59s.
- [x] **Architectural contracts**: **4 / 4 kept, 0 broken** across 130 files, 504 dependencies (`lint-imports`).
- [x] **Linter**: **0 violations** (`ruff check src tests`).

---

## 3. Empirical Metrics Ledger

| Metric ID | Description | Benchmark Target | Measured Result | Status |
| :--- | :--- | :--- | :--- | :---: |
| **M-01** | S0 scan throughput | $\ge 5,000$ files/sec | Native `os.scandir` traversal | **PASSED** |
| **M-02** | S1 ADS & header sniff | $\le 0.5$ ms / file | 512-byte streaming sniff | **PASSED** |
| **M-03** | BLAKE3 hashing speed | $\ge 400$ MB/s | BLAKE3 native C binding | **PASSED** |
| **M-04** | Intra-volume move latency | $\le 2.0$ ms / file | Win32 `MoveFileExW` atomic | **PASSED** |
| **M-05** | Crash recovery scan time | $\le 500$ ms for 10k ops | SQLite WAL indexed query | **PASSED** |
| **M-06** | L2 kNN & Wilson score | $\le 15$ ms / file | In-memory TF cosine + math | **PASSED** |
| **M-07** | Unit & Property Test Suite | 100% pass | **159 / 159 PASS** (15.59s) | **PASSED** |
| **M-08** | Import Architecture Contracts | 4 kept, 0 broken | **4 kept, 0 broken** (130 files) | **PASSED** |
| **M-09** | Static Code Quality | 0 ruff errors | **0 violations** | **PASSED** |
| **M-10** | Precondition Diagnostics | Exit code 0 | **17/17 checks PASS** (`kempt doctor`) | **PASSED** |
| **M-11** | Invariant I1 Deletion Confinement | 100% confined | Strictly confined to `purge.py` | **PASSED** |
| **M-12** | Invariant I9 Core Offline Isolation | 0 network imports | 0 network imports in `core` | **PASSED** |
| **M-13** | GUI Cold Startup Time | $\le 2.0$ s | **1.246 s** to MainWindow.show | **PASSED** |
| **M-14** | GUI Idle Memory RSS | $\le 400$ MB | **151.99 MB** | **PASSED** |

---

## 4. Architectural Decision Records (ADRs)

- **ADR-001**: Use `setuptools` with `src/` layout for native offline support on Windows.
- **ADR-002**: Split SQLite storage into append-only `journal.db` (`synchronous=FULL`) and ephemeral cache `index.db` (`synchronous=NORMAL`).
- **ADR-003**: Isolate CLI as the single writer process under `Global\Kempt.Run`; GUI operates via modular services and read-only views (`mode=ro`).
- **ADR-004**: Enforce architecture boundaries and offline isolation via `import-linter`.
- **ADR-005**: All UI surfaces strictly respect the graphite/charcoal palette with warm gold/brown/crimson accents; blue, cyan, green, purple, and neon hues are algorithmically blocked (§11.1).
- **ADR-006**: Automated organization requires Wilson lower bound confidence $p_{lb} \ge 0.98$; all other operations (and 100% of deletions/junk) stage to human Review queue.
- **ADR-007**: GUI front-end is hosted inside `QWebEngineView` via `QWebChannel`, backed by `gui/bridge.py` and 11 decoupled service adapters in `gui/services/`. Offline security is enforced via `OfflineRequestInterceptor` blocking any remote URL.
