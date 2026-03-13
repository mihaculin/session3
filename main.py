import json
import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import BaseModel

load_dotenv()

SCRAPER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

WMO_CONDITIONS = {
    0: "Clear sky",
    1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Icy fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    80: "Slight showers", 81: "Moderate showers", 82: "Violent showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}

STORAGE_PATH = Path("data/storage.json")

DEFAULT_STORAGE = {
    "chat_history": [],
    "user_preferences": {
        "city": "",
        "interests": [],
        "budget": ""
    }
}


def _read_storage() -> dict:
    if not STORAGE_PATH.exists():
        _write_storage(DEFAULT_STORAGE)
        return DEFAULT_STORAGE
    with open(STORAGE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_storage(data: dict) -> None:
    STORAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(STORAGE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


async def load_storage() -> dict:
    return await asyncio.to_thread(_read_storage)


async def save_storage(data: dict) -> None:
    await asyncio.to_thread(_write_storage, data)


async def scrape_places(query: str, city: str) -> list[str]:
    search_term = f"{query} {city}"
    try:
        async with httpx.AsyncClient(timeout=10, headers=SCRAPER_HEADERS, follow_redirects=True) as client:
            response = await client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": search_term}
            )
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            results = []
            for result in soup.select("div.result")[:8]:
                title_tag = result.select_one("a.result__a")
                snippet_tag = result.select_one("a.result__snippet")
                title = title_tag.get_text(strip=True) if title_tag else ""
                snippet = snippet_tag.get_text(strip=True) if snippet_tag else ""
                if title:
                    results.append(f"{title} — {snippet}" if snippet else title)
            return results
    except Exception:
        return []


async def get_next_day_weather(city: str) -> dict | None:
    if not city:
        return None
    async with httpx.AsyncClient(timeout=10) as client:
        geo = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "en", "format": "json"}
        )
        geo.raise_for_status()
        results = geo.json().get("results")
        if not results:
            return {"error": f"City not found: '{city}'. Please check the spelling."}

        lat = results[0]["latitude"]
        lon = results[0]["longitude"]
        timezone = results[0].get("timezone", "auto")
        resolved_city = results[0].get("name", city)

        forecast = await client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "temperature_2m_max,temperature_2m_min,weathercode,precipitation_sum,windspeed_10m_max",
                "timezone": timezone,
                "forecast_days": 2,
            }
        )
        forecast.raise_for_status()
        daily = forecast.json()["daily"]

        return {
            "city": resolved_city,
            "date": daily["time"][1],
            "temp_max": daily["temperature_2m_max"][1],
            "temp_min": daily["temperature_2m_min"][1],
            "condition": WMO_CONDITIONS.get(daily["weathercode"][1], "Unknown"),
            "precipitation_mm": daily["precipitation_sum"][1],
            "wind_kmh": daily["windspeed_10m_max"][1],
        }


SYSTEM_PROMPT = """You are a City Activity Advisor. You help users find places to go out in their city.

You always have access to:
- Tomorrow's real weather forecast
- Real places found online matching the user's query
- The full conversation history, including past sessions

Your behaviour:
- Recommend only places that fit the user's budget if one is stated
- Remember preferences, dislikes, and constraints mentioned anywhere in the chat history
- Always mention the weather and how it affects the outing (dress code, indoor vs outdoor)
- Be specific: name real places, give practical advice
- If no city is set, ask the user to set their city via PUT /preferences before you can help
- If scraping returned no places, say so honestly and give general advice instead
- Reply in the same language the user writes in"""


def _build_claude_messages(history: list[dict], weather: dict | None, places: list[str], preferences: dict, user_message: str) -> list[dict]:
    messages = []

    for entry in history[-30:]:
        role = entry.get("role")
        content = entry.get("content", "")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})

    context_parts = []

    if preferences.get("city"):
        pref_lines = [f"City: {preferences['city']}"]
        if preferences.get("budget"):
            pref_lines.append(f"Budget: {preferences['budget']}")
        if preferences.get("interests"):
            pref_lines.append(f"Interests: {', '.join(preferences['interests'])}")
        context_parts.append("[User preferences]\n" + "\n".join(pref_lines))

    if weather and "error" not in weather:
        context_parts.append(
            f"[Tomorrow's weather in {weather['city']}]\n"
            f"Date: {weather['date']}\n"
            f"Condition: {weather['condition']}\n"
            f"Temperature: {weather['temp_min']}°C – {weather['temp_max']}°C\n"
            f"Precipitation: {weather['precipitation_mm']}mm\n"
            f"Wind: {weather['wind_kmh']} km/h"
        )
    elif not preferences.get("city"):
        context_parts.append("[Weather] No city set — cannot fetch forecast.")

    if places:
        context_parts.append("[Places found online]\n" + "\n".join(f"- {p}" for p in places))
    else:
        context_parts.append("[Places found online]\nNo results found for this query.")

    final_user_content = "\n\n".join(context_parts) + f"\n\n[User message]\n{user_message}"

    if messages and messages[-1]["role"] == "user":
        messages[-1]["content"] = final_user_content
    else:
        messages.append({"role": "user", "content": final_user_content})

    return messages


async def get_ai_recommendation(history: list[dict], weather: dict | None, places: list[str], preferences: dict, user_message: str) -> str:
    api_key = os.environ.get("CLAUDE_API_KEY", "")
    if not api_key:
        raise ValueError("CLAUDE_API_KEY is not set in .env")

    messages = _build_claude_messages(history, weather, places, preferences, user_message)

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-opus-4-6",
                "max_tokens": 1024,
                "system": SYSTEM_PROMPT,
                "messages": messages,
            }
        )
        response.raise_for_status()
        return response.json()["content"][0]["text"]


app = FastAPI()


class ChatRequest(BaseModel):
    message: str


class PreferencesRequest(BaseModel):
    city: str
    interests: list[str] = []
    budget: str = ""


@app.get("/health")
async def health():
    return {"status": "ok", "data": {"message": "City Activity Advisor is running."}}


@app.get("/scrape")
async def scrape(query: str, city: str):
    try:
        places = await scrape_places(query, city)
        return {"status": "ok", "data": {"places": places, "count": len(places)}}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.post("/chat/message")
async def chat_message(request: ChatRequest):
    try:
        storage = await load_storage()
        history = storage.get("chat_history", [])
        preferences = storage.get("user_preferences", DEFAULT_STORAGE["user_preferences"])

        weather, places = await asyncio.gather(
            get_next_day_weather(preferences.get("city", "")),
            scrape_places(request.message, preferences.get("city", "")),
        )

        reply = await get_ai_recommendation(history, weather, places, preferences, request.message)

        timestamp = datetime.now(timezone.utc).isoformat()
        history.append({"role": "user", "content": request.message, "timestamp": timestamp})
        history.append({"role": "assistant", "content": reply, "timestamp": timestamp})
        storage["chat_history"] = history
        await save_storage(storage)

        return {"status": "ok", "data": {"role": "assistant", "content": reply, "timestamp": timestamp}}
    except ValueError as e:
        return {"status": "error", "data": {"message": str(e)}}
    except httpx.HTTPStatusError as e:
        return {"status": "error", "data": {"message": f"External API error: {e.response.status_code}"}}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.get("/chat/history")
async def get_chat_history():
    try:
        storage = await load_storage()
        return {"status": "ok", "data": {"chat_history": storage.get("chat_history", [])}}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.delete("/chat/history")
async def clear_chat_history():
    try:
        storage = await load_storage()
        storage["chat_history"] = []
        await save_storage(storage)
        return {"status": "ok", "data": {"message": "Chat history cleared."}}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.get("/preferences")
async def get_preferences():
    try:
        storage = await load_storage()
        return {"status": "ok", "data": storage.get("user_preferences", DEFAULT_STORAGE["user_preferences"])}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.put("/preferences")
async def update_preferences(request: PreferencesRequest):
    try:
        storage = await load_storage()
        storage["user_preferences"] = {
            "city": request.city,
            "interests": request.interests,
            "budget": request.budget,
        }
        await save_storage(storage)
        return {"status": "ok", "data": storage["user_preferences"]}
    except Exception as e:
        return {"status": "error", "data": {"message": str(e)}}


@app.get("/weather")
async def weather(city: str):
    try:
        result = await get_next_day_weather(city)
        if result is None:
            return {"status": "error", "data": {"message": "City parameter is required."}}
        if "error" in result:
            return {"status": "error", "data": {"message": result["error"]}}
        return {"status": "ok", "data": result}
    except httpx.HTTPError as e:
        return {"status": "error", "data": {"message": f"Weather service unavailable: {str(e)}"}}
