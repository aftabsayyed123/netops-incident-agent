# Fiber cut / uplink down
## Symptoms
Packet loss at 100% on a device and every device below it; traffic drops to near zero; CPU on the affected device drops. Typical cause: a fiber cut or optic failure on the uplink.
## Diagnose
1. Run interface_status on the suspected device and check the uplink for "down" with loss of signal.
2. Confirm that the devices below it are all unreachable while the parent is healthy.
## Remediate
1. reroute_traffic on the suspected device FIRST, to restore service over the protection path (medium risk, reversible). Needs approval.
2. dispatch_field_tech with site = the device whose uplink failed (e.g. agg-2) and the failed span in the reason (the permanent repair takes hours; customers must not wait for it).
## Close
Verify packet loss returns below 1% on all affected sites, then open a ticket for the permanent repair.
