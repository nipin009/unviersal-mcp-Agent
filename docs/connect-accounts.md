# Connecting accounts (OAuth servers)

Start the stack (`make up`, `make serve`, `make web`) and open http://localhost:5173. Then go to
**Servers** (top right) → **Connect** next to the server. A popup asks you to sign in and approve
access. When it closes, the server shows as *connected* with its tools.

- Tokens are stored **encrypted** in Postgres (Fernet, key `NEXUS_SECRET_KEY`) and refresh automatically.
- Tokens are owned by the admin who connected them: only that user's chats can use the tools.
- **Disconnect** (unlink icon) deletes the tokens and asks the provider to revoke them.
- Sending, sharing and invitations always ask for your approval first (`config/policy.yaml`).

| Server | What you need | Cost |
|---|---|---|
| Notion | Nothing to set up. Click Connect and pick the pages to share. | Free |
| Gmail, Calendar, Drive | One Google Cloud OAuth client (below) | Free (5k requests/day per product) |
| Slack | A Slack app installed by a workspace admin (below) | Free |

## Google Workspace (Gmail, Calendar, Drive)

1. Go to https://console.cloud.google.com and create a project (e.g. "nexus").
2. **APIs & Services → Library**: enable the **Gmail API**, **Google Calendar API** and
   **Google Drive API**, plus their **MCP** services if they're listed separately.
3. **Google Auth Platform → Branding/Audience**: set the user type to **External** and the app to
   *Testing*. Add your Google address under **Test users**.
4. **Clients → Create client**: choose **Web application**, with this authorized redirect URI:
   `http://localhost:8000/oauth/callback`
5. Put the ID and secret in `.env`:
   ```
   GOOGLE_OAUTH_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_OAUTH_CLIENT_SECRET=...
   ```
6. Restart the API, then connect gmail, calendar and drive one by one.

Note: in *Testing* mode Google expires refresh tokens after **7 days**; click Connect again when
a server shows "needs sign-in". Removing that limit requires Google's app verification, because
Gmail scopes are "restricted".

Scopes requested (least privilege; change them in `config/mcp_servers.yaml`):
- Gmail: `gmail.modify` (read and label, no permanent delete) and `gmail.compose` (drafts and send).
- Calendar: `calendar.events` and `calendar.readonly`.
- Drive: `drive.readonly` and `drive.file` (writes only to files Nexus created).

## Slack

1. Go to https://api.slack.com/apps → **Create New App** → *From scratch*, and pick your workspace.
2. **OAuth & Permissions**:
   - Add the redirect URL `http://localhost:8000/oauth/callback`. If Slack insists on HTTPS, use a
     tunnel (e.g. `cloudflared tunnel --url http://localhost:8000`) and set `NEXUS_PUBLIC_URL` to
     the tunnel URL.
   - Add the **User Token Scopes** listed under `slack.oauth.scopes` in `config/mcp_servers.yaml`.
3. Enable the app for the Slack MCP server (Slack's "MCP / AI apps" settings). A workspace admin
   may need to approve it.
4. Put `SLACK_CLIENT_ID` and `SLACK_CLIENT_SECRET` (from **Basic Information**) in `.env`,
   restart the API and click Connect.

## Other deployments

Set `NEXUS_PUBLIC_URL` (where browsers reach the API) and `NEXUS_APP_URL` (the UI). The redirect
URI registered with each provider must be `${NEXUS_PUBLIC_URL}/oauth/callback`.
