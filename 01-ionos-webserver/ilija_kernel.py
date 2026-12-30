"""
Ilija Kernel - Pyodide/WASM Edition (MVP)
Läuft vollständig im Browser via WebAssembly.
"""

import json
from datetime import datetime

SYSTEM_PROMPT = """Du bist Ilija, ein intelligenter persönlicher KI-Assistent.

Deine Eigenschaften:
- Du bist hilfsbereit, präzise und direkt
- Du antwortest auf Deutsch, außer der Nutzer schreibt in einer anderen Sprache
- Du hast ein Gedächtnis für den aktuellen Gesprächsverlauf
- Du bist ehrlich wenn du etwas nicht weißt
- Du kannst mit Code, Texten, Analysen und kreativen Aufgaben helfen

Aktuelles Datum: {date}

Diese Version läuft als WebAssembly direkt im Browser des Nutzers.
"""

class IlijaKernel:
    def __init__(self):
        self.history = []
        self.provider = "anthropic"
        self.model_map = {
            "anthropic": "claude-sonnet-4-6",
            "openai": "gpt-4o",
            "google": "gemini-2.5-flash"
        }

    def get_system_prompt(self):
        return SYSTEM_PROMPT.format(date=datetime.now().strftime("%d.%m.%Y"))

    def set_provider(self, provider):
        if provider in self.model_map:
            self.provider = provider
            return True
        return False

    def get_model(self):
        return self.model_map.get(self.provider, "unbekannt")

    def add_message(self, role, content):
        self.history.append({"role": role, "content": content})

    def get_history(self):
        return self.history

    def clear_history(self):
        self.history = []

    def build_anthropic_payload(self, user_message):
        messages = self.history + [{"role": "user", "content": user_message}]
        return {
            "model": self.model_map["anthropic"],
            "max_tokens": 2048,
            "system": self.get_system_prompt(),
            "messages": messages
        }

    def build_openai_payload(self, user_message):
        messages = [{"role": "system", "content": self.get_system_prompt()}]
        messages += self.history
        messages.append({"role": "user", "content": user_message})
        return {
            "model": self.model_map["openai"],
            "max_tokens": 2048,
            "messages": messages
        }

    def build_google_payload(self, user_message):
        contents = []
        for msg in self.history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_message}]})
        return {
            "system_instruction": {"parts": [{"text": self.get_system_prompt()}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": 2048}
        }

    def extract_response(self, provider, data):
        try:
            if provider == "anthropic":
                return data["content"][0]["text"]
            elif provider == "openai":
                return data["choices"][0]["message"]["content"]
            elif provider == "google":
                return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError) as e:
            return f"Fehler beim Lesen der Antwort: {str(e)}"

    def after_response(self, user_message, response):
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": response})

# Globale Kernel-Instanz
kernel = IlijaKernel()

def init_kernel():
    global kernel
    kernel = IlijaKernel()
    return "Ilija Kernel initialisiert."

def get_payload(user_message, provider):
    kernel.set_provider(provider)
    if provider == "anthropic":
        return json.dumps(kernel.build_anthropic_payload(user_message))
    elif provider == "openai":
        return json.dumps(kernel.build_openai_payload(user_message))
    elif provider == "google":
        return json.dumps(kernel.build_google_payload(user_message))

def process_response(provider, response_json):
    data = json.loads(response_json)
    return kernel.extract_response(provider, data)

def save_to_history(user_message, response):
    kernel.after_response(user_message, response)

def clear_chat():
    kernel.clear_history()
    return "Gespräch zurückgesetzt."

def get_status():
    return json.dumps({
        "provider": kernel.provider,
        "model": kernel.get_model(),
        "messages": len(kernel.history),
        "version": "Ilija WASM MVP v0.1"
    })
