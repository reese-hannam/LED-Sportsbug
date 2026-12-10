# Building and shipping a SportsBug

This is the builder's checklist for preparing a unit for a customer. The customer's own instructions are in [SETUP-GUIDE.md](SETUP-GUIDE.md): print it and put it in the box.

Units for customers run the **`commercial`** branch. That branch is also their update channel: when a customer taps **Settings → Check now**, their device installs whatever is on `commercial` on GitHub. Treat pushing to it like shipping a release (see [Releasing an update](#releasing-an-update)).

## 1. Flash the SD card

Use Raspberry Pi Imager and pick **Raspberry Pi OS Lite (64-bit)**. In the customisation screen:

| Setting | Value |
|---|---|
| Hostname | `sportsbug` |
| Username and password | Your own builder account. Use a strong password. |
| Wi-Fi | **Your** workshop network. It's wiped before shipping. |
| Time zone | The customer's time zone, if you know it. They can also set it during setup. |
| SSH | On, with a password. It's turned off before shipping. |

Use a good-quality, name-brand card (A1 or A2 rated). Cheap cards are the most common cause of failures in the field.

## 2. Install the software

```bash
ssh <you>@sportsbug.local
sudo apt-get update && sudo apt-get install -y git
git clone -b commercial https://github.com/reese-hannam/LED-Sportsbug.git led-sports-bug
cd led-sports-bug
sudo bash deploy/install-pi.sh
sudo reboot
```

The install takes 20 to 40 minutes on a Pi 3. If the connection drops, run the same `sudo bash deploy/install-pi.sh` again and it carries on where it stopped.

## 3. Burn-in test

Leave the unit running for **at least 24 hours** before shipping. Problems with cards, power and solder joints show up early. Then check each of these:

- [ ] **Panel test.** Run `sudo systemctl stop sportsbug && sudo .venv/bin/python tools/paneltest.py && sudo systemctl start sportsbug`. Every color and the border should be clean on both panels.
- [ ] **Power.** `vcgencmd get_throttled` must print `throttled=0x0` after a day at full brightness. Anything else means the power supply or wiring needs fixing before it ships.
- [ ] **Temperature.** `vcgencmd measure_temp` should stay under about 70 °C in the closed enclosure.
- [ ] **Service health.** `systemctl status sportsbug` shows active (running). `journalctl -u sportsbug --since "1 day ago" | grep -i -c traceback` should be 0 or close to it.
- [ ] **Software check.** `.venv/bin/python tools/selfcheck.py` reports all checks passed.
- [ ] **Updates.** **Settings → Software update → Check now** says up to date.
- [ ] **Wi-Fi recovery.** Unplug your router for 5 minutes, then plug it back in. Within a few minutes the panel goes back to scores by itself.

## 4. Test the customer's setup yourself

Do the customer's first-time setup once, exactly as they will:

1. Run `sudo bash deploy/prepare-for-shipping.sh --keep-ssh`. The unit wipes itself and powers off.
2. Power it back on. Within about a minute it should show **NO WIFI / JOIN SPORTSBUG SETUP / NO PASSWORD**.
3. Follow [SETUP-GUIDE.md](SETUP-GUIDE.md) from Step 2 with your phone. The setup page should pop up by itself after you join SportsBug Setup. Check that it joins with no password from both an iPhone and an Android phone.
4. Finish the wizard and confirm scores appear.

## 5. Prepare for shipping

This must be the **last** thing you do:

```bash
cd ~/led-sports-bug
sudo bash deploy/prepare-for-shipping.sh
```

It:

- checks the software is current
- resets all settings, so the customer gets the setup wizard
- forgets every saved Wi-Fi network, including yours
- clears logs and shell history
- turns SSH off
- powers off

Your SSH session drops partway through, which is expected. Wait for the green light to stop blinking before unplugging.

The script refuses to power off if any Wi-Fi network or password is still saved afterwards. If the panel comes back on instead of shutting down within a couple of minutes, connect a keyboard and screen and read `/var/log/sportsbug-ship.log` to see what was left.

## 6. Pack it

- Put cardboard or foam over the LED face. The panels scratch easily.
- Take off the stand feet and wrap them separately.
- Connect the power supply inside before screwing the back plate on, and wrap the connection with electrical tape so it can't work loose in shipping. The customer only plugs it into the wall.
- Include a printed copy of the setup guide (`docs/SportsBug Setup Guide.pdf`).
- Mark the box fragile.

## Releasing an update

Devices never check on their own: a unit only looks at the `commercial` branch when its owner taps **Settings → Check now**. Updates are for sending a fix when someone reports a problem. Any device that checks gets whatever is on the branch, so a bad push can reach every owner who taps Check now:

1. Do the work on `main` or a feature branch, not on `commercial`.
2. Test it on **your own** unit for at least a day.
3. Run `.venv/bin/python tools/selfcheck.py` and make sure it passes.
4. Bring it onto `commercial`, then push:

   ```bash
   git checkout commercial
   git merge main
   git push public commercial
   ```

5. On your own unit, tap **Settings → Check now → Install** and watch it come back.
6. Ask the customer to open **Settings**, tap **Check now**, then **Install**.

If an update breaks on a customer's device, it undoes itself:

- An update that fails its checks while installing is rolled back before anything restarts.
- A version that crashes three times on start is replaced by the previous one.

Even so, fix it forward quickly with another push.

**Never** force-push `commercial` to an older commit to "undo" a release. Push a new commit that reverts the change instead (`git revert`).

Anything that has to change on the system itself goes in `deploy/system-setup.sh`, which runs after every update. Examples: the service file, the setup-hotspot config, log limits. Keep that script safe to run any number of times.

## Support

When a customer has a problem, ask them to open **Settings** and read you:

- the **Version**
- whether a **Power problem detected** warning is showing
- the **Temperature**

Most problems are Wi-Fi (they changed their router or password) or power (a different supply, or the plug not pushed all the way in).
