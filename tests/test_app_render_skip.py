from __future__ import annotations

import asyncio
import unittest
from pathlib import Path

import foxdash_lite.app as app_module

from rich.align import Align
from rich.table import Table
from rich.text import Text
from textual.widgets import Static

from foxdash_lite.app import FoxDashApp, render_key
from foxdash_lite.state_store import DashboardStateStore


def _card(value: str, *, style: str = "bold white") -> Table:
    table = Table.grid(expand=True)
    table.add_column(width=8, style="dim")
    table.add_column(ratio=1)
    table.add_row("RPM", Align.center(Text(value, style=style)))
    return table


class RenderKeyTests(unittest.TestCase):
    def test_identical_renderables_share_a_key(self) -> None:
        self.assertEqual(render_key(_card("1500")), render_key(_card("1500")))

    def test_text_and_style_changes_change_the_key(self) -> None:
        self.assertNotEqual(render_key(_card("1500")), render_key(_card("1510")))
        self.assertNotEqual(render_key(_card("1500")), render_key(_card("1500", style="bold red")))

    def test_unknown_renderables_never_match(self) -> None:
        marker = object()
        self.assertNotEqual(render_key(marker), render_key(marker))


class _CountingApp(FoxDashApp):
    CSS_PATH = str(Path(app_module.__file__).with_name("theme.tcss"))

    def set_interval(self, *args, **kwargs):  # drive ticks by hand
        return None


class RefreshSkipTests(unittest.TestCase):
    def test_unchanged_tick_does_not_touch_cards(self) -> None:
        async def scenario() -> tuple[int, int]:
            app = _CountingApp(state_store=DashboardStateStore(source_name="test"))
            calls: list[str] = []
            original = Static.update

            def counting_update(widget, content="", *, layout=True):
                calls.append(widget.id or "card-content")
                original(widget, content, layout=layout)

            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                Static.update = counting_update
                try:
                    app.refresh_dashboard()
                    first = len(calls)
                    calls.clear()
                    app.refresh_dashboard()
                    second = calls.count("card-content")
                finally:
                    Static.update = original
            return first, second

        first, second = asyncio.run(scenario())
        self.assertGreaterEqual(first, 0)
        self.assertEqual(second, 0)


class BarCellSnapTests(unittest.TestCase):
    """D3: snapping and settled-card skipping."""

    def test_cell_helpers_match_drawn_bars(self) -> None:
        from foxdash_lite.formatting import range_bar, range_cells, score_bar, score_cells

        for value in (-5, 0, 3.2, 17.5, 49.9, 50, 63.3, 99.4, 100, 140):
            self.assertEqual(score_cells(value, 8), score_bar(value, width=8).plain.count("━"), value)
        for kind, lo, hi in (("rpm", 800, 4000), ("boost", 0, 1500), ("rail", 200, 1700), ("airflow", 100, 900)):
            for value in (lo - 50, lo, (lo + hi) / 3, (lo + hi) / 2, hi * 0.9, hi, hi + 10):
                drawn = range_bar(value, lo=lo, hi=hi, width=14, kind=kind).plain.count("━")
                self.assertEqual(range_cells(value, lo=lo, hi=hi, width=14, kind=kind), drawn, (kind, value))

    def test_bar_snaps_once_it_draws_the_target_cells(self) -> None:
        from foxdash_lite.formatting import score_cells

        app = FoxDashApp(state_store=DashboardStateStore(source_name="test"))
        cells = lambda v: score_cells(v, 8)  # noqa: E731
        app._animated_value("k", 10.0, cells)
        values = [app._animated_value("k", 90.0, cells) for _ in range(12)]
        self.assertEqual(values[-1], 90.0)
        snapped_at = values.index(90.0)
        # Without snapping the same glide is still moving at that point.
        app.BAR_CELL_SNAP = False
        app._bar_visuals.clear()
        app._animated_value("k", 10.0, cells)
        unsnapped = [app._animated_value("k", 90.0, cells) for _ in range(12)]
        self.assertNotEqual(unsnapped[snapped_at], 90.0)
        self.assertEqual([cells(v) for v in values[snapped_at:]], [cells(v) for v in unsnapped[snapped_at:]])

    def test_settled_card_is_not_rebuilt_until_inputs_change(self) -> None:
        async def scenario() -> list[str]:
            store = DashboardStateStore(source_name="test")
            app = _CountingApp(state_store=store)
            builds: list[str] = []
            original = app.render_driver
            app.render_driver = lambda s: builds.append("driver") or original(s)  # type: ignore[method-assign]
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                from foxdash_lite.telemetry import TelemetrySnapshot
                store.publish_telemetry(TelemetrySnapshot(timestamp="a", sample=1, rpm=1500.0, speed_mph=40.0, telemetryValid=True))
                for _ in range(15):
                    app.refresh_dashboard()
                    await pilot.pause()
                settled = len(builds)
                for _ in range(5):
                    app.refresh_dashboard()
                await pilot.pause()
                builds.append(f"settled:{settled}:{len(builds)}")
                store.publish_telemetry(TelemetrySnapshot(timestamp="b", sample=2, rpm=2500.0, speed_mph=55.0, telemetryValid=True))
                app.refresh_dashboard()
                await pilot.pause()
            return builds

        builds = asyncio.run(scenario())
        marker = next(b for b in builds if b.startswith("settled:"))
        _, settled, after = marker.split(":")
        self.assertEqual(settled, after)          # no rebuilds while settled
        self.assertEqual(builds[-1], "driver")    # new sample rebuilds


if __name__ == "__main__":
    unittest.main()
