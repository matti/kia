# Kia command reference

[Quick start](../README.md#quick-start) · [Charging](#charging-and-schedules) · [Map](#terminal-map) · [Trips](#parking-history) · [Remote controls](#other-remote-operations) · [SSH](#client-connection)

## Commands

```sh
kia status
kia status --plain
kia status --json
kia km
kia heat 23 --defrost --dry-run
kia heat 23
kia heat 22.5 --minutes 10 --defrost
kia fry
kia heat stop
```

- `status` shows a color dashboard with a battery gauge, estimated range,
  odometer, cache age, locks, windows, heaters, 12 V battery, charge limits
  and warnings. FL/FR/RL/RR indicate front/rear and left/right. The old
  `details` spelling is an alias for the same view. The pixel car appears at
  70 columns or more. Narrow terminals use a compact view. Use `--plain`
  or `NO_COLOR=1` for text. Piped output stays plain by default.
  Use `kia status --color` to explicitly request colors.
- `status` and `km` request a live update from the car and may wake it.
  Use `--cached` on `status`, `km`, `charge` or `schedule` to read the Kia
  cloud cache instead without waking the car. Check the update time before
  relying on it. The blower field indicates airflow, which can also come from cooling.
  `Cable ?` means the car did not confirm the plug state. An idle cable
  can report the same signal as a disconnected one.
  `km` prints only the number. Read and control commands accept `--json`.
- `heat` requests cabin climate control. The system can also cool the cabin
  if the selected setpoint is below the current temperature. The library
  encodes 14 to 31.5 °C in half-degree steps. The requested duration defaults
  to five minutes. The CLI accepts 1 to 30 minutes. The vehicle can apply
  its own limits. `--defrost` requests front windshield defrost. Use
  `--wheel` and `--rear` for the steering wheel and rear window heaters.
- `fry` is a shortcut for `kia heat 23 --minutes 30 --defrost --wheel --rear`
  and accepts `--dry-run` and `--json`.
- After a confirmed heat request the CLI reads the cache up to three
  times, looking for a new timestamp. For example, `kia heat 30` sends
  30 °C and can report a car target of 25 °C. JSON keeps the request in
  `celsius` and the car target in `reported_celsius` (null when unavailable).
  This value is the HVAC setpoint. Cabin air can still be colder or warmer. A different
  target never triggers another control command.
- `heat stop` requests climate shutdown. Both climate commands accept `--dry-run`
  to preview the request with networking disabled and no keyring access.
- Live control requires a unique VIN match and an electric vehicle. An
  accepted submission is followed by notification checks for about 30
  seconds. Exit 0 means confirmed for live control. Exit 1 indicates an
  error or rejection, 2 invalid arguments and 3 an uncertain outcome.
  Check Kia App before retrying an unconfirmed or interrupted command.

## Charging and schedules

```sh
kia charge
kia charge start
kia charge stop
kia charge cheap --by 07:00
kia charge cheap --hours 4 --by 07:00 --dry-run
kia charge limit 80
kia charge limit 80 90
kia spot
kia spot --hours 4 --by 07:00
kia schedule
kia schedule charge 22:00 06:00
kia schedule charge off
kia schedule heat 07:30 23 --days mon,tue,wed,thu,fri --defrost
kia schedule heat off --slot 1
```

`charge` requests live charging status by default; use `kia charge --cached`
to read the cached status without waking the car. A single limit applies to both AC and DC.
With two limits the order is AC then DC. Starting and stopping charging
does not rewrite the limits or schedule. A missing cable reading does not
block either request. When Kia Connect does not report live charging power directly,
`kiad` estimates power from the observed charging rate (adjusted for AC charger
efficiency) once enough SoC progress is observed, and displays remaining time to
the target limit.

`kia spot` fetches public 15-minute Finnish spot electricity prices (VAT included)
from `api.porssisahko.net` without waking the car or touching Kia Connect.
Use `--hours` (default 4), `--by HH:MM` (Helsinki deadline) and `--kw` (default 3.6)
to preview the cheapest contiguous charging window and cost estimate.

`kia charge cheap` schedules the car's off-peak charging window (exclusive mode,
requiring `kia pin`) for the cheapest contiguous spot window within the next 24 hours
or before `--by HH:MM`. Without `--hours`, it reads the car's battery percentage and
AC charge limit (`--cached` skips waking the car) and estimates grid charging hours
at `--kw` (default 3.6 kW at 90% AC efficiency on the 64 kWh battery). Pass `--dry-run`
to preview the chosen window and estimated cost without writing to the car.

`kia auto` manages 24/7 spot-price bracket auto-charging in `kiad` (for a host
that stays awake and online). Save the home geofence first while parked at home
(`kia auto home`, default 200 m radius) and enable with `kia auto on` (`kia auto off`
disables). Default price brackets cap charging at 80% (`<=3 snt: 80%`, `<=6 snt: 70%`,
`<=10 snt: 50%`, `<=15 snt: 30%`; higher prices stop charging). Customize thresholds
with `kia auto brackets 3:80 6:70 10:50 15:30` and preview the current decision with
`kia auto check --dry-run`. Explicit `kia charge start` or `kia charge stop` sets a
manual override until the session ends or the car leaves home. When enabled,
`kia status` and `kia charge` show the live auto-charging decision and next qualifying
price slot, and live status checks wake `kiad`'s auto-charge loop immediately when an
action is needed.

Schedules require a PIN. `kia schedule` requests live settings by default;
use `kia schedule --cached` to read the cache instead. Times use the vehicle clock. Charging windows are
exclusive by default. Add `--prefer` to allow charging outside the window.
Climate schedules specify departure time, defaulting to daily and slot 1.
Use `--slot 2` for the other departure. The library encodes 17 to 27 °C
for departures. The combined endpoint writes both departures and charging
settings together. The CLI loads current settings first. The library fills
unreported settings with defaults. Check `kia schedule` after an update.

## Terminal map

```sh
kia location
kia location --zoom 17
kia location --cached
kia location --vehicle
kia location --json
```

The diamond marks the last position. North is up. Use zoom 14 to 18
(default 16). The scale assumes a typical terminal cell twice as high as
it is wide. A larger zoom number shows a smaller area. Use `--plain`
for coordinates alone or `--color` to force a map when piping. With
`NO_COLOR=1` the interactive map uses monochrome symbols.

By default the CLI requests GPS directly from the car. This may wake it.
If the fix is missing or more than two minutes old, the CLI warns and
shows the newest available position. The map shows the age of the GPS
fix. Large stores and shopping centres appear as landmarks where available.

Use `--cached` to skip the live request and compare the parking report
with the GPS point in vehicle status. Use `--vehicle` for the latter alone.
In JSON, `updated` and `position_updated` both refer to the GPS fix.
Only a recent direct fix sets `fresh` to true. A fallback from a live
request includes a `warning` field.

Rendering uses local [Shortbread](https://shortbread-tiles.org/) vector
tiles in the `kia-map` Podman volume. The installer fetches the
[Helsinki extract](https://download.bbbike.org/osm/bbbike/Helsinki/) once.
Run `./maps.sh helsinki --refresh` to update it or `./maps.sh finland`
to add [national coverage](https://download.geofabrik.de/europe/finland/)
(about 1.8 GB). Outside coverage the CLI prints coordinates. The map
provider never receives the vehicle coordinates. Map data ©
[OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under the Open Database License.

See [the EU response review](../RESPONSES.md) for what the trip records,
GPS data and auxiliary fields can tell us.

## Parking history

The EU trip records reviewed here contain no endpoints. The server polls
the cached parking endpoint every five minutes and backs off to an hour
between attempts on errors. The collector never requests live GPS.
`kia server` shows the last successful poll, independent of the age of
the GPS fix. Suspending the computer or ending the desktop session leaves
gaps. A poll after waking can only recover the latest available point.

SQLite stores observations in the private `kia-parking-data` Podman volume.
Each successful poll removes observations older than 90 days. The volume
persists across service restarts and upgrades. Daily `kia trips` requests
match the same vehicle's observations on the server. Monthly summaries
and trip reports without history remain available.

The matcher interprets trip times in the EU adapter's timezone. It looks
for a parking observation within ten minutes before departure with a fix
no more than a day old. Arrival requires a GPS timestamp within two minutes
of departure plus the reported trip duration. These are estimates. Cached
data can lag, short stops can be missed and some trips will have no match.
The CLI shows coordinates with an `Estimated` label and `?` for a missing
endpoint. JSON includes `start_position` and `end_position` when available.

## Other remote operations

| Commands | Purpose |
| --- | --- |
| `kia status` | Read vehicle status, locks, openings, heaters and warnings |
| `kia location` | Request GPS and show the car on a map |
| `kia trips`, `kia trips YYYY-MM-DD`, `kia trips YYYY-MM` | Read today, a day or a month |
| `kia lock`, `kia unlock` | Control the doors |
| `kia lights`, `kia horn` | Flash hazards or flash with horn |
| `kia valet on`, `kia valet off` | Toggle valet mode |
| `kia navigate LAT LON "Name"` | Send a destination |

Lights, horn, valet mode, navigation and schedules use the PIN.
Append `--dry-run` to any control to preview it offline. Coordinates and
destination names supplied as arguments may appear in shell history.



## Server and keyring

`kia server` reports the latest successful parking poll, consecutive failures,
time until the next poll and data retention in days. Use `kia server --json`
for scripts. `kia setup` and `kia pin` run on the server host and restart
the service after saving the credentials.

The launcher reads the keyring once and passes credentials over stdin.
A short-lived access grant is reused in the container's temporary filesystem.
The image, database and command arguments contain no login credentials.
Use `systemctl --user stop kiad.service` before clearing the account with
`secret-tool clear service kia-connect application kia-cli`. Disable the
unit too if it should stay off after the next login.

## Client connection

By default the client connects to `$XDG_RUNTIME_DIR/kiad/api.sock` inside
a private directory. Access to this socket allows car controls. No TCP
port is published. For a remote server, forward its socket over a trusted
SSH connection and point `KIA_SOCKET` at the private local socket. For
example, after starting the service on that host, substitute its actual
runtime path for the example below.

```sh
ssh -N -L "$XDG_RUNTIME_DIR/kia-remote.sock:/run/user/1000/kiad/api.sock" user@server
# In another terminal
KIA_SOCKET="$XDG_RUNTIME_DIR/kia-remote.sock" kia server
```

The client never falls back to a direct Kia connection. It sends one
newline-terminated JSON request per socket connection, for example
`{"version":1,"argv":["status"]}`. The server validates commands and returns
`code` and optional `data`, `warning` and `error` fields. Client dimensions
and color preferences are optional. The client sets a 30-second deadline
for starting queued requests. A failed connection after sending a
command leaves its outcome unknown. Check the car before retrying.



## Development

The build uses the `kia-pip` volume. Unit tests run without networking and
exercise the real EU request serializer against a fake HTTP transport.
To update dependencies, edit `requirements.in`, regenerate the hash lock,
review the changes and rerun the installer.

```sh
podman build --target builder -t localhost/kia-builder .
podman run --rm -v "$PWD:/src:Z" -v kia-uv:/root/.cache/uv localhost/kia-builder \
    uv pip compile --generate-hashes -o requirements.txt requirements.in
./install.sh
```
