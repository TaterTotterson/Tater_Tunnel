# Tater Tunnel v0.5.5

This release hardens Home Agent access, pairing, managed app installs, and
Forgejo setup. It does not change the WireGuard device profile format or require
re-pairing existing devices.

## Changes

- Require a private dashboard key to create a browser session. The macOS menu
  app opens the dashboard with that key; Linux and Docker users can print a
  dashboard link with `python -m tater_tunnel.home_agent --print-dashboard-url`.
- Resolve and pin home-service target hostnames when saved. Existing routes are
  pinned on Home Agent startup. Edit a route if its target address changes.
- Preserve legacy devices' access to existing services without automatically
  granting them access to future services.
- Track pairing failures by client address through Caddy and retain the rate
  limit across VPS Agent restarts.
- Repair Forgejo data ownership when installing, enabling, or restarting it.
  Show web readiness and failed setup stage in Control Center.
- Generate Forgejo's initial administrator password inside the container and
  show it once in Control Center. Forgejo requires a password change on login.
- Pin each pulled managed-app image to its digest in the installed Compose file
  so reboots do not silently pick up a moved tag. Pin the Home Agent Compose
  example to this release tag.

## Updating

Update the macOS app and VPS Agent to this version. Linux and Docker Home Agent
users should use the dashboard link command in the README. A browser session
opened before updating will expire; open the dashboard again from the app.

Forgejo installations that failed earlier can be retried with **Apply changes**.
This release can repair storage ownership, but the exact cause of a specific
failure still requires the container logs. No VPS data is deleted by the repair.

The VPS still terminates device and home WireGuard tunnels. Applications should
use their own TLS for traffic that the VPS must not read. Full device-to-home
encryption requires a future device setup change.
