"""The window of a collection session, drawn with pygame-ce: the plate as
seen from above (breadboard edge at the bottom), the points with their
counts, the current target, and beside it what to do, the progress and the
result of the last knock. Colours, fonts and the status rows are those of
the live display (`host/live/render.py`). Nothing here reads a clock, a port
or a file.

How the person knows when to knock: the frame around the plate, the ring on
the target and the large word beside the plate share one colour. Amber
("WAIT") while the hand should move or the firmware is not armed; green
("KNOCK") when the next knock counts; gray when paused. The frame is wide
enough to be seen while looking at the plate, not at the screen.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Sequence

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

import kc_paths  # noqa: E402,F401
import render  # noqa: E402

import kc_checks  # noqa: E402
import kc_session as cs  # noqa: E402
import kc_store as ks  # noqa: E402

Color = tuple[int, int, int]

GO: Color = (27, 175, 122)
PHASE_WORD = {
    cs.DONE: "DONE",
    cs.PAUSED: "PAUSED",
    cs.NO_SETTINGS: "NO BOARD YET",
    cs.MISMATCH: "WRONG SETTINGS",
    cs.BUSY: "WAIT",
    cs.SETTLE: "WAIT",
    cs.KNOCK: "KNOCK",
}


def phase_color(phase: str, theme: render.Theme) -> Color:
    if phase == cs.KNOCK:
        return GO
    if phase in (cs.BUSY, cs.SETTLE):
        return theme.warn
    if phase in (cs.MISMATCH, cs.NO_SETTINGS):
        return theme.bad
    return theme.muted


@dataclass(frozen=True)
class Layout:
    plate: pygame.Rect  # 3:2
    panel: pygame.Rect
    status: pygame.Rect
    unit: float


def layout(size: tuple[int, int]) -> Layout:
    w, h = max(size[0], 480), max(size[1], 320)
    unit = min(h, w * 0.6) / 100.0
    margin = int(3 * unit)
    status_h = int(11 * unit)
    status = pygame.Rect(margin, h - status_h - margin // 2, w - 2 * margin, status_h)
    top = pygame.Rect(margin, margin, w - 2 * margin, status.top - 2 * margin)
    frame = int(1.6 * unit) + margin  # room for the coloured frame
    caption = int(4 * unit)
    area_w = int(top.width * 0.64)
    plate_w = min(area_w - 2 * frame, int((top.height - 2 * frame - caption) * 1.5))
    plate_h = int(plate_w / 1.5)
    plate = pygame.Rect(top.left + frame, top.top + frame + (top.height - 2 * frame - caption - plate_h) // 2, plate_w, plate_h)
    panel = pygame.Rect(plate.right + frame + margin, top.top, top.right - plate.right - frame - margin, top.height)
    return Layout(plate, panel, status, unit)


def to_px(plate: pygame.Rect, xy_cm) -> tuple[int, int]:
    """Plate coordinates (cm, origin at the centre, y up, the breadboard
    edge y = -10 at the bottom) -> pixels."""
    w_cm, h_cm = kc_checks.PLATE_CM
    return (
        int(round(plate.left + (xy_cm[0] / w_cm + 0.5) * plate.width)),
        int(round(plate.top + (0.5 - xy_cm[1] / h_cm) * plate.height)),
    )


def to_cm(plate: pygame.Rect, pos) -> tuple[float, float] | None:
    """Pixels -> plate coordinates; None outside the plate."""
    if not plate.collidepoint(pos):
        return None
    w_cm, h_cm = kc_checks.PLATE_CM
    return (((pos[0] - plate.left) / plate.width - 0.5) * w_cm, (0.5 - (pos[1] - plate.top) / plate.height) * h_cm)


def _blit(surface: pygame.Surface, image: pygame.Surface, pos, anchor: str = "topleft") -> pygame.Rect:
    rect = image.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
    surface.blit(image, rect)
    return rect


def _fit(fonts: render.Fonts, text: str, size: float, color: Color, width: int) -> pygame.Surface:
    image = fonts.text(text, size, color)
    if image.get_width() > width > 0:
        image = fonts.text(text, max(10.0, size * width / image.get_width()), color)
    return image


def draw_plate_base(
    surface: pygame.Surface,
    lay: Layout,
    theme: render.Theme,
    fonts: render.Fonts,
    frame: Color,
    strongest: int | None = None,
    peaks_mg: Sequence[float] | None = None,
    clipped: Sequence[int] = (),
) -> None:
    """The plate without any session on it: the coloured frame, the cell
    lines, the accelerometers (squares) and the piezo discs (circles), and
    the caption that says where the breadboard is. `strongest` marks one
    accelerometer (with its peak from `peaks_mg`), `clipped` the discs whose
    input clipped. Shared with the live position display
    (`locate/live_view.py`)."""
    plate, unit = lay.plate, lay.unit
    line = max(2, int(0.4 * unit))

    # The frame: the colour that says wait or knock.
    pygame.draw.rect(surface, frame, plate.inflate(int(3.2 * unit), int(3.2 * unit)), border_radius=int(unit))
    pygame.draw.rect(surface, theme.panel, plate)
    for k in (1, 2):
        x = plate.left + round(plate.width * k / 3)
        y = plate.top + round(plate.height * k / 3)
        pygame.draw.line(surface, theme.grid, (x, plate.top), (x, plate.bottom), max(1, line // 2))
        pygame.draw.line(surface, theme.grid, (plate.left, y), (plate.right, y), max(1, line // 2))
    pygame.draw.rect(surface, theme.ink, plate, line)

    # The parts under the plate, faint: accelerometers (squares), piezos (discs).
    half = max(3, int(1.1 * unit))
    for k, pos in enumerate(kc_checks.SENSOR_POS_CM):
        x, y = to_px(plate, pos)
        marked = strongest == k
        box = pygame.Rect(x - half, y - half, 2 * half, 2 * half)
        pygame.draw.rect(surface, theme.second if marked else theme.grid, box, 0 if marked else max(1, line // 2))
        if marked and peaks_mg is not None:  # of the last knock; under the square, between the rows of points
            _blit(surface, fonts.text(f"I{k}  {peaks_mg[k]:.0f} mg", 2.6 * unit, theme.second), (x, y + half + 2), "midtop")
        else:
            _blit(surface, fonts.text(f"I{k}", 2.6 * unit, theme.second if marked else theme.muted), (x + half + 3, y), "midleft")
    for k, pos in enumerate(kc_checks.PIEZO_POS_CM):
        x, y = to_px(plate, pos)
        bad = k in clipped
        pygame.draw.circle(surface, theme.bad if bad else theme.grid, (x, y), half, max(1, line // 2))
        _blit(surface, fonts.text(f"P{k}", 2.6 * unit, theme.bad if bad else theme.muted), (x, y - half - 2), "midbottom")

    caption = "breadboard and cables along this edge  (the plate as seen from above)"
    _blit(surface, _fit(fonts, caption, 2.8 * unit, theme.ink2, plate.width), (plate.centerx, plate.bottom + int(2.4 * unit)), "midtop")


def draw_plate(surface: pygame.Surface, lay: Layout, session: cs.Collector, now: float, theme: render.Theme, fonts: render.Fonts) -> None:
    plate, unit = lay.plate, lay.unit
    phase = session.phase(now)
    color = phase_color(phase, theme)
    line = max(2, int(0.4 * unit))
    last = session.last.check if session.last is not None else None
    if last is None:
        draw_plate_base(surface, lay, theme, fonts, color)
    else:
        draw_plate_base(surface, lay, theme, fonts, color, last.strongest, last.peaks_mg, last.clipped)

    # The points: a dot each, filled when its knocks are in, with the count.
    have, want = session.accepted_per_point(), session.quota_per_point()
    target = session.visit.point if session.visit is not None else None
    r = max(4, int(1.3 * unit))
    for i, point in enumerate(session.points):
        x, y = to_px(plate, (point.x_cm, point.y_cm))
        if want[i] == 0:  # skipped altogether
            pygame.draw.line(surface, theme.muted, (x - r, y - r), (x + r, y + r), max(1, line // 2))
            pygame.draw.line(surface, theme.muted, (x - r, y + r), (x + r, y - r), max(1, line // 2))
            continue
        full = have[i] >= want[i]
        if full:
            pygame.draw.circle(surface, theme.accent, (x, y), r)
        else:
            pygame.draw.circle(surface, theme.panel, (x, y), r)
            if have[i]:
                pygame.draw.circle(surface, theme.accent, (x, y), max(2, int(r * math.sqrt(have[i] / want[i]))))
            pygame.draw.circle(surface, theme.ink2, (x, y), r, max(1, line // 2))
        if i != target:
            _blit(surface, fonts.text(f"{have[i]}", 2.3 * unit, theme.ink2), (x, y + r + 1), "midtop")

    # The target: a ring and a cross-hair in the phase colour; the ring
    # breathes when the next knock counts.
    if target is not None:
        point = session.points[target]
        x, y = to_px(plate, (point.x_cm, point.y_cm))
        pulse = 0.5 + 0.5 * math.sin(now * 2 * math.pi * 1.2) if phase == cs.KNOCK else 0.0
        big = int((3.6 + 0.9 * pulse) * unit)
        width = max(3, int(0.8 * unit))
        pygame.draw.circle(surface, color, (x, y), big, width)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            pygame.draw.line(surface, color, (x + dx * (r + 3), y + dy * (r + 3)), (x + dx * (big + int(1.6 * unit)), y + dy * (big + int(1.6 * unit))), width)
        tag = fonts.text(f"{point.id}", 3.4 * unit, theme.on_accent)
        box = tag.get_rect(midtop=(x, y + big + int(2.0 * unit))).inflate(int(1.2 * unit), int(0.5 * unit))
        box.clamp_ip(plate)
        pygame.draw.rect(surface, color, box, border_radius=int(0.5 * unit))
        _blit(surface, tag, box.center, "center")


def panel_lines(session: cs.Collector, now: float) -> list[tuple[str, str]]:
    """(role, text) lines of the panel beside the plate; roles: phase, big,
    text, small, good, warn, gap."""
    phase = session.phase(now)
    lines: list[tuple[str, str]] = [("phase", PHASE_WORD[phase])]
    visit, point = session.visit, session.target
    c = session.counts()
    if visit is not None and point is not None:
        lines += [
            ("big", f"point {point.id}"),
            ("text", f"x {point.x_cm:+g} cm   y {point.y_cm:+g} cm"),
            ("big", f"knock {session.done_in_visit + 1} of {visit.quota}"),
            ("text", f"pass {visit.pass_no + 1} of {session.plan[-1].pass_no + 1},  visit {session.visit_index + 1} of {len(session.plan)}"),
        ]
    else:
        lines.append(("big", "all points done"))
    if phase in (cs.NO_SETTINGS, cs.MISMATCH, cs.PAUSED):
        lines.append(("warn" if phase != cs.PAUSED else "text", cs.PHASE_TEXT[phase]))
    lines.append(("text", f"{c['accepted']} of {c['wanted']} knocks   ({c['rejected']} undone, {c['damaged']} damaged, {c['ignored']} ignored)"))
    lines.append(("gap", ""))
    if session.last is None:
        lines.append(("small", "no knock yet"))
    else:
        report = session.last
        for i, text in enumerate(report.lines()):
            if report.status == "ignored":
                role = "small"
            elif i == 0:
                role = "warn" if report.status == ks.DAMAGED else "good"
            else:
                role = "warn" if ("LABEL?" in text or "NO ONSET" in text or "clipped (" in text or text.startswith("no data")) else "small"
            lines.append((role, text))
    return lines


def draw_panel(
    surface: pygame.Surface, lay: Layout, session: cs.Collector, now: float, theme: render.Theme, fonts: render.Fonts, keys: Sequence[str]
) -> None:
    panel, unit = lay.panel, lay.unit
    phase = session.phase(now)
    y = panel.top
    sizes = {"phase": 13.0, "big": 7.0, "text": 3.6, "small": 3.3, "good": 3.6, "warn": 3.6}
    for role, text in panel_lines(session, now):
        if role == "gap":
            y += int(2 * unit)
            pygame.draw.line(surface, theme.grid, (panel.left, y), (panel.right, y), 1)
            y += int(2 * unit)
            continue
        color = {
            "phase": phase_color(phase, theme), "big": theme.ink, "text": theme.ink2, "small": theme.ink2,
            "good": theme.ink, "warn": theme.bad,  # green is kept for "knock now"
        }[role]  # fmt: skip
        box = _blit(surface, _fit(fonts, text, sizes[role] * unit, color, panel.width), (panel.left, y))
        y = box.bottom + int((1.4 if role in ("phase", "big") else 0.9) * unit)
    # Progress bar and the keys, at the bottom of the panel.
    c = session.counts()
    bottom = panel.bottom
    for text in reversed(keys):
        bottom = _blit(surface, _fit(fonts, text, 2.9 * unit, theme.muted, panel.width), (panel.left, bottom), "bottomleft").top - int(0.5 * unit)
    track = pygame.Rect(panel.left, bottom - int(3.5 * unit), panel.width, int(1.6 * unit))
    pygame.draw.rect(surface, theme.grid, track)
    if c["wanted"]:
        bar = track.copy()
        bar.width = int(track.width * min(1.0, c["accepted"] / c["wanted"]))
        pygame.draw.rect(surface, theme.accent, bar)


def status_rows(session: cs.Collector, source: str, source_ok: bool, last_line_age: float | None) -> list[list[render.StatusItem]]:
    c = session.counts()
    since = "no line yet" if last_line_age is None else f"{last_line_age:.1f} s ago" if last_line_age < 120 else f"{last_line_age / 60:.0f} min ago"
    row1 = [
        render.StatusItem("source", source, not source_ok),
        render.StatusItem("last line", since),
        render.StatusItem("set", f"{session.meta.get('set')}  person {session.meta.get('person')}  {session.meta.get('tool')}, {session.meta.get('force')}"),
    ]
    if c["bad_lines"]:
        row1.append(render.StatusItem("bad lines", str(c["bad_lines"]), True))
    settings = session.assembler.settings or session.settings
    row2 = [
        render.StatusItem("firmware", settings.summary() if settings is not None else "no settings line yet", settings is None),
        render.StatusItem("folder", session.directory.name),
    ]
    return [row1, row2]


def draw(
    surface: pygame.Surface,
    session: cs.Collector,
    now: float,
    theme: render.Theme,
    fonts: render.Fonts,
    source: str = "",
    source_ok: bool = True,
    last_line_age: float | None = None,
    keys: Sequence[str] = (),
) -> Layout:
    lay = layout(surface.get_size())
    surface.fill(theme.bg)
    draw_plate(surface, lay, session, now, theme, fonts)
    draw_panel(surface, lay, session, now, theme, fonts, keys)
    render.draw_status(surface, lay.status, status_rows(session, source, source_ok, last_line_age), theme, fonts)
    return lay
