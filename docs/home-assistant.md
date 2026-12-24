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

## Late-scratch alerts on your phone

On game days the app checks every five minutes whether one of your starters has
been ruled out before his game, and sends the best replacement to your phone.
Each player is sent once a week, from early morning on the day he plays.

1. Install the **Home Assistant** app on your phone, sign in, and allow
   notifications.
2. Restart Fantasy Football Draft Optimizer. Your phone should say
   "Late-scratch alerts are on".

If several phones or tablets have the Home Assistant app, nothing is pushed
until you choose one: Home Assistant lists their names in its notifications.
Enter one under **Settings > Apps > Fantasy Football Draft Optimizer >
Configuration**, such as `mobile_app_pixel_9`, and restart the app.

Alerts need the `homeassistant_api` permission, which lets the app use Home
Assistant's API. It only lists the notification services and sends to them.

## Bring over an existing database (optional)

Skip this to start fresh and reconnect your leagues in the browser. Importing
keeps your league list, logins, and recommendation and draft-grade history.

First, start the app on Home Assistant once so its config folder exists, and
stop the copy running on your PC.

### With PowerShell

Windows includes `ssh` and `scp`. Set up access once:

1. Copy your public SSH key. If you don't have one, run
   `ssh-keygen -t ed25519` first.

   ```powershell
   Get-Content "$HOME\.ssh\id_ed25519.pub" | Set-Clipboard
   ```

2. In Home Assistant, install the **Terminal & SSH** app. Under its
   **Configuration** tab, paste the key into `authorized_keys`.
3. In the same tab's **Network** section, set the port to `22`. Save, then start
   the app.

Then, from this project's folder on your PC:

1. Copy the database over. Type `yes` if asked whether to trust the device.

   ```powershell
   scp data\ffdo.db root@homeassistant.local:/app_configs/ffdo.db
   ```

2. Move it into the app's folder, whose name starts with a code that Home
   Assistant generates:

   ```powershell
   ssh root@homeassistant.local 'mv /app_configs/ffdo.db /app_configs/*_ffdo/'
   ```

   If this reports no such directory, the app has not been started yet.

3. Restart the app. Its log should say `Imported ffdo.db`.

If `homeassistant.local` isn't found, use the device's IP address. When you're
done, clear the port and restart **Terminal & SSH** to turn remote SSH off
again. Never forward port 22 on your router.

### With Samba

1. Install the **Samba share** app, open `\\homeassistant.local` from Windows,
   and open `app_configs`, then the folder ending in `_ffdo`.
2. Copy `data/ffdo.db` from the PC into that folder.
3. Restart the app. Its log should say `Imported ffdo.db`.

### What the import does

The import replaces the current database, keeps the old one as
`ffdo.db.before-import`, and removes the file from the config folder. The PC and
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
