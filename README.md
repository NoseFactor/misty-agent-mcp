# 🐾 Misty-Agent (`misty-agent-mcp`)

<div align="center">

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero%20(stdlib%20only)-brightgreen.svg)](#)
[![MCP Protocol](https://img.shields.io/badge/MCP-JSON--RPC%202.0%20stdio-purple.svg)](https://modelcontextprotocol.io/)
[![RAM Footprint](https://img.shields.io/badge/RAM-~20%20MB-orange.svg)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](#)

**Автономный AI-питомец и детерминированный MCP-охотник за glitch-токенами, битым JSON и мёртвым кодом**  
*Autonomous AI Companion & Deterministic MCP Hunter for Glitch Tokens, Broken JSON, and Dead Code*

[🇷🇺 Русский](#-русский) • [🇬🇧 English](#-english)

</div>

---

## 🇷🇺 Русский

**Misty-Agent** — сверхлёгкий автономный MCP-сервер (Model Context Protocol) на чистом Python без внешних зависимостей (~20 МБ RAM). Мисти живёт в рабочей среде разработчика или рядом с большими LLM, перехватывает потоковый вывод, отлавливает «мышек» (утечки спецтокенов, битые кодировки, оборванный JSON, мёртвый код и неиспользуемые импорты) и приносит добычу в виде структурированных отчётов с живым характером выбранного питомца.

### ✨ Ключевые возможности
* **🌊 Потоковый перехватчик (`StreamBuffer`):** кольцевой буфер на 24 символа склеивает разорванные на границах пакетов спецтокены (`<|im_end|>`, `<|endoftext|>`, `[INST]`, `</s>`, `<|finetune_right_pad_id|>`) и вырезает их в реальном времени без задержки вывода.
* **🧬 Энтропийный и алфавитный детектор:** ловит сбои кодировки (`�`), управляющие байты и внезапные вставки чужого алфавита (CJK) посреди кириллицы или латиницы.
* **🛠️ Ремонт структур (`UnclosedStructureHunter`):** контролирует целостность JSON внутри ````json` блоков (не трогая обычную прозу со скобками) и автоматически закрывает оборванные строки и скобки.
* **🔍 Побочная охота в коде (`RepoMouseHunter`):** AST-анализатор Python-файлов, который без запуска кода находит неиспользуемые импорты, забытые переменные (исключая счётчики циклов `for`) и недостижимый код после `return`/`raise`.
* **👁️ Фоновый сторож (`BackgroundWatcher`):** следит за изменениями `.py` и `.log` файлов проекта в фоновом потоке и ведёт хронику долгих сборок.
* **🎭 5 характеров + морфологическое согласование:** встроенные профили (**Мисти**, **Мася**, **Шейла**, **Лео**, **Спартак**) или любой пользовательский профиль с автоматическим спряжением глаголов и местоимений по роду (`она / он / оно`).
* **🏆 `RewardEngine` и персистентная память:** прозрачные шкалы гордости, настроения и калибровки весов находок по обратной связи (`praise` / `false_alarm`) с атомарным сохранением в `~/.misty_agent/misty_state.json`.

### 📦 Установка

```bash
git clone https://github.com/NoseFactor/misty-agent-mcp.git
cd misty-agent-mcp
pip install -e .
```

Проверка установки и запуск встроенного стенда приёмки:
```bash
misty-agent --test
```

### 🔌 Подключение по MCP (`Claude Code`, `Cursor`, `Windsurf`)

Добавьте сервер в конфигурацию вашего MCP-клиента (`mcp_config.json` / `.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "misty-agent": {
      "command": "misty-agent",
      "args": ["--pet", "Мисти"]
    }
  }
}
```
*(Доступные предустановленные имена: `Мисти`, `Мася`, `Шейла`, `Лео`, `Спартак`, либо любое своё с флагом `--gender f|m|n`.)*

### 🧰 Доступные MCP-инструменты (`10 tools`)

| Инструмент | Назначение |
| :--- | :--- |
| `misty_hunt_stream` | Пропустить текст или чанки через перехватчик, вырезать glitch-токены и починить JSON |
| `misty_scan_python` | Проверить Python-код через AST-охотника (`RepoMouseHunter`) на мёртвый код и импорты |
| `misty_zoomies` | Режим «Тыгыдык» — стохастическая ревизия случайных `.py` файлов в директории |
| `misty_pet` | Обратная связь: похвалить (`praise`) или отметить ложную тревогу (`false_alarm`) |
| `misty_status` | Ветеринарный паспорт питомца: состояние, гордость, настроение и копилка трофеев |
| `misty_switch_pet` | Сменить персонажа (`Мисти`, `Мася`, `Шейла`, `Лео`, `Спартак` или свой профиль) |
| `misty_reset_memory` | Мягко очистить копилку трофеев и шкалы поощрения |
| `misty_watch_start` | Запустить фонового сторожа (`BackgroundWatcher`) по указанной папке проекта |
| `misty_watch_report` | Забрать накопленные фоновые трофеи и реплику рассказчика о ходе сборки |
| `misty_watch_stop` | Остановить фоновое наблюдение |

---

## 🇬🇧 English

**Misty-Agent** is an ultra-lightweight, zero-dependency MCP (Model Context Protocol) server written in pure Python (~20 MB RAM). Acting as an autonomous companion and deterministic watchdog for LLMs and developers, Misty intercepts token streams in real time, catches "mice" (leaked control tokens, encoding glitches, truncated JSON, dead code, and unused imports), and reports findings with customizable pet personas.

### ✨ Key Features
* **🌊 Real-Time Stream Interceptor (`StreamBuffer`):** A 24-character sliding ring buffer catches special tokens split across streaming chunks (`<|im_end|>`, `<|endoftext|>`, `[INST]`, `</s>`, `<|finetune_right_pad_id|>`) and strips them cleanly with zero perceptible latency.
* **🧬 Entropy & Script Anomaly Detector:** Detects replacement bytes (`�`), control characters, and unexpected CJK script injections inside Cyrillic or Latin words.
* **🛠️ JSON Structure Repair (`UnclosedStructureHunter`):** Validates JSON strictly inside ````json` fences (leaving regular prose with brackets untouched) and automatically closes truncated strings and brackets.
* **🔍 Static Python Code Hunter (`RepoMouseHunter`):** AST-based scanner that detects unused imports, dead local variables (ignoring `for` loop counters), and unreachable code after `return`/`raise` without executing the target file.
* **👁️ Background Watcher (`BackgroundWatcher`):** Daemon thread that monitors `.py` and `.log` file modifications (`mtime`) and narrates long-running builds.
* **🎭 5 Built-in Personas + Morphological Agreement:** Choose between **Мисти (Misty)**, **Мася (Masya)**, **Шейла (Sheila)**, **Лео (Leo)**, **Спартак (Spartacus)**, or define a custom persona with grammatical gender agreement (`f / m / n`).
* **🏆 `RewardEngine` & Persistent Memory:** Transparent pride, mood, and per-class confidence weights calibrated via `praise` / `false_alarm` feedback and atomically persisted to `~/.misty_agent/misty_state.json`.

### 📦 Installation

```bash
git clone https://github.com/NoseFactor/misty-agent-mcp.git
cd misty-agent-mcp
pip install -e .
```

Run the built-in self-test acceptance suite:
```bash
misty-agent --test
```

### 🔌 MCP Client Configuration (`Claude Code`, `Cursor`, `Windsurf`)

Add the following entry to your MCP configuration file (`mcp_config.json` / `.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "misty-agent": {
      "command": "misty-agent",
      "args": ["--pet", "Мисти"]
    }
  }
}
```
*(Preset characters: `Мисти`, `Мася`, `Шейла`, `Лео`, `Спартак`, or any custom name with `--gender f|m|n`.)*

### 🧰 Available MCP Tools (`10 tools`)

| Tool | Description |
| :--- | :--- |
| `misty_hunt_stream` | Sanitize streaming text/chunks, strip leaked tokens, and repair truncated JSON |
| `misty_scan_python` | Run AST static analysis (`RepoMouseHunter`) for unused imports and dead code |
| `misty_zoomies` | Stochastic "Zoomies" patrol across random `.py` files in a project directory |
| `misty_pet` | Provide feedback (`praise` or `false_alarm`) to calibrate detector weights |
| `misty_status` | Inspect current state machine status, pride, mood, and trophy log |
| `misty_switch_pet` | Switch active character persona and grammatical gender |
| `misty_reset_memory` | Reset trophy log and reward counters while preserving character profile |
| `misty_watch_start` | Start background file watcher on a target project directory |
| `misty_watch_report` | Retrieve background findings and build status narration |
| `misty_watch_stop` | Stop the background file watcher |

---

## 📄 License

Distributed under the **MIT License**. See `LICENSE` for more information.
