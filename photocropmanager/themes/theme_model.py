"""Immutable, portable theme data. No UI or persistence dependencies."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class ThemeModel:
    schema_version: int
    id: str
    name: str
    background_mode: str
    start_color: str
    middle_color: str
    end_color: str
    gradient_angle: int
    accent_color: str
    panel_color: str
    panel_opacity: float
    panel_radius: int
    button_radius: int
    shadow_strength: str
    text_color_mode: str
    text_color: str
    font_family: str
    font_size: int
    animation_enabled: bool
    canvas_background: str

    def to_dict(self) -> dict:
        return asdict(self)
