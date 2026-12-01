"""WCAG AA text contrast (4.5:1) of the colour tokens the UI actually uses, read from frontend/src/styles.css.
Later [data-theme] blocks override earlier ones, exactly as in the browser. No browser needed."""
import re
import unittest
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / "frontend" / "src" / "styles.css"


def tokens(theme: str) -> dict:
    values = {}
    for block in re.findall(r'\[data-theme="%s"\]\s*\{(.*?)\}' % theme, CSS.read_text(encoding="utf-8"), re.S):
        for name, value in re.findall(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6})\b", block):
            values[name] = value                              # last block wins, like the cascade
    return values


def luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def ratio(a: str, b: str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def darker(hex_colour: str, factor: float) -> str:
    return "#" + "".join("%02x" % round(int(hex_colour[i:i + 2], 16) * factor) for i in (1, 3, 5))


class Contrast(unittest.TestCase):
    def check(self, theme, pairs):
        t = tokens(theme)
        for fg, bg in pairs:
            value = ratio(t[fg], t[bg])
            self.assertGreaterEqual(value, 4.5, f"{theme}: {fg} on {bg} = {value:.2f}")

    def test_text_tokens_on_page_and_cards(self):
        for theme in ("dark", "light"):
            self.check(theme, [(fg, bg) for fg in ("tx", "tx2", "tx3") for bg in ("bg", "s1", "s2")])

    def test_accent_text_and_filled_buttons(self):
        for theme in ("dark", "light"):
            t = tokens(theme)
            self.check(theme, [("ac", "bg"), ("ac", "s1"), ("ac-ink", "ac-fill")])
            # the primary button darkens on hover (filter: brightness(0.92)): still readable
            self.assertGreaterEqual(ratio(t["ac-ink"], darker(t["ac-fill"], 0.92)), 4.5, theme)
        self.check("light", [("ac", "s3")])

    def test_light_theme_up_and_down_colours(self):
        self.check("light", [("up", "s1"), ("up", "bg"), ("dn", "s1")])

    def test_primary_button_uses_the_fill_token_and_darkens_on_hover(self):
        css = CSS.read_text(encoding="utf-8")
        self.assertIn(".btn.primary { background: var(--ac-fill, var(--ac))", css)
        self.assertNotIn("filter: brightness(1.08)", css)


if __name__ == "__main__":
    unittest.main()
