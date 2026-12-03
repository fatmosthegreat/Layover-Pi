# Layover-Pi

A Raspberry Pi that holds your holiday photos and videos while you travel, then backs them up to **Google Photos** and/or **Google Drive** by itself once you're home.

No mobile data and no evenings spent uploading from the hotel. The Pi copies every file from your camera's SD card or a USB drive, checks each copy is identical to the original, and waits for your home Wi-Fi. You check on it from your phone over the Pi's own Wi-Fi, on a page styled like an airport departure board.

**Who it's for:** people who travel with a **camera**, shoot hundreds of photos a day, and don't want to carry a laptop. If you mostly shoot on your phone, you don't need this: your phone's own backup already does the job.

> **Status: early.** Copying, checking, the board, the photo gallery, Google sign-in and uploads all work.
> **Not yet:** copying starts **automatically** when you plug in a card (for now it's one command, see [Copying photos onto the Pi](#copying-photos-onto-the-pi)), and a **power-off button**.

---

## The trip it's built for

You're away for two weeks with a camera. Each day you shoot 500 to 1,000 photos and a few 4K clips, which is **20 to 60 GB a day**. The card fills up, and that card is the only copy of the trip. Lose it, drop it or let it fail, and those days are gone.

The usual ways out all cost you something:

- **Bring a laptop:** heavy, and you're copying files every night. The upload at home still waits for you.
- **Copy to your phone:** it runs out of space within a few days, and back home it's tied up for hours uploading.
- **Upload over hotel Wi-Fi:** slow, unreliable, and it eats your evening.
- **Buy more cards and hope:** still one copy of everything, sitting in a bag.

**With Layover-Pi**, a box the size of a deck of cards sits in your bag with a power bank. Each evening you plug the card in and walk away. The Pi copies every file, checks each one, and shows "ON BOARD" on your phone when it's done. Now the card and the Pi each hold a copy. When you get home, the Pi joins your Wi-Fi and uploads the whole trip to a Google Photos album and/or a Drive folder by itself, with your phone and laptop left free.

### Why not just a phone and an SD adapter?

| | Phone + SD adapter | Layover-Pi |
|---|---|---|
| **Space** | A day of RAW photos or 4K video (20–60 GB) fills it fast | Goes onto the Pi's own storage; your phone stays empty |
| **Each evening** | You import by hand and wait with the phone | Plug the card in and walk away; it starts by itself |
| **Back home** | Hours of uploading, plugged in, with the app open | Uploads by itself while you get on with your day |
| **Lost or stolen phone** | Your trip's only copy might be on it | The photos are still on the Pi |
| **Every file checked** | No | Each copy is compared byte-for-byte with the card |

---

## What you need

- **Raspberry Pi 4B** (2 GB or more) with a **32 GB+ microSD card**
- A **5 V / 3 A** USB-C power supply at home, and a **power bank that can deliver 5 V / 3 A** for travelling (weaker ones make the Pi restart)
- A **USB SD card reader** and/or USB thumb drive
- A **Google account**
- Recommended: a **USB SSD** for storing photos (the SD card fills up and wears out)

## Install

1. **Put Raspberry Pi OS on the SD card** with [Raspberry Pi Imager](https://www.raspberrypi.com/software/): choose **Raspberry Pi OS (64-bit)**. In its settings, set a username and password, **your home Wi-Fi**, and **turn on SSH**.
2. Start the Pi and connect to it from your computer: `ssh <your-username>@<pi-name>.local`
3. Install Layover-Pi with one line:
   ```sh
   curl -fsSL https://fatmosthegreat.github.io/Layover-Pi/install | sudo bash
   ```
   It downloads a fixed release from GitHub, checks its fingerprint (SHA-256) before running anything, and takes a few minutes. At the end it shows the **Wi-Fi name and password** to use on your phone.

**To update** later, run the same line again. You can [read the installer](docs/install) before running it.

## First-time setup (on your phone, at home)

1. Join the Wi-Fi **`layover-pi`** with the password above. Your phone will say **"No Internet Connection"**. That's expected, so stay connected.
2. Open **http://layover.local** in your browser. If that doesn't load, use **http://10.42.0.1**.
3. Tip: **Share → Add to Home Screen** makes it a one-tap app.
4. Tap **⚙ Settings**, then:
   - **Sign in with Google.** Do this at home: the Pi needs internet for this step. Google will say **"Google hasn't verified this app"**. Tap **Advanced → Go to Layover-Pi**, and tick **every** box (Photos and Drive).
   - **Home Wi-Fi:** tap **Use "…" as home** while the Pi is on your home Wi-Fi, or add it by name and password. Uploads only start on a home Wi-Fi: its name **and** its router must match, so a hotel network with the same name won't start them.
   - **Uploads:** set the **current trip** (e.g. "Japan 2026") and where it goes: **Photos**, **Drive** or **Both**.
   - **Hotspot:** change the Wi-Fi name or password if you like.
   - Optional, **Save to Photos (one time):** installs a certificate on your phone so you can save many photos and videos to your camera roll in one go. The certificate only works for this Pi's own page.

## Travelling

1. Plug in your card reader or drive and the power bank. About 40 seconds later the **`layover-pi`** Wi-Fi appears.
2. Copy the card (see below). The board shows **BOARDING** with progress, then **ON BOARD ✓ SAFE TO REMOVE**.
3. Browse and save photos under **Arrivals**. Move rejects to the **Bin**: they're kept, but never uploaded.
4. Unplug once the board shows **ON BOARD**.

No internet is needed for any of this. Everything is copied to the Pi's own storage and checked byte-for-byte; nothing on your card is changed.

## Back home

Power the Pi near your home Wi-Fi. **GATE HOME** turns **OPEN** and **TO GOOGLE** shows the upload progress. Each trip gets its own **album** in Google Photos and/or its own folder `Layover-Pi/<trip>` in Drive. You can move that folder anywhere in Drive, and uploads still find it. Cards show **DEPARTED** once everything is up.

## Copying photos onto the Pi

Until automatic copying is ready, copy a card over SSH. `lsblk` shows the card's name (usually `sda1`):

```sh
sudo mount -o ro /dev/sda1 /mnt          # read-only: nothing on the card can change
sudo -u layover env LAYOVER_STATE=/var/lib/layover LAYOVER_MEDIA=/srv/layover \
  /opt/layover-pi/.venv/bin/python -m layover.ingest /mnt/DCIM --label SD-A7
sudo umount /mnt
```

It skips files already on the Pi, and if it's interrupted, running it again carries on where it stopped.

---

## Privacy and security

- **Your photos** go only from your Pi to **your own** Google account.
- **Google permissions:** Photos **add only** (it can't see or delete anything already there), Drive **only its own files**, and your email address (to show who's signed in). Details are in the [privacy policy](https://fatmosthegreat.github.io/Layover-Pi/privacy.html).
- **Sign-in helper:** finishing a Google sign-in needs the app's private credentials, which can't be published. A small [helper](signin-helper/worker.js) on Cloudflare adds them and passes the request to Google; it stores and logs nothing.
- **The Pi's Wi-Fi password is the lock.** The page has no login of its own and only answers on the Pi's own Wi-Fi. Keep the random password, or choose a long one, and only share it with people you trust.
- **If your Pi is lost or stolen:** go to [myaccount.google.com/permissions](https://myaccount.google.com/permissions) → **Layover-Pi** → **Remove access**. Its Google access stops immediately.
- The services run as their own restricted user in a sandbox, and the installer turns on automatic security updates.

## Using the Pi for other things

Layover-Pi always runs its own Wi-Fi on the Pi's built-in Wi-Fi chip, and uses ports **80 and 443** on that Wi-Fi's address (10.42.0.1). Other projects on the same Pi are fine, as long as they don't need the Wi-Fi chip for themselves or ports 80/443 on all addresses. To pause Layover-Pi until the next restart:

```sh
sudo systemctl stop layover-web layover-http layover-upload && sudo nmcli con down layover-ap
```

## Troubleshooting

| Problem | Try |
|---|---|
| `layover.local` doesn't open | Use **http://10.42.0.1**; check the phone is on the `layover-pi` Wi-Fi |
| The phone keeps leaving the Pi's Wi-Fi | When it asks, choose to stay connected or **Use Without Internet**; turn off Wi-Fi Assist |
| Sign-in fails | Sign in at home: the Pi needs internet for this step |
| Uploads say "waiting for home" | Check **⚙ → Home Wi-Fi**, and that the Pi is on that Wi-Fi |
| Something failed | `journalctl -u layover-upload -u layover-web -n 50` |

---

## For developers

| Folder | What's in it |
|---|---|
| `layover/` | The app: web page and API (`web.py`), catalog (`db.py`), verified copy (`ingest.py`), uploads (`uploader.py`), Google sign-in (`google.py`), and the page itself (`static/`) |
| `deploy/` | `install.sh`, the systemd services, the hotspot set-up and permissions; `release.sh` publishes a version |
| `signin-helper/` | The Cloudflare Worker that finishes Google sign-ins |
| `docs/` | The project website (GitHub Pages): home, privacy policy, sign-in return page, and `install`, the one-line installer |
| `spikes/` | Early experiments, kept for reference |

Python + FastAPI on the Pi, plain HTML/CSS/JS on the page (no build step), SQLite for the catalog.

**Using your own Google app** instead of the shared one: create a Google Cloud OAuth client (*Web application*), deploy `signin-helper/` to your own Cloudflare account with your client ID and secret, host `docs/oauth.html` somewhere public, and set `LAYOVER_GOOGLE_CLIENT_ID`, `LAYOVER_SIGNIN_HELPER` and `LAYOVER_RELAY` for the services.
