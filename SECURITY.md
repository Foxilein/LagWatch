# Security policy

The current 0.1.x line receives security fixes. Update to the latest available patch release in that line.

Report suspected vulnerabilities privately through GitHub. Include the version, installation method, affected component, reproduction steps and impact. Remove private network data, credentials and database files from the report. [Report a vulnerability](https://github.com/Foxilein/LagWatch/security/advisories/new)

If private vulnerability reporting is unavailable, contact the repository owner privately on GitHub to arrange disclosure. Keep exploit details out of public issues until a fix is available. [Repository owner](https://github.com/Foxilein)

## Deployment boundary

LagWatch is an unauthenticated local service. The default HTTP bind address is loopback. Anyone who can reach the dashboard can view data and modify the target list. Use an SSH tunnel or bind to a trusted LAN address with firewall restrictions. Keep router port forwarding disabled. The database and CSV exports can contain information about your network and monitoring schedule.

The service validates HTTP hosts, rejects cross-origin API calls and validates destinations before passing them to the Linux ping executable. Measurements are sent by the server to the destinations an operator configures. The optional browser test contacts the same LagWatch origin.
