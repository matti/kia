# Kia e-Soul in your terminal

Check your range, warm up the cabin, start or stop charging and find your car on a street map. `kia` is an unofficial Linux client for Kia Connect Europe, built and tested with an e-Soul in Finland.

![kia status showing a pixel-art Kia e-Soul, 83% battery, 312 km of range and active charging](docs/e-soul.png)

*The output of `kia status` with example readings. The pixel car appears in terminals at least 70 columns wide.*

[Quick start](#quick-start) · [Mobile app](#mobile-app) · [Everyday commands](#everyday-commands) · [Terminal map](#find-the-car) · [Full command reference](docs/commands.md) · [EU response notes](RESPONSES.md)

## Quick start

You'll need a Linux desktop with Python 3.11+, Bash, rootless Podman, a systemd user session and an unlocked Secret Service keyring with `secret-tool`. The client uses the Python standard library. The server and its dependencies run in a container.

Before connecting your account, review Kia's terms for your region, including [section 7.4.2](https://eu-connect.kia.com/content/dam/kia-uvo/global/assets/legal-documents/kia-connect-tou/may-2026/Kia%20Connect_ToU-Finland-Finnish.pdf) of the Finnish terms. The project uses the unofficial [hyundai-kia-connect-api](https://github.com/Hyundai-Kia-Connect/hyundai_kia_connect_api) library. Vehicle support varies by model and equipment.

### 1. Build and preview a command

```sh
git clone https://github.com/matti/kia.git
cd kia
./install.sh
export PATH="$HOME/.local/bin:$PATH"
kia heat 22.5 --minutes 10 --defrost --dry-run
```

The installer builds the image, runs the test suite, installs `kia` and `kiad` in `~/.local/bin` and downloads the Helsinki map extract. Once installed, `--help` and `--dry-run` work offline without a Kia account.

### 2. Connect your car

The service records cached parking positions locally every five minutes and keeps 90 days of observations. See [what gets stored](#where-your-data-goes) before starting it.

```sh
install -Dm644 docs/kiad.service ~/.config/systemd/user/kiad.service
systemctl --user daemon-reload
systemctl --user enable kiad.service
kia setup
```

Enter your Kia account email, VIN, password and optional remote PIN at the prompts. `kia setup` saves them in the desktop keyring and starts the service. Give the container a few seconds to start before checking the connection.

```sh
kia server
kia status
```

Already have a keyring entry? Use `systemctl --user start kiad.service` in place of `kia setup`. To change just the PIN, run `kia pin`.

## Mobile app

<img src="docs/mobile.png" width="320" alt="e-Soul mobile dashboard with battery, range, door locks and climate controls">

The optional phone interface uses a separate Tailscale node named `kiad`.
It runs alongside the desktop service in userspace and leaves the computer's
existing Tailscale profile alone. The computer must be awake and logged in.

1. Install Tailscale on the Linux host and phone. Sign in with the same
   untagged Tailscale user account. Enable MagicDNS and HTTPS in the tailnet.
2. Run `kiad web on` on the desktop. Then run `kiad web login` and follow
   the sign-in link to authorize the new node. Choose the same tailnet.
3. Open the HTTPS address printed by `kiad web on` on the phone and choose
   **Add to Home Screen**. You can also try `http://kiad/` for a redirect.

The app checks the [Tailscale Serve identity](https://tailscale.com/kb/1312/serve)
against the desktop account. It binds the backend to loopback, checks the
proxy user ID, and accepts API requests only from the app's HTTPS origin.
Keep the desktop account private. Other processes running as that user
already have vehicle access through the CLI socket. HTTPS certificate
issuance records the node name in [public certificate logs](https://tailscale.com/kb/1153/enabling-https).
No Funnel is required. `kiad web off` stops the phone interface and keeps
the node identity for reuse. Remove the node in Tailscale to revoke it.

The **Vehicle** tab requests live status from the car. Tap the refresh icon
to fetch a fresh reading. The **Charge** tab shows Finnish spot electricity prices
and lets you schedule charging for the cheapest window. The **Map** tab requests live GPS on open and
falls back to the newest cached point if needed, with a separate **Live GPS**
button to retry. Remote controls ask for confirmation before sending. Status
pages can still show older readings after a successful command.

## Everyday commands

| Task | Command |
| --- | --- |
| Request live battery, range, locks and warnings from the car | `kia status` |
| Read cached status without waking the car | `kia status --cached` |
| Read the odometer as a number | `kia km` |
| Warm up the cabin and defrost the windshield | `kia heat 22.5 --minutes 10 --defrost` |
| Warm up to 23 °C for 30 min with defrost, wheel and rear window heat | `kia fry` |
| Stop climate control | `kia heat stop` |
| Check, start or stop charging | `kia charge` · `kia charge start` · `kia charge stop` |
| Show Finnish spot prices and cheapest window | `kia spot` · `kia spot --by 07:00 --hours 4` |
| Schedule charging for the cheapest spot window | `kia charge cheap --by 07:00` |
| Configure 24/7 home spot-price bracket auto-charging | `kia auto` · `kia auto home` · `kia auto on` |
| Set AC and DC limits to 80% and 90% | `kia charge limit 80 90` |
| Inspect departure and charging schedules | `kia schedule` |
| List trips for today or a particular day | `kia trips` · `kia trips 2026-02-14` |
| Print machine-readable status | `kia status --json` |

**The car can choose a different temperature.** If you request `kia heat 30` and the car reports a target of 25 °C, the client shows both values. It sends the command once. A missing readback stays unknown.

Use `--dry-run` to preview a control before sending it. If the result is unconfirmed, check the Kia app before retrying. The [command reference](docs/commands.md) covers schedules, locks, navigation, exit codes and more.

## Find the car

`kia location` asks the car for a GPS fix and may wake it. The diamond marks the car. The timestamp shows when that position was recorded. If Kia returns an old fix, the client warns you and uses the newest point it can find.

![Terminal street map with a diamond marking an example position in central Helsinki](docs/location.png)

*Example location in central Helsinki. Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).*

Use `kia location --cached` to skip the live GPS request or `kia location --zoom 17` for a closer view. Maps render from local vector tiles. The default extract covers the Helsinki region. Run `./maps.sh finland` for national coverage. Outside the installed map area, the client prints coordinates.

## Where your data goes

- **Account.** The local `kiad` service reads your credentials from the desktop keyring at startup. It talks to Kia Connect and reuses a short-lived access grant in temporary storage.
- **Access.** The CLI connects to a private Unix socket. Anyone with access to it can control the car. You can [forward the socket over SSH](docs/commands.md#client-connection). The optional mobile app uses Tailscale Serve.
- **Location.** The map provider receives no vehicle coordinates. The server stores parking observations in SQLite in the `kia-parking-data` Podman volume. Stopping or upgrading the service preserves this history.
- **Spot prices.** `kia spot` and `kia charge cheap` fetch public 15-minute Finnish VAT-included prices from [porssisahko.net](https://api.porssisahko.net/v2/latest-prices.json). No vehicle or account data is sent to the price provider.
- **Trips.** The [EU trip records we examined](RESPONSES.md) omit departure and arrival coordinates. The server matches nearby parking observations by time and labels the results as estimates. Sleep, logout and short stops can leave gaps.

To stop the server and disable startup at graphical login, run `systemctl --user disable --now kiad.service`. To troubleshoot, check `kia server` and `journalctl --user -u kiad.service -n 30`.
