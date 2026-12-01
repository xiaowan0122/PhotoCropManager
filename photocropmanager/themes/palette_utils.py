"""Theme color math shared by Qt style and previews."""

from dataclasses import dataclass


def rgb(hex_color):
    return tuple(int(hex_color[index:index + 2], 16) for index in (1, 3, 5))


def mix(a, b, weight):
    return "#" + "".join(f"{round(x * (1 - weight) + y * weight):02X}"
                         for x, y in zip(rgb(a), rgb(b), strict=True))


def luminance(color):
    def linear(value):
        channel = value / 255
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
    return sum(weight * linear(channel)
               for weight, channel in zip((0.2126, 0.7152, 0.0722), rgb(color), strict=True))


def contrast(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


def foreground(backgrounds, preferences=("#172621", "#F7FAFF", "#000000", "#FFFFFF")):
    for candidate in preferences:
        if min(contrast(candidate, color) for color in backgrounds) >= 4.5:
            return candidate
    return None


def stops(theme):
    if theme.background_mode == "solid":
        return ((0.0, theme.start_color), (1.0, theme.start_color))
    if theme.background_mode == "gradient_three":
        return ((0.0, theme.start_color), (0.5, theme.middle_color), (1.0, theme.end_color))
    return ((0.0, theme.start_color), (1.0, theme.end_color))


@dataclass(frozen=True, slots=True)
class Palette:
    text: str
    muted: str
    panel_underlay: str | None
    surface: str
    border: str
    disabled: str
    accent: str
    accent_text: str
    hover: str
    pressed: str
    status: str
    warning: str
    error: str
    dark: bool


def build_palette(theme):
    backgrounds = [color for _, color in stops(theme)]
    samples = [mix(a, b, step / 16) for a, b in zip(backgrounds, backgrounds[1:])
               for step in range(17)]
    composites = [mix(color, theme.panel_color, theme.panel_opacity) for color in samples]
    underlay = None
    text = foreground(composites)
    if text is None:
        # No single foreground spans a gradient from near-black to near-white.
        # Keep the configured opacity over a stable, same-theme backing.
        underlay = theme.panel_color
        composites = [underlay]
        text = foreground(composites)
    if theme.text_color_mode == "custom":
        text = theme.text_color
    representative = composites[len(composites) // 2]
    dark = luminance(representative) < 0.18
    muted = next((color for step in range(28, -1, -4)
                  if min(contrast(color := mix(text, representative, step / 100), bg)
                         for bg in composites) >= 4.5), text)
    surface = mix(representative, "#FFFFFF" if not dark else "#101725", 0.68)
    accent = theme.accent_color
    accent_text = foreground((accent,))
    target = "#FFFFFF" if luminance(accent_text) < 0.18 else "#000000"
    hover, pressed = mix(accent, target, 0.17), mix(accent, target, 0.28)
    return Palette(text, muted, underlay, surface, mix(surface, text, 0.23),
                   mix(surface, text, 0.55), accent, accent_text, hover, pressed,
                   "#16664C" if not dark else "#8CE3BF",
                   "#7A440C" if not dark else "#FFD398",
                   "#9A2A36" if not dark else "#FFB7BF", dark)
