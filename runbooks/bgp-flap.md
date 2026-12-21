# BGP session flapping
## Symptoms
Routes withdrawn and re-advertised repeatedly, traffic shifting between paths, short bursts of packet loss.
## Diagnose
1. Check the BGP neighbor state history and the interface errors on the peering link.
## Remediate
1. Apply route dampening or shut the unstable peer (high risk). Needs approval from the network lead.
## Close
Session stable for 30 minutes.
