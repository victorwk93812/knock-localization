"""The window of the live position display, drawn with pygame-ce: the plate
as seen from above (breadboard edge, y = -10 cm, at the bottom) with the
nine accelerometers and the four discs, the estimate of the last knock, a
trail of the ones before it, and beside the plate the coordinates, the zone,
the time from the knock's first line to the screen, and what the firmware
and the features said about the knock.

The plate itself (frame, cell lines, sensors, caption), the layout, the
colours, the fonts and the status rows are those of the collection window
(`collect/kc_view.py`) and of the live display of Benchmark 1
(`live/render.py`). Nothing here reads a clock, a port or a file.
"""

from __future__ import annotations

import os
import textwrap
from typing import Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

import kc_view  # noqa: E402
import protocol  # noqa: E402
import render  # noqa: E402
from live_estimate import Estimate  # noqa: E402

Color = tuple[int, int, int]

#: Characters per line of the panel's running text before it is wrapped.
WRAP = 44
#: Seconds for which the newest estimate is ringed.
FRESH_S = 0.8


def _mix(a: Color, b: Color, w: float) -> Color:
    return tuple(int(round(a[i] + (b[i] - a[i]) * w)) for i in range(3))  # type: ignore[return-value]


def _clamped(plate: pygame.Rect, xy_cm) -> tuple[tuple[int, int], bool]:
    """Pixel position of a point, pulled onto the plate if it is outside;
    the flag says that it was."""
    x, y = kc_view.to_px(plate, xy_cm)
    cx, cy = min(max(x, plate.left), plate.right), min(max(y, plate.top), plate.bottom)
    return (cx, cy), (cx, cy) != (x, y)


def draw_plate(surface: pygame.Surface, lay: kc_view.Layout, state, now: float, theme: render.Theme, fonts: render.Fonts) -> None:
    plate, unit = lay.plate, lay.unit
    last: Estimate | None = state.last
    frame = theme.grid if last is None else theme.accent if last.ok else theme.warn
    if last is not None and last.amp_mg is not None:
        kc_view.draw_plate_base(surface, lay, theme, fonts, frame, last.strongest, last.amp_mg, last.clipped)
    else:
        kc_view.draw_plate_base(surface, lay, theme, fonts, frame)
    width = max(2, int(0.5 * unit))
    r = max(4, int(1.3 * unit))

    # The trail: earlier estimates, the older the fainter, numbered back.
    trail = [e for e in state.trail if e.ok and e is not last]
    for age, e in enumerate(reversed(trail), start=1):
        (x, y), _ = _clamped(plate, e.xy_cm)
        color = _mix(theme.accent, theme.panel, min(0.85, 0.35 + 0.5 * age / max(1, len(trail))))
        pygame.draw.circle(surface, color, (x, y), r)
        kc_view._blit(surface, fonts.text(f"-{age}", 2.3 * unit, theme.muted), (x + r + 2, y), "midleft")

    if last is None:
        return
    # Where the knock really was, when that is known (simulation).
    if last.true_cm is not None:
        (tx, ty), _ = _clamped(plate, last.true_cm)
        if last.ok:
            pygame.draw.line(surface, theme.ink2, (tx, ty), _clamped(plate, last.xy_cm)[0], max(1, width // 2))
        for dx, dy in ((1, 1), (1, -1)):
            pygame.draw.line(surface, theme.ink, (tx - dx * r, ty - dy * r), (tx + dx * r, ty + dy * r), width)
    if not last.ok:
        return
    (x, y), outside = _clamped(plate, last.xy_cm)
    big = int(2.4 * unit)
    fresh = last.t_shown is None or now - last.t_shown < FRESH_S
    if fresh:
        pygame.draw.circle(surface, theme.accent, (x, y), int(4.6 * unit), width)
    pygame.draw.circle(surface, theme.accent, (x, y), big, width if outside else 0)
    pygame.draw.circle(surface, theme.ink, (x, y), big, max(1, width // 2))
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        pygame.draw.line(surface, theme.ink, (x + dx * (big + 2), y + dy * (big + 2)), (x + dx * (big + int(2 * unit)), y + dy * (big + int(2 * unit))), max(1, width // 2))
    tag = fonts.text(f"{last.xy_cm[0]:+.1f}, {last.xy_cm[1]:+.1f}", 3.2 * unit, theme.on_accent)
    box = tag.get_rect(midbottom=(x, y - big - int(2.4 * unit))).inflate(int(1.2 * unit), int(0.5 * unit))
    box.clamp_ip(plate)
    pygame.draw.rect(surface, theme.accent, box, border_radius=int(0.5 * unit))
    kc_view._blit(surface, tag, box.center, "center")


def _wrapped(role: str, text: str) -> list[tuple[str, str]]:
    return [(role, part) for part in textwrap.wrap(text, WRAP) or [""]]


def panel_lines(state) -> list[tuple[str, str]]:
    """(role, text) lines beside the plate; roles: phase, bad, big, text,
    small, warn, gap."""
    lines: list[tuple[str, str]] = []
    last: Estimate | None = state.last
    if last is None:
        if state.settings is None:
            lines += [("bad", "NO BOARD YET"), ("text", "waiting for the firmware's settings line")]
        else:
            lines += [("phase", "READY"), ("text", "knock on the plate")]
    elif last.ok:
        zone = last.zone
        lines += [
            ("big", f"x {last.xy_cm[0]:+.1f} cm"),
            ("big", f"y {last.xy_cm[1]:+.1f} cm"),
            ("text", f"zone {zone} ({protocol.ZONE_NAMES[zone]})"),
        ]
    else:
        lines.append(("bad", "NO ESTIMATE"))
        lines += _wrapped("warn", last.reason)
    if last is not None:
        error = last.error_cm()
        if error is not None:
            lines.append(("text", f"error {error:.1f} cm from the simulated knock (x)"))
        total = last.total_s
        lines.append(("text", "first line to screen: ..." if total is None else f"first line to screen: {total * 1000:.0f} ms"))
        lines.append(("small", f"its lines took {last.receive_s * 1000:.0f} ms, the estimate {last.compute_s * 1000:.1f} ms more"))
        name = "knock" if last.n is None else f"knock {last.n}"
        lines.append(("small", f"{name} from {last.src or '?'}, flags {last.flags or '-'}"))
        for note in last.notes:
            if not note.startswith("flags "):
                lines += _wrapped("warn", note)
    lines.append(("gap", ""))
    lines += _wrapped("small", f"model: {state.model_text}")
    if state.synthetic_model:
        lines.append(("warn", "the model was trained on SYNTHETIC data"))
    c = state.counts()
    lines.append(("small", f"{c['knocks']} knocks: {c['estimated']} with an estimate, {c['no_estimate']} without"))
    return lines


def draw_panel(surface: pygame.Surface, lay: kc_view.Layout, state, theme: render.Theme, fonts: render.Fonts, keys: Sequence[str]) -> None:
    panel, unit = lay.panel, lay.unit
    y = panel.top
    sizes = {"phase": 11.0, "bad": 9.0, "big": 10.0, "text": 3.8, "small": 3.3, "warn": 3.5}
    colors = {"phase": theme.muted, "bad": theme.bad, "big": theme.ink, "text": theme.ink2, "small": theme.ink2, "warn": theme.bad}
    for role, text in panel_lines(state):
        if role == "gap":
            y += int(2 * unit)
            pygame.draw.line(surface, theme.grid, (panel.left, y), (panel.right, y), 1)
            y += int(2 * unit)
            continue
        box = kc_view._blit(surface, kc_view._fit(fonts, text, sizes[role] * unit, colors[role], panel.width), (panel.left, y))
        y = box.bottom + int((1.4 if role in ("phase", "bad", "big") else 0.9) * unit)
    bottom = panel.bottom
    for text in reversed(keys):
        bottom = kc_view._blit(surface, kc_view._fit(fonts, text, 2.9 * unit, theme.muted, panel.width), (panel.left, bottom), "bottomleft").top - int(0.5 * unit)


def status_rows(state, source: str, source_ok: bool, last_line_age: float | None) -> list[list[render.StatusItem]]:
    since = "no line yet" if last_line_age is None else f"{last_line_age:.1f} s ago" if last_line_age < 120 else f"{last_line_age / 60:.0f} min ago"
    row1 = [render.StatusItem("source", source, not source_ok), render.StatusItem("last line", since)]
    if state.firmware_status:
        row1.append(render.StatusItem("firmware says", state.firmware_status))
    if state.bad_lines:
        row1.append(render.StatusItem("bad lines", str(state.bad_lines), True))
    settings = state.settings
    row2 = [render.StatusItem("firmware", settings.summary() if settings is not None else "no settings line yet", settings is None)]
    if state.log_name:
        row2.append(render.StatusItem("log", state.log_name))
    return [row1, row2]


def draw(
    surface: pygame.Surface,
    state,
    now: float,
    theme: render.Theme,
    fonts: render.Fonts,
    source: str = "",
    source_ok: bool = True,
    last_line_age: float | None = None,
    keys: Sequence[str] = (),
) -> kc_view.Layout:
    """One frame. `state` is a `live_app.LiveState`."""
    lay = kc_view.layout(surface.get_size())
    surface.fill(theme.bg)
    draw_plate(surface, lay, state, now, theme, fonts)
    draw_panel(surface, lay, state, theme, fonts, keys)
    render.draw_status(surface, lay.status, status_rows(state, source, source_ok, last_line_age), theme, fonts)
    return lay


def draw_estimate_mark(surface: pygame.Surface, plate: pygame.Rect, unit: float, theme: render.Theme, estimate: Estimate) -> None:
    """The estimate of a guided knock over the collection window: a ringed
    dot, and a line to the point that was asked for."""
    if not estimate.ok:
        return
    (x, y), outside = _clamped(plate, estimate.xy_cm)
    width = max(2, int(0.5 * unit))
    if estimate.true_cm is not None:
        pygame.draw.line(surface, theme.second, _clamped(plate, estimate.true_cm)[0], (x, y), width)
    pygame.draw.circle(surface, theme.second, (x, y), int(1.8 * unit), width if outside else 0)
    pygame.draw.circle(surface, theme.ink, (x, y), int(1.8 * unit), max(1, width // 2))
