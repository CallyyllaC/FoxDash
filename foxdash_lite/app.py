from __future__ import annotations

from collections import deque
import math
import time
from typing import Any, Callable, Deque

from rich.console import Group, RenderableType
from rich.align import Align
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.color import Color
from textual.containers import Horizontal
from textual.strip import Strip
from textual.visual import Visual
from textual.widget import Widget
from textual.widgets import Static

from .formatting import (
    range_cells,
    score_cells,
    CYAN,
    FUCHSIA,
    fmt,
    fmt_pressure,
    fmt_sig,
    range_bar,
    score_bar,
    hero_score_bar,
    signed,
    signed_pressure,
    signed_sig,
    state_style,
    efficiency_state,
    mood_state,
    metric_table,
    bar_with_trend,
    value_delta_text,
    value_delta_percent_text,
)
from .brightness_policy import AmbientPaletteController
from .linked_brightness import LinkedBacklightOutput
from .power_manager import PowerState, PowerStatus
from .runtime_types import EnvironmentSnapshot
from .state_store import DashboardStateStore
from .telemetry import TelemetrySnapshot
from .telemetry_engine import ECONOMY_MOVING_KMH
from .ui_text import UiText


def render_key(renderable: Any) -> Any:
    """Cheap structural key for the Rich renderables the dashboard builds.

    Two renderables with equal keys paint identical cells at the same size, so
    an unchanged card can skip Textual's (comparatively expensive) re-render.
    Anything unrecognised gets a fresh sentinel and therefore always updates.
    """
    if isinstance(renderable, str):
        return renderable
    if isinstance(renderable, Text):
        return (
            "text",
            renderable.plain,
            renderable.style,
            tuple(renderable.spans),
            renderable.justify,
            renderable.overflow,
            renderable.no_wrap,
            renderable.end,
        )
    if isinstance(renderable, Table):
        return (
            "table",
            renderable.expand,
            renderable.width,
            renderable.padding,
            tuple((row.style, row.end_section) for row in renderable.rows),
            tuple(
                (
                    column.width,
                    column.min_width,
                    column.max_width,
                    column.ratio,
                    column.justify,
                    column.vertical,
                    column.style,
                    column.no_wrap,
                    column.overflow,
                    tuple(render_key(cell) for cell in column.cells),
                )
                for column in renderable.columns
            ),
        )
    if isinstance(renderable, Align):
        return (
            "align",
            renderable.align,
            renderable.vertical,
            renderable.width,
            renderable.height,
            renderable.pad,
            renderable.style,
            render_key(renderable.renderable),
        )
    if isinstance(renderable, Group):
        return ("group", renderable.fit, tuple(render_key(item) for item in renderable.renderables))
    return object()


class DitherCard(Widget):
    """Bordered card with a faint terminal-native texture beneath its content.

    Textual renders ``render()`` beneath children composed by ``compose()``.
    That lets the dither live safely inside the card without being painted over
    the border/title or the telemetry itself.
    """

    can_focus = False

    def __init__(self, content: RenderableType = "", *, texture_colour: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._content = content
        self._content_key: Any = object()
        self._texture_colour = texture_colour
        self._texture_cache: tuple[tuple[int, int, str], Text] | None = None
        self._strip_cache_key: Any = None
        self._strip_cache: list[Strip] = []

    def compose(self) -> ComposeResult:
        yield Static(self._content, classes="card-content")

    def update(self, content: RenderableType, *, layout: bool = True) -> None:
        self._content = content
        if self.is_mounted:
            self.query_one(".card-content", Static).update(content, layout=layout)

    def update_if_changed(self, content: RenderableType) -> None:
        """Repaint only when the card's cells would actually change.

        The card's size comes from the CSS grid, never from its content, so a
        content change needs a repaint of this card only, not a screen layout.
        """
        key = render_key(content)
        if key == self._content_key:
            return
        self._content_key = key
        self.update(content, layout=False)

    def set_texture_colour(self, colour: str) -> None:
        if colour != self._texture_colour:
            self._texture_colour = colour
            self.refresh()

    def render_line(self, y: int) -> Strip:
        """Serve the static texture from rendered lines cached per look.

        Textual's default path re-converts ``render()`` into strips after
        every refresh, and alert cards refresh on every pulse tick only to
        recolour their border. The texture's strips depend solely on the
        size, the texture colour and the widget's visual style, so they are
        converted once per change of those (the same conversion Textual's
        ``Widget._render_content`` performs).
        """
        width, height = self.size
        visual_style = self.visual_style
        key = (width, height, self._texture_colour, visual_style)
        if key != self._strip_cache_key:
            self._strip_cache = Visual.to_strips(self, self._render(), width, height, visual_style)
            self._strip_cache_key = key
        try:
            return self._strip_cache[y]
        except IndexError:
            return Strip.blank(width, visual_style.rich_style)

    def render(self) -> RenderableType:
        width = max(1, self.content_size.width)
        height = max(1, self.content_size.height)
        cache_key = (width, height, self._texture_colour)
        if self._texture_cache is not None and self._texture_cache[0] == cache_key:
            return self._texture_cache[1]
        texture = self._build_texture(width, height)
        self._texture_cache = (cache_key, texture)
        return texture

    def _build_texture(self, width: int, height: int) -> Text:
        texture = Text()
        # Intentionally sparse and ASCII-only. One small dot per roughly 79
        # cells is enough to test material depth without becoming visual grit.
        for y in range(height):
            line = []
            for x in range(width):
                marker = ((x * 17) + (y * 31) + ((x // 4) * 7)) % 79
                line.append("." if marker == 0 else " ")
            texture.append("".join(line), style=self._texture_colour)
            if y < height - 1:
                texture.append("\n")
        return texture


class TrendTracker:
    """Tiny rolling trend tracker for glance arrows."""

    THRESHOLDS: dict[str, float] = {
        "coolant": 0.4,
        "fuelTemp": 0.4,
        "intakeTemp": 0.4,
        "ambientTemp": 0.4,
        "externalTemp": 0.4,
        "boostProxy": 25.0,
        "boostErrorProxy": 20.0,
        "railProxy": 25.0,
        "railErrorProxy": 15.0,
        "mapProxy": 25.0,
        "dpfDiffProxy": 1.0,
        "fapTemp": 1.0,
        "rpm": 40.0,
        "speed_mph": 0.5,
        "pedalProxy": 1.5,
        "airFlowMeasured": 20.0,
        "airFlowError": 20.0,
        "egrActual": 1.5,
        "egrError": 1.5,
        "airMixerActual": 1.5,
        "airMixerError": 1.5,
        "airCPress_bar": 0.2,
        "lambdaValue": 0.08,
    }
    # Readings that are a state, not a level, and must not drive an arrow:
    # lambda 8.000 is the ECU's saturation value on overrun fuel cut, and
    # before lambdaReady the ECU reports a fixed post-start default. Either
    # clears that history, so no arrow compares across the gap.
    SATURATION: dict[str, float] = {"lambdaValue": 7.999}
    READY_FLAG: dict[str, str] = {"lambdaValue": "lambdaReady"}

    def __init__(self, maxlen: int = 8) -> None:
        self.maxlen = maxlen
        self._history: dict[str, Deque[float]] = {}

    def update(self, snapshot: TelemetrySnapshot) -> None:
        for key in self.THRESHOLDS:
            value = getattr(snapshot, key, None)
            if isinstance(value, (int, float)):
                ready = self.READY_FLAG.get(key)
                if (key in self.SATURATION and value >= self.SATURATION[key]) or (
                    ready is not None and not getattr(snapshot, ready, False)
                ):
                    self._history.pop(key, None)
                    continue
                q = self._history.setdefault(key, deque(maxlen=self.maxlen))
                q.append(float(value))

    def arrow(self, key: str) -> str:
        q = self._history.get(key)
        if not q or len(q) < 3:
            return "→"
        threshold = self.THRESHOLDS.get(key, 1.0)
        delta = q[-1] - q[0]
        if delta > threshold:
            return "↑"
        if delta < -threshold:
            return "↓"
        return "→"


class FoxDashApp(App[None]):
    """Textual prototype for the 4-inch dashboard UI."""

    CSS_PATH = "theme.tcss"
    # D3: finish a bar's glide once it draws the same cells as its target.
    BAR_CELL_SNAP = True

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("d", "toggle_debug", "Debug"),
        ("[", "dim_ui", "Dim UI"),
        ("]", "brighten_ui", "Brighten UI"),
    ]

    def __init__(
        self,
        *,
        state_store: DashboardStateStore,
        refresh_hz: float = 10.0,
        show_frame_counter: bool = False,
        layout_mode: str = "compact",
        emoji_mode: bool = False,
        ui_brightness: float = 100.0,
        use_ambient_brightness: bool = False,
        power_status: Callable[[], PowerStatus] | None = None,
    ) -> None:
        super().__init__()
        # Ignition monitor is read-only from the UI's point of view: one cheap
        # snapshot per existing refresh tick, no timers or callbacks of its own.
        self._power_status = power_status
        self.state_store = state_store
        self.refresh_hz = max(1.0, min(refresh_hz, 60.0))
        self.show_debug = False
        self.show_frame_counter = show_frame_counter
        self.layout_mode = layout_mode
        self.emoji_mode = emoji_mode
        self._last_snapshot: TelemetrySnapshot | None = None
        self._last_trend_key: tuple[int, str] | None = None
        self.trends = TrendTracker()
        # Visual-only interpolation. Values/states remain raw/published.
        self._bar_visuals: dict[str, float] = {}
        # D3 (owner-approved 2026-11-25): an eased bar snaps to its target
        # once it already draws the same number of cells, and a card whose
        # bars have all settled is not rebuilt until its snapshot or trend
        # arrows change. See docs/review/wp1-findings.md D3.
        self._card_animating = False
        self._card_memo: dict[str, tuple[Any, Any] | None] = {}
        self._bar_alpha = 0.35
        self._dpf_visual_temp: float | None = None
        self._dpf_thermal_alpha = 0.22
        self._feedback_classes = (
            "feedback-good",
            "feedback-caution",
            "feedback-alert",
            "feedback-power",
            "feedback-power-urgent",
        )
        # Last values pushed into Textual. Textual's border and border-title
        # setters, and Static.update(), repaint unconditionally (the latter
        # with a full screen layout), so the 10 Hz tick only touches what
        # actually changed. This is what keeps the Pi Zero's main thread idle.
        self._static_keys: dict[str, Any] = {}
        self._card_style_keys: dict[str, tuple[str, str, str, str, bool]] = {}
        self._dpf_style_key: tuple[str, str] | None = None
        self._border_titles: dict[str, str] = {}
        # Palette colours depend only on the brightness factor; recomputing
        # ~24 hex blends per 10 Hz tick bought nothing between changes.
        self._palette_cache: dict[tuple[str, str], str] = {}
        self._palette_cache_brightness: float | None = None
        self._ui_brightness = self._clamp_brightness(ui_brightness)
        self._ambient_palette = (
            AmbientPaletteController(initial_percent=self._ui_brightness)
            if use_ambient_brightness else None
        )
        self._linked_backlight = LinkedBacklightOutput() if use_ambient_brightness else None
        self.ui_text = UiText.load()

    def compose(self) -> ComposeResult:
        yield Static(id="status_bar")
        # One concise driving cue. It is intentionally singular and priority-based:
        # mechanical protection wins over economy when the two disagree.
        yield Static(id="feedback_bar")
        with Horizontal(id="score_row"):
            yield DitherCard(id="efficiency_card", classes="score-card", texture_colour="#0d2a35")
            yield DitherCard(id="mood_card", classes="score-card", texture_colour="#2a1031")
        with Horizontal(id="mid_row"):
            yield DitherCard(id="driver_card", classes="data-card wide-card", texture_colour="#1a2028")
            yield DitherCard(id="thermal_system_card", classes="data-card wide-card", texture_colour="#0d2b35")
        with Horizontal(id="bottom_row"):
            yield DitherCard(id="pressure_card", classes="data-card wide-card", texture_colour="#2a1031")
            yield DitherCard(id="flow_card", classes="data-card wide-card", texture_colour="#2a1031")
        # The DPF strip is a persistent footer: summary first, details above it.
        yield Static(id="dpf_bar")
        yield Static(id="debug_card", classes="debug-card hidden")

    def on_mount(self) -> None:
        if self._linked_backlight is not None:
            self._linked_backlight.start()
        self.screen.add_class(self.layout_mode)
        self._install_border_titles()
        self._apply_base_chrome()
        self._apply_card_alert_styles(self._last_snapshot) if self._last_snapshot else None
        self.set_interval(1.0 / self.refresh_hz, self.refresh_dashboard)
        self.refresh_dashboard()

    def _install_border_titles(self) -> None:
        """Place the persistent data-card titles in their upper borders.

        Textual draws border titles inside the top edge, so the labels stop
        consuming a whole content row.  The card CSS supplies the matching title
        background colour, creating the clean cut-through treatment used by the
        design reference.
        """
        titles = {
            "#driver_card": " DRIVER ",
            "#thermal_system_card": " THERMAL / SYSTEM ",
            "#pressure_card": " PRESSURE ",
            "#flow_card": " FLOW / EXHAUST ",
            "#debug_card": " DEBUG ",
        }
        for selector, title in titles.items():
            self.query_one(selector).border_title = title

    @staticmethod
    def _abs_over(value: Any, limit: float) -> bool:
        return isinstance(value, (int, float)) and abs(float(value)) > limit

    # Air-mass tracking tolerance shared with FoxDash's calibrated Flow
    # efficiency score (telemetry_calibration.score_flow_efficiency; the ECU
    # publishes no tolerance of its own): max(55 mg, 11 % of
    # target), applied only while fuel is injected. Over 127k recorded polls
    # the former fixed 20 mg sat at the median normal tracking error (16 mg)
    # and lit the card in 43 % of driving; during overrun fuel cut the air
    # target is not being regulated and 62 % of those polls exceeded even the
    # tolerance. Together: 11 % of driving.
    AIR_FLOW_ALERT_MIN_MG = 55.0
    AIR_FLOW_ALERT_FRACTION = 0.11

    @classmethod
    def _air_flow_alert(cls, s: TelemetrySnapshot) -> bool:
        error = s.airFlowError
        if not isinstance(error, (int, float)):
            return False
        if not (isinstance(s.injFlow, (int, float)) and s.injFlow > 0.0):
            return False  # fuel cut or unknown: air-mass control is not active
        target = s.airFlowSetting if isinstance(s.airFlowSetting, (int, float)) else 0.0
        allowed = max(cls.AIR_FLOW_ALERT_MIN_MG, abs(float(target)) * cls.AIR_FLOW_ALERT_FRACTION)
        return abs(float(error)) > allowed

    # Day/night palette endpoints. The day endpoint is the current full-bright
    # dashboard. The night endpoint is intentionally still readable rather than
    # trying to turn the car display into an almost-black stealth game HUD.
    _PALETTE: dict[str, dict[str, tuple[str, str]]] = {
        "screen": {"background": ("#010205", "#03050a")},
        "status": {"background": ("#03070b", "#07101a")},
        "efficiency_card": {
            "border": ("#0b7186", "#22dbff"), "background": ("#03090d", "#081923"),
            "title": ("#0b7186", "#22dbff"), "texture": ("#040b0f", "#0a2029"),
        },
        "mood_card": {
            "border": ("#7a1a87", "#f04cff"), "background": ("#0a040c", "#1b0b20"),
            "title": ("#7a1a87", "#f04cff"), "texture": ("#0d050f", "#210d26"),
        },
        "driver_card": {
            "border": ("#77838d", "#dce8f2"), "background": ("#07080b", "#10121a"),
            "title": ("#a4b0ba", "#eefbff"), "texture": ("#090b0f", "#141821"),
        },
        "thermal_system_card": {
            "border": ("#0b7186", "#22dbff"), "background": ("#03090d", "#081a23"),
            "title": ("#0b7186", "#22dbff"), "texture": ("#040b0f", "#0a2029"),
        },
        "pressure_card": {
            "border": ("#7a1a87", "#f04cff"), "background": ("#0a040c", "#1b0b20"),
            "title": ("#7a1a87", "#f04cff"), "texture": ("#0d050f", "#210d26"),
        },
        "flow_card": {
            "border": ("#7a1a87", "#f04cff"), "background": ("#0a040c", "#1b0b20"),
            "title": ("#7a1a87", "#f04cff"), "texture": ("#0d050f", "#210d26"),
        },
    }

    @staticmethod
    def _clamp_brightness(value: Any) -> float:
        try:
            return max(1.0, min(100.0, float(value)))
        except (TypeError, ValueError):
            return 100.0

    def _palette_mix(self, dark: str, bright: str) -> str:
        # 1% is the dimmest approved night endpoint, 100% is full day.
        if self._palette_cache_brightness != self._ui_brightness:
            self._palette_cache.clear()
            self._palette_cache_brightness = self._ui_brightness
        key = (dark, bright)
        colour = self._palette_cache.get(key)
        if colour is None:
            amount = (self._ui_brightness - 1.0) / 99.0
            colour = self._palette_cache[key] = self._lerp_hex(dark, bright, amount)
        return colour

    def _palette_colour(self, card: str, part: str) -> str:
        dark, bright = self._PALETTE[card][part]
        return self._palette_mix(dark, bright)

    def set_ui_brightness(self, percent: float, *, update_cards: bool = True) -> None:
        """Interpolate dashboard palette colours without writing hardware PWM."""
        value = self._clamp_brightness(percent)
        if abs(value - self._ui_brightness) < 0.05:
            return
        self._ui_brightness = value
        self._apply_base_chrome()
        if update_cards and self._last_snapshot is not None:
            self._apply_card_alert_styles(self._last_snapshot)

    def _set_linked_brightness(self, percent: float, *, update_cards: bool = True) -> None:
        """One brightness factor feeds both palette interpolation and PWM."""
        self.set_ui_brightness(percent, update_cards=update_cards)
        if self._linked_backlight is not None:
            self._linked_backlight.request_palette(self._ui_brightness)

    def stop_brightness_output(self) -> None:
        if self._linked_backlight is not None:
            self._linked_backlight.stop()

    def on_unmount(self) -> None:
        self.stop_brightness_output()

    def action_dim_ui(self) -> None:
        # Manual control takes over both the palette and PWM until restart.
        self._ambient_palette = None
        self._set_linked_brightness(self._ui_brightness - 10.0)

    def action_brighten_ui(self) -> None:
        self._ambient_palette = None
        self._set_linked_brightness(self._ui_brightness + 10.0)

    def _apply_base_chrome(self) -> None:
        self.screen.styles.background = Color.parse(self._palette_colour("screen", "background"))
        self.query_one("#status_bar", Static).styles.background = Color.parse(self._palette_colour("status", "background"))

    def _pulse_colour(self, low: str, high: str, *, period: float = 2.4) -> str:
        phase = (math.sin((time.monotonic() * math.tau) / period) + 1.0) / 2.0
        # Keep the lower portion of the breath comparatively calm.
        phase = 0.20 + (0.80 * phase)
        return self._lerp_hex(low, high, phase)

    def _set_card_style(self, card_name: str, *, alert: bool) -> None:
        card = self.query_one(f"#{card_name}", DitherCard)
        if alert:
            border = self._pulse_colour("#741b25", "#ff5a52", period=2.2)
            background = self._palette_mix("#070204", "#1c090d")
            title = self._pulse_colour("#8e2730", "#ff7566", period=2.2)
            texture = self._palette_mix("#0b0205", "#28080e")
        else:
            border = self._palette_colour(card_name, "border")
            background = self._palette_colour(card_name, "background")
            title = self._palette_colour(card_name, "title")
            texture = self._palette_colour(card_name, "texture")
        style_key = (border, background, title, texture, alert)
        previous = self._card_style_keys.get(card_name)
        if previous == style_key:
            return
        self._card_style_keys[card_name] = style_key
        # Every style assignment refreshes the card, so only touch what
        # changed: an alert pulse recolours the border and title alone.
        if previous is None or previous[0] != border:
            card.styles.border = ("round", Color.parse(border))
        if previous is None or previous[1] != background:
            card.styles.background = Color.parse(background)
            card.styles.border_title_background = Color.parse(background)
        if previous is None or previous[2] != title:
            card.styles.border_title_color = Color.parse(title)
        card.set_texture_colour(texture)
        if previous is None or previous[4] != alert:
            card.set_class(alert, "card-alert")

    def _apply_card_alert_styles(self, s: TelemetrySnapshot | None) -> None:
        """Apply family palette plus a slow breathing red edge for real alerts."""
        if s is None:
            for name in ("efficiency_card", "mood_card", "driver_card", "thermal_system_card", "pressure_card", "flow_card"):
                self._set_card_style(name, alert=False)
            return
        eff_key = efficiency_state(
            s.efficiencyScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            dpf_status=s.dpfStatus,
            battery_v=s.batteryV,
        )
        mood_key = mood_state(
            s.moodScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            obd_connection=s.obdConnection,
            battery_v=s.batteryV,
        )
        alerts = {
            "efficiency_card": eff_key in {"THERMAL", "DPF PRESS", "LOW VOLT"},
            "mood_card": mood_key in {"hot", "low volts", "no OBD"},
            "driver_card": False,
            "thermal_system_card": (
                isinstance(s.coolant, (int, float)) and float(s.coolant) > 105
            ) or (
                isinstance(s.fuelTemp, (int, float)) and float(s.fuelTemp) > 75
            ) or (
                isinstance(s.intakeTemp, (int, float)) and float(s.intakeTemp) > 75
            ),
            "pressure_card": self._abs_over(s.railErrorProxy, 160) or self._abs_over(s.boostErrorProxy, 220),
            "flow_card": (
                self._air_flow_alert(s)
                or self._abs_over(s.egrError, 20)
                or self._abs_over(s.airMixerError, 20)
            ),
        }
        for name, active in alerts.items():
            self._set_card_style(name, alert=active)

    def action_toggle_debug(self) -> None:
        self.show_debug = not self.show_debug
        debug = self.query_one("#debug_card", Static)
        debug.set_class(not self.show_debug, "hidden")
        self.refresh_dashboard()

    def refresh_dashboard(self) -> None:
        state = self.state_store.latest()
        if self._ambient_palette is not None:
            environment = state.environment
            percent = self._ambient_palette.update(
                ambient_lux=environment.ambient_lux_filtered,
                sensor_ok=environment.sensor_ok and environment.light_state == "measuring",
                sample=environment.sample,
                now=time.monotonic(),
            )
            # Do not touch the hardware until a valid sensor sample arrives.
            # Afterwards a sensor failure holds both outputs at their last level.
            if self._ambient_palette.has_measurement:
                self._set_linked_brightness(percent, update_cards=False)
        snap = state.telemetry
        self._last_snapshot = snap
        power = self._power_status() if self._power_status is not None else None
        trend_key = (snap.sample, snap.timestamp)
        if trend_key != self._last_trend_key:
            self.trends.update(snap)
            self._last_trend_key = trend_key
        self._update_static(self.query_one("#status_bar", Static), self.render_status(snap, power))
        feedback = self.query_one("#feedback_bar", Static)
        if power is not None and power.state is not PowerState.NORMAL:
            # The power banner borrows the driving-cue slot: same size, same
            # edge-lit treatment, no layout shift. When power returns the very
            # next tick renders the normal cue again; nothing else is touched.
            self._update_static(feedback, self.render_power_banner(power, width=feedback.content_size.width))
            self._set_feedback_class(feedback, self._power_banner_class(power))
        else:
            self._update_static(feedback, self.render_feedback(snap))
            self._apply_feedback_style(feedback, snap)
        dpf = self.query_one("#dpf_bar", Static)
        self._update_static(dpf, self.render_dpf(snap))
        self._apply_dpf_temperature_style(dpf, snap.fapTemp)
        self._update_score_border_titles(snap)
        self._update_card("efficiency_card", self.render_efficiency, snap)
        self._update_card("mood_card", self.render_mood, snap)
        self._update_card("driver_card", self.render_driver, snap)
        self._update_card("thermal_system_card", self.render_thermal_system, snap)
        self._update_card("pressure_card", self.render_pressure, snap)
        self._update_card("flow_card", self.render_flow_exhaust, snap)
        self._apply_card_alert_styles(snap)
        if self.show_debug:
            self._update_static(self.query_one("#debug_card", Static), self.render_debug(snap, state.environment, power))

    def _update_static(self, widget: Static, content: RenderableType) -> None:
        """Static.update() without the repaint when nothing visible changed.

        Every dashboard Static has a CSS-fixed height, so content changes never
        need the full screen layout that Static.update() performs by default.
        """
        key = render_key(content)
        widget_id = widget.id or str(id(widget))
        if self._static_keys.get(widget_id) == key:
            return
        self._static_keys[widget_id] = key
        widget.update(content, layout=False)

    def _update_card(self, name: str, render: Callable[[TelemetrySnapshot], RenderableType], snap: TelemetrySnapshot) -> None:
        """Rebuild a card unless its last build was settled on the same inputs.

        A card's content depends only on the snapshot, the trend arrows
        (updated once per new sample) and its bars' eased positions. When the
        previous build used the same snapshot and trend state and none of its
        bars was still moving, rebuilding would produce the identical
        renderable, so the work is skipped.
        """
        memo = self._card_memo.get(name)
        if memo is not None and memo[0] is snap and memo[1] == self._last_trend_key:
            return
        self._card_animating = False
        self.query_one(f"#{name}", DitherCard).update_if_changed(render(snap))
        self._card_memo[name] = None if self._card_animating else (snap, self._last_trend_key)

    def _animated_value(self, key: str, target: Any, cells: Callable[[float], int] | None = None) -> Any:
        if not isinstance(target, (int, float)):
            return target
        t = float(target)
        prev = self._bar_visuals.get(key)
        if prev is None:
            self._bar_visuals[key] = t
            return t
        if abs(t - prev) < 0.01:
            self._bar_visuals[key] = t
            return t
        current = prev + (t - prev) * self._bar_alpha
        if cells is not None and self.BAR_CELL_SNAP and cells(current) == cells(t):
            # Already drawing the target's cells: the rest of the glide
            # would not change a single cell, so finish it now (D3).
            current = t
        self._bar_visuals[key] = current
        if current != t:
            self._card_animating = True
        return current

    def _score_bar(self, key: str, value: Any, *, width: int = 10, muted: bool = False) -> Text:
        visual = self._animated_value(f"score:{key}", value, lambda v: score_cells(v, width))
        return score_bar(visual, width=width, style_value=value, muted=muted)

    def _hero_score_bar(
        self,
        key: str,
        value: Any,
        *,
        width: int = 22,
        track_colour: str = "#142a35",
    ) -> Text:
        """Single-row visual anchor for the primary Efficiency/Mood result.

        The raw score and state remain immediate. Only the filled length is
        visually interpolated, exactly like the compact bars elsewhere. The
        dark card-family track is static, so the active fill grows *inside* a
        stable rail rather than appearing to float in the card.
        """
        visual = self._animated_value(f"hero-score:{key}", value, lambda v: score_cells(v, width))
        return hero_score_bar(
            visual,
            width=width,
            style_value=value,
            track_colour=track_colour,
        )

    def _metric_bar(
        self,
        key: str,
        value: Any,
        *,
        lo: float,
        hi: float,
        width: int = 5,
        kind: str = "",
        absolute: bool = False,
        scale: str | None = None,
    ) -> Text:
        if isinstance(value, (int, float)) and absolute:
            target = abs(float(value))
        else:
            target = value
        visual = self._animated_value(
            f"metric:{key}", target, lambda v: range_cells(v, lo=lo, hi=hi, width=width, kind=kind, scale=scale)
        )
        return range_bar(visual, lo=lo, hi=hi, width=width, kind=kind, style_value=value, scale=scale)

    def _obd_status_kind(self, s: TelemetrySnapshot) -> str:
        """Classify live transport health for the tiny status heartbeat."""
        source = (s.obdConnection or "").lower()
        stale = float(s.lastUpdateAge_s) if isinstance(s.lastUpdateAge_s, (int, float)) else 0.0
        if any(word in source for word in ("missing", "failed", "offline", "no obd", "error", "disconnect")):
            return "lost"
        if not source:
            return "lost"
        if stale > 2.0 or any(word in source for word in ("wait", "sweep", "reconnect", "pending")):
            return "watch"
        if any(word in source for word in ("replay", "sim", "live", "connected", "ok")):
            return "healthy"
        return "watch"

    def _obd_label(self, s: TelemetrySnapshot) -> str:
        source = (s.obdConnection or "").lower()
        if "replay" in source:
            return "OBD REPLAY"
        if "sim" in source:
            return "OBD SIM"
        if "sweep" in source or "connect" in source:
            return "OBD WAIT"
        if any(word in source for word in ["live", "connected", "ok"]):
            return "OBD OK"
        if self._obd_status_kind(s) == "lost":
            return "OBD LOST"
        return f"OBD {s.obdConnection.upper()}" if s.obdConnection else "OBD LOST"

    def _obd_status_colour(self, s: TelemetrySnapshot) -> str:
        kind = self._obd_status_kind(s)
        if kind == "healthy":
            return self._pulse_colour("#1d7649", "#79f0a4", period=3.4)
        if kind == "watch":
            return self._pulse_colour("#804800", "#ffb000", period=2.0)
        return self._pulse_colour("#7d1e27", "#ff645b", period=1.3)

    def _miles_compact(self, value: Any) -> str:
        if isinstance(value, (int, float)):
            v = float(value)
            if abs(v) >= 1000:
                return f"{v/1000:.1f}k mi"
            return f"{v:.0f}mi"
        return "--"

    def _regen_remaining_text(self, s: TelemetrySnapshot) -> str:
        """Distance until the ECU's distance-scheduled regeneration.

        ``avg10Regen_mi`` is not a running average: WP2 found it constant at
        1001 km while both recorded regenerations began exactly when
        ``lastRegen_mi`` reached 1000 km, so this difference is the distance
        to the scheduled regeneration (a soot-driven one may still come
        sooner).
        """
        if isinstance(s.avg10Regen_mi, (int, float)) and isinstance(s.lastRegen_mi, (int, float)):
            remaining = float(s.avg10Regen_mi) - float(s.lastRegen_mi)
            if remaining <= 25:
                return "soon"
            return f"~{remaining:.0f}mi"
        return "--"

    _DPF_THERMAL_STOPS: tuple[tuple[float, str, str], ...] = (
        # Cold begins neutral/slate, not blue. The DPF is a hot exhaust system,
        # not a little aquarium just because temperature is low.
        (0.0, "#66717c", "#0a1017"),
        (100.0, "#777766", "#11110e"),
        (150.0, "#8d7b54", "#15120d"),
        (200.0, "#ad8740", "#191309"),
        (250.0, "#cf9425", "#1d1107"),
        (300.0, "#e5a419", "#211005"),
        (350.0, "#ffb000", "#241004"),
        (400.0, "#ff8800", "#280d04"),
        (450.0, "#ff6100", "#2b0905"),
        (500.0, "#f23a2d", "#2c070a"),
    )

    @staticmethod
    def _lerp_hex(start: str, end: str, amount: float) -> str:
        """Blend two RGB hex colours for terminal-safe stepped thermal light."""
        amount = max(0.0, min(1.0, amount))
        a = tuple(int(start[index:index + 2], 16) for index in (1, 3, 5))
        b = tuple(int(end[index:index + 2], 16) for index in (1, 3, 5))
        blended = tuple(round(left + ((right - left) * amount)) for left, right in zip(a, b))
        return "#%02x%02x%02x" % blended

    def _dpf_colours(self, temp_c: float | None) -> tuple[str, str]:
        """Return interpolated edge and tint colours across DPF heat bands."""
        if temp_c is None:
            return self._DPF_THERMAL_STOPS[0][1], self._DPF_THERMAL_STOPS[0][2]
        stops = self._DPF_THERMAL_STOPS
        if temp_c <= stops[0][0]:
            return stops[0][1], stops[0][2]
        for index in range(1, len(stops)):
            upper_t, upper_border, upper_bg = stops[index]
            lower_t, lower_border, lower_bg = stops[index - 1]
            if temp_c <= upper_t:
                amount = (temp_c - lower_t) / max(1.0, upper_t - lower_t)
                return (
                    self._lerp_hex(lower_border, upper_border, amount),
                    self._lerp_hex(lower_bg, upper_bg, amount),
                )
        return stops[-1][1], stops[-1][2]

    def _apply_dpf_temperature_style(self, widget: Static, temp_c: Any) -> None:
        """Gently ease the DPF edge/tint through its thermal palette.

        The numerical temperature and DPF status remain immediate. Only the
        decorative edge lighting is interpolated, just like the visual bars.
        """
        target = float(temp_c) if isinstance(temp_c, (int, float)) else None
        if target is None:
            visual = self._dpf_visual_temp
        elif self._dpf_visual_temp is None:
            visual = target
        else:
            visual = self._dpf_visual_temp + ((target - self._dpf_visual_temp) * self._dpf_thermal_alpha)
        self._dpf_visual_temp = visual
        border_colour, background_colour = self._dpf_colours(visual)
        # DPF red means genuinely hot, not merely normal burning. Only the
        # red end of its own thermal scale gets the same quiet breathing edge.
        if isinstance(visual, (int, float)) and visual >= 500:
            border_colour = self._pulse_colour("#852026", "#ff645b", period=2.2)
        previous = self._dpf_style_key
        if previous == (border_colour, background_colour):
            return
        self._dpf_style_key = (border_colour, background_colour)
        if previous is None or previous[0] != border_colour:
            widget.styles.border = ("round", Color.parse(border_colour))
        if previous is None or previous[1] != background_colour:
            widget.styles.background = Color.parse(background_colour)

    def _update_score_border_titles(self, s: TelemetrySnapshot) -> None:
        """Put the live Efficiency/Mood verdicts into their card borders."""
        efficiency_key = efficiency_state(
            s.efficiencyScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            dpf_status=s.dpfStatus,
            battery_v=s.batteryV,
        )
        mood_key = mood_state(
            s.moodScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            obd_connection=s.obdConnection,
            battery_v=s.batteryV,
        )
        _face, mood_label = self.ui_text.mood(mood_key)
        self._set_border_title("efficiency_card", f" {self.ui_text.efficiency_label(efficiency_key)} ")
        self._set_border_title("mood_card", f" {mood_label} ")

    def _set_border_title(self, card_name: str, title: str) -> None:
        # Textual repaints the whole card on every border_title assignment.
        if self._border_titles.get(card_name) == title:
            return
        self._border_titles[card_name] = title
        self.query_one(f"#{card_name}", DitherCard).border_title = title

    def _feedback(self, s: TelemetrySnapshot) -> tuple[str, str]:
        """Choose the one driver-facing cue from the shared interpretation.

        This deliberately does not re-diagnose RPM/pedal locally. The engine
        publishes drive state and guidance reason once; UI and LEDs merely
        explain/render it rather than starting a second argument.
        """
        obd = (s.obdConnection or "").lower()
        thermal = (s.thermalState or "").lower()
        dpf = (s.dpfStatus or "").lower()
        guidance = (s.guidanceReason or "").lower()
        drive = (s.drivingState or "").lower()
        batt = float(s.batteryV) if isinstance(s.batteryV, (int, float)) else None

        if any(word in obd for word in ("disconnect", "failed", "missing", "offline", "no obd", "error")):
            return "obd_wait", "alert"
        if not s.telemetryValid:
            return "telemetry_incomplete", "caution"
        if batt is not None and batt < 11.8:
            return "low_voltage", "alert"
        if "hot" in thermal:
            return "thermal_hot", "alert"
        if "pressure" in dpf:
            return "dpf_pressure", "alert"
        if "lugging" in drive or guidance in {"low_rpm_high_demand", "low_rpm_demand", "reverse_low_rpm_load"}:
            return "lugging", "caution"
        if "cold" in thermal:
            return "cold", "caution"
        if guidance in {"high_rpm_low_gear", "high_rpm_low_load", "engine_braking"}:
            return "high_rpm", "caution"
        if guidance in {"coasting_ok", "fuel_cut_overrun"}:
            return "coasting", "good"
        if (isinstance(s.efficiencyScore, (int, float)) and s.efficiencyScore >= 78 and
                isinstance(s.moodScore, (int, float)) and s.moodScore >= 72):
            return "happy_path", "good"
        return "default", "good"

    def _apply_feedback_style(self, widget: Static, s: TelemetrySnapshot) -> None:
        _message, severity = self._feedback(s)
        self._set_feedback_class(widget, f"feedback-{severity}")

    def _set_feedback_class(self, widget: Static, active: str) -> None:
        # Exactly one feedback class at a time, so leaving the power banner
        # cannot strand its edge colour on the normal driving cue.
        for css_class in self._feedback_classes:
            widget.set_class(css_class == active, css_class)

    _POWER_URGENT_S = 10.0

    def _power_banner_class(self, power: PowerStatus) -> str:
        urgent = power.state is PowerState.COMMITTED and not power.dry_run
        if power.remaining_s is not None and power.remaining_s <= self._POWER_URGENT_S:
            urgent = True
        return "feedback-power-urgent" if urgent else "feedback-power"

    def render_power_banner(self, power: PowerStatus, *, width: int = 40) -> RenderableType:
        """Two-row countdown in the driving-cue slot: message, then draining rail."""
        width = max(10, int(width))
        headline = Text(justify="center", no_wrap=True, overflow="crop")
        if power.dry_run:
            headline.append("DRY RUN · ", style="bold #a4b0ba")

        if power.state is PowerState.PENDING:
            remaining = power.remaining_s if power.remaining_s is not None else 0.0
            urgent = remaining <= self._POWER_URGENT_S
            label_colour = (
                self._pulse_colour("#8e2730", "#ff7566", period=1.0)
                if urgent else self._pulse_colour("#a86f00", "#ffc340", period=2.2)
            )
            headline.append("EXTERNAL POWER LOST", style=f"bold {label_colour}")
            headline.append("  ·  ", style="dim")
            headline.append("shutdown in ", style="#a4b0ba")
            headline.append(f"{math.ceil(remaining):d}s", style="bold #eefbff")
            return Group(Align.center(headline), self._power_rail(power.progress, width, urgent=urgent))

        # COMMITTED.
        if power.dry_run:
            headline.append("SHUTDOWN WOULD START NOW", style="bold #ffb000")
            detail = Text("Restore external power to reset the test", style="#a4b0ba", justify="center")
        else:
            headline.append("POWERING OFF", style=f"bold {self._pulse_colour('#8e2730', '#ff7566', period=1.6)}")
            detail = Text(power.detail or "Saving logs", style="#a4b0ba", justify="center")
        return Group(Align.center(headline), Align.center(detail))

    @staticmethod
    def _power_rail(fraction: float, width: int, *, urgent: bool) -> Text:
        """Draining rail drawn like the hero score rails: styled background cells."""
        fill_colour = "#ff3b30" if urgent else "#ffb000"
        track_colour = "#2a0b0e" if urgent else "#2a1d05"
        filled = max(0, min(width, int(math.ceil(max(0.0, min(1.0, fraction)) * width))))
        rail = Text(no_wrap=True, overflow="crop")
        if filled:
            rail.append(" " * (filled - 1), style=f"on {fill_colour}")
            # The leading cell is a touch brighter so the drain reads as motion.
            rail.append(" ", style=f"on {'#ff7566' if urgent else '#ffd36a'}")
        if width - filled:
            rail.append(" " * (width - filled), style=f"on {track_colour}")
        return rail

    def render_feedback(self, s: TelemetrySnapshot) -> RenderableType:
        key, severity = self._feedback(s)
        message = self.ui_text.tip(key)
        style = {
            "good": f"bold {CYAN}",
            "caution": "bold yellow",
            "alert": "bold red",
        }.get(severity, "bold white")
        return Align.center(Text(message, style=style))

    def render_status(self, s: TelemetrySnapshot, power: PowerStatus | None = None) -> RenderableType:
        text = Text()
        if power is not None and power.enabled and not power.gpio_ok and power.gpio_error:
            # Quiet but honest: the ignition monitor cannot see the UPS signal.
            text.append("PWR ?", style="bold #ffb000")
            text.append(" | ", style="dim")
        text.append(f"{fmt(s.batteryV, 1)}V", style="bold cyan")
        if isinstance(s.airCPress_bar, (int, float)):
            text.append(" | ", style="dim")
            text.append("A/C ", style="dim")
            text.append(f"{fmt_sig(s.airCPress_bar)}bar", style="bold white")
            if isinstance(s.airCPressSessionMin_bar, (int, float)) and isinstance(s.airCPressSessionMax_bar, (int, float)):
                text.append(" ", style="dim")
                text.append(f"{fmt_sig(s.airCPressSessionMin_bar)}–{fmt_sig(s.airCPressSessionMax_bar)}", style="bold cyan")
        text.append(" | ", style="dim")
        text.append(self._obd_label(s), style=f"bold {self._obd_status_colour(s)}")
        if self.show_frame_counter:
            text.append(" | ", style="dim")
            text.append(f"#{s.sample}", style="dim")
        return text

    def render_dpf(self, s: TelemetrySnapshot) -> RenderableType:
        # One-line footer. It is deliberately compact rather than a marquee: the
        # driver gets a stable emissions summary without text wandering about.
        text = Text()
        text.append("DPF ", style="bold cyan")
        text.append(f"{fmt(s.dpfSoot, 3)}g ", style="bold white")
        text.append(f"{s.dpfStatus}{s.dpfTrendArrow}", style=state_style(s.dpfStatus))
        text.append(" | Δ ", style="dim")
        text.append(f"{fmt_pressure(s.dpfDiffProxy)}mbar", style="bold white")
        text.append(" | ", style="dim")
        text.append(f"{fmt(s.fapTemp, 0)}°C", style="bold white")
        text.append(" | Regen in ", style="dim")
        text.append(self._regen_remaining_text(s), style="bold white")
        # Both are ECU estimates (WP2): additive remaining is 940 minus the
        # additive dosed, not a level reading, and DPF life moves in ~120 km
        # recomputed steps. The "~" says so without hiding either figure.
        text.append(" | Eolys ", style="dim")
        if isinstance(s.fapAdditivePercent, (int, float)):
            text.append(f"~{s.fapAdditivePercent:.0f}%", style="bold cyan")
        elif isinstance(s.fapAdditiveRemain, (int, float)):
            text.append(f"~{s.fapAdditiveRemain:.0f}mL", style="bold cyan")
        else:
            text.append("--", style="dim")
        if isinstance(s.fapLifeLeft_mi, (int, float)):
            text.append(" DPF ", style="dim")
            text.append("~" + self._miles_compact(s.fapLifeLeft_mi), style="bold white")
        return text

    def _three_line_hero(
        self,
        art_lines: list[str],
        *,
        state_key: str,
        bar_key: str,
        score: Any,
        track_colour: str,
    ) -> Table:
        """Three-line badge/blob beside a single prominent main score rail.

        The primary rail is left-aligned within its own column so enlarging it
        grows into the free space on the right, never back over the badge.
        """
        hero = Table.grid(expand=True, padding=0)
        hero.add_column(width=8, justify="center", no_wrap=True, overflow="crop")
        hero.add_column(ratio=1, no_wrap=True, overflow="crop")

        art = Text(
            "\n".join(art_lines[:3] + [""] * max(0, 3 - len(art_lines))),
            style=state_style(state_key),
        )
        hero.add_row(
            Align.center(art, vertical="middle"),
            Align.left(
                self._hero_score_bar(
                    bar_key,
                    score,
                    width=26,
                    track_colour=track_colour,
                ),
                vertical="middle",
                height=3,
            ),
        )
        return hero

    def _compact_score_pairs(
        self,
        pairs: list[tuple[str, str, Any]],
        *,
        width: int = 8,
    ) -> Table:
        """Two compact sub-score groups per line beneath the main bar."""
        table = Table.grid(expand=True)
        table.add_column(width=8, style="dim", no_wrap=True, overflow="crop")
        table.add_column(width=width, no_wrap=True, overflow="crop")
        table.add_column(width=2)
        table.add_column(width=9, style="dim", no_wrap=True, overflow="crop")
        table.add_column(width=width, no_wrap=True, overflow="crop")
        # Pairs are intentionally arranged 2 per line so they read as
        # subordinate diagnostics rather than four competing headline bars.
        for left, right in ((pairs[0], pairs[1]), (pairs[2], pairs[3])):
            left_label, left_key, left_value = left
            right_label, right_key, right_value = right
            table.add_row(
                Text(left_label, style="dim #75818c"),
                self._score_bar(left_key, left_value, width=width, muted=True),
                "",
                Text(right_label, style="dim #75818c"),
                self._score_bar(right_key, right_value, width=width, muted=True),
            )
        return table

    def render_efficiency(self, s: TelemetrySnapshot) -> RenderableType:
        state_key = efficiency_state(
            s.efficiencyScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            dpf_status=s.dpfStatus,
            battery_v=s.batteryV,
        )
        table = Table.grid(expand=True, padding=0)
        # The status badge itself contains the human-facing state wording.
        # Avoid duplicating it beside the bar; the score card is already doing
        # enough work without shouting the same verdict twice.
        table.add_row(self._three_line_hero(
            self.ui_text.efficiency_badge(state_key),
            state_key=state_key,
            bar_key="efficiencyScore",
            score=s.efficiencyScore,
            track_colour="#0b2b37",
        ))
        table.add_row(self._compact_score_pairs([
            ("Zone", "effOperatingZone", s.effOperatingZone),
            ("Load", "effLoad", s.effLoad),
            ("Thermal", "effThermal", s.effThermal),
            ("Flow", "effFlow", s.effFlow),
        ]))
        return table

    def render_mood(self, s: TelemetrySnapshot) -> RenderableType:
        state_key = mood_state(
            s.moodScore,
            driving_state=s.drivingState,
            thermal_state=s.thermalState,
            obd_connection=s.obdConnection,
            battery_v=s.batteryV,
        )
        table = Table.grid(expand=True, padding=0)
        table.add_row(self._three_line_hero(
            self.ui_text.mood_art(state_key),
            state_key=state_key,
            bar_key="moodScore",
            score=s.moodScore,
            track_colour="#300f35",
        ))
        table.add_row(self._compact_score_pairs([
            ("Thermal", "moodThermalComfort", s.moodThermalComfort),
            ("Strain", "moodStrain", s.moodStrain),
            ("Delivery", "moodDelivery", s.moodDelivery),
            ("Electrical", "moodElectrical", s.moodElectrical),
        ]))
        return table

    @staticmethod
    def _economy_text(s: TelemetrySnapshot) -> Text:
        """Instantaneous economy beside the journey average.

        Fuel use comes from the ECU's injected quantity and engine speed
        (WP2). Moving: imperial mpg, matching the dashboard's mph and miles.
        Overrun fuel cut burns nothing, so it says "fuel cut" rather than an
        infinite mpg. Stationary: litres per hour.
        """
        text = Text(justify="center", no_wrap=True, overflow="crop")
        # Same "moving" threshold the engine uses for instantaneous economy.
        moving = isinstance(s.speed_mph, (int, float)) and s.speed_mph / 0.621371 >= ECONOMY_MOVING_KMH
        fuel = s.injFlow if isinstance(s.injFlow, (int, float)) else None
        running = isinstance(s.rpm, (int, float)) and s.rpm >= 300.0
        if not running or fuel is None:
            text.append("--", style="bold white")
        elif moving and fuel <= 0.05:
            text.append("fuel cut", style=f"bold {CYAN}")
        elif moving and isinstance(s.economyInstant_mpg, (int, float)):
            mpg = s.economyInstant_mpg
            text.append("99+ mpg" if mpg >= 99.5 else f"{mpg:.0f} mpg", style="bold white")
        elif isinstance(s.fuelRate_lph, (int, float)):
            text.append(f"{s.fuelRate_lph:.1f} L/h", style="bold white")
        else:
            text.append("--", style="bold white")
        if isinstance(s.economyTrip_mpg, (int, float)):
            text.append("  trip ", style="dim")
            text.append(f"{s.economyTrip_mpg:.0f} mpg", style=f"bold {CYAN}")
        return text

    @staticmethod
    def _lambda_reading(s: TelemetrySnapshot) -> tuple[Text, float | None]:
        """Exhaust lambda for the Flow/Exhaust card (WP2: 21CB8001 +4).

        Lean running is normal for a diesel, so the value carries no warning
        colour. With the engine stopped the ECU reports fixed defaults, and
        8.000 is its saturation value, shown as fuel cut when no fuel is
        injected and as ">8.0" otherwise.
        """
        lam = s.lambdaValue
        running = isinstance(s.rpm, (int, float)) and s.rpm >= 300.0
        if not isinstance(lam, (int, float)) or not running:
            return Text("--", style="bold white"), None
        if not s.lambdaReady:
            # Post-start default while the sensor heats, not a measurement.
            return Text("warm-up", style="dim"), None
        if lam >= 7.999:
            if isinstance(s.injFlow, (int, float)) and s.injFlow <= 0.05:
                return Text("fuel cut", style=f"bold {CYAN}"), None
            return Text(">8.0", style="bold white"), 8.0
        return Text(f"{lam:.2f}", style="bold white"), float(lam)

    def render_driver(self, s: TelemetrySnapshot) -> RenderableType:
        """Driver inputs with bars only on RPM and speed.

        Gear and economy deliberately span the *entire* right-hand area
        that RPM/Speed normally divide into value + bar columns. They are
        centred in that merged space, not parked in the normal value column.
        The session acceleration range that used to fill the last row now
        lives in the debug view.
        """

        def live_row(value: str, bar: RenderableType) -> Table:
            row = Table.grid(expand=True)
            row.add_column(width=10, justify="right", style="bold white", no_wrap=True, overflow="crop")
            row.add_column(ratio=1, no_wrap=True, overflow="crop")
            row.add_row(value, bar)
            return row

        table = Table.grid(expand=True)
        table.add_column(width=13, style="dim", no_wrap=True, overflow="crop")
        # This is intentionally one *merged* content area. RPM/Speed create
        # their own internal value+bar columns; Gear/Acceleration use all of it.
        table.add_column(ratio=1, no_wrap=True, overflow="crop")

        table.add_row(
            "RPM",
            live_row(
                fmt_sig(s.rpm),
                bar_with_trend(
                    self._metric_bar("rpm", s.rpm, lo=800, hi=4000, kind="rpm", width=14),
                    self.trends.arrow("rpm"),
                ),
            ),
        )
        table.add_row(
            "Speed",
            live_row(
                fmt_sig(s.speed_mph),
                bar_with_trend(
                    self._metric_bar("speed_mph", s.speed_mph, lo=0, hi=80, kind="speed", width=14),
                    self.trends.arrow("speed_mph"),
                ),
            ),
        )
        table.add_row("Gear", Align.center(Text(str(s.gear or "--"), style="bold white")))
        table.add_row("Economy", Align.center(self._economy_text(s)))
        return table

    def render_pressure(self, s: TelemetrySnapshot) -> RenderableType:
        table = Table.grid(expand=True)
        table.add_row(metric_table(
            ("Rail", value_delta_text(fmt_pressure(s.railProxy), s.railErrorProxy, delta_kind="rail_delta"), bar_with_trend(self._metric_bar("railProxy", s.railProxy, lo=200, hi=1700, kind="rail", width=14), self.trends.arrow("railProxy"))),
            ("Boost", value_delta_text(fmt_pressure(s.boostProxy), s.boostErrorProxy, delta_kind="boost_delta"), bar_with_trend(self._metric_bar("boostProxy", s.boostProxy, lo=0, hi=1500, kind="boost", width=14), self.trends.arrow("boostProxy"))),
            ("MAP", fmt_pressure(s.mapProxy), bar_with_trend(self._metric_bar("mapProxy", s.mapProxy, lo=900, hi=2600, kind="map", width=14), self.trends.arrow("mapProxy"))),
            label_width=7, value_width=14, bar_width=18,
        ))
        return table

    def render_flow_exhaust(self, s: TelemetrySnapshot) -> RenderableType:
        table = Table.grid(expand=True)
        table.add_row(metric_table(
            ("Air", value_delta_text(fmt_sig(s.airFlowMeasured), s.airFlowError, delta_kind="air_delta"), bar_with_trend(self._metric_bar("airFlowMeasured", s.airFlowMeasured, lo=100, hi=900, kind="airflow", width=14), self.trends.arrow("airFlowMeasured"))),
            ("EGR", value_delta_percent_text(f"{fmt_sig(s.egrActual)}%", s.egrError, delta_kind="egr_delta"), bar_with_trend(self._metric_bar("egrActual", s.egrActual, lo=0, hi=100, kind="egr", width=14), self.trends.arrow("egrActual"))),
            # Lambda replaced the air-mixer row (WP2): the mixer is at 0 % in
            # 99.5 % of running polls. It still lights the card when it misses
            # its target and stays in the debug view.
            self._lambda_row(s),
            label_width=7, value_width=14, bar_width=18,
        ))
        return table

    def _lambda_row(self, s: TelemetrySnapshot) -> tuple[str, Text, Text]:
        reading, bar_value = self._lambda_reading(s)
        bar = self._metric_bar("lambdaValue", bar_value, lo=1.0, hi=4.5, kind="lambda", width=14)
        # No arrow beside "fuel cut", "warm-up" or "--": they are states.
        arrow = self.trends.arrow("lambdaValue") if bar_value is not None and bar_value < 7.999 else ""
        return ("Lambda", reading, bar_with_trend(bar, arrow))

    def render_thermal_system(self, s: TelemetrySnapshot) -> RenderableType:
        table = Table.grid(expand=True)
        table.add_row(metric_table(
            ("Cool", f"{fmt_sig(s.coolant)}°", bar_with_trend(self._metric_bar("coolant", s.coolant, lo=40, hi=110, kind="coolant", width=18), self.trends.arrow("coolant"))),
            ("Fuel", f"{fmt_sig(s.fuelTemp)}°", bar_with_trend(self._metric_bar("fuelTemp", s.fuelTemp, lo=0, hi=80, kind="fuel_temp", width=18), self.trends.arrow("fuelTemp"))),
            ("Intake", f"{fmt_sig(s.intakeTemp)}°", bar_with_trend(self._metric_bar("intakeTemp", s.intakeTemp, lo=0, hi=80, kind="intake_temp", width=18), self.trends.arrow("intakeTemp"))),
            ("Ambient", f"{fmt_sig(s.ambientTemp)}°", bar_with_trend(self._metric_bar("ambientTemp", s.ambientTemp, lo=-10, hi=40, kind="ambient_temp", width=18), self.trends.arrow("ambientTemp"))),
            label_width=8, value_width=8, bar_width=22,
        ))
        return table

    @staticmethod
    def _additive_debug_text(s: TelemetrySnapshot) -> str:
        """ECU additive estimate: remaining = reference - dosed (WP2)."""
        vol, remain = s.fapAdditiveVol, s.fapAdditiveRemain
        if isinstance(vol, (int, float)) and isinstance(remain, (int, float)):
            return (f"est. remaining {remain:.0f} of {vol:.0f} mL ({fmt(s.fapAdditivePercent)}%) | "
                    f"dosed since reset {vol - remain:.0f} mL")
        return f"est. remaining {fmt(remain)} mL"

    @staticmethod
    def _power_debug_text(power: PowerStatus) -> str:
        external = {True: "yes", False: "no"}.get(power.external_power, "--")
        gpio = "gpio ok" if power.gpio_ok else f"gpio {power.gpio_error or 'starting'}"
        dry = " | DRY RUN" if power.dry_run else ""
        return f"{power.state.value} | ext {external} | {gpio} | countdown #{power.countdown_id}{dry}"

    def render_debug(
        self,
        s: TelemetrySnapshot,
        environment: EnvironmentSnapshot,
        power: PowerStatus | None = None,
    ) -> RenderableType:
        table = Table.grid(expand=True)
        table.add_column(ratio=1, style="dim")
        table.add_column(ratio=3)
        pwm = self._linked_backlight.snapshot() if self._linked_backlight is not None else None
        pwm_text = (
            f" | PWM {pwm.actual_pwm if pwm.actual_pwm is not None else '--'}"
            f"/{pwm.target_pwm if pwm.target_pwm is not None else '--'}"
            if pwm is not None else ""
        )
        goal = (
            f"{self._ambient_palette.target_percent:.1f}%"
            if self._ambient_palette is not None and self._ambient_palette.target_percent is not None
            else "--"
        )
        fields: list[tuple[str, Any]] = [
            ("Keys", "q quit | d debug | [ dim | ] brighten"),
            ("Source", self.state_store.latest().source_name),
            ("Adapter", s.adapterState),
            ("Protocol", s.protocol),
            ("Poll", f"{s.pollHealth} @ {fmt(s.sampleRateHz, 2)} Hz"),
            ("Timestamp", s.timestamp),
            ("Session", f"{s.sessionId or '--'} | boot {s.bootId[:8] if s.bootId else '--'}"),
            ("Score", f"{fmt(s.scoreConfidence, 0)}% | {s.scoreReason}"),
            ("Brightness", f"palette {self._ui_brightness:.1f}% / target {goal} {pwm_text} | {'AUTO' if self._ambient_palette is not None else 'MANUAL'}"),
            *(([("PWM error", pwm.error)] if pwm is not None and pwm.error else [])),
            ("Drive", f"{s.drivingState} | {signed(s.guidanceCorrection, 2)} {s.guidanceReason}"),
            (
                "Light",
                f"raw {fmt(environment.ambient_lux_raw, 1)} lx | "
                f"filtered {fmt(environment.ambient_lux_filtered, 1)} lx | "
                f"{environment.light_state} "
                f"(i2c-{environment.sensor_bus if environment.sensor_bus is not None else '--'} "
                f"{f'0x{environment.sensor_address:02X}' if environment.sensor_address is not None else '--'})"
                f"{f' | {environment.sensor_error}' if environment.sensor_error else ''}",
            ),
            *(([("Power", self._power_debug_text(power))] if power is not None else [])),
            ("A/C", f"{fmt_sig(s.airCPress_bar)} bar | session {fmt_sig(s.airCPressSessionMin_bar)}–{fmt_sig(s.airCPressSessionMax_bar)}"),
            ("Boost", f"{fmt_pressure(s.boostProxy)} target {fmt_pressure(s.boostTargetProxy)} delta {signed_pressure(s.boostErrorProxy)}"),
            ("Rail", f"{fmt_pressure(s.railProxy)} target {fmt_pressure(s.railTargetProxy)} delta {signed_pressure(s.railErrorProxy)}"),
            ("Air", f"{fmt(s.airFlowMeasured)}/{fmt(s.airFlowSetting)} err {signed(s.airFlowError)}"),
            ("EGR", f"{fmt(s.egrActual)}/{fmt(s.egrTarget)} err {signed(s.egrError)}"),
            ("Mixer", f"{fmt(s.airMixerActual)}/{fmt(s.airMixerTarget)} err {signed(s.airMixerError)}"),
            ("FAP", f"{fmt(s.dpfSoot, 3)}g {s.dpfStatus}{s.dpfTrendArrow} temp {fmt(s.fapTemp)}°C diff {fmt_pressure(s.dpfDiffProxy)}"),
            ("Regen", f"last {fmt(s.lastRegen_mi)} mi | interval {fmt(s.avg10Regen_mi)} mi | life {fmt(s.fapLifeLeft_mi)} mi"),
            ("Lambda", f"{fmt(s.lambdaValue, 3)}{' (fuel cut)' if isinstance(s.lambdaValue, (int, float)) and s.lambdaValue >= 7.999 else ''}"),
            ("Fuel", f"{fmt(s.fuelRate_lph, 2)} L/h | now {fmt(s.economyInstant_mpg, 0)} mpg | trip {fmt(s.economyTrip_mpg, 1)} mpg, {fmt(s.tripFuel_l, 2)} L over {fmt(s.tripDistance_mi, 1)} mi"),
            ("Accel", f"{signed(s.relativeAccel_mps2, 2)} m/s² | session {signed(s.relativeAccelSessionMin_mps2, 1)}/{signed(s.relativeAccelSessionMax_mps2, 1)}"),
            ("Additive", self._additive_debug_text(s)),
            ("Inj corr", f"{signed(s.inj1FlowCorr,2)} {signed(s.inj2FlowCorr,2)} {signed(s.inj3FlowCorr,2)} {signed(s.inj4FlowCorr,2)}"),
        ]
        for label, value in fields:
            table.add_row(label, str(value))
        return table
