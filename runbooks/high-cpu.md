# High CPU on a router
## Symptoms
CPU above 90% on one router, latency rising on the router and devices below it, some packet loss. Often caused by a runaway routing or monitoring process.
## Diagnose
1. Run cpu_top on the device to find the process using the CPU.
2. Check recent changes on the device.
## Remediate
1. restart_process for the runaway process (medium risk: brief control-plane flap). Needs approval.
2. If CPU stays high, reroute_traffic away from the device.
## Close
CPU below 60% for 15 minutes and latency back to normal.
