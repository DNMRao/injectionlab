"""Small statistics helpers for pass rates (utility, attack success rate)."""

import math


def wilson_interval(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval for a pass rate passed/total (Wilson score interval).

    Better than "rate ± 1.96·std" for small samples and rates near 0 or 1:
    24/24 does NOT mean "always 100%"; the interval says it is at least ~86%.
    """
    if total == 0:
        return 0.0, 1.0  # no data: anything is possible
    p = passed / total
    denom = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denom
    return round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)
