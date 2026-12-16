"""Native timeline boundaries and directed source ranges, in integer microseconds."""

from math import floor, isfinite


def frame_time(seconds, fps):
    seconds, fps = float(seconds), float(fps)
    if not (isfinite(seconds) and isfinite(fps) and seconds >= 0 and fps > 0):
        raise ValueError("sec >= 0 and fps > 0 required")
    return floor(floor(seconds * fps + .5) * 1_000_000 / fps + .5)


def last_frame_offset(duration_us, fps):
    """Local presentation time of the last visible frame in a half-open shot."""
    return max(0, duration_us - frame_time(1 / fps, fps))


def shot_stop(cursor, start_us, end_us, speed):
    """Unrounded output end in seconds. Accumulate first, snap only the boundaries."""
    if not isfinite(speed) or speed <= 0:
        raise ValueError("镜头速率须为正有限值")
    return cursor + (end_us / 1e6 - start_us / 1e6) / speed


def source_range(start_us, target_duration_us, speed=1):
    # The native writer preserves the source trim origin. Only output boundaries snap.
    duration = target_duration_us if abs(speed-1) < 1e-9 else round(target_duration_us * speed)
    return {"start": start_us, "duration": duration}


def source_endpoints(timerange, reverse):
    low = timerange["start"]
    high = low + timerange["duration"]
    return (high, low) if reverse else (low, high)
