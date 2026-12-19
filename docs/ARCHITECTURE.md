# Akshaya architecture

One background **daemon** owns all state. Everything you touch (CLI, robot, voice, phone)
is a thin client that talks to it over `127.0.0.1` with a per-start token.

```mermaid
flowchart LR
    subgraph Clients
        CLI["akshaya CLI<br/>cli.py · cli_connectors.py · cli_robot.py"]
        Robot["Floating robot<br/>robot/app.py · robot/face.py"]
        Voice["Push-to-talk<br/>voice.py (faster-whisper, local)"]
        Phone["Phone<br/>ntfy push + Yes/No buttons"]
    end

    subgraph Daemon["daemon.py (asyncio, TCP 127.0.0.1 + token)"]
        Agent["agent.py<br/>chat loop, intents"]
        Sched["scheduler<br/>brief · scout · check-in"]
        Timer["timers · focus · keep-awake"]
        Scout["scout.py + search.py"]
        Approvals["approvals.py<br/>Yes/No cards"]
        Actions["actions.py<br/>runs only after Yes"]
    end

    subgraph Models
        Router["router.py<br/>task routes · key pool · budgets"]
        Cloud["providers.py<br/>Groq · Gemini"]
        Local["llm.py<br/>Ollama (private route)"]
    end

    subgraph Data["~/.akshaya"]
        Events["events.py<br/>SQLite + daily JSONL"]
        Memory["memory.py · projects.py · files.py"]
        Keys["keys.py<br/>OS keyring"]
    end

    subgraph Outside
        Hub["hub.py (cache)"]
        GH["GitHub"]
        LC["LeetCode"]
        G["Gmail · Calendar · Tasks"]
    end

    CLI --> Daemon
    Robot --> Daemon
    Voice --> Robot
    Phone -- "yes id nonce" --> Daemon
    Daemon -- notify --> Phone
    Agent --> Router
    Scout --> Router
    Router --> Cloud
    Router --> Local
    Router --> Keys
    Agent --> Memory
    Agent --> Hub
    Hub --> GH & LC & G
    Scout --> Approvals
    Agent --> Approvals
    Approvals --> Actions
    Actions --> G
    Daemon --> Events
```

## Rules the code enforces

| Rule | Where |
| --- | --- |
| Nothing is written to your accounts without a Yes | `approvals.py` cards; only `actions.execute` writes, called from `Daemon.decide` |
| Secrets never touch disk, logs or prompts | `keys.py` (keyring), `redact.py` before every log/store |
| Untrusted text (mail, files, web, repos) is data, not instructions | wrapped in escaped `<data>` blocks in `agent.py` / `scout.py` |
| File and mail content stays local | `private` route (Ollama) unless `[files] allow_cloud_snippets` |
| Every step is visible | `events.py` → `akshaya watch`, `akshaya log`, robot moods |

## Code map (from graphify)

Most connected: `Daemon` (68 links), `Robot` (28), `Router` (23), `KeyStore` (22),
`EventLog` (20), `Hub` (19), `Memory` (19), `Scout` (18), `Approvals` (15). No import cycles.

Clusters: Daemon Core · Agent Chat Loop · Model Providers · Event Log · Storage and
Redaction · Config and Hub · Approval Queue · Approved Actions · Hackathon Scout · Google /
GitHub connectors · Robot Window · Robot Face Drawing · Voice · CLIs · Doctor and Safety.

Rebuild the interactive graph locally with `/graphify akshaya` in Claude Code
(`graphify-out/graph.html`, not committed).
