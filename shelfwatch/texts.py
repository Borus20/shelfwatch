"""Words of the page, the reports and the messages: one JSON file per language in texts/."""

import json
from importlib.resources import files

LANGUAGES = {
    "en": "English",
    "es": "Español",
    "pt": "Português",
    "fr": "Français",
    "de": "Deutsch",
    "it": "Italiano",
    "ru": "Русский",
    "tr": "Türkçe",
    "zh": "中文",
    "ja": "日本語",
    "ko": "한국어",
    "hi": "हिन्दी",
    "id": "Bahasa Indonesia",
    "ar": "العربية",
}
RIGHT_TO_LEFT = {"ar"}

TEXTS = {
    code: json.loads(files(__package__).joinpath("texts", f"{code}.json").read_text("utf-8")) for code in LANGUAGES
}
