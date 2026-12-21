# Bad configuration push
## Symptoms
Error rate and latency jump on a device and the devices below it within minutes of a configuration change. Typical causes: wrong MTU, QoS policy or ACL.
## Diagnose
1. get_recent_changes for the device and its parent in the last 30 minutes.
2. Run interface_status to look for errors such as MTU mismatch or CRC errors.
## Remediate
1. rollback_config for the change id (medium risk, restores the last known-good configuration). Needs approval.
2. Block further automated pushes to the device until the change is reviewed.
## Close
Error rate back to baseline; the change owner reviews the failed change.
