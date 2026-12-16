"""Screen geometry for computers with one or more monitors.

A computer's screens are a list of rectangles [x0, y0, x1, y1] (x1/y1
exclusive) in its own global coordinates. Monitors can be any size and need
not line up, so "the right edge" of a computer is, per height, the right side
of the right-most monitor at that height.

Sides are named from the computer's own point of view: "left" = its left
outer edge, and so on.
"""

OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
HORIZONTAL = ("left", "right")  # sides where the position along the edge is y


def bbox(rects):
    return [min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects)]


def find(rects, x, y):
    for r in rects:
        if r[0] <= x < r[2] and r[1] <= y < r[3]:
            return r
    return None


def _clamp_to(r, x, y):
    return min(max(x, r[0]), r[2] - 1), min(max(y, r[1]), r[3] - 1)


def clamp(rects, x, y, prev=None):
    """The point on the screens nearest to (x, y). Pushing against the edge of
    a monitor keeps the cursor on that monitor (prev = where it was), as a real
    cursor does, instead of jumping to whichever monitor happens to be nearer."""
    if find(rects, x, y):
        return x, y
    own = find(rects, *prev) if prev else None
    if own:
        return _clamp_to(own, x, y)
    best = None
    for r in rects:
        cx, cy = _clamp_to(r, x, y)
        d = (cx - x) ** 2 + (cy - y) ** 2
        if best is None or d < best[0]:
            best = (d, cx, cy)
    return best[1], best[2]


def _covering(rects, side, t):
    """Monitors that reach position t along the given side."""
    if side in HORIZONTAL:
        return [r for r in rects if r[1] <= t < r[3]]
    return [r for r in rects if r[0] <= t < r[2]]


def _outermost(rects, side, t):
    """(monitor, t) of the outermost monitor on that side at position t."""
    cover = _covering(rects, side, t)
    if not cover:  # a gap between monitors: use the nearest one
        if side in HORIZONTAL:
            r = min(rects, key=lambda r: min(abs(t - r[1]), abs(t - (r[3] - 1))))
            t = min(max(t, r[1]), r[3] - 1)
        else:
            r = min(rects, key=lambda r: min(abs(t - r[0]), abs(t - (r[2] - 1))))
            t = min(max(t, r[0]), r[2] - 1)
        cover = _covering(rects, side, t)
    key = {"left": lambda r: r[0], "right": lambda r: -r[2],
           "top": lambda r: r[1], "bottom": lambda r: -r[3]}[side]
    return min(cover, key=key), t


def outer_point(rects, side, t, inset=0):
    """The point on the outer edge `side` at position t (moved `inset` pixels inwards)."""
    r, t = _outermost(rects, side, t)
    if side == "left":
        return r[0] + inset, t
    if side == "right":
        return r[2] - 1 - inset, t
    if side == "top":
        return t, r[1] + inset
    return t, r[3] - 1 - inset


def at_outer_edge(rects, x, y, side):
    """True if (x, y) is on the outer edge `side`: no monitor continues beyond it."""
    r = find(rects, x, y)
    if r is None:
        return False
    if side == "right":
        return x >= r[2] - 1 and find(rects, r[2], y) is None
    if side == "left":
        return x <= r[0] and find(rects, r[0] - 1, y) is None
    if side == "bottom":
        return y >= r[3] - 1 and find(rects, x, r[3]) is None
    return y <= r[1] and find(rects, x, r[1] - 1) is None


def beyond(rects, x, y, side):
    """True if (x, y) went past the outer edge `side` (so the cursor leaves this computer)."""
    if find(rects, x, y):
        return False
    t = y if side in HORIZONTAL else x
    r, _ = _outermost(rects, side, t)
    if side == "left":
        return x < r[0]
    if side == "right":
        return x > r[2] - 1
    if side == "top":
        return y < r[1]
    return y > r[3] - 1


def along(side, x, y):
    return y if side in HORIZONTAL else x


def map_along(side, t, src, dst):
    """Maps position t along an edge from one computer's bounding box to another's."""
    if side in HORIZONTAL:
        a0, a1, b0, b1 = src[1], src[3], dst[1], dst[3]
    else:
        a0, a1, b0, b1 = src[0], src[2], dst[0], dst[2]
    return b0 + (t - a0) * (b1 - b0) / max(1.0, a1 - a0)
