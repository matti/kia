# e-Soul EU response review

The field names below were observed in responses from one EU e-Soul account
and in a data export from the same account. The review used read-only
requests and inspected nested fields in the original responses. No raw
vehicle data, tokens, identifiers or private coordinates are included here.

## Trip history

| Source | Scope reviewed | Fields relevant to reconstruction |
| --- | --- | --- |
| EU tripinfo | Live and exported daily and monthly records | Day, time, duration, idle time, distance, average and maximum speed, daily counts |
| Driving Insight | Filtered trip records | ID, ignition on and off times, driving distance and time, idle time, speeds, calculated odometer, energy breakdown, regeneration and tags |
| Driving Insight spreadsheets | Exported trip workbooks | Date, ignition and end time, distance, duration, energy, recuperation and tags |
| EU drvhistory | Live cumulative and recent responses | Date, period, calculated odometer and energy by motor, climate, battery management, electronics and regeneration |

The two exports overlap. Their trip counts must not be added together.
None of these trip records supplied coordinates, street addresses or
route geometry. The filtered records had zero tag entries. An ID in
Driving Insight does not establish a link to either GPS snapshot. The
results apply to the inspected responses, not every possible Kia service.

## Location sources

- A direct EU `/location` request returns `gpsDetail.coord` and a compact
  UTC `time`. In a live check, both cached sources agreed with each other
  while the direct request returned a newer point several kilometres away.
  The CLI checks the GPS timestamp even for direct responses.
- The parking response has one `gpsDetail` with `coord.lat`, `coord.lon`,
  `time`, `head`, speed and `accuracy.hdop` / `accuracy.pdop`. The two
  dilution values were zero in the sample. They cannot establish accuracy
  in metres.
- Vehicle status has a separate `Location.GeoCoord`, including altitude,
  `Location.Date`, a component timestamp, offset and speed. Its point
  and time differed from the parking response. Neither had a trip ID.
  The two points are not treated as the ends of a trip.
- The adapter reads the parking time using its EU timezone convention.
  The vehicle's compact `Date` values use UTC. All times are displayed in
  Helsinki time. The server keeps a local log of parking observations.
  Its estimates rely on timing and cannot prove a trip's endpoints.

## Fields beyond the original CLI

Vehicle status contained 136 populated leaf paths in the sample.
The combined status exposes the blower speed, 12 V battery percentage,
individual door and window states, washer and brake fluid warnings,
key battery warning and charge targets. The JSON view also exposes
`Service.ConnectedCar.RemoteControl.Available` and
`RemoteControl.SleepMode` as raw codes.

The second departure climate settings appeared under
`Green.Reservation.Departure.Climate2`, a sibling of `Schedule2`.
The pinned library reads `Schedule2.Climate`. The CLI now fills missing
fields from the alternate object before reporting or updating schedules.
An `OFF` temperature is not a numeric target.

The responses also contain `WaitingTime`, `Temperature.RangeType`,
`SequenceDetails`, `SequenceSubcode`, charger time estimates and
individual lamp warning fields. The sample does not establish a complete
mapping of these codes. In particular a zero connector fastening state
without a lock state does not establish whether the cable is unplugged.

## Vehicle profile capabilities

Read-only inspection of `GET /spa/vehicles/{id}/profile` on the 2023 EU e-Soul
(`ccuCCS2ProtocolSupport: 0`) established which remote controls are enabled:

- **Supported**: cabin climate and front defrost (`remoteAirCtrlControlOption: 1`),
  steering wheel heater (`heatingSteeringWheel: "1"`), rear window and side
  mirror heaters (`heatingRearWindow: "1"`, `heatingSideMirror: "1"`), horn and
  hazard lights (`hornLightAvailable: 1`, `lightOnlyAvailable: 1`,
  `remoteLightControlOption: 1`), valet mode (`remoteValetActOption: 1`),
  schedules (`scheduleLinkService: 1`), and navigation (`finalDestinationNoti: 1`).
- **Unsupported**: remote seat heating/ventilation (`seatHeaterVent` all zero, no
  `Cabin.Seat` block in status, and sending `seatHeaterVentCMD` returns `5031`
  `ServiceTemporaryUnavailable`), remote window control (`windowControlOption: 0`),
  and remote charge port door control (`chargePortDoorOption: 0`).
