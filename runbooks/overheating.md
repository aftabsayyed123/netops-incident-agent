# Overheating at a site
## Symptoms
Temperature above 70 °C on one site, error rate and packet loss rising, other sites normal. Usually failed cooling (fan or air conditioning) at the cell site.
## Diagnose
1. Read get_device_metrics for temperature over the last hour.
2. Confirm no other site is affected (a local, not a network, problem).
## Remediate
1. dispatch_field_tech to the site to repair the cooling (low risk).
2. If temperature passes 80 °C, power down non-essential radios to protect hardware.
## Close
Temperature below 55 °C and error rate back to normal.
