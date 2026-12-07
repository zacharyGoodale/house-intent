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

Requests that carry a browser `Origin` header are refused. Follow-up turns such as "yes" use the MCP session, so an agent can relay confirmation prompts. Hosted chats such as ChatGPT and claude.ai connect from their vendors' servers, so they cannot reach a tailnet-only address. ChatGPT can use the OpenAI tunnel below instead. Do not use `tailscale funnel` with this endpoint until it supports OAuth.

### Connect ChatGPT through the OpenAI MCP tunnel

OpenAI's `tunnel-client` opens an outbound tunnel from this machine to OpenAI, so ChatGPT can reach the loopback MCP endpoint. No inbound port is opened and nothing is published to the internet. The tunnel adds the bearer header itself, so ChatGPT never holds the MCP key.

1. In OpenAI's [Tunnels management](https://platform.openai.com/settings/organization/tunnels), create a tunnel and note its ID (`tunnel_...`). Then create a [runtime API key](https://platform.openai.com/settings/organization/api-keys). The key's owner needs the Tunnels Read and Use permissions. The long-running daemon does not need an admin key, so do not give it one.
2. Install the `tunnel-client` binary to `~/.local/bin/tunnel-client`.
3. Create the env file readable only by you with `install -m 600 /dev/null ~/.config/tunnel-client/env`, then put both values in it:

        CONTROL_PLANE_TUNNEL_ID=tunnel_...
        CONTROL_PLANE_API_KEY=<runtime-api-key>

4. Write the MCP key as a ready-made header to a private file:

        (umask 077; printf 'Bearer %s' "$HOUSE_INTENT_MCP_KEY" > ~/.config/house-intent/chatgpt-mcp-auth)

5. Create `~/.config/tunnel-client/house.yaml`. It references the secrets and does not contain them:

        control_plane:
          api_key: env:CONTROL_PLANE_API_KEY
        mcp:
          server_urls:
            - channel: main
              url: http://127.0.0.1:8767/mcp
          extra_headers:
            Authorization: file:/home/<user>/.config/house-intent/chatgpt-mcp-auth
        log:
          level: info
        health:
          listen_addr: 127.0.0.1:8781

6. Validate it with `set -a; . ~/.config/tunnel-client/env; set +a; tunnel-client doctor --config ~/.config/tunnel-client/house.yaml`. Every check should pass. `health_listener` fails only if the daemon is already running and holding that port.
7. Run the tunnel as a systemd user service. Save this as `~/.config/systemd/user/tunnel-client-house.service`:

        [Unit]
        Description=OpenAI Secure MCP Tunnel for House Intent
        StartLimitIntervalSec=0

        [Service]
        EnvironmentFile=%h/.config/tunnel-client/env
        ExecStart=%h/.local/bin/tunnel-client run --config %h/.config/tunnel-client/house.yaml
        Restart=always
        RestartSec=5

        [Install]
        WantedBy=default.target

    Then enable it, and enable lingering so it starts at boot without a login session:

        systemctl --user daemon-reload
        systemctl --user enable --now tunnel-client-house
        sudo loginctl enable-linger "$USER"

    A user unit cannot wait for the system's `network-online.target`, so `Restart=always` with no start limit keeps retrying until the network and the bridge are up. Check it with `curl -s http://127.0.0.1:8781/readyz` (it should return `ready`). Logs are in `journalctl --user -u tunnel-client-house`.

8. With developer mode on in ChatGPT, open [ChatGPT Plugins](https://chatgpt.com/plugins), select **+**, then **Add custom MCP server**, and choose **Tunnel** under **Connection**. Select the tunnel and set authentication to **None**, because the tunnel adds the bearer header. Then select **Create as a plugin**. ChatGPT then sees the same `ask_house` and `list_devices` tools. ChatGPT lists the tunnel only if it is associated with your ChatGPT workspace in Tunnels management, not only with the Platform organization.

The tunnel acts as the Home Assistant user who owns the MCP key, so anything that user can do by voice, ChatGPT can also do. The same safety policy and confirmations apply. To revoke access, stop the service, or delete the tunnel or the runtime key in the OpenAI dashboard.

## Survive reboots

`house-intent.service` and `house-intent-proxy.service` are enabled system units. `tailscale serve` settings persist in `tailscaled`. On boot the bridge can start before Home Assistant accepts connections. It then exits with `cannot connect to Home Assistant` and systemd restarts it until Home Assistant is up. For about the first minute, `unknown_command` warnings about automation and script definitions are also expected. After a reboot, check:

    systemctl --failed; systemctl --user --failed
    systemctl status house-intent house-intent-proxy
    systemctl --user status tunnel-client-house
    curl -s http://127.0.0.1:8781/readyz
