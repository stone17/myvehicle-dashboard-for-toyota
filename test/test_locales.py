import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOCALES_DIR = ROOT / "frontend" / "static" / "locales"
TEMPLATES_DIR = ROOT / "frontend" / "templates"
LOCALE_FILES = sorted(LOCALES_DIR.glob("*.json"))


def _flatten_keys(node, prefix=""):
    keys = set()
    for key, value in node.items():
        path = f"{prefix}{key}"
        keys.add(path)
        if isinstance(value, dict):
            keys |= _flatten_keys(value, f"{path}.")
    return keys


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_all_five_locales_present():
    assert {p.stem for p in LOCALE_FILES} == {"en", "de", "es", "fr", "nl"}


@pytest.mark.parametrize("locale_file", LOCALE_FILES, ids=lambda p: p.stem)
def test_locale_key_parity_with_english(locale_file):
    """Every locale defines exactly the same nested keys as en.json (no missing or stale keys)."""
    en_keys = _flatten_keys(_load(LOCALES_DIR / "en.json"))
    keys = _flatten_keys(_load(locale_file))
    assert sorted(en_keys - keys) == [], f"{locale_file.name} is missing keys"
    assert sorted(keys - en_keys) == [], f"{locale_file.name} has extra keys"


@pytest.mark.parametrize("locale_file", LOCALE_FILES, ids=lambda p: p.stem)
def test_locale_core_sections_and_non_empty_values(locale_file):
    data = _load(locale_file)
    for section in ("nav", "dashboard", "trips", "analytics", "time_range"):
        assert isinstance(data.get(section), dict), f"{locale_file.name} lacks section '{section}'"

    def walk(node, path=""):
        for key, value in node.items():
            if isinstance(value, dict):
                walk(value, f"{path}{key}.")
            else:
                assert isinstance(value, str) and value.strip(), f"Empty value {path}{key} in {locale_file.name}"

    walk(data)


def test_template_i18n_keys_exist_in_english():
    """Regression guard: every data-i18n key referenced by a template resolves in en.json."""
    en = _load(LOCALES_DIR / "en.json")
    pattern = re.compile(r'data-i18n(?:-title|-placeholder)?="([^"]+)"')
    missing = []
    for template in TEMPLATES_DIR.glob("*.html"):
        for key in pattern.findall(template.read_text(encoding="utf-8")):
            node = en
            for part in key.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            if not isinstance(node, str):
                missing.append(f"{template.name}: {key}")
    assert missing == []


def test_options_do_not_nest_i18n_spans():
    """<option> elements cannot contain markup; data-i18n must sit on the option itself."""
    offenders = []
    for template in TEMPLATES_DIR.glob("*.html"):
        for option in re.findall(r"<option[^>]*>(.*?)</option>", template.read_text(encoding="utf-8"), re.S):
            if "<span" in option:
                offenders.append(f"{template.name}: {option.strip()}")
    assert offenders == []
