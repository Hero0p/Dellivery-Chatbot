"""
Write docs/template_review.md: every customer-facing template in all four languages, side by side,
for a native Hindi speaker and a native Tamil speaker to read (docs/plan.md, Phase 9).

Run it again after any change to src/templates/, so the sheet always shows what customers get.
Run from the project root: python -m scripts.template_sheet
"""

# ==========================================
# 1. SETUP
# ==========================================
from pathlib import Path

from src import replies

ROOT = Path(__file__).resolve().parent.parent
SHEET = ROOT / "docs" / "template_review.md"
NAMES = {"en": "English", "hi": "Hindi", "ta": "Tamil", "hinglish": "Hinglish"}
ORDER = ("en", "hi", "ta", "hinglish")
INTRO = """# Template review

Every message the bot sends a customer is one of these templates. This sheet is for a native Hindi
speaker and a native Tamil speaker to read before real customers get them (docs/plan.md, Phase 9).
Made by `python -m scripts.template_sheet` from `src/templates/`. Do not edit it by hand: change the
template, then run the script again.

For each template, please check that it:
- reads naturally and politely, as a delivery company would write to a customer;
- says the same as the English, with nothing added or left out;
- never promises a refund, a discount or free delivery.

Words in `{braces}` are filled in by the app, such as `{days}` with "tomorrow or Thu 24 Dec". Keep them
as they are. Write a better wording under any template that needs one. Hinglish is Hindi in Latin
letters, as people type it on their phones.

| Language | Reviewer | Date | Result |
|---|---|---|---|
| Hindi and Hinglish | | | Not reviewed yet |
| Tamil | | | Not reviewed yet |
"""


# ==========================================
# 2. WRITE THE SHEET
# ==========================================
def section(title: str, texts: dict[str, str]) -> list[str]:
    lines = [f"### {title}", ""]
    lines += [f"- **{NAMES[lang]}:** {texts[lang]}" for lang in ORDER]
    return lines + [""]


def sheet() -> str:
    lines = [INTRO, "## Templates", ""]
    for key in replies.TEMPLATES["en"]["text"]:
        lines += section(f"`{key}`", {lang: replies.template(key, lang) for lang in ORDER})
    lines += [
        "## The formal tone",
        "",
        "A brand with the formal tone (brand_config) gets these instead of the ones above with the same name.",
        "",
    ]
    for tone in replies.TONES[1:]:
        for key in replies.TONE_KEYS:
            lines += section(f"`{key}`, {tone}", {lang: replies.template(key, lang, tone) for lang in ORDER})
    lines += ["## Words inside the templates", "", "Days, months and slots, as the app fills them in.", ""]
    for part in ("today", "tomorrow", "or"):
        lines += section(f"`{part}`", {lang: replies.words(lang)[part] for lang in ORDER})
    for part in ("slots", "weekdays", "weekday_names", "months"):
        values = {lang: replies.words(lang)[part] for lang in ORDER}
        lines += section(f"`{part}`", {lang: ", ".join(value.values() if isinstance(value, dict) else value) for lang, value in values.items()})
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    SHEET.write_text(sheet(), encoding="utf-8")
    print(f"Wrote {SHEET.relative_to(ROOT)}: {len(replies.TEMPLATES['en']['text'])} templates in {len(ORDER)} languages.")


if __name__ == "__main__":
    main()
