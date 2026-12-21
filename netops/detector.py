"""Anomaly detection: an Isolation Forest per device role, trained on a known-normal window,
plus hard rules for states that need no statistics (a link at 100% loss is down, full stop)."""
from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import IsolationForest

from netops.simulator import DEVICES, METRICS, ROLE, Telemetry

HARD_RULES = {"packet_loss_pct": 50.0, "temperature_c": 70.0, "cpu_pct": 90.0}


@dataclass
class Anomaly:
    device: str
    minute: int
    score: float                 # higher = more anomalous
    metrics: dict
    reasons: list


def _features(telemetry: Telemetry, device: str, start: int, end: int) -> np.ndarray:
    series = telemetry.series[device]
    return np.array([[series[m][t] for m in METRICS] for t in range(start, end)])


class Detector:
    def __init__(self, contamination: float = 0.01, seed: int = 0):
        self.contamination = contamination
        self.seed = seed
        self.models: dict[str, IsolationForest] = {}
        self.baseline: dict[str, tuple[np.ndarray, np.ndarray]] = {}

    def fit(self, telemetry: Telemetry, train_minutes: int) -> "Detector":
        for role in sorted(set(ROLE.values())):
            rows = np.vstack([_features(telemetry, d, 0, train_minutes) for d in DEVICES if ROLE[d] == role])
            # scale per role so one metric (traffic in Mbps) can't dominate the others
            mean, std = rows.mean(axis=0), rows.std(axis=0) + 1e-9
            self.baseline[role] = (mean, std)
            self.models[role] = IsolationForest(n_estimators=200, contamination=self.contamination,
                                                random_state=self.seed).fit((rows - mean) / std)
        return self

    def detect(self, telemetry: Telemetry, start: int, end: int, min_consecutive: int = 3) -> list[Anomaly]:
        """Flags a device only after `min_consecutive` anomalous minutes in a row (fewer false alarms)."""
        found = []
        for device in DEVICES:
            role = ROLE[device]
            mean, std = self.baseline[role]
            x = _features(telemetry, device, start, end)
            z = (x - mean) / std
            flags = self.models[role].predict(z) == -1
            scores = -self.models[role].score_samples(z)
            run = 0
            for offset, flagged in enumerate(flags):
                values = dict(zip(METRICS, x[offset].round(3).tolist()))
                hard = [f"{m} {values[m]} over {limit}" for m, limit in HARD_RULES.items() if values[m] >= limit]
                run = run + 1 if (flagged or hard) else 0
                if run == min_consecutive:
                    deviations = sorted(zip(METRICS, z[offset]), key=lambda p: abs(p[1]), reverse=True)[:2]
                    reasons = hard or [f"{m} {values[m]} ({dev:+.1f} sd)" for m, dev in deviations]
                    found.append(Anomaly(device, start + offset - min_consecutive + 1, round(float(scores[offset]), 3),
                                         values, reasons))
        return sorted(found, key=lambda a: a.minute)
