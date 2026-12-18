"""Decode the 0547:2001 TouchPlanet MTouch2 connected to this table."""

from itertools import pairwise
from math import dist, exp
from statistics import mean

WIDTH, HEIGHT = 64, 63
BASELINE_FRAMES = 48
MAX_CONTACTS = 10
# The startup reference packet decodes to all 255. A second open of the
# same USB connection can start mid-scan, without that initial packet.
REFERENCE = bytes.fromhex(
    "9bed5779b12dd1fbdf9b0ffbad7b93a9ddad315567c7e5852bbb118b7139b99f"
    "bfade5634f357b817b453d7bfbdf4ba5a96fdb7f75a743019119173f2193e105"
)


def scans(packets):
    """Yield complete grids, skipping the status row and end marker."""
    reference = REFERENCE
    rows = []
    synchronized = False
    for index, packet in enumerate(packets):
        if len(packet) != WIDTH:
            raise ValueError("Unexpected MTouch2 packet size")
        if index < 3 and all(byte & 1 for byte in packet):
            reference = packet
        if packet.count(0) <= 20:
            rows.append(packet)
            if len(rows) > 65:
                raise ValueError("MTouch2 scan delimiter missing. Reconnect the table and retry.")
            continue
        if synchronized and len(rows) == 64:
            offsets = [(255 - byte) // 2 for byte in reference]
            frame = [((byte + offset) & 255) ^ offset
                     for row in rows[:HEIGHT]
                     for byte, offset in zip(row, offsets)]
            if index < 200 and mean(abs(a - b) for a, b in pairwise(frame)) > 12:
                raise ValueError("Unrecognized sensor data. Reconnect the table and retry.")
            yield frame
        synchronized = True
        rows.clear()


# A single finger covers more rows than columns on this electrode grid.
# Widths are standard deviations in cells, estimated from isolated touches.
SIGMA_X, SIGMA_Y = 0.70, 1.25
START_THRESHOLD = 4.0
HOLD_THRESHOLD = 3.2


def squared_distance(dx, dy):
    return (dx / SIGMA_X) ** 2 + (dy / SIGMA_Y) ** 2


def fingertips(signal):
    """Fit one footprint at a time so overlapping fingers can be resolved."""
    residual = signal.copy()
    contacts = []
    while len(contacts) < MAX_CONTACTS:
        peak = max(residual)
        if peak < HOLD_THRESHOLD:
            break
        index = residual.index(peak)
        row, col = divmod(index, WIDTH)
        xs = range(max(0, col - 2), min(WIDTH, col + 3))
        ys = range(max(0, row - 4), min(HEIGHT, row + 5))
        total = sx = sy = 0.0
        for y in ys:
            for x in xs:
                if abs(x - col) <= 1 and abs(y - row) <= 2:
                    weight = max(0, residual[y * WIDTH + x] - 1.9) ** 2
                    total += weight
                    sx += x * weight
                    sy += y * weight
        if total - (peak - 1.9) ** 2 < 3:
            # Reject isolated spikes without losing other fingers in this scan.
            residual[index] = 0
            continue
        cx, cy = sx / total, sy / total
        amplitude = peak * exp(0.5 * squared_distance(col - cx, row - cy))
        for y in ys:
            for x in xs:
                footprint = exp(-0.5 * squared_distance(x - cx, y - cy))
                residual[y * WIDTH + x] -= amplitude * footprint
        contacts.append(((cx, cy), peak))
    return contacts


def match_contacts(previous, candidates):
    """Assign each contact at most once. Resolve close pairs jointly."""
    costs = {
        (contact, i): squared_distance(x - px, y - py)
        for contact, (px, py) in previous.items()
        for i, ((x, y), _) in enumerate(candidates)
    }
    matches = {}
    for contact, i in sorted(costs, key=costs.get):
        if costs[contact, i] > 25:
            break
        if contact in matches or i in matches.values():
            continue
        # A single strong central peak can otherwise pull a neighbor across
        # the cluster when the weaker fingertip moves from one side to the other.
        for other, j in matches.items():
            if costs[contact, j] + costs[other, i] < costs[contact, i] + costs[other, j]:
                matches[other] = i
                i = j
        matches[contact] = i
    return matches


class Sensor:
    """Associate fingertip locations across scans and preserve contact IDs."""

    def __init__(self):
        self.baseline = [0.0] * (WIDTH * HEIGHT)
        self.warmup = BASELINE_FRAMES
        self.signal = [0.0] * (WIDTH * HEIGHT)
        self.points = {}
        self.missed = {}
        self.next_id = 0

    def update(self, frame):
        if self.warmup:
            self.baseline = [b + v / BASELINE_FRAMES for b, v in zip(self.baseline, frame)]
            self.warmup -= 1
            return {}
        delta = [b - v for b, v in zip(self.baseline, frame)]
        if max(delta) < HOLD_THRESHOLD:
            self.baseline = [b - v / 100 for b, v in zip(self.baseline, delta)]
            self.signal = [0.0] * len(frame)
            self.points = {}
            self.missed.clear()
            return {}
        self.signal = [0.4 * old + 0.6 * new for old, new in zip(self.signal, delta)]
        return self.track(fingertips(self.signal))

    def track(self, candidates):
        # Match on physical distance, independently of changing peak strength.
        matches = match_contacts(self.points, candidates)
        points = {}
        for contact, i in matches.items():
            point, _ = candidates[i]
            previous = self.points[contact]
            if dist(previous, point) < 0.65:
                point = tuple(a * 0.6 + b * 0.4 for a, b in zip(previous, point))
            points[contact] = point

        # Briefly retain a weak contact during overlap, but never after lift-off.
        for contact, (x, y) in self.points.items():
            if contact in points:
                self.missed.pop(contact, None)
                continue
            misses = self.missed.get(contact, 0)
            if misses < 2 and self.signal[round(y) * WIDTH + round(x)] >= HOLD_THRESHOLD:
                self.missed[contact] = misses + 1
                points[contact] = (x, y)
            else:
                self.missed.pop(contact, None)

        for i, (point, strength) in enumerate(candidates):
            if len(points) == MAX_CONTACTS:
                break
            if i in matches.values() or strength < START_THRESHOLD:
                continue
            while self.next_id in self.points or self.next_id in points:
                self.next_id = (self.next_id + 1) % 65536
            points[self.next_id] = point
            self.next_id = (self.next_id + 1) % 65536
        self.points = points
        return points


TARGETS = ((0.12, 0.12), (0.88, 0.12), (0.88, 0.88), (0.12, 0.88))


class Calibration:
    """Fit both sensor axes to the display, allowing flips and rotations."""

    def __init__(self, corners):
        if not isinstance(corners, (list, tuple)) or len(corners) != len(TARGETS):
            raise ValueError("Expected four calibration points.")
        for point in corners:
            if not isinstance(point, (list, tuple)) or len(point) != 2 or not all(
                type(value) in (int, float) and 0 <= value < limit
                for value, limit in zip(point, (WIDTH, HEIGHT))
            ):
                raise ValueError("Invalid calibration coordinates.")
        tl, tr, br, bl = corners
        self.center = tuple(map(mean, zip(*corners)))
        span = 2 * (TARGETS[1][0] - TARGETS[0][0])
        self.right = [(b - a + c - d) / span for a, b, c, d in zip(tl, tr, br, bl)]
        self.down = [(d - a + c - b) / span for a, b, c, d in zip(tl, tr, br, bl)]
        self.area = self.right[0] * self.down[1] - self.right[1] * self.down[0]
        if abs(self.area) < 1000 or any(
                dist(self.map(p), target) > 0.045 for p, target in zip(corners, TARGETS)):
            raise ValueError("Targets were inconsistent. Try the four corners again.")

    def map(self, point):
        dx, dy = (v - center for v, center in zip(point, self.center))
        u = (dx * self.down[1] - dy * self.down[0]) / self.area
        v = (dy * self.right[0] - dx * self.right[1]) / self.area
        return 0.5 + u, 0.5 + v
