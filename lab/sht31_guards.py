"""Causal experimental checks on raw temperature; no sensor-failure diagnosis."""
from collections import deque
from dataclasses import asdict, dataclass
import math


@dataclass(frozen=True)
class GuardConfig:
    reference_c: float
    frozen_seconds: float = 30
    frozen_epsilon_c: float = 0
    ewma_lambda: float = 0.1
    ewma_limit_c: float = 0.3
    ewma_persistence: int = 3
    ewma_warmup_samples: int = 10
    device_id: str = 'esp32_sht31_01'

    def __post_init__(self):
        if not all(math.isfinite(value) for value in (
            self.reference_c, self.frozen_seconds, self.frozen_epsilon_c,
            self.ewma_lambda, self.ewma_limit_c)):
            raise ValueError('Configuration values must be finite')
        if self.frozen_seconds <= 0 or self.frozen_epsilon_c < 0:
            raise ValueError('Invalid frozen-data duration or tolerance')
        if not 0 < self.ewma_lambda <= 1 or self.ewma_limit_c <= 0:
            raise ValueError('Invalid EWMA weighting or limit')
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in (self.ewma_persistence, self.ewma_warmup_samples)):
            raise ValueError('EWMA sample counts must be positive integers')

    def to_dict(self):
        return asdict(self)


class GuardStream:
    """One explicitly configured device. Out-of-order/duplicate samples are ignored.

    EWMA baseline is frozen, never updated from incoming measurements. This detects
    deviation from the reference, including real environmental changes, not uniquely drift.
    """
    def __init__(self, config):
        self.config = config
        self.last = None
        self.reset()

    def reset(self):
        self.raw = deque()
        self.ewma = 0.0
        self.count = 0
        self.violation_count = 0
        self.violation_sign = 0

    def process(self, row):
        cfg = self.config
        if row['device_id'] != cfg.device_id:
            return {'state': 'unsupported_device', 'frozen': None, 'ewma': None}
        previous = self.last
        if (previous and row['boot_id'] == previous['boot_id']
                and row['sequence_number'] <= previous['sequence_number']):
            return {'state': 'ignored_duplicate_or_out_of_order', 'frozen': None, 'ewma': None}
        continuous = (previous is not None and row['boot_id'] == previous['boot_id']
            and row['sequence_number'] == previous['sequence_number'] + 1
            and row['sample_interval_ms'] == previous['sample_interval_ms']
            and 0 < row['uptime_ms'] - previous['uptime_ms'] <= 3 * row['sample_interval_ms'])
        if not continuous:
            self.reset()
        self.last = dict(row)
        value = row.get('temperature_c')
        if (row['sensor_status'] != 'ok' or value is None
                or not isinstance(value, (float, int)) or isinstance(value, bool)
                or not math.isfinite(value)):
            self.reset()
            return {'state': 'sensor_error', 'frozen': None, 'ewma': None}
        tick = row['uptime_ms']
        self.raw.append((tick, float(value)))
        boundary = tick - cfg.frozen_seconds * 1000
        # Keep the predecessor at the boundary so full elapsed time is required.
        while len(self.raw) > 1 and self.raw[1][0] <= boundary:
            self.raw.popleft()
        span = (tick - self.raw[0][0]) / 1000
        spread = max(item[1] for item in self.raw) - min(item[1] for item in self.raw)
        frozen_ready = span >= cfg.frozen_seconds
        frozen = {'state': 'ok' if frozen_ready else 'warming_up',
            'label': int(spread <= cfg.frozen_epsilon_c + 1e-12) if frozen_ready else None,
            'range_c': spread, 'observed_span_s': span,
            'required_span_s': cfg.frozen_seconds, 'epsilon_c': cfg.frozen_epsilon_c}
        residual = value - cfg.reference_c
        self.ewma = cfg.ewma_lambda * residual + (1 - cfg.ewma_lambda) * self.ewma
        self.count += 1
        ewma_ready = self.count >= cfg.ewma_warmup_samples
        sign = 1 if self.ewma > cfg.ewma_limit_c else -1 if self.ewma < -cfg.ewma_limit_c else 0
        if ewma_ready and sign:
            self.violation_count = self.violation_count + 1 if sign == self.violation_sign else 1
            self.violation_sign = sign
        else:
            self.violation_count = 0
            self.violation_sign = 0
        ewma = {'state': 'ok' if ewma_ready else 'warming_up',
            'label': int(self.violation_count >= cfg.ewma_persistence) if ewma_ready else None,
            'value_c': self.ewma, 'residual_c': residual, 'reference_c': cfg.reference_c,
            'limit_c': cfg.ewma_limit_c, 'consecutive_exceedances': self.violation_count,
            'direction': 'up' if self.ewma > 0 else 'down' if self.ewma < 0 else 'none'}
        return {'state': 'ok', 'frozen': frozen, 'ewma': ewma}
