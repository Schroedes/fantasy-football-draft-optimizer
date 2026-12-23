# Running on Home Assistant OS

The repository doubles as a Home Assistant app repository (apps were called
add-ons until 2026). Home Assistant builds the app on the device from the
`Dockerfile` and `config.yaml` at the repository root.

The app has no login, and it stores your ESPN cookies. Anyone who can reach
port 8000 can see and change your leagues, so **never forward that port on your
router**. Use Tailscale to reach it away from home.

## Install

1. In Home Assistant, go to **Settings > Apps > Install app**.
2. Open the top-right menu, choose **Repositories**, and add
   `https://github.com/Schroedes/fantasy-football-draft-optimizer`.
3. Install **Fantasy Football Draft Optimizer**. The first install builds the
   app on the device, so give it a few minutes.
4. Turn on **Start on boot** and **Watchdog**, then start it.
5. Open `http://homeassistant.local:8000`.

If port 8000 is already taken, change it under the app's **Configuration** tab.

## Bring over an existing database (optional)

Skip this to start fresh and reconnect your leagues in the browser. Importing
keeps your league list, logins, and recommendation and draft-grade history.

1. Start the app on Home Assistant once, so its config folder exists.
2. Stop the copy running on your PC.
3. Install the **Samba share** app, open `\\homeassistant.local` from Windows,
   and open `app_configs`, then the folder ending in `_ffdo`.
4. Copy `data/ffdo.db` from the PC into that folder.
5. Restart the app. Its log should say `Imported ffdo.db`.

The import replaces the current database, keeps the old one as
`ffdo.db.before-import`, and removes the file from the shared folder. The PC and
Home Assistant copies do not sync afterwards.

## Reach it away from home

1. Install the **Tailscale** app on Home Assistant, start it, and sign in from
   its web page.
2. Install Tailscale on your phone or laptop with the same account.
3. In the Tailscale admin console, find the Home Assistant device and copy its
   address. Consider turning off key expiry for it, or it will eventually need
   a new sign-in.
4. Open `http://<that address>:8000`.

Leave Tailscale Funnel off: it publishes to the open internet.

## Update

Home Assistant offers an update only when `version` in `config.yaml` changes, so
raise it in any change you want on the device. Updates keep the database.

## Backups

Home Assistant backups that include this app include its database and saved
logins. The app stops briefly while it is backed up. Keep a copy off the
device, since SD cards wear out.
