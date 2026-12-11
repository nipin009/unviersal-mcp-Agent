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

## Google Workspace (Gmail, Calendar, Drive)

Google's official MCP servers need an OAuth client marked **for an AI-powered agent**, plus
both the product APIs and their MCP services enabled. For your own account, Google's
*personal mode* does all of it on one page, with no consent-screen setup or app verification.

1. Sign in to https://console.cloud.google.com with the Google account you want Nexus to use.
2. Open personal mode setup for a web client:
   https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=web&isAgent=true
3. **Select Project** → **Create a new project** (e.g. "nexus").
4. Client details:
   - **Name**: `Nexus`
   - **Authorized redirect URIs** → **+ Add URI**: `http://localhost:8000/oauth/callback`
   - Leave **Use this client for an AI-powered agent** selected.
5. Accept the Google API Services User Data Policy → **Continue**. Google enables the
   Workspace APIs and MCP services and creates the client.
6. Copy the **Client ID** and **Client Secret** into `.env`, replacing the whole lines:
   ```
   GOOGLE_OAUTH_CLIENT_ID=1234...-abc.apps.googleusercontent.com
   GOOGLE_OAUTH_CLIENT_SECRET=GOCSPX-...
   ```
7. Restart the API, open **Integrations** in the sidebar, and click **Connect account** on
   gmail, then calendar, then drive. Approve the requested access in each popup.

Several people, or an existing project: enable the Gmail, Calendar and Drive APIs *and* the
Gmail, Calendar and Drive **MCP** APIs, configure the consent screen (Google Auth Platform →
Branding, Audience with test users, Data Access with the scopes below), then **Clients → Create
client** → Web application, the redirect URI above, and **Use this client for an AI-powered
agent** ticked. Google's guide: https://developers.google.com/workspace/guides/configure-mcp-servers

If tool calls fail with `invalid token` or 401/403: the client lacks the AI-powered agent
setting, an API or MCP service is disabled, or a scope wasn't granted (Disconnect, then
Connect again).

Google asks you to confirm some calls itself: reading mail from other senders, sending,
changing shared events, trashing files. The chat then pauses on a **Confirmation requested**
card with Google's choices (*Allow once*, *Always allow this tool*, *Don't allow*); *Always*
lasts about 90 days on Google's side. Until you answer, Google withholds that data (an empty
result marked `DATA_PROTECTION_POLICY`). This is on for the servers with `elicitation: true` in
`config/mcp_servers.yaml`.

Scopes requested (least privilege; change them in `config/mcp_servers.yaml`):
- Gmail: `gmail.modify` (read and label, no permanent delete) and `gmail.compose` (drafts and send).
- Calendar: `calendar.events` and `calendar.readonly`.
- Drive: `drive.readonly` and `drive.file` (writes only to files Nexus created).

## Other deployments

Set `NEXUS_PUBLIC_URL` (where browsers reach the API) and `NEXUS_APP_URL` (the UI). The redirect
URI registered with each provider must be `${NEXUS_PUBLIC_URL}/oauth/callback`.
