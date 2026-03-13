# Project: City Outing Assistant (Chat App with AI Agent)

## Overview

A chat application that helps the user find places to go out in the city.
The AI agent (powered by Claude API) handles conversation, queries weather for the next day,
and scrapes the internet for relevant places based on user input.

---

## Tech Stack

- **Framework:** FastAPI
- **AI:** Claude API (Anthropic) — use the user's API key
- **Weather:** Open-Meteo API (free, no key required) — always fetch for **next day**
- **Scraping:** Use only Python standard library + `httpx` + `BeautifulSoup4` — no Playwright, Selenium, or external scraping services
- **Storage:** Single JSON file (`data/storage.json`) — all persistent data lives here
- **Environment:** Python virtual environment, dependencies in `requirements.txt`

---

## Architecture: Clean Architecture

Strictly separate concerns into the following layers. Never skip layers or mix responsibilities.

### Layer Structure

```
ubiquitous-telegram/
├── app/
│   ├── main.py                              # FastAPI app factory, router registration
│   ├── dependencies.py                      # DI wiring — binds interfaces to concrete implementations
│   ├── api/
│   │   ├── chat.py                          # /chat routes
│   │   ├── preferences.py                   # /preferences routes
│   │   └── health.py                        # /health route
│   ├── use_cases/
│   │   ├── send_message.py                  # SendMessageUseCase
│   │   ├── get_chat_history.py              # GetChatHistoryUseCase
│   │   ├── clear_chat_history.py            # ClearChatHistoryUseCase
│   │   ├── get_preferences.py               # GetPreferencesUseCase
│   │   └── update_preferences.py            # UpdatePreferencesUseCase
│   ├── domain/
│   │   ├── entities/
│   │   │   ├── message.py                   # Message(role, content, timestamp)
│   │   │   ├── preferences.py               # UserPreferences(city, interests)
│   │   │   └── weather.py                   # Weather(date, summary, temperature_max, temperature_min, condition)
│   │   └── interfaces/
│   │       ├── ai_service.py                # AbstractAIService
│   │       ├── weather_service.py           # AbstractWeatherService
│   │       ├── scraper_service.py           # AbstractScraperService
│   │       └── storage_service.py           # AbstractStorageService
│   └── infrastructure/
│       ├── ai/
│       │   └── claude_client.py             # Implements AbstractAIService via Claude API
│       ├── weather/
│       │   └── open_meteo_client.py         # Implements AbstractWeatherService via Open-Meteo
│       ├── scraper/
│       │   └── web_scraper.py               # Implements AbstractScraperService via httpx + BS4
│       └── storage/
│           └── json_storage.py              # Implements AbstractStorageService — reads/writes storage.json
├── data/
│   └── storage.json                         # Single persistent data file
├── .env                                     # Secrets (CLAUDE_API_KEY) — never commit
├── .env.example                             # Template for required env vars
├── requirements.txt
└── CLAUDE.md
```

### Layer Rules

- `api/` depends on `use_cases/` only
- `use_cases/` depends on `domain/` interfaces only — never on infrastructure directly
- `infrastructure/` implements `domain/` interfaces
- Dependency injection is used everywhere — no hardcoded instantiation inside business logic

---

## Dependency Injection

- Use FastAPI's built-in `Depends()` for injecting services into routes
- Define abstract interfaces in `domain/` and inject concrete implementations via a `dependencies.py` file at the app root
- Never instantiate infrastructure classes inside use cases or routers

---

## Data Storage

- **One JSON file only:** `data/storage.json`
- This file stores:
  - `chat_history`: list of all messages (role + content + timestamp)
  - `user_preferences`: city, interests, and any other user info collected during chat
- Always read the full file before writing; always write the full file back (no partial updates)
- The storage service must go through a domain interface

### `storage.json` structure

```json
{
  "chat_history": [
    {
      "role": "user | assistant",
      "content": "...",
      "timestamp": "ISO8601"
    }
  ],
  "user_preferences": {
    "city": "",
    "interests": []
  }
}
```

---

## AI Agent Behavior

- The agent receives the full chat history on every turn (for context)
- On each user query the agent must:
  1. Fetch **next day** weather for the user's city
  2. Scrape relevant places based on the query
  3. Combine weather + places + chat history into a prompt
  4. Return a natural language recommendation
- Claude API key is loaded from environment variable `CLAUDE_API_KEY`

---

## Web Scraping Rules

- Use only `httpx` (async HTTP) + `BeautifulSoup4` (HTML parsing)
- No Playwright, Selenium, Puppeteer, Scrapy, or any browser automation
- Scrape public search result pages or directory sites relevant to the query
- Handle errors gracefully — if scraping fails, continue with available data

---

## Environment & Dependencies

- Always use a Python virtual environment (`venv`)
- All dependencies listed in `requirements.txt`
- Load secrets from `.env` file using `python-dotenv`
- Required env variables:
  - `CLAUDE_API_KEY`

---

## API Endpoints

All routes live under `app/api/`. Each route depends only on a use case via `Depends()`. No business logic in routers.

---

### `POST /chat/message`

Send a user message. The agent runs the full pipeline: load history → fetch next-day weather → scrape places → call Claude → persist both messages → return reply.

**Request body:**
```json
{ "message": "string" }
```

**Response `200 OK`:**
```json
{
  "role": "assistant",
  "content": "string",
  "timestamp": "2025-03-12T10:00:00Z"
}
```

**Errors:**
| Status | Reason |
|--------|--------|
| `422` | Missing or invalid `message` field |
| `500` | Claude API failure, weather failure (non-recoverable) |

**Use case:** `SendMessageUseCase`

---

### `GET /chat/history`

Return the full conversation history from `storage.json`.

**Response `200 OK`:**
```json
{
  "chat_history": [
    {
      "role": "user",
      "content": "Where can I go for dinner tomorrow?",
      "timestamp": "2025-03-12T09:55:00Z"
    },
    {
      "role": "assistant",
      "content": "Based on tomorrow's weather...",
      "timestamp": "2025-03-12T09:55:03Z"
    }
  ]
}
```

**Use case:** `GetChatHistoryUseCase`

---

### `DELETE /chat/history`

Clear all messages. User preferences are preserved.

**Response `200 OK`:**
```json
{ "message": "Chat history cleared." }
```

**Use case:** `ClearChatHistoryUseCase`

---

### `GET /preferences`

Return current user preferences.

**Response `200 OK`:**
```json
{
  "city": "Bucharest",
  "interests": ["restaurants", "rooftop bars", "live music"]
}
```

**Use case:** `GetPreferencesUseCase`

---

### `PUT /preferences`

Update user city and interests. Both fields required. Overwrites existing preferences.

**Request body:**
```json
{
  "city": "string",
  "interests": ["string"]
}
```

**Response `200 OK`:**
```json
{
  "city": "Bucharest",
  "interests": ["restaurants", "rooftop bars"]
}
```

**Errors:**
| Status | Reason |
|--------|--------|
| `422` | Missing `city` or `interests` field |

**Use case:** `UpdatePreferencesUseCase`

---

### `GET /health`

Liveness check.

**Response `200 OK`:**
```json
{ "status": "ok" }
```

**Use case:** none — inline response in router

---

### Summary

| Method | Path | Use Case | Router file |
|--------|------|----------|-------------|
| `POST` | `/chat/message` | `SendMessageUseCase` | `api/chat.py` |
| `GET` | `/chat/history` | `GetChatHistoryUseCase` | `api/chat.py` |
| `DELETE` | `/chat/history` | `ClearChatHistoryUseCase` | `api/chat.py` |
| `GET` | `/preferences` | `GetPreferencesUseCase` | `api/preferences.py` |
| `PUT` | `/preferences` | `UpdatePreferencesUseCase` | `api/preferences.py` |
| `GET` | `/health` | — | `api/health.py` |

---

## Coding Rules

- No comments in code
- No commits (`git commit`, `git push`)
- Think fully before editing — understand the full impact across layers first
- When facing an ambiguous situation, stop and ask for clarification
- Keep all persistent data in `data/storage.json` — no other files, no databases
- Use `async`/`await` throughout (FastAPI async routes, async httpx)
