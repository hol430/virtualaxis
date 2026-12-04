# Pure, independently testable axis transformations.
from dataclasses import dataclass
import math

LIMIT = 32767
DEFAULT_DEADZONE = 0.03
DEFAULT_EXPONENT = 1.0
DEFAULT_INVERT = False
DEFAULT_END_DEADZONE = 0.02

def clamp(x, low, high):
    return max(low, min(x, high))

@dataclass(frozen = True)
class Axis:
    minimum: float
    maximum: float
    center: float | None
    deadzone: float = 0.03
    exponent: float = 1.0
    invert: bool = False
    end_deadzone: float = 0.02

    def __post_init__(self):
        numbers = [self.minimum, self.maximum, self.deadzone, self.exponent,
                   self.end_deadzone]

        if self.center is not None:
            numbers.append(self.center)

        if not all(type(v) in (int, float) and math.isfinite(v) for v in numbers):
            raise ValueError("Axis parameters must be finite numbers")

        if type(self.invert) is not bool:
            raise ValueError("Axis invert must be a boolean")

        if not self.minimum < self.maximum:
            raise ValueError(f"Axis minimum ({self.minimum}) must be less than maximum ({self.maximum})")

        if self.center is not None and not self.minimum < self.center < self.maximum:
            raise ValueError(f"Axis center ({self.center}) must be between minimum ({self.minimum}) and maximum ({self.maximum})")

        if not 0 <= self.deadzone < 1 or not 0 <= self.end_deadzone < 1:
            raise ValueError(f"Axis deadzone ({self.deadzone}) and end_deadzone ({self.end_deadzone}) must be in [0, 1)")

        if self.exponent <= 0:
            raise ValueError(f"Axis exponent ({self.exponent}) must be positive")

        if self.center is None and self.deadzone + self.end_deadzone >= 1:
            raise ValueError(f"Axis deadzone ({self.deadzone}) and end_deadzone ({self.end_deadzone}) must sum to less than 1 for non-centered axes")

        if self.center is not None and self.deadzone + self.end_deadzone >= 1:
            raise ValueError(f"Axis deadzone ({self.deadzone}) and end_deadzone ({self.end_deadzone}) must sum to less than 1 for centered axes")

    def output(self, raw: int) -> int:
        if self.center is None:
            # Unipolar physical slider, signed virtual range
            x = clamp((raw - self.minimum) / (self.maximum - self.minimum), 0, 1)
            x = clamp((x - self.deadzone) / (1 - self.deadzone - self.end_deadzone), 0, 1)
            if self.invert:
                x = 1 - x

            return round((2 * x ** self.exponent - 1) * LIMIT)

        # Bipolar physical axis, signed virtual range
        span = self.maximum - self.center if raw >= self.center else self.center - self.minimum
        x = clamp((raw - self.center) / span, -1, 1)
        magnitude = clamp((abs(x) - self.deadzone) / (1 - self.deadzone - self.end_deadzone), 0, 1)
        y = math.copysign(magnitude ** self.exponent, x)
        return round((-y if self.invert else y) * LIMIT)
