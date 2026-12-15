"""Skill Engine & Skill Registry for KAZ AI — dynamic tool loading by intent domain."""
from __future__ import annotations
from typing import Dict, List, Any, Optional
from app.tools.registry import ToolRegistry, get_registry

class Skill:
    def __init__(self, name: str, description: str, tool_names: List[str]):
        self.name = name
        self.description = description
        self.tool_names = tool_names

class SkillRegistry:
    def __init__(self, tool_reg: Optional[ToolRegistry] = None):
        self.tool_reg = tool_reg or get_registry()
        self.skills: Dict[str, Skill] = {}
        self._register_default_skills()

    def _register_default_skills(self):
        self.skills["desktop"] = Skill(
            name="desktop",
            description="Control local desktop applications, volume, and clipboard",
            tool_names=["open_application", "close_application", "set_volume", "media_control", "get_clipboard", "set_clipboard", "clipboard_history", "data_usage"]
        )
        self.skills["browser"] = Skill(
            name="browser",
            description="Search web and open web links",
            tool_names=["open_url", "search_web", "search_youtube", "web_answer"]
        )
        self.skills["music"] = Skill(
            name="music",
            description="Control Spotify and media playback",
            tool_names=["play_spotify", "media_control", "set_volume"]
        )
        self.skills["notes"] = Skill(
            name="notes",
            description="Record, search, and manage personal notes and persistent memories",
            tool_names=["add_journal_entry", "search_journal"]
        )
        self.skills["calendar"] = Skill(
            name="calendar",
            description="Fetch, add, and clear events from calendar schedule",
            tool_names=["add_calendar_event", "get_calendar_events", "clear_calendar_events"]
        )
        self.skills["tasks"] = Skill(
            name="tasks",
            description="Create and list tasks and reminders",
            tool_names=["create_reminder", "list_reminders", "complete_reminder"]
        )
        self.skills["screen"] = Skill(
            name="screen",
            description="Capture screen and analyze visual elements using multimodal AI vision",
            tool_names=["take_screenshot", "read_screen"]
        )
        self.skills["power"] = Skill(
            name="power",
            description="Suspend or hibernate the computer",
            tool_names=["suspend_system", "hibernate_system"]
        )
        self.skills["meeting"] = Skill(
            name="meeting",
            description="Record meetings with the Note Taker app",
            tool_names=["record_meeting"]
        )
        self.skills["timers"] = Skill(
            name="timers",
            description="Set, show, and cancel timers and alarms",
            tool_names=["set_timer", "set_alarm", "cancel_timers"]
        )
        self.skills["system"] = Skill(name="system", description="Laptop status, lock screen, theme",
            tool_names=["system_status", "lock_screen", "set_dark_mode"])
        self.skills["finance"] = Skill(name="finance", description="Currency conversion", tool_names=["convert_currency"])
        self.skills["email"] = Skill(name="email", description="Draft emails", tool_names=["draft_email"])
        self.skills["briefing"] = Skill(name="briefing", description="Daily briefing", tool_names=["daily_briefing"])
        self.skills["weather"] = Skill(
            name="weather",
            description="Check current weather and forecasts for any city or location",
            tool_names=["get_weather"]
        )
        self.skills["calculator"] = Skill(
            name="calculator",
            description="Perform mathematical calculations and unit/temperature conversions",
            tool_names=["calculate"]
        )
        self.skills["windows"] = Skill(
            name="windows",
            description="Close, minimize, or maximize the focused desktop window",
            tool_names=["window_control"]
        )
        self.skills["whatsapp"] = Skill(
            name="whatsapp",
            description="Send, call, or read messages on WhatsApp",
            tool_names=["send_whatsapp_message", "whatsapp_call", "whatsapp_read_last_message", "whatsapp_setup"]
        )

    def get_schemas_for_intent(self, intent: str) -> List[Dict[str, Any]]:
        intent_low = intent.lower()
        active_tools = set()

        if any(w in intent_low for w in ("weather", "temperature", "forecast", "rain", "sunny", "climate", "degree", "celsius", "fahrenheit")):
            active_tools.update(self.skills["weather"].tool_names)
            active_tools.update(self.skills["calculator"].tool_names)
        if any(w in intent_low for w in ("calculate", "calc", "math", "convert", "sum", "plus", "minus", "times", "divided")):
            active_tools.update(self.skills["calculator"].tool_names)
        if any(w in intent_low for w in ("song", "music", "spotify", "artist", "album", "play")):
            active_tools.update(self.skills["music"].tool_names)
        if any(w in intent_low for w in ("hibernate", "suspend", "sleep", "put the pc", "put my pc", "shut")):
            active_tools.update(self.skills["power"].tool_names)
        if any(w in intent_low for w in ("record", "meeting", "recording", "minutes", "note taker", "note-taker")):
            active_tools.update(self.skills["meeting"].tool_names)
        if any(w in intent_low for w in ("timer", "alarm", "countdown", "wake me")):
            active_tools.update(self.skills["timers"].tool_names)
        if any(w in intent_low for w in ("battery", "memory", "ram", "storage", "disk space", "wifi", "wi-fi", "uptime", "lock", "dark mode", "light mode", "theme", "how is my laptop", "how's my laptop")):
            active_tools.update(self.skills["system"].tool_names)
        if any(w in intent_low for w in ("convert", "naira", "dollar", "pound", "euro", "exchange rate", "currency", "how much is")):
            active_tools.update(self.skills["finance"].tool_names)
        if any(w in intent_low for w in ("email", "mail", "draft")):
            active_tools.update(self.skills["email"].tool_names)
        if any(w in intent_low for w in ("briefing", "brief me", "good morning", "my day", "what's up today", "catch me up")):
            active_tools.update(self.skills["briefing"].tool_names)
        if any(w in intent_low for w in ("calendar", "schedule", "meeting", "event")):
            active_tools.update(self.skills["calendar"].tool_names)
        if any(w in intent_low for w in ("screen", "look", "see", "code", "picture", "window")):
            active_tools.update(self.skills["screen"].tool_names)
        if any(w in intent_low for w in ("window", "close this", "minimize", "minimise", "maximize", "maximise", "unmaximize", "unmaximise")):
            active_tools.update(self.skills["windows"].tool_names)
        if any(w in intent_low for w in ("whatsapp", "whats app")):
            active_tools.update(self.skills["whatsapp"].tool_names)
        if any(w in intent_low for w in ("remind", "reminder", "task", "todo")):
            active_tools.update(self.skills["tasks"].tool_names)
        if any(w in intent_low for w in ("note", "journal", "remember", "save", "plan")):
            active_tools.update(self.skills["notes"].tool_names)
        if any(w in intent_low for w in ("open", "app", "application", "volume", "copy", "copied", "paste", "clipboard", "data", "metered")):
            active_tools.update(self.skills["desktop"].tool_names)
        if any(w in intent_low for w in ("search", "web", "google", "youtube", "url", "link", "who is", "who was", "what is", "when did", "news", "latest")):
            active_tools.update(self.skills["browser"].tool_names)

        # If no specific domain detected, return all schemas
        if not active_tools:
            return self.tool_reg.all_schemas()

        return [t for t in self.tool_reg.all_schemas() if t["name"] in active_tools]

_skill_registry_instance: Optional[SkillRegistry] = None

def get_skill_registry() -> SkillRegistry:
    global _skill_registry_instance
    if _skill_registry_instance is None:
        _skill_registry_instance = SkillRegistry()
    return _skill_registry_instance
