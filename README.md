# Home Assistant — Stopfinder (Transfinder) custom integration

Tracks your child's school bus as a `device_tracker`, with sensors for stop times,
GPS status, bus number, geo alerts, district announcements and the student's
profile — using the same undocumented Stopfinder API the mobile app uses.

> Reverse-engineered from observed traffic and the app bundle. No official API
> exists. Automated access may violate Stopfinder's ToS — the realistic risk is
> your account being disabled, which also breaks the app for you. This
> integration polls only inside the day's route windows (announcements get a
> wider bracket around them), and not at all outside those.

## How it works

1. **Discovery** — `GET mytransfinder.com/$xcom/getStopfinder.asp?email=…`
   returns your district's API base URL as plain text.
2. **Login** — `POST {base}/tokens` with `grantType: "password"` returns a JWT
   (`token`, used in a custom `token:` header for every REST call) plus a
   refresh token.
3. **Identity** — `GET {base}/systems/apiversions` yields `clientId`
   (`x-client-keys`) and `sfClientId`.
4. **Roster** — `GET {base}/students?dateStart&dateEnd` gives each student's
   trips, stops, bus number, `dataSourceId`, `timeZoneMinutes`, and the
   before/after padding that defines the route window.
5. **Geo alerts** — `POST {base}/GeoAlertNotifications/{subscriberId}?language=xx`
   with one `{riderId, subscriberId, tripId, dataSourceId}` entry per rider/trip
   for today, returning the latest notification for each.
6. **Announcements** — `GET {base}/announcementssent` returns district notices,
   newest first, checked inside a wider window bracketing the day's trips.
7. **Live position** — `GET {base}/gps?groupName={clientId}_{dataSourceId}_{busNumber}`
   returns `{latitude, longitude, timestamp}`. The coordinator polls this every
   10s (configurable) while a trip window is open. Outside a window the timer
   does not exist at all, so nothing is requested.

## Why REST polling and not SignalR?

The app's primary source is a SignalR hub, and `/gps` is only its fallback. An
early version of this integration did try the hub (via `pysignalr`) and got no
data; the `/gps` capture then made it unnecessary. The bundle explains what that
attempt was up against — connecting means getting *all* of the following right:

- **`wss://{base}/VehicleEventHub?stopfinderadminversion=2.0&groupName={group}`**,
  with `skipNegotiation: true` and the WebSockets transport, so there is no
  `/negotiate` POST to discover anything from. Clients that always negotiate
  cannot talk to it at all.
- **MessagePack**, not JSON (`{name: "messagepack", version: 1}`), so frames are
  binary.
- **The `opaqueToken`, not the JWT**, passed as an `access_token` query
  parameter. Using the REST token here fails auth — an easy and silent mistake.
- **`keepAliveIntervalInMilliseconds: 10000` against a
  `serverTimeoutInMilliseconds: 60000`**, so a client that does not ping gets
  dropped.
- Group membership is implicit in the query string: `VehicleEventHub` has no join
  call. (Only `RealTimeUpdateHub` exposes `Subscribe`/`Unsubscribe` invokes.)
  Server→client method is `ReceiveVehicleEvents`, payload at `data[0]`.

What it buys is **latency, not data**: the frames carry the same
`Timestamp`/`Latitude`/`Longitude` the REST endpoint returns — the app remaps the
REST response into that exact shape so both paths feed one code path — and speed
and heading are absent from the app entirely. Against that, it costs a runtime
dependency (this integration currently has none, which matters for HACS), a
persistent socket to supervise, reconnect handling, and a binary protocol to keep
working across app updates. At a 10s poll the gap is small enough that REST wins
on robustness. If sub-10s tracking or `RealTimeUpdates` ETAs ever become the
goal, the hub is the way — the details above are the map.

## Entities (per student)

- **device_tracker "Bus"** — live GPS position; available only when the latest
  fix is fresh (< 5 min old). Attributes: bus number, trip, direction, pickup /
  dropoff stop, reported-at time.
- **GPS status** — derived, using the app's own four values:
  | State | Meaning |
  |---|---|
  | `ValidGPS` | A fresh fix is in hand. |
  | `Searching` | Trip is running, waiting on the first report. |
  | `NotAvailable` | Trip is running but nothing fresh has arrived for 5 minutes. |
  | `NoVehicleAssigned` | The trip has no bus assigned, so there is nothing to track. |
  | *unknown* | Outside every trip window. |
- **Bus number** — current `busNumber`; a separate entity because substitutions
  change it. See [Vehicle substitution](#vehicle-substitution).
- **Active trip** — trip name (also encodes AM/PM and direction).
- **Last geo alert** — timestamp of the most recent geo-alert notification for
  that student, with the zone name, subject, message, trip and alert id as
  attributes. Unknown until one fires.
- **Last geo alert message** — the same alert's text as the state, for
  dashboards that want to show the words without digging into attributes.
- **Next pickup** / **Next dropoff** — timestamps for when the bus reaches *this
  student's* stop, from `pickUpTime` / `dropOffTime`, with the stop name and trip
  as attributes. These are not the same as the route window: the route may start
  at 07:21 while your stop is at 07:40. Unknown once the day's last trip has
  passed, since the roster we hold covers today only. Attributes also carry
  `scheduled_time` (the timetable), `district_adjust_minutes` (the district's
  own `adjustMinutes`) and `delayed_start_minutes`, so on a delay day the history
  shows whether the district moved the trip itself.

### Profile (diagnostic, changes once or twice a school year)

**Student**, **Grade**, **School**, **District** and **Bus stop**. These are
marked diagnostic so they sit in their own panel rather than crowding the
dashboard. "Bus stop" is the student's end of the route — the pickup on the way
to school, the dropoff on the way home — which is the one that stays put.

`District` is the API's district key cased for reading — `bartholomew` becomes
`Bartholomew` — not a marketing name: no endpoint we call returns a friendlier
one, and the only `clientName` in the app comes from message threads. A key that
already carries capitals (an acronym like `BCSC`) is left alone. This is display
only; `x-client-keys` still goes out lowercase, as the app sends it.

### Account entities (one device for the subscription, not per student)

- **Announcement** — subject of the most recent district notice, with the full
  message, sender, read/archived state and id as attributes.
- **Announcement time** — when it was sent. See [Announcements](#announcements).
- **Delayed start** (`select`) — see [Delayed start](#delayed-start).

## Delayed start

On a snow delay the district may not move the trips in the schedule this
integration reads. On the one delay observed, `adjustMinutes` stayed at 0 while
the bus ran two hours late, so the tracker watched the normal window, saw only
the bus idling in the lot, and stopped before the real run began.

**Delayed start** (none, 30 minutes … 3 hours) moves today's **to-school** trips
later by that much: the tracking window, the GPS status, *Next pickup* and the
announcement window all follow. Dismissal trips are left alone.

- It takes effect at once. A window that opened on the normal schedule closes,
  and the delayed one opens when that bus is due.
- It lapses at midnight, back to *None*. Set it on the morning of the delay
  (or from an automation that morning); one set the evening before would apply
  to that evening, not the next day.
- It does not stack on the district's own shift: if the district does set
  `adjustMinutes`, the larger of the two is used.
- It applies to every student on the account.

From an automation:

```yaml
action: select.select_option
target:
  entity_id: select.stopfinder_bartholomew_delayed_start  # yours follows your district
data:
  option: "120"
```

The schedule is also re-read through the school-day bracket (see
[Nothing is requested outside a window](#nothing-is-requested-outside-a-window)),
so a delay the district *does* publish in the schedule after midnight moves the
windows without any setting.

## Field trip bus (on demand)

A field trip runs on a bus that is not on your student's roster, so the regular
trip windows never open for it. The **Field trip bus** device tracks any bus by
number, but only while you ask it to:

- **Bus number** (`text`) — type the bus number you were given.
- **Start tracking** (`button`) — begins polling `/gps` for that bus at the same
  cadence as the regular tracker (*Seconds between position checks*). Pressing
  it again on the same number extends the auto-stop; on a new number it
  switches to that bus.
- **Stop tracking** (`button`) — stops polling. Nothing more is requested.
- **Location** (`device_tracker`) — the bus's position. Unavailable while
  stopped and until the first position arrives. While tracking, the last
  position is kept even after it goes quiet (a parked bus stops reporting), with
  `status`, `reported_at` and `fix_age_seconds` attributes saying how current
  it is.
- **Status** (`sensor`) — *Stopped*, *Searching* (started, nothing back yet),
  *Reporting*, or *No recent position* (nothing new for 5 minutes).

Safety nets so a forgotten tracker does not poll all night:

- **Auto-stop** after 10 hours by default (*Hours after Start before field trip
  tracking stops by itself*, 1–24).
- **A restart stops it.** The bus number is remembered; the running state is not.
- Editing the number while tracking does not retarget the poll until Start is
  pressed again, so a half-typed number is never requested.

The `/gps` group name is `{clientId}_{dataSourceId}_{busNumber}`; the first two
parts are the district's and are taken from your student's roster (and
remembered, so a day with an empty roster still works).

## Announcements

District-wide notices, e.g. *"233 running 20 mins late - Bus 242"*. Rare, but
they are how a bus substitution reaches you.

`GET /announcementssent` returns the subscriber's **whole history**, so a notice
from last school year is a perfectly normal response. Two consequences shape the
design:

- **Age, not presence, is what makes a notice current.** That is why
  `Announcement time` is a separate timestamp entity: an automation can gate on
  it rather than firing on whatever happens to be newest.
- **The `stopfinder_announcement` event only fires for ids not seen before**, and
  the first poll after a restart only primes that set — so last year's notice
  never replays.

```yaml
automation:
  - alias: Fresh bus announcement
    triggers:
      - trigger: event
        event_type: stopfinder_announcement
    conditions:
      # Belt and braces: ignore anything sent more than a day ago.
      - condition: template
        value_template: >
          {{ (now() - (trigger.event.data.sent_on | as_datetime)).days < 1 }}
    actions:
      - action: notify.mobile_app_your_phone  # your device's own service
        data:
          title: "{{ trigger.event.data.subject }}"
          message: "{{ trigger.event.data.message }}"
```

Event data: `entry_id`, `announcement_id`, `subject`, `message`, `sent_on`,
`sent_by`, `read`, `archived`.

Polled every 15 minutes by default, inside a window of their own that brackets
the day's trips — three hours either side by default, so a 07:21 route means
checking from 04:21 until three hours after the last trip ends. That is wide
enough to catch the morning notice that matters, and still nothing at all on a
day with no trips. See [Nothing is requested outside a
window](#nothing-is-requested-outside-a-window).

The app has no cadence to copy here: it refetches on app resume and on UI
navigation, never on a timer.

## Vehicle substitution

Dispatch can swap the bus mid-day (`vehicleSubstitutionEnabled`), and the bus
number is what the `/gps` `groupName` is built from — so a stale roster means
politely asking for the position of a bus that is no longer running the trip.

The roster is therefore re-read **every 15 minutes while a trip is running**, and
once more the moment a trip window opens, before the first group name is built.
That matches the app, which re-fetches the roster on
`interval(60 * CACHE_LIFETIME_MINUTES * 1000)` with `CACHE_LIFETIME_MINUTES = 15`
— which is exactly why the app follows the substitute bus and an
integration that refreshed only at day rollover did not.

### How a substitution is noticed

The app announces substitutions through a **message thread**, which this
integration does not read. So rather than guess at that feed, the swap is
detected from the roster itself: the last bus number seen for each trip is
remembered, and any change to it is a substitution — including the common case
where **yesterday's bus is not the one running this morning**.

That baseline is persisted on the config entry, so it survives both the day
boundary and a Home Assistant restart. A trip seen for the first time only seeds
the baseline, since there is nothing for it to have changed from, and a
no-service day leaves the baseline untouched so a Monday swap is still caught.

Two things happen on a change:

- **`stopfinder_vehicle_substitution`** is raised on the event bus.
- **A Home Assistant notification** appears, standing in for the app's own.
  Turn it off with *Raise a notification when the bus is substituted*.

The **Bus number** sensor also carries `substituted`, `previous_bus_number` and
`substituted_at` as attributes, cleared at the start of each day so
`substituted` means "substituted today".

**The held position is discarded too.** A fix from the bus that just came off the
trip is not merely stale — it is the wrong vehicle, and its timestamp is recent
enough to pass the freshness gate, so the map would otherwise show the old bus
with apparent confidence until the substitute reported for the first time.

For automations:

```yaml
automation:
  - alias: Bus substituted
    triggers:
      - trigger: event
        event_type: stopfinder_vehicle_substitution
    actions:
      - action: notify.mobile_app_your_phone  # your device's own service
        data:
          title: "Bus change for {{ trigger.event.data.student }}"
          message: >
            {{ trigger.event.data.trip }} is now bus
            {{ trigger.event.data.bus_number }}
            (was {{ trigger.event.data.previous_bus_number }}).
```

Event data: `entry_id`, `rider_id`, `student`, `trip_id`, `trip`,
`previous_bus_number`, `bus_number`, `detected_at`.

**Timing caveat.** The roster is only re-read while a trip window is open, so a
swap entered after the window opens is noticed within one refresh interval —
up to 15 minutes by default. Lowering *Minutes between schedule re-reads* to 5
narrows that at the cost of a few more requests per window.

## Geo alerts

Geo alerts are the zones you draw in the Stopfinder app ("tell me when the bus
reaches Spring Hill"). The integration reads the notifications those zones
produce — it does not create or edit the zones themselves.

Alongside the sensor, each newly seen alert raises a **`stopfinder_geo_alert`**
event, which is the better automation trigger:

```yaml
automation:
  - alias: Bus reached the neighbourhood
    triggers:
      - trigger: event
        event_type: stopfinder_geo_alert
        event_data:
          zone: Spring Hill
    actions:
      - action: notify.mobile_app_your_phone  # your device's own service
        data:
          message: "{{ trigger.event.data.message }}"
```

Event data: `entry_id`, `rider_id`, `student`, `trip_id`, `zone`, `subject`,
`message`, `alert_type`, `sent_on`, `alert_id`.

The zones themselves are not read from the API — see known gaps.

Two behaviours worth knowing:

- **The endpoint repeats itself.** `POST /GeoAlertNotifications/{subscriberId}`
  returns the *latest* alert per (rider, trip) on every call, so alerts are
  deduplicated on their id — otherwise an automation would fire once a minute
  for as long as the alert stood.
- **The first poll after a restart only primes that set.** An alert that fired
  while Home Assistant was down populates the sensor but does not raise an
  event, so a restart cannot replay yesterday's arrival.

Polled every 20s by default while a trip is running, and never otherwise.

The app's own cadence for this call is 60s
(`interval(4 * CACHE_LIFETIME_MINUTES * 1000)`, where `CACHE_LIFETIME_MINUTES` is
15), but that is only its floor: the app *also* receives geo alerts by push — its
handler builds them from `additionalData` on an incoming message — so it never
waits on the poll. Having no push available, polling faster is the only way to
narrow the gap. Expect to trail the native app by up to the poll interval; you
cannot beat push with polling.

`alertType` is passed through verbatim as an attribute rather than interpreted:
the app writes it (`false` for a push-delivered alert) but never reads it back,
so the bundle gives no basis for naming its two states.

## Upgrading to 1.0.0

**Breaking:** the GPS-status sensor no longer reports `NoSignal`. It now uses the
app's own vocabulary, so any automation matching on `NoSignal` needs updating —
`NotAvailable` is the closest equivalent. The entity, its id and its history are
unchanged; only the state strings are.

The poll interval is now a per-entry option (**Configure** on the integration
card), defaulting to 10s while a trip is running.

## Design notes

**Freshness, not presence, decides availability.** The `/gps` payload has no
status, speed, or heading field — only a position and a Unix-epoch `timestamp`.
The app calls this endpoint `getLastBusLocation` and it has no notion of whether
a route is running, so it will happily hand back a stale fix. Availability is
therefore gated on age (`GPS_STALE_AFTER_SECONDS`, 300). That is not a guess:
300s is the app's own constant, and it drops the bus from its map with the reason
*"Has not received vehicle events in 5 minutes"*.

**Poll cadence, and why it isn't 60s.** The app's REST poll of `/gps` is on a
60s timer — `interval(60000)`; in fact every REST poll in the app lands on 60s,
the geo-alert refresh included, whether written as a literal or computed — but
that is the *fallback* half of `iif(connected, signalRStream, polling)`. Normally
the app receives pushed vehicle events over its SignalR hub as they happen, which
is why its map moves more often than once a minute. Being REST-only, adopting 60s
would make the app's degraded case our normal case, so the default is **10s while
a trip is running** and nothing at all outside a window.

### Nothing is requested outside a window

Two timers, and two windows that decide what either may do.

- **The schedule tick** runs always, and is local work: it computes which trips
  are running. Three things make it reach the network — the roster refresh at
  day rollover, and, while the announcement window is open, announcements and a
  roster re-read every *Minutes between schedule re-reads* (so a delay published
  after midnight moves the trip windows before the bus runs).
- **The in-window timer** is armed only while a *trip* window is open, and
  carries `/gps` every tick plus geo alerts on their own slower clock. Disarmed,
  it is silent.

| Window | Bounds | Drives |
|---|---|---|
| Trip | `[start − beforeTrip, finish + afterTrip]` | `/gps`, geo alerts |
| Announcement | `[first start − lead, last finish + trail]` | announcements, roster re-read |
| Neither | — | nothing at all |

The announcement window is deliberately the wider of the two: a *"bus running
late"* notice goes out well before the bus is due, so confining it to the trip
windows would surface it only once it had stopped being useful. It is anchored on
the route's own start and finish, so with the default 3-hour lead a 07:21 route
starts announcement polling at **04:21**, and a day finishing at 15:12 keeps
checking until 18:12.

For the sample two-trip schedule that works out to roughly 55 announcement
requests across a school day, plus `/gps` and geo alerts only during the two
~90-minute trip windows. **On a weekend, a snow day, or overnight there are no
requests at all** — a day with no trips has no windows. Opening a window fetches
immediately rather than waiting out an interval, the way the app does with
`startWith(0)`.

Everything is tunable under **Configure**:

| Setting | Default | Range |
|---|---|---|
| Seconds between position checks | 10 | 10–300 |
| Seconds between geo alert checks | 20 | 10–300 |
| Minutes between schedule re-reads (during trips and school hours) | 15 | 5–240 |
| Raise a notification when the bus is substituted | on | on/off |
| Minutes between announcement checks | 15 | 5–1440 |
| Hours before the first trip to start checking announcements | 3 | 0–12 |
| Hours after the last trip to keep checking announcements | 3 | 0–12 |
| Seconds between schedule re-checks | 60 | 30–600 |

Set both announcement hours to 0 to confine announcements to the trip windows.
The staleness gate that decides when the tracker goes unavailable is deliberately
*not* exposed: 300s is the app's own constant, and changing it would break the
freshness contract the GPS-status sensor is built on.

**Route windows follow the app's `isTripRunning`.** The trip's own
`adjustMinutes` shifts both ends of the window first, then the student's
`beforeTrip` / `afterTrip` pad them. Times from `/students` are naive
district-local and get `timeZoneMinutes` attached (not converted); the `/gps`
`timestamp` is epoch UTC.

**Requests are deduplicated by bus.** Siblings on the same bus share one
`groupName`, so they share one request per poll — the app caches by endpoint for
the same reason.

**Entity ids key on `riderId`, never bus number,** because
`vehicleSubstitutionEnabled` means the bus can change day to day.

**Tokens.** The JWT's envelope `expiration` is .NET `DateTime.MinValue`, so the
real TTL comes from decoding the `exp` claim. Renewal uses the refresh grant
(`grantType: "refresh"`), falling back to a full re-login only if the refresh
token is rejected. The refresh token **rotates on every use**, so the newest one
is persisted to the config entry. A rejected password raises a reauth flow rather
than failing silently.

## Known gaps / TODOs

- **Multi-district parents**: `apiversions` returns an array; only the first
  client is used. The app groups the array by `sfApiUri`, comma-joins the
  `clientId`s into a single lowercased `X-Client-Keys` per host, fans out across
  distinct hosts, and merges the day-blocks by date.
- **ETA is not implemented.** `POST {base}/realtimeupdates/multiple` takes an
  array of `{clientId}_{dataSourceId}_{tripId}_{stopId}` group names and returns
  `etaInMinutes`, `etA_TimeStamp`, `planned_TimeStamp` and `onTime` per stop —
  a better automation trigger than raw coordinates. It is gated on the student's
  `enableEtaAlerts` and on the district reporting `supportedProductVersion`
  `v2.5`.
- **Scan events are not implemented.** `GET {base}/action/scannedrecords/current?date=`
  exposes actual scan-on / scan-off records, i.e. whether the child boarded.
- **Geo alert zones are read-only here.** The notifications are surfaced, but the
  zones themselves are managed in the app; `/geoalerts` (GET/POST/DELETE),
  `/geoalerts/unique` and `/geoalertsettings/mapsettings/` would be needed to
  create or edit them from Home Assistant.
- **Speed / heading** are genuinely absent — not just from `/gps`, but from the
  app, whose only `heading` handling is for the phone's own location arrow.
- **Server-side version gating exists.** The app sends
  `X-StopfinderApp-Version: 3.1.0` (still 3.1.0 as of app build 3.1.5) and the
  server can force an upgrade, nulling the token. If Transfinder raises the
  minimum, this integration will start failing auth until `APP_VERSION` is bumped.
- **Push device registration**: the login/refresh response's `lastDeviceId` is
  what the app keys push re-registration on, not session eviction — so signing in
  here should not sign your phone out, but it may make the phone re-register its
  push device. This integration uses its own random `deviceId` and keeps it
  stable across reauth.

## Install

Copy `custom_components/stopfinder` into your Home Assistant
`config/custom_components/` directory, or add this repo to HACS:

1. HACS → three-dot menu → **Custom repositories**.
2. Add `https://github.com/ThinkerVerse/ha-stopfinder`, category **Integration**.
3. Install **Stopfinder**, then restart Home Assistant.
4. Settings → Devices & Services → **Add Integration** → Stopfinder, and sign in
   with your Stopfinder email and password.

**Configure** on the integration card exposes the position-check interval
(default 10s, range 10-300s), which applies only while a trip window is open.

The manifest must end up at exactly
`config/custom_components/stopfinder/manifest.json`. Dropping the whole repo
folder in nests it one level too deep, and the only symptom is the frontend
saying *"Config flow could not be loaded: Invalid handler specified."* — which is
the generic message for any import-time failure.

## Tests

```bash
pip install pytest aiohttp
python3 -m pytest tests/ -q
```

The suite covers roster, `/gps`, geo-alert and announcement parsing, route-window maths
(including `adjustMinutes`), the derived GPS-status matrix, request
deduplication, geo-alert priming and event dedupe, the guarantee that nothing is
polled outside a trip window, and an import smoke test for the whole package.

## Scrub before publishing

Remove captured tokens, your email, subscriber/rider IDs, and home coordinates
from commits, issues, and traffic dumps. `.gitignore` already excludes `*.mitm`,
flow exports, APKs, and source maps.

### Versioning / releases

```bash
# after committing changes and bumping manifest.json "version"
git tag v1.6.0
git push origin main --tags
# then create a GitHub Release from that tag; HACS will offer it as an update
```
