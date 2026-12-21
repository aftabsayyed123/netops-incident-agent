# INC-0001 — P1 — fiber_cut on agg-2

## Impact
- 4 customer sites affected; 7 devices alarmed.
- Detected at minute 90 of the observation window.

## Root cause
agg-2: Te0/0/1 (uplink to core) DOWN — loss of signal (LOS), rx power -40 dBm; all access ports down (no upstream)
Confidence: 85%. Runbook: fiber-cut.

## Evidence
- 7 devices alarmed within 5 min, all at or below agg-2
- agg-2: packet_loss_pct 100.0 over 50.0
- T3 `get_device_metrics` {'device': 'agg-2', 'minutes': 10}: {'device': 'agg-2', 'window_minutes': 10, 'metrics': {'latency_ms': {'last': 4.547, 'avg': 4.138, 'max': 4.63, 'normal_avg': 4.002}, 'packet_loss_pct': {'last': 100.0, 'avg': 100.0, 'max': 100.0, 'nor
- T5 `run_diagnostic` {'device': 'agg-2', 'check': 'interface_status'}: {'device': 'agg-2', 'check': 'interface_status', 'output': 'Te0/0/1 (uplink to core) DOWN — loss of signal (LOS), rx power -40 dBm; all access ports down (no upstream)'}

## Actions
- Approval: **approve** by noc-lead
- reroute_traffic {'device': 'agg-2'} → executed
- dispatch_field_tech {'site': 'agg-2', 'reason': 'Fiber/optic failure on uplink'} → executed

## Outcome
Resolved: service metrics back to normal.
Ticket: OPS-1

## Follow-ups
- Review whether detection could have been earlier (thresholds, consecutive-minute rule).
- Add this incident to the evaluation set.
