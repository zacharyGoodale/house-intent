# Home Assistant setup

## Configure a real home

1. In Home Assistant, put your devices in areas (and areas on floors), and expose to Assist the entities voice may control. That is all House Intent needs. Optional overrides go in `~/.config/house-intent/config/` or the directory in `HOUSE_INTENT_CONFIG_DIR`; see the [configuration guide](configuration.md).
2. For direct CLI access, set `HA_URL`, `HA_TOKEN`, `HOUSE_INTENT_ALLOW_REAL=1`, and `TYPESAFE_API_KEY` in your private environment. Start the CLI with `--ha real` after checking scope and safety.
3. To load variables from a local file for development, set `HOUSE_INTENT_DEV_ENV` to its path. Keep provider keys and Home Assistant tokens in that file or your normal secret store.

## Install the voice bridge

Copy `custom_components/house_intent` into your Home Assistant `custom_components` directory and restart Home Assistant. The integration needs the authenticated bridge URL. The speech service is optional: add its URL and key to get House Intent's STT and TTS entities, or leave them empty and choose any other speech provider in the Assist pipeline. See the [voice pipeline guide](speech.md). Configure service addresses and keys in the integration flow. Use a trusted certificate on each endpoint.

For a same-host Linux deployment, install the project's dependencies and make Caddy available on `PATH`. Copy the files in `deploy/*.example` for the service environment and user mapping to `~/.config/house-intent/service.env` and `~/.config/house-intent/users.json`. Put your private TOML files in `~/.config/house-intent/config/`. In the user mapping, replace the example key with the Home Assistant user ID and set the named environment variable to that user's HA token. Choose a separate bridge key of at least 32 characters. The example enables the OpenAI fallback. Adjust it if you use another backend.

Run the systemd installer as an administrator, with the account that owns the checkout and the absolute checkout path.

    sudo bash deploy/install-system-service.sh --user hauser --repo-dir /srv/house-intent

The bridge listens on loopback. Put the Caddy CA certificate reported by the installer into the trusted CA configuration for the HA integration. For a manual deployment, run `uv run house-intent-server --help` and provide the private user map and configuration directory. Terminate TLS before accepting requests from another machine.

## Connect AI agents over MCP

The bridge can also serve an MCP endpoint with two tools:

- `ask_house` forwards natural-language text to the same router, so Jev routing, the safety policy and confirmations all still apply. The agent never makes raw Home Assistant service calls.
- `list_devices` returns the rooms, devices, modes and lists in scope, by friendly name, with each device's kind and whether voice can control it. It reads the in-memory catalog, so it calls neither Home Assistant nor Jev, and it never returns entity IDs.

The tool guidance tells agents to call `ask_house` directly when the user names a device, room, scene or command, and to use `list_devices` only for discovery. A direct call is one round trip. Friendly names, aliases and list names are visible to any agent that connects, so rename anything you would not want an agent to see.

To turn it on, add `mcp_key_env` to a user in `users.json`, and put a random key of at least 32 characters in `service.env` under that name. Each key belongs to exactly one Home Assistant user. It must differ from `HOUSE_INTENT_BRIDGE_KEY` and from every other MCP key.

    {"<ha-user-id>": {"token_env": "HA_TOKEN_LOCAL_USER", "mcp_key_env": "HOUSE_INTENT_MCP_KEY_LOCAL_USER"}}

The endpoint listens on `127.0.0.1:8767` (change it with `--mcp-port`). It runs on its own port so you can publish it without exposing the bridge. To publish it only to your tailnet with HTTPS:

    tailscale serve --bg --https=8767 http://127.0.0.1:8767

Run `tailscale serve status` first and pick an HTTPS port that is not already in use; reusing a port replaces whatever it served. An agent on a tailnet device can then connect to `https://<machine>.<tailnet>.ts.net:8767/mcp` with the header `Authorization: Bearer <key>`. For example, in Claude Code:

    claude mcp add --transport http house https://<machine>.<tailnet>.ts.net:8767/mcp --header "Authorization: Bearer $HOUSE_INTENT_MCP_KEY"

Requests that carry a browser `Origin` header are refused. Follow-up turns such as "yes" use the MCP session, so an agent can relay confirmation prompts. ChatGPT and claude.ai connect from their vendors' servers, so they cannot reach a tailnet-only address. Do not use `tailscale funnel` with this endpoint until it supports OAuth.
