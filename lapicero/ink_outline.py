"""Pressure ink geometry: smoothed samples and the filled outline around them.

Pure math on document coordinates; the only Qt use is building paths and polygons.
"""

import math
import struct
import sys
from array import array
from itertools import chain

from PySide6.QtCore import QByteArray, QDataStream, QIODevice, Qt
from PySide6.QtGui import QPainterPath, QPolygonF

from .model import pressure_width


def pressure_samples(points, pressures, width, first, last):
    """Discs (center, radius) along the smoothed curve of InkCanvas._path.

    Segment i (1-based) runs from the midpoint before points[i] to the one after
    it, with points[i] as control. Returns the start of segment `first` plus two
    samples per segment up to `last`, so consecutive ranges join seamlessly.
    """
    radius = lambda p: pressure_width(width, p) / 2
    n = len(points)

    def boundary(i):  # Start of segment i (= end of segment i - 1).
        if i <= 1:
            return points[0], pressures[0]
        if i >= n:
            return points[-1], pressures[-1]
        return (((points[i - 1][0] + points[i][0]) / 2, (points[i - 1][1] + points[i][1]) / 2),
                (pressures[i - 1] + pressures[i]) / 2)

    start, start_p = boundary(first)
    samples = [(start, radius(start_p))]
    for i in range(first, last + 1):
        control, control_p = points[i], pressures[i]
        end, end_p = boundary(i + 1)
        for t in (.5, 1.0):
            a, b, c = (1 - t) ** 2, 2 * t * (1 - t), t * t
            samples.append(((a * start[0] + b * control[0] + c * end[0],
                             a * start[1] + b * control[1] + c * end[1]),
                            radius(a * start_p + b * control_p + c * end_p)))
        start, start_p = end, end_p
    return samples


def new_outline_path():
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    return path


OUTLINE_TOLERANCE = .03  # Largest gap, in document units, between a round cap and its polygon.


INNER_PIVOT = .35  # Radians: sharper inner bends pivot on the disc center.


def _arc(points, center, r, start, sweep):
    """Append the arc after its start point: from angle start, turning by sweep."""
    step = 2 * math.acos(max(-1.0, 1 - OUTLINE_TOLERANCE / r)) if r > OUTLINE_TOLERANCE else math.pi / 2
    n = max(1, math.ceil(abs(sweep) / step))
    cx, cy, cos, sin = center[0], center[1], math.cos, math.sin
    for k in range(1, n + 1):
        angle = start + sweep * k / n
        points.append((cx + r * cos(angle), cy + r * sin(angle)))


def _polygon(points):
    """QPolygonF from (x, y) tuples, read in bulk: one QPointF per vertex from
    Python cost more than all the outline math."""
    coordinates = array("d", chain.from_iterable(points))
    if sys.byteorder == "big":
        coordinates.byteswap()
    data = QByteArray(struct.pack("<I", len(points)) + coordinates.tobytes())  # Must outlive the stream.
    stream = QDataStream(data, QIODevice.OpenModeFlag.ReadOnly)
    stream.setByteOrder(QDataStream.ByteOrder.LittleEndian)
    stream.setFloatingPointPrecision(QDataStream.FloatingPointPrecision.DoublePrecision)
    polygon = QPolygonF()
    stream >> polygon
    return polygon


def _turn(angle):
    """An angle difference folded into (-pi, pi]."""
    return angle - 2 * math.pi * math.ceil((angle - math.pi) / (2 * math.pi))


def outline_polygon(samples):
    """One closed polygon covering discs at samples joined by tangent hulls.

    It follows the left tangents forward, around the last disc, back along the
    right tangents and around the first disc, always turning the same way, with
    round arcs on the outside of bends. Inside a bend the tangents cross and
    loop with the same orientation, so the nonzero fill keeps them solid. One
    polygon per stroke fills much faster than a union of hundreds of discs.
    """
    kept = []
    for center, r in samples:  # Drop discs inside a neighbor; their hulls are covered too.
        if kept and math.dist(kept[-1][0], center) <= r - kept[-1][1]:
            kept.pop()
            while kept and math.dist(kept[-1][0], center) <= r - kept[-1][1]:
                kept.pop()
        if kept and math.dist(kept[-1][0], center) <= kept[-1][1] - r:
            continue
        kept.append((center, r))
    if len(kept) == 1:
        (center, r), = kept
        points = [(center[0] + r, center[1])]
        _arc(points, center, r, 0.0, -2 * math.pi)
        return _polygon(points)
    atan2, acos, dist, cos, sin = math.atan2, math.acos, math.dist, math.cos, math.sin
    edges = [(atan2(b[1] - a[1], b[0] - a[0]), acos((ra - rb) / dist(a, b)))
             for (a, ra), (b, rb) in zip(kept, kept[1:])]  # Tangent (theta, phi) per hull.
    theta, phi = edges[0]
    (cx, cy), r = kept[0]
    left = [(cx + r * cos(theta + phi), cy + r * sin(theta + phi))]
    right = [(cx + r * cos(theta - phi), cy + r * sin(theta - phi))]
    last = len(kept) - 1
    for i in range(1, last + 1):
        (cx, cy), r = kept[i]
        theta, phi = edges[i - 1]
        left_in, right_in = theta + phi, theta - phi
        left.append((cx + r * cos(left_in), cy + r * sin(left_in)))
        right.append((cx + r * cos(right_in), cy + r * sin(right_in)))
        if i == last:
            break
        theta, phi = edges[i]
        # Outside a bend the tangents part: round it. Inside they cross and loop
        # with the outline's own orientation, which stays filled; sharp inner
        # bends pivot on the center, like a stroker's inner join.
        for side, start, end, outward in ((left, left_in, theta + phi, -1), (right, right_in, theta - phi, 1)):
            sweep = _turn(end - start)
            if abs(sweep) * r <= OUTLINE_TOLERANCE:
                continue  # Both tangents meet at one point, within tolerance.
            if sweep * outward > 0:
                _arc(side, (cx, cy), r, start, sweep)
            else:
                if -sweep * outward > INNER_PIVOT:
                    side.append((cx, cy))
                side.append((cx + r * cos(end), cy + r * sin(end)))
    theta, phi = edges[-1]
    _arc(left, kept[-1][0], kept[-1][1], theta + phi, -2 * phi)  # Around the end, to the right tangent.
    left.extend(reversed(right[:-1]))
    theta, phi = edges[0]
    _arc(left, kept[0][0], kept[0][1], theta - phi, -(2 * math.pi - 2 * phi))  # Around the start, back.
    return _polygon(left)


def add_outline(path, samples):
    """Add the closed outline of consecutive pressure samples to a path."""
    path.addPolygon(outline_polygon(samples))
    path.closeSubpath()
    return path


def pressure_outline(stroke):
    """Filled outline of a pressure stroke along the smoothed curve of InkCanvas._path."""
    points = stroke.points
    return add_outline(new_outline_path(),
                       pressure_samples(points, stroke.pressures, stroke.width, 1, len(points) - 1))


def clamp_pressure(pressure):
    """0..1 tablet pressure, or None for missing or non-finite readings."""
    if pressure is None or not math.isfinite(pressure):
        return None
    return max(0.0, min(1.0, pressure))


def ink_width(stroke):
    """Widest painted width of a stroke, including pressure."""
    if stroke.pressures is None:
        return stroke.width
    return pressure_width(stroke.width, max(stroke.pressures))
