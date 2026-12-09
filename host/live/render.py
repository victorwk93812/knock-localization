"""Drawing with pygame: the avatar, the plate map with the amplitude bars and
the status lines. Everything is drawn by code from simple shapes; there are
no image files. Nothing here reads a clock, a port or a file: the caller
passes the model and the time.

The avatar is drawn at twice the size and scaled down, which smooths the
edges (pygame's own shapes are not anti-aliased).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

import avatar as av  # noqa: E402
import protocol  # noqa: E402
from model import LiveModel  # noqa: E402

Color = tuple[int, int, int]


@dataclass(frozen=True)
class Theme:
    name: str
    bg: Color
    panel: Color  # plate surface
    ink: Color  # main text, plate outline, largest bar
    ink2: Color  # secondary text
    muted: Color  # other bars, hints
    grid: Color  # cell lines, bar tracks, ground line
    accent: Color  # the hit cell
    on_accent: Color  # text on the accent colour
    second: Color  # second-largest bar
    warn: Color  # uncertain
    bad: Color  # a lost port
    shadow: Color
    skin: Color = (242, 200, 160)
    hair: Color = (58, 44, 40)
    shirt: Color = (42, 120, 214)
    trousers: Color = (60, 70, 86)
    shoes: Color = (34, 36, 42)
    face: Color = (43, 38, 36)
    mouth: Color = (120, 36, 40)


LIGHT = Theme(
    "light", bg=(252, 252, 251), panel=(255, 255, 255), ink=(11, 11, 11), ink2=(82, 81, 78),
    muted=(160, 158, 150), grid=(214, 212, 203), accent=(42, 120, 214), on_accent=(255, 255, 255),
    second=(235, 104, 52), warn=(214, 142, 0), bad=(200, 40, 40), shadow=(226, 224, 216),
)  # fmt: skip
DARK = Theme(
    "dark", bg=(16, 18, 22), panel=(26, 29, 35), ink=(244, 244, 240), ink2=(190, 190, 184),
    muted=(120, 122, 126), grid=(64, 68, 76), accent=(66, 146, 240), on_accent=(255, 255, 255),
    second=(245, 124, 72), warn=(240, 176, 40), bad=(255, 96, 96), shadow=(8, 9, 11),
    trousers=(96, 108, 128), shoes=(150, 154, 164),
)  # fmt: skip


class Fonts:
    """pygame's built-in font at any size, cached."""

    def __init__(self) -> None:
        if not pygame.font.get_init():
            pygame.font.init()
        self._cache: dict[int, pygame.font.Font] = {}

    def get(self, size: float) -> pygame.font.Font:
        px = max(10, int(round(size)))
        font = self._cache.get(px)
        if font is None:
            font = self._cache[px] = pygame.font.Font(None, px)
        return font

    def text(self, text: str, size: float, color: Color, alpha: float = 1.0) -> pygame.Surface:
        image = self.get(size).render(text, True, color)
        if alpha < 1.0:
            image.set_alpha(int(255 * max(0.0, alpha)))
        return image


def _blit(surface: pygame.Surface, image: pygame.Surface, pos, anchor: str = "topleft") -> pygame.Rect:
    rect = image.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
    surface.blit(image, rect)
    return rect


def _mix(a: Color, b: Color, w: float) -> Color:
    w = max(0.0, min(1.0, w))
    return tuple(int(round(x + (y - x) * w)) for x, y in zip(a, b))  # type: ignore[return-value]


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Layout:
    avatar: pygame.Rect
    map: pygame.Rect  # the plate outline, 3:2
    legend: pygame.Rect
    status: pygame.Rect
    unit: float  # base length for text sizes (follows the window height)


def layout(size: tuple[int, int]) -> Layout:
    w, h = max(size[0], 320), max(size[1], 240)
    unit = min(h, w * 0.62) / 100.0
    margin = int(3 * unit)
    status_h = int(11 * unit)
    status = pygame.Rect(margin, h - status_h - margin // 2, w - 2 * margin, status_h)
    top = pygame.Rect(margin, margin, w - 2 * margin, status.top - 2 * margin)
    if w >= 1.15 * h:  # side by side
        avatar = pygame.Rect(top.left, top.top, int(top.width * 0.40), top.height)
        area = pygame.Rect(avatar.right + margin, top.top, top.right - avatar.right - margin, top.height)
    else:  # one above the other
        avatar = pygame.Rect(top.left, top.top, top.width, int(top.height * 0.56))
        area = pygame.Rect(top.left, avatar.bottom + margin, top.width, top.bottom - avatar.bottom - margin)
    legend_h = int(4.5 * unit)
    map_w = min(area.width, int((area.height - legend_h) * 1.5))
    map_h = int(map_w / 1.5)
    plate = pygame.Rect(0, 0, map_w, map_h)
    plate.centerx = area.centerx
    plate.top = area.top + (area.height - legend_h - map_h) // 2
    legend = pygame.Rect(plate.left, plate.bottom + int(unit), plate.width, legend_h)
    return Layout(avatar, plate, legend, status, unit)


# --------------------------------------------------------------------------
# Avatar
# --------------------------------------------------------------------------

#: The avatar is drawn this many times larger and scaled down.
SUPERSAMPLE = 2
#: Room above the ground, in figure heights: the jump with the arms up.
_HEADROOM = 1.34
_HALF_WIDTH = 0.62


def _capsule(surface, color, a, b, width: float) -> None:
    """A thick line with round ends."""
    r = max(1, int(round(width / 2.0)))
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    d = math.hypot(dx, dy)
    if d > 0.5:
        nx, ny = -dy / d * r, dx / d * r
        pygame.draw.polygon(surface, color, [(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)])
    pygame.draw.circle(surface, color, (int(round(ax)), int(round(ay))), r)
    pygame.draw.circle(surface, color, (int(round(bx)), int(round(by))), r)


def _polyline(surface, color, points, width: float) -> None:
    for a, b in zip(points, points[1:]):
        _capsule(surface, color, a, b, width)


def _head_image(pose: av.Pose, r: float, theme: Theme) -> pygame.Surface:
    """The head, upright, on its own transparent surface; the centre of the
    head is the centre of the surface."""
    half = int(r * 1.4) + 2
    size = 2 * half
    c = half
    turn, nod, bow = pose.turn, pose.head_nod, pose.bow
    side = 1.0 if turn >= 0 else -1.0

    # Skin: a larger circle, set low, cut to the head's outline. What it
    # leaves free at the top (and at the back when turned) is hair.
    skin = pygame.Surface((size, size), pygame.SRCALPHA)
    centre = (c + turn * 0.35 * r, c + (0.50 + 0.22 * nod + 0.55 * bow) * r)
    pygame.draw.circle(skin, theme.skin, (int(centre[0]), int(centre[1])), int(1.15 * r))
    outline = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.circle(outline, (255, 255, 255, 255), (c, c), int(r))
    skin.blit(outline, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)

    head = pygame.Surface((size, size), pygame.SRCALPHA)
    if abs(turn) > 0.05:  # nose, seen from the side
        pygame.draw.circle(head, theme.skin, (int(c + side * 0.97 * r), int(c + 0.24 * r)), int(0.15 * r * abs(turn)))
    pygame.draw.circle(head, theme.hair, (c, c), int(r))
    head.blit(skin, (0, 0))

    # Features move with the turn, the nod and the bow.
    squeeze = 1.0 - 0.5 * bow
    fx = c + turn * 0.42 * r
    fy = c + (0.22 * nod + 0.50 * bow) * r
    spacing = 0.36 * r * (1.0 - 0.35 * abs(turn))
    eye_y = fy + 0.02 * r * squeeze
    ink = theme.face
    line = max(2.0, 0.07 * r)
    for s in (-1.0, 1.0):
        ex = fx + s * spacing
        # The eye on the side the head turns to is seen at an angle.
        narrow = 1.0 - 0.45 * abs(turn) if s == side and abs(turn) > 0.05 else 1.0
        w = 0.15 * r * narrow
        if pose.eye_happy > 0.5:
            pts = [(ex + w * 1.3 * u, eye_y + 0.02 * r - 0.14 * r * (1.0 - u * u)) for u in (-1.0, -0.6, -0.2, 0.2, 0.6, 1.0)]
            _polyline(head, ink, pts, line)
        elif pose.eye_open > 1.15:  # wide open: white with a small pupil
            big = 0.20 * r * min(pose.eye_open / 1.6, 1.0)
            pygame.draw.circle(head, (255, 255, 255), (int(ex), int(eye_y)), int(big * 1.15))
            pygame.draw.circle(head, ink, (int(ex), int(eye_y)), max(2, int(big * 0.5)))
        elif pose.eye_open < 0.2:
            _capsule(head, ink, (ex - w * 1.2, eye_y + 0.03 * r), (ex + w * 1.2, eye_y + 0.03 * r), line)
        else:
            h = 0.24 * r * min(pose.eye_open, 1.0)
            pygame.draw.ellipse(head, ink, pygame.Rect(int(ex - w / 2), int(eye_y - h / 2), max(2, int(w)), max(2, int(h))))
        if pose.brow > 0.15:
            by = eye_y - (0.30 + 0.12 * pose.brow) * r
            lift = 0.05 * r * pose.brow
            _capsule(head, ink, (ex - s * 0.13 * r, by), (ex + s * 0.13 * r, by + lift), line * 0.85)

    mx = c + turn * 0.46 * r
    my = fy + 0.50 * r * squeeze
    mw = 0.25 * r * (1.0 - 0.25 * abs(turn))
    if pose.mouth_round > 0.5:
        rw, rh = 0.13 * r, (0.10 + 0.12 * pose.mouth_open) * r
        pygame.draw.ellipse(head, theme.mouth, pygame.Rect(int(mx - rw), int(my - rh * 0.6), int(2 * rw), int(2 * rh)))
    elif pose.mouth_open > 0.15:
        depth = (0.08 + 0.26 * pose.mouth_open) * r
        wide = mw * (1.0 + 0.25 * pose.mouth_open)
        top = my - 0.05 * r
        pts = [(mx - wide, top), (mx + wide, top)]
        pts += [(mx + wide * math.cos(a), top + depth * math.sin(a)) for a in (i * math.pi / 10 for i in range(1, 10))]
        pygame.draw.polygon(head, theme.mouth, pts)
        _capsule(head, ink, (mx - wide, top), (mx + wide, top), line * 0.8)
    else:
        curve = 0.13 * r * pose.smile
        pts = [(mx + mw * u, my + curve * (0.5 - u * u)) for u in (-1.0, -0.66, -0.33, 0.0, 0.33, 0.66, 1.0)]
        _polyline(head, ink, pts, line)
    return head


def figure_bounds(sk: av.Skeleton) -> tuple[float, float, float, float]:
    """(x0, y0, x1, y1) in figure coordinates around everything draw_figure
    paints: limbs, head with nose, shadow and the sparks of the clap."""
    points = sk.points().values()
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    reach = 1.4 * sk.head_r + 0.03  # the head's own surface is the widest
    return (min(min(xs) - 0.08, sk.head[0] - reach, -0.20), -0.06,
            max(max(xs) + 0.08, sk.head[0] + reach, 0.20), max(max(ys) + 0.08, sk.head[1] + reach))  # fmt: skip


def draw_figure(surface: pygame.Surface, sk: av.Skeleton, pose: av.Pose, origin: tuple[float, float], scale: float, theme: Theme) -> None:
    """Draw the avatar. `origin` is the point on the ground between the feet
    in pixels, `scale` the pixels of one figure height."""

    def px(p: av.Point) -> tuple[float, float]:
        return (origin[0] + p[0] * scale, origin[1] - p[1] * scale)

    def w(x: float) -> float:
        return x * scale

    # Shadow: smaller while the feet are off the ground.
    shrink = 1.0 - 0.55 * min(sk.hop / av.JUMP_HEIGHT, 1.0)
    sw, sh = w(0.36) * shrink, w(0.05) * shrink
    pygame.draw.ellipse(surface, theme.shadow, pygame.Rect(int(origin[0] - sw / 2), int(origin[1] - sh / 2), int(sw), int(sh)))

    # Legs and shoes.
    for s, hip, knee, foot in ((-1, sk.l_hip, sk.l_knee, sk.l_foot), (1, sk.r_hip, sk.r_knee, sk.r_foot)):
        ankle = (foot[0], foot[1] + 0.035)
        _capsule(surface, theme.trousers, px(hip), px(knee), w(0.075))
        _capsule(surface, theme.trousers, px(knee), px(ankle), w(0.065))
        toe = s * 0.045 * (1.0 - abs(pose.turn)) + 0.07 * pose.turn
        heel = -s * 0.012 * (1.0 - abs(pose.turn)) - 0.02 * pose.turn
        _capsule(surface, theme.shoes, px((foot[0] + heel, foot[1] + 0.027)), px((foot[0] + toe, foot[1] + 0.027)), w(0.054))
    _capsule(surface, theme.trousers, px(sk.l_hip), px(sk.r_hip), w(0.085))

    # Neck, then the body over it.
    _capsule(surface, theme.skin, px(sk.chest), px(sk.head), w(0.05))
    ls, rs, lh, rh = px(sk.l_shoulder), px(sk.r_shoulder), px(sk.l_hip), px(sk.r_hip)
    pygame.draw.polygon(surface, theme.shirt, [ls, rs, rh, lh])
    for a, b in ((ls, rs), (rs, rh), (rh, lh), (lh, ls)):
        _capsule(surface, theme.shirt, a, b, w(0.075))

    # Head (over the body: in a bow it comes forward).
    r = w(sk.head_r)
    head = _head_image(pose, r, theme)
    if abs(sk.head_angle) > 1e-3:
        head = pygame.transform.rotozoom(head, -math.degrees(sk.head_angle), 1.0)
    surface.blit(head, head.get_rect(center=(int(px(sk.head)[0]), int(px(sk.head)[1]))))

    # Arms last: the hands can be on the head or in front of the body.
    for shoulder, elbow, hand in ((sk.l_shoulder, sk.l_elbow, sk.l_hand), (sk.r_shoulder, sk.r_elbow, sk.r_hand)):
        _capsule(surface, theme.shirt, px(shoulder), px(elbow), w(0.058))
        _capsule(surface, theme.skin, px(elbow), px(hand), w(0.046))
        pygame.draw.circle(surface, theme.skin, (int(px(hand)[0]), int(px(hand)[1])), int(w(0.036)))

    if pose.spark > 0.2:  # the clap
        cx = (sk.l_hand[0] + sk.r_hand[0]) / 2.0
        cy = (sk.l_hand[1] + sk.r_hand[1]) / 2.0 + 0.02
        for k in range(5):
            a = math.pi * (0.15 + 0.175 * k)
            inner, outer = 0.07, 0.07 + 0.06 * pose.spark
            _capsule(
                surface, theme.warn,
                px((cx + inner * math.cos(a), cy + inner * math.sin(a))),
                px((cx + outer * math.cos(a), cy + outer * math.sin(a))),
                w(0.014),
            )  # fmt: skip


class AvatarView:
    """Draws the avatar panel: figure, ground line, marks and the caption."""

    def __init__(self, fonts: Fonts) -> None:
        self.fonts = fonts
        #: Set to 1 to draw the figure directly (faster, rougher edges).
        self.supersample = SUPERSAMPLE
        self._buffer: pygame.Surface | None = None

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, pose: av.Pose, caption: str, hint: str, theme: Theme) -> None:
        caption_h = rect.height * 0.15
        ground_y = rect.bottom - caption_h - rect.height * 0.03
        scale = min((ground_y - rect.top) / _HEADROOM, rect.width / (2 * _HALF_WIDTH))
        origin = (int(rect.centerx), int(ground_y))
        thick = max(1, int(scale * 0.004))
        # Rectangles, not lines: the same rows in the panel and in the buffer.
        pygame.draw.rect(surface, theme.grid, pygame.Rect(rect.left + rect.width // 10, origin[1], rect.width - 2 * (rect.width // 10), thick))

        # The figure, drawn large on a buffer that covers only the figure,
        # and scaled down into the panel.
        sk = av.skeleton(pose)
        x0, y0, x1, y1 = figure_bounds(sk)
        fig = pygame.Rect(0, 0, int((x1 - x0) * scale) + 2, int((y1 - y0) * scale) + 2)
        fig.left = origin[0] + int(math.floor(x0 * scale))
        fig.top = origin[1] - int(math.ceil(y1 * scale))
        ss = max(1, int(self.supersample))
        size = (fig.width * ss, fig.height * ss)
        if self._buffer is None or self._buffer.get_width() < size[0] or self._buffer.get_height() < size[1]:
            self._buffer = pygame.Surface((int(size[0] * 1.2), int(size[1] * 1.2)))
        buffer = self._buffer.subsurface(pygame.Rect(0, 0, size[0], size[1]))
        buffer.fill(theme.bg)
        local = ((origin[0] - fig.left) * ss, (origin[1] - fig.top) * ss)
        pygame.draw.rect(buffer, theme.grid, pygame.Rect(0, local[1], size[0], thick * ss))
        draw_figure(buffer, sk, pose, local, scale * ss, theme)
        surface.blit(pygame.transform.smoothscale(buffer, fig.size) if ss > 1 else buffer, fig)

        def px(p: av.Point) -> tuple[float, float]:
            return (origin[0] + p[0] * scale, origin[1] - p[1] * scale)

        # Text beside the head is drawn at full sharpness, after the scaling.
        if pose.mark and pose.mark_alpha > 0.02:
            color = theme.warn if pose.mark == "?" else theme.second
            image = self.fonts.text(pose.mark, 0.30 * scale, color, pose.mark_alpha)
            _blit(surface, image, px((sk.head[0] + 0.20, sk.head[1] + 0.13)), "center")
        if pose.ha > 0.05:
            for s, dy, size_k in ((1, 0.10, 0.15), (-1, 0.17, 0.12)):
                wobble = 0.012 * pose.breath * s
                image = self.fonts.text("HA", size_k * scale, theme.ink2, pose.ha)
                _blit(surface, image, px((sk.head[0] + s * 0.26, sk.head[1] + dy + wobble)), "center")

        top = ground_y + rect.height * 0.045
        if caption:
            image = self.fonts.text(caption.upper(), rect.height * 0.085, theme.ink)
            if image.get_width() > rect.width:
                image = self.fonts.text(caption.upper(), rect.height * 0.085 * rect.width / image.get_width(), theme.ink)
            top = _blit(surface, image, (rect.centerx, top), "midtop").bottom + rect.height * 0.008
        if hint:
            _blit(surface, self.fonts.text(hint, rect.height * 0.042, theme.ink2), (rect.centerx, top), "midtop")


# --------------------------------------------------------------------------
# Plate map
# --------------------------------------------------------------------------


def cell_rect(plate: pygame.Rect, zone: int) -> pygame.Rect:
    col, row = protocol.ZONE_CELL[zone]
    x0 = plate.left + round(plate.width * col / 3)
    x1 = plate.left + round(plate.width * (col + 1) / 3)
    y0 = plate.top + round(plate.height * row / 3)
    y1 = plate.top + round(plate.height * (row + 1) / 3)
    return pygame.Rect(x0, y0, x1 - x0, y1 - y0)


def draw_map(surface: pygame.Surface, lay: Layout, model: LiveModel, now: float, theme: Theme, fonts: Fonts) -> None:
    plate, unit = lay.map, lay.unit
    knock = model.last_knock
    flash = model.flash(now)
    hit_zone = knock.zone if knock is not None else None
    unsure = knock is not None and knock.zone is None
    candidates = model.candidates()
    feat = model.stream.last_feat
    ranking = feat.ranking() if feat is not None else []
    peak = feat.amplitudes[ranking[0]] if ranking else 0.0
    line = max(2, int(0.45 * unit))
    board = model.stream.board
    missing = board.missing() if board is not None else []
    saturated = model.stream.last_saturated

    pygame.draw.rect(surface, theme.panel, plate)
    if unsure:  # under the labels and bars, so that they stay readable
        big = fonts.text("?", 0.85 * plate.height, _mix(theme.panel, theme.warn, 0.22 + 0.60 * flash))
        _blit(surface, big, plate.center, "center")
    for zone in range(protocol.SENSORS):
        cell = cell_rect(plate, zone)
        is_hit = zone == hit_zone
        if is_hit:  # bright on arrival, fading to a tint that stays
            pygame.draw.rect(surface, _mix(theme.panel, theme.accent, 0.16 + 0.84 * flash), cell)
        on_fill = is_hit and flash > 0.45
        pad = int(0.09 * cell.height)

        off = zone in missing  # the firmware is not reading this sensor
        label = fonts.text(f"I{zone}", 0.30 * cell.height, theme.on_accent if on_fill else theme.muted if off else theme.ink)
        box = _blit(surface, label, (cell.left + pad, cell.top + pad))
        if off:
            tag = fonts.text("OFF", 0.19 * cell.height, theme.bad)
            _blit(surface, tag, (box.right + pad // 2, box.bottom - int(0.03 * cell.height)), "bottomleft")

        # Amplitude bar along the bottom of the cell.
        track = pygame.Rect(cell.left + pad, cell.bottom - pad - int(0.13 * cell.height), cell.width - 2 * pad, int(0.13 * cell.height))
        pygame.draw.rect(surface, _mix(theme.grid, theme.panel, 0.35) if not on_fill else _mix(theme.accent, theme.on_accent, 0.35), track)
        if feat is not None:
            a = feat.amplitudes[zone]
            if math.isfinite(a):
                if ranking and zone == ranking[0]:
                    color = theme.on_accent if on_fill else theme.ink
                elif len(ranking) > 1 and zone == ranking[1]:
                    color = theme.second
                else:
                    color = theme.muted
                if peak > 0 and a > 0:
                    bar = track.copy()
                    bar.width = max(2, int(track.width * min(a / peak, 1.0)))
                    pygame.draw.rect(surface, color, bar)
                text = f"{a:.0f}"
            else:
                color, text = theme.muted, "nan"
            strong = ranking and zone in ranking[:2]
            value = fonts.text(text, 0.19 * cell.height, (theme.on_accent if on_fill else theme.ink if strong else theme.ink2))
            box = _blit(surface, value, (track.right, track.top - int(0.03 * cell.height)), "bottomright")
            if zone in saturated:  # clipped: the real peak is higher
                cap = pygame.Rect(track.right - max(3, track.width // 16), track.top, max(3, track.width // 16), track.height)
                pygame.draw.rect(surface, theme.bad, cap)
                tag = fonts.text("SAT", 0.16 * cell.height, theme.on_accent if on_fill else theme.bad)
                _blit(surface, tag, (box.left - pad // 2, box.bottom), "bottomright")

    # Cell lines, then the outline of the plate.
    for k in (1, 2):
        x = plate.left + round(plate.width * k / 3)
        y = plate.top + round(plate.height * k / 3)
        pygame.draw.line(surface, theme.grid, (x, plate.top), (x, plate.bottom), max(1, line // 2))
        pygame.draw.line(surface, theme.grid, (plate.left, y), (plate.right, y), max(1, line // 2))
    pygame.draw.rect(surface, theme.warn if unsure else theme.ink, plate, line)

    if hit_zone is not None:
        pygame.draw.rect(surface, theme.accent, cell_rect(plate, hit_zone), line + int(line * flash))
    if unsure:
        # The two sensors that were too close to call, and a question mark.
        for zone in candidates:
            cell = cell_rect(plate, zone)
            pygame.draw.rect(surface, theme.warn, cell, line)
            mark = fonts.text("?", 0.34 * cell.height, theme.warn)
            _blit(surface, mark, (cell.right - int(0.09 * cell.height), cell.top + int(0.07 * cell.height)), "topright")

    # Legend under the plate.
    size = min(0.72 * lay.legend.height, 3.2 * unit)
    x = lay.legend.left
    y = lay.legend.centery
    parts = [("bars: peak per sensor [mg]", theme.ink2, None), ("largest", theme.ink, theme.ink), ("second", theme.ink2, theme.second)]
    if saturated:
        parts.append(("SAT = clipped", theme.bad, None))
    if unsure:
        parts.append(("? = not sure which", theme.warn, None))
    for text, color, swatch in parts:
        if swatch is not None:
            box = pygame.Rect(int(x), int(y - size * 0.28), int(size * 0.9), int(size * 0.5))
            pygame.draw.rect(surface, swatch, box)
            x = box.right + size * 0.3
        rect = _blit(surface, fonts.text(text, size, color), (x, y), "midleft")
        x = rect.right + size * 1.1


# --------------------------------------------------------------------------
# Status lines
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class StatusItem:
    label: str
    value: str
    alert: bool = False


def status_items(model: LiveModel, now: float, source: str, source_ok: bool = True) -> list[list[StatusItem]]:
    """Two rows: where the lines come from and how many; then the firmware's
    settings and the host's share of the latency."""
    stream = model.stream
    knocks = f"{len(stream.knocks)}"
    if stream.uncertain:
        knocks += f" ({stream.uncertain} not sure)"
    feat = stream.last_feat
    if feat is not None and feat.n is not None:
        knocks += f"  board n={feat.n}"
    if stream.last_line_t is None:
        since = "no line yet"
    else:
        age = max(0.0, now - stream.last_line_t)
        since = f"{age:.1f} s ago" if age < 120 else f"{age / 60:.0f} min ago"
    row1 = [StatusItem("source", source, not source_ok), StatusItem("knocks", knocks), StatusItem("last line", since)]
    if stream.board is not None:
        off = stream.board.missing()
        present = protocol.SENSORS - len(off)
        text = f"{present}/{protocol.SENSORS}" + (f" ({' '.join(f'I{i}' for i in off)} off)" if off else "")
        row1.append(StatusItem("sensors", text, bool(off)))
    if stream.bad_lines:
        row1.append(StatusItem("bad lines", str(stream.bad_lines), True))
    if stream.restarts:
        age = max(0.0, now - (stream.last_restart_t or now))
        when = f"{age:.0f} s ago" if age < 120 else f"{age / 60:.0f} min ago"
        times = "" if stream.restarts == 1 else f", {stream.restarts} times"
        row1.append(StatusItem("watchdog", f"BOARD RESTARTED {when}{times}", True))
    settings = stream.settings.summary() if stream.settings is not None else "no settings line yet"
    latency = model.latency()
    row2 = [StatusItem("firmware", settings)]
    board = stream.board
    if board is not None and (board.i2c_errors or board.bus_recoveries or board.reinits):
        row2.append(StatusItem("bus", f"{board.i2c_errors or 0} errors, {board.bus_recoveries or 0} recoveries, {board.reinits or 0} reinits"))
    row2.append(StatusItem("latency", latency.text() if latency else "no hit yet"))
    return [row1, row2]


def draw_status(surface: pygame.Surface, rect: pygame.Rect, rows: list[list[StatusItem]], theme: Theme, fonts: Fonts) -> None:
    pygame.draw.line(surface, theme.grid, (rect.left, rect.top), (rect.right, rect.top), 1)
    row_h = (rect.height - 4) / max(1, len(rows))
    for i, row in enumerate(rows):
        size = row_h * 0.74
        gap = size * 1.0

        def measure(s: float) -> float:
            font = fonts.get(s)
            return sum(font.size(f"{item.label} ")[0] + font.size(item.value)[0] for item in row) + gap * (len(row) - 1)

        total = measure(size)
        if total > rect.width:  # shrink the row to fit the window
            size *= rect.width / total
            gap *= rect.width / total
        x = float(rect.left)
        y = rect.top + 4 + row_h * (i + 0.5)
        for item in row:
            box = _blit(surface, fonts.text(f"{item.label} ", size, theme.muted), (x, y), "midleft")
            box = _blit(surface, fonts.text(item.value, size, theme.bad if item.alert else theme.ink), (box.right, y), "midleft")
            x = box.right + gap


# --------------------------------------------------------------------------
# The whole frame
# --------------------------------------------------------------------------


def unsure_reason(model: LiveModel) -> str:
    """Why the last knock was `HIT:?`, as far as its FEAT line tells."""
    knock = model.last_knock
    if knock is None or knock.zone is not None or knock.feat is None:
        return ""
    best = model.candidates()
    if not best:
        return "no sensor data for this knock"
    if len(best) == 1:
        return f"only I{best[0]} has a value"
    return f"I{best[0]} and I{best[1]} too close to call"


class Renderer:
    def __init__(self) -> None:
        self.fonts = Fonts()
        self.avatar = AvatarView(self.fonts)

    def draw(
        self,
        surface: pygame.Surface,
        model: LiveModel,
        now: float,
        theme: Theme = LIGHT,
        source: str = "",
        source_ok: bool = True,
        hint: str = "",
    ) -> None:
        lay = layout(surface.get_size())
        surface.fill(theme.bg)
        pose = model.avatar.pose(now)
        state = model.avatar
        if state.state == av.ACTION:
            caption = av.ACTION_NAMES[state.zone]
            sub = f"zone {state.zone}, {protocol.ZONE_NAMES[state.zone]}"
        elif state.state == av.UNSURE:
            caption, sub = av.UNSURE_NAME, unsure_reason(model)
        else:
            caption, sub = "", hint
        self.avatar.draw(surface, lay.avatar, pose, caption, sub, theme)
        draw_map(surface, lay, model, now, theme, self.fonts)
        draw_status(surface, lay.status, status_items(model, now, source, source_ok), theme, self.fonts)
