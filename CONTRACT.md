## 0.4.128 Independent recordings for Enhanced Radar captions

Only a primary, recurring, zero-audio configuration may use Enhanced
Radar captions as search hints. Never request its audio in this mode.
Require a single tagged, complete exact callsign, a resolved public
frequency and facility, and a duration no longer than 20 seconds.
Preserve transcript retention, attribution and budget accounting. No
provider identifiers, secret links or audio are added to the index.

For these hints only, allow a Broadcastify archive interval from 42
seconds before the caption through 30 seconds after, clipped to the
authorized time window. Check the duration and at most four candidate
recordings independently. A targeted match needs the exact callsign
and the same instruction. M requires one verified recording. Keep
ordinary live listening independent. The private review grants below
still apply. Never infer who spoke.

The optional Airframes live scanner can use the same hints within its
existing permissions and receiver, age, leg and speech limits. If a
recording already has a transcript, its sole tag and instruction must
also agree. Both speech passes must agree with the reference. A real
recording always supplies the sound. Do not synthesize missing words.

## 0.4.126 Matching Atlanta calls and replay captions

Live handoffs can also come from exact spoken calls or approved routine
uplinks on the same leg. Treat them as short-lived search hints only.
Never infer aircraft settings, clearances or speaker identity. For the
optional uncaptioned Airframes path, require the additional per-leg
airframes-transcribe.json opt-in, active receiver, matching facility and
channel, bounded single recording and shared speech budget. Require two
exact callsign passes before live playback and agreement on the target
before following another switch. No raw Airframes audio, archive links
or AI transcripts from this path persist in Flight Wall.

The optional Airframes search follows the exact leg even outside Atlanta.
Use only the relevant endpoint of a live flight for local ground or tower
searches. A bare channel must resolve to one live ground or tower service
at that endpoint. Without a frequency, check one covered channel for the
requested role per poll. Never substitute another channel for an explicit
frequency. Broadcastify requests remain limited to Atlanta.

For cross-provider caption lookup, only a single tagged, untruncated
Airframes caption on the same operating track with an exact callsign and
an approved Atlanta facility, role and
frequency can guide a live scan or a private M lookup. The live reader
uses existing poll slots. A targeted archive lookup spans at most one
minute, respects the delay and requires one overlapping transmission.
Independently transcribe the Broadcastify recording without sending a
flight number or reference text. Require the exact callsign and matching
instruction before adding a targeted result. Independent Broadcastify
scanning continues when no caption is available. Neither source identifies
an individual speaker. No LiveATC or Enhanced Radar retrieval is added.

M is explicit and metered. Require a focused private review, a single
matching planned leg in both Broadcastify grants and the Airframes grant,
a retained track and an unexpired local caption. Recheck before spending
and before accepting a result. Never use the historical grant for live
capture or request historical Airframes audio. Only the existing marker
fields survive. Enter and V can request one AI caption per verified digest
per visit within the leg allowance. Loss of caption access alone must not
block separately verified playback. No audio or new transcript on disk.

## 0.4.125 Radio call replay

A deliberate V from Radio Only allows sequential, metered archive
lookups for the selected flight, starting with the selected call.
Require the same private review and listening grants, the displayed
track, focus and current display lease. Cancel on loss of permission.
Stop on an unsuccessful output or archive failure. Keep all audio in
memory only during review. No automatic archive fetch from an ordinary
replay. Live capture reserves a small share of its existing per-leg
poll and clip ceilings for granted bookmarks. Allow delayed surface
checks inside the existing age, geography and cost limits.
A missing Airframes recording can be tried once more during the same
eligible live flight. No Airframes recording is saved.
Only an aggregate bookmark count joins the owner's existing recap.
LiveATC opens on explicit tap in an external browser with a fixed
airport code and no referrer. No automated retrieval or recording.

## 0.4.124 Family hours

An explicit all scope in the private camera-rotation.json exception
restores otherwise eligible cards on family afternoons. The old two-key
shape remains camera-only. Keep family pages eligible and allow static
host cards past their usual timer only inside the covered window. Respect
the local return date even on pause. This exception confers no new
presence, custody, permission, freshness or feature state.

## 0.4.123 Camera visits

A deliberate C press or paired Show on TV request can visit the camera
list during family focus. Skip it on automatic laps. An explicit visit
ends on leaving the card. Recheck ordinary privacy and feed eligibility.
Only the awake display may consume the latest eight-second paired request.
Keep clips and timestamps off Companion. A private camera-rotation.json
can restore ordinary camera rotation for up to 31 days, start inclusive,
resume exclusive by board date. Never change custody or presence.

## 0.4.122 On-demand radio and illustrated motion

The TV-only Radio Only page requires broadcastify-review.json and
broadcastify-listen.json in the private directory, both schema 2
rotation grants with the same time zone, opaque leg and start. Review
is a separate local opt-in. It never starts live listening. It allows
later on-demand play within the 30-day track retention period, only
for a matching retained operating track. Neither a schedule change nor
an automatic highlight can issue a review request. Keep the two most
recent matched tracks, at most 24 calls each, in radio-bookmarks.json.
Each entry binds the track and planned leg to an approved channel,
second and SHA-256 of the matched bytes. Filter expired entries on read
and drop them on subsequent writes. No media, URL or transcript goes
in this file. Every press must revalidate permissions and use the same
poll and clip budgets. Results must match the original source and hash.
No Airframes audio is archived or replayed by this feature.

flight-uplinks.json is an independent schema 2 grant for whole routine
incoming lines and the coded header of a matched H1 aircraft report.
These appear transiently only on the private live display. No arbitrary
dispatch text, history payload, new provider, waking or tracking rights.
A parsed handoff or a recent ground track may change scan priority on
the approved ATL channels. Leave the callsign matcher in charge. Count
each archive scan against the existing limit. Late or interrupted clips
can be retried without relaxing grants. Keep observed tracks separate
from visual motion. The Batocera heartbeat guard may raise powersave
temporarily for a visible 3D scene and restores what it changed.

## 0.4.121 Radio recognition and replay timing

An unresolved Atlanta call can get one additional transcription of
the same download, without the speech filter and with spoken numbers.
No target goes to either prompt. Skip conflicting calls, service failures
and revoked grants. Reserve both passes under the same leg counter.
Alternate passes stop at two thirds of the existing seconds allowance.
Replay must allow for the HDMI probe, wake sound, speech and drain.
If the chapter has too little time left, keep the clip for a later visit.

## 0.4.120 Delayed radio calls

Atlanta group archives use a three-minute window ending 610 seconds ago.
Start only when the full window falls within the authorized local day
and preflight bounds. Only a successful live read advances the live
cursor. Keep the existing request limits, deduplication, callsign
filter and 15-minute age limit.

## 0.4.119 Find Buzz and return highlights

The optional owner-only flight-highlights.json uses rotation grant schema 2.
It authorizes indexing existing observations for the bound operating legs
and same-day playback only. It cannot wake the board, change tracking,
request audio, authorize uplink text or enable live radio. Existing early
legs retain their separate permissions. Broadcastify replay still needs a
matching live grant, an exact callsign and an unexpired clip in memory.
Changing either replay grant invalidates queued audio.

The native F shortcut only selects an eligible slot. A paired browser can
queue that same action for up to eight seconds on an awake board. Only
the next authenticated awake native display poll can consume the tap.
Return only the availability flag to the paired family page. Do not add
flight history, radio clips or identifiers to the shortcut payload.

## 0.4.118 Mixed-source morning highlights

Index only recent VDL2 seconds verified in the matched Airframes feed for
the eligible leg. Ignore Q0 link tests, duplicate seconds and reports
seen only on ADSB.lol. Keep the limit of 999 timestamps per leg and the
same-day, gate-in and grant checks. Read the existing in-memory samples
without a provider request or any new field in the live display response.

## 0.4.117 Family album sound and duplicate uploads

Use 100% clip volume on the first visible turn of each new manual album
video for new albums. Preserve legacy preferences until changed and leave
pre-upgrade clips silent in first-play mode. Pause within a turn keeps its
sound. A later turn, including a continuation, is silent. Journal membership
survives midnight and a normal restart. Never raise the system mixer.
Treat an inconclusive comparison as a distinct upload. Compare private
TV copies locally, recheck matches on commit, and keep signatures, frames
and audio out of responses and logs. Do not change temporary shares,
security playback or the separate family message player.

## 0.4.115 Early operating legs

The optional local early-tracking.json uses the same owner-only schema 2
and exact leg bindings as rotation-wake.json. A wake grant by itself never
changes billing. For approved pre-09:00 local departures, allow quiet-hour
operating lookups from 60 minutes before scheduled departure up to an hour
after planned arrival. Keep the fresh roster check, two-away pause, and both
spending ceilings. Passenger, nearby and watch requests gain no exception.
Space routine matched status refreshes outside the final hour at least
four minutes apart. Leave active approach and rollout cadence unchanged.

The private early-replay-index.json back-references up to two completed
legs of existing history on the same local date and records activity
timestamps. It contains no audio, transcript or message body. The TV
checks for newly completed legs in addition to prepared daily reels.
Live animation preempts playback. No schedule is promoted to a live fix.

Exceptions to earlier live-only behavior apply only with the new opt-in.
An exact, routine, whole Airframes uplink can appear on the TV transiently
for a validated leg. Exclude arbitrary dispatch text and personal details.
Never put an excerpt in replay, local logs or maintenance status.
The TV can keep up to eight confirmed Broadcastify clips in RAM until
played during a matching chapter, revoked, restarted or the local date
changes. Require both current grants. Never replay Airframes audio.
Atlanta archive checks use existing live poll slots and the existing
record budget. Re-reading overlapping records can still be billable.

## 0.4.114 Private daily reel and receiver diagnostics

The optional owner-only day-reel.json holds one local ISO day and at most
six short-lived sets of replay samples and activity seconds. Only prepare
these for completed legs. Source timestamps can be archive reception times.
Never include message bodies, provider credentials or person identifiers.
The display uses the same privacy and card gates as Past Flights, with a
separate deck key. Live scenes preempt it. It never initiates tracking,
grants permission to listen, or modifies the two-flight history.

The receiver writes aggregate outcomes for up to twelve opaque grants
to broadcastify-results.json. HDMI completion measures the output process,
not TV volume or who spoke. flightaware-last-limit.json records the final
daily reservation time, not a provider error or invoice.
Broadcastify audio uses a speech-band filter and gpt-4o-transcribe
with an English aviation prompt. The prompt contains no expected flight
number, airline or itinerary. The exact match runs locally. Regular
companion voice requests keep their existing transcription model.

## 0.4.112 Rotation listening and scheduled board wake

Airframes and Broadcastify retain separate opt-ins. Their existing private
files also accept schema 2, an IANA timezone and a legs dictionary of up to
32 exact SHA-256 leg bindings with integer Unix departure seconds as values.
Require both the scheduled instant and digest to match and the current
local day to equal the departure day. Keep the original one-day formats.
No geographic expansion of Broadcastify or changes to provider caps.

Use a separate owner-only rotation-wake.json in the same schema for early
starts. The time window permits a full status check. Only a fresh matching
operating roster can wake the display, from 60 minutes before departure to
ordinary morning wake or three hours past start, whichever comes first.
Preserve the manual W shortcut, display privacy and overnight payment gates.

## 0.4.110 Private Atlanta listener

The local TV process reads three owner-only regular files from its private
data directory. Use mode 0600 inside the mode 0700 directory. Never package
them, send them to the browser or upload them as release assets.

- `broadcastify-calls.key` is a JSON object with `api_key`, `key_id` and
  `app_id` for an approved [Broadcastify Calls client](https://support.broadcastify.com/hc/en-us/articles/50488286518427-Broadcastify-Calls-Client-API).
- `openai.key` is the existing private transcription key. Only short radio
  samples go to OpenAI. The local matcher never prompts with a flight number.
- `broadcastify-listen.json` has exactly `schema` set to 1, `timezone` set
  to an IANA zone, `operating_day` in YYYY-MM-DD and `legs` set to one to
  twelve digests from `broadcastify_radio.leg_id`. Each is lowercase SHA-256
  of `DALnumber|origin|destination|start` with no leading zeros on the
  number, uppercase IATA airports and the roster start in whole Unix seconds.
  A changed roster start requires renewed authorization. The local day
  must match both the clock and the departure. No grant means no requests.

Require a verified live operating scene in the active deck. History,
guest, demo, sleep, loss of focus and sharing suppress listening. Only the
matching focused live scene may play a clip. Atlanta channels are selected
by phase and proximity. They do not indicate which radio the pilot tuned.
No audio enters a replay, API response or log. Up to eight captioned
matches wait in RAM, eligible for under 15 minutes. Discard on leg change.
The private usage file counts up to 700 live queries, 900 candidate clips
and 3,600 rounded audio seconds per leg across restarts. The provider's
monthly dollar limit is managed separately. Never raise it automatically.

## 0.4.109 Operating flight reports

Use fresh operating roster context and the existing private Airframes
connection. Limit airport and route requests to a single eligible leg,
respect disabled cards, reject ambiguous or cancelled matches and never
use a radio receiver as evidence of aircraft position. An unavailable
directory is unknown. A zero requires explicit live feed counts.
Keep reduced coverage, verified D-ATIS fields and planned paths in RAM.
Only send a coverage label, verified bulletin letter and revision to the
TV. Keep reports out of maintenance status, Alexa and public endpoints.
The paired owner may see a milestone recap drawn from existing history.
Coverage email is user-initiated in the local mail client. No recipients,
itineraries, recordings or automatic sends are added.

## 0.4.108 Direct listening during the operating animation

Audio from Airframes is off by default. Only the focused local live scene
may request one recent call for a verified Delta operating flight. Require
an owner-installed private day grant, current authorization, a fresh leg
and an unambiguous receiver, frequency, time, single callsign and full
transcript match. Skip uncertain results, expired grants, demo, guests,
deadheads, history, taxi replay and previews. Reserve shared API capacity
for tracking and captions before archive metadata. Never send the API key
to audio storage. Use a bounded in-memory buffer, only the local default
HDMI sink and a fresh display acknowledgement before starting speech.
Stop on exit or loss of eligibility. Never persist, log, forward or include
audio or signed links in status, replay, exports or releases.

## 0.4.107 Regional airport pairs and message priority

The private Airframes key plus nearby enrichment opt-in enables a single
region request at most every 90 seconds during eligible viewing. Send a
whole-degree region only. Exclude the private pin and target identifiers.
Reserve shared quota for operating flights. Keep positions on ADSB.lol.
Match exact hex plus a callsign or verified registration, require active
airborne status and a compatible observed position, and suppress incomplete
or ambiguous pairs. Expire positions at 120 seconds and regional evidence at
300 seconds. Keep only matched metadata in RAM. Never infer a filed plan.

Use the existing metered fallback only on unresolved inner candidates.
The outer group must never trigger a FlightAware purchase. Show the sources
of visible pairs, including Airframes.io and its community of feeders at
https://airframes.io. For the same operating leg prefer Airframes when
protocol, allowed label and UTC second agree. Preserve other ADSB.lol
reports independently. No recording or streaming changes.

An explicit local nearby budget above $2 and up to $5 may use at most
half the total monthly FlightAware budget. Settings up to $2 keep their
20% share. Never increase the total, reset usage, change the daily cap or
consume the final operating reserve. Store larger values as a private
extension with a zero legacy allowance so older releases can still start.

## 0.4.106 Yesterday’s dinner and radio captions

Only paired family browsers can answer for the previous board-local date.
Bind the prompt to the uncancelled selected main, independently of the menu
currently open. Preserve the original dinner display interval. Draft plans,
desserts, expired-on-arrival writes and ambiguous records cannot start a
reminder. Preserve at most eight date slots in the private personal store
on write, from yesterday through the next six days. Use canonical food
names from the selected recipe, never a regenerated menu or inferred sides.

Both cooking decisions and any leftover declaration require an explicit
answer. The first complete answer wins for the household. An identical
retry is harmless. Keep the original meal date on estimates and protect
newer purchases, active lists and today’s cooking. Never reselect dinner,
email the recipe, update shopping or call a model for a check-in. Whole
dishes use dated opaque cooking receipts that prior pantry readers accept.

Accept an Airframes result only in the same uninterrupted operating session.
Keep only validated public channel codes with the existing private captions.
The channel describes where a call was heard and cannot establish what the
pilot tuned. Catch up for up to 15 minutes on the live card. Never infer
an audio recording ID from a transcript ID. Keep signed URLs out of storage.

## 0.4.105 Airframes captions and data link

Only an owner-installed private airframes.key enables these two additional
read-only requests. Never ask for credentials on the TV, through the
companion or in chat. A configured Airframes key takes precedence over
Enhanced Radar, including bad keys, outages and throttling. No automated
likes, stream capture, stored audio URLs or audio files from Airframes.

Only exact operating callsign matches may reach the TV, tagged with the
correct source and no inferred speaker role. Cache recent radio captions
only inside the local replay store. The independent message query discards
message bodies immediately. Merge only validated activity metadata in
memory after matching the active operating window, callsign and aircraft.
Recheck lease and source eligibility after network I/O. Data from
[Airframes.io and its community of feeders](https://airframes.io).

## 0.4.104 Local operating replay and optional radio

The TV reads private operating-replay.json directly. Never serve replay
points, transcripts, audio, quotas or keys via status, Alexa, companion or
maintenance routes. Only record matched operating scenes. An hour of gate
artwork alone cannot displace a completed recording. The TV lists at most two
tracks. Expire tracks after 30 days and radio after 28 days. Keep provider
material out of backups. Reject replay in guest mode, demo, a backend outage
or with hidden flight, Buzz or scene cards. Replay never mutates live feeds,
freshness, timers, reminders, family presence, or the active operating leg.

Radio requires independent local credentials, express opt-in and permission
for this use, provider attribution and an eligible operating leg. Exact
callsign is a flight match, never identification of a speaker. A confirmed
airborne phase can continue radio during position gaps but cannot generate
new positions. The one-flight test locks to one provider leg before its first
query. Keep the lock and usage totals across restarts and month changes.
Never spend on playback. No automated Airframes recording or rebroadcast.

## 0.4.103 Illustrated turnaround and Nearby cadence

From 0.4.113, an eligible animated predeparture scene holds from 60 minutes
before estimated OUT (scheduled OUT fallback). With motion disabled only
the final five minutes hold. Keep existing taxi lookup windows, replay priority, arrival
expiry and actual OOOI requirements. Show the tug moving the aircraft only
after actual OUT, for at most 35 seconds from receipt within the first 125
seconds, yielding to observed positions. The gate scene is an illustration,
with no inferred airport position, loading status or passenger counts.

Use only the current, continuous, matched ADSB.lol surface trace for a
possible Atlanta listening channel. No gate, replay, ambiguous crossing
or stale hint. It is never a clearance, handoff or operational assignment.
The manual companion action opens a fixed external airport directory only
on a tap, without a referrer, flight identifiers, keys or audio ingestion.

## 0.4.102 Icon tray

Derive each icon's topic from the final eligible slots in display order.
Include repeated pages and manual navigation as appropriate. Keep topic
codes local to the GUI. Never send identifiers, titles or hidden categories
to the footer. Update the white cursor immediately, including during wipes.
Keep the ring, ticker bounds, fixed LED pitch and motion preference intact.
The icon strip and Settings legend artwork use display resolution after
the LED pass. Leave the main layout at 512 x 256. Use identical row geometry
for keyboard and D-pad jumps, LED fallback tiles and the TV overlay. Keep
clip selection on Camera Highlights. Group the news with local events and
the family schedule with meals, even with extra album turns.

Keep up to 28 visible cards separate. Above 28, show one counted icon per
adjacent run of the same known topic, except for the selected run, which
always opens in order. Unknown topics remain separate. Apply grouping after
eligibility filtering. Never change the actual rotation or card durations.
Use the widest expansion to reserve a stable ticker width across the lap.
Rebuild counts on deck changes and clear them with the icon overlay.

## 0.4.98 Held flight views and Companion

Space holds the card selection. Continue checking scene eligibility,
observations, timestamps, and radio expiry. An older packet expiring
cannot hide a newer match. Keep motion preferences and the ground replay
controls independent of this selection. Use airport-specific presentation
meshes only as artwork. An illustrative gate set cannot supply a position.

Only the owner's paired, same-origin Companion may request one configured
desktop wake. No network target may be supplied by a browser or voice.
The optional local desktop-wake.json is private, outside releases. Store
only bounded monthly section totals in companion-layout-counts.json,
separate from voice budgets. Do not log clicks, account or device IDs,
request values, audio, pairing, wake or background polling for this review.

## 0.4.97 Airport scenery and sky

Select public, offline geography from the current fix. Never put a calendar,
rotation or private route list in an asset, change operating eligibility,
or infer a clearance from a nearby runway. A regional image cannot supply a
surface fix. Use the same observed time for the lens, inset and postcard.
Draw at most one local terrain texture and one site's structures at once.
Keep the normal board and software path independent of this GL artwork.

Retain existing source, time, distance and altitude checks for surface
weather. Separate sample conditions from observations. A cloud report
supplies coverage and optional bases, never actual visibility from the
aircraft. Use the airport as the visual reference for mountain silhouettes.

## 0.4.96 Digital radio

Require separate local opt-in, a saved ADSB.lol key, all hybrid tracking
checks and an active Delta operating leg with observed movement clocks.
Match both a normalized flight number and the current US registration or
its civil ICAO address. Reject conflicting identifiers, ambiguous legs,
positions, future events, events before movement and events 15 minutes old.
Never use a message to set flight status, ETA, clearance or aircraft position.

Consume the global stream ephemerally. Discard bodies and station data.
Limit the private display to a fixed topic vocabulary, protocol, approved
label, count and age. Recheck on paused frames. Never expose it in public,
maintenance or voice status. Keep only start times on disk, charge each
connection against the shared allowance, protect surface tracking and
honor rate limits. No new FlightAware or AI requests.

## 0.4.95 Sleep checks

Only the authenticated native display reporting sleep can request the
compact response. Omit all cards when idle. A new share and all active
calls take the full status path. Never paint an idle response. A failed
wake refresh keeps the screen black and retries on the usual cadence.
Flight-only reads use the same validated roster and current configuration
as the full calendar view. Never reuse a cached household access decision.

## 0.4.94 Idle display

Enter sleep with no active card, transition, camera player or family media.
Clear both presentation paths directly on entry and on exposure. Skip
compositing while idle and check input at 8 Hz. Keep the status heartbeat,
privacy gates, local controls, W override and new-call handling active.
Rebuild from current household context before displaying cards on wake.

## 0.4.93 Night calls

Use the effective native sleep state, including the local W override, for
the paired Companion indicator. Expire it after 15 seconds without a fresh
authenticated native display report. It cannot indicate HDMI power or
grant permission to use a microphone or camera. Only a new, valid call
on a focused private board can interrupt scheduled sleep. Do not show the
normal deck or overlays, modify the sleep schedule or queue other shares.
Keep the local Y requirement for replies. Return to the current sleep state
after hangup, timeout, lost focus, loss of access or dismissal.

Allow a dinner budget up to $10 per UTC month. Retain all earlier
reservations when changing the limit. Defaults remain disabled with zero
spend. Only the authenticated owner may change the limit in Setup.

## 0.4.92 Pantry pick

Count new, distinct positive pantry confirmations across both phones and
confirmed shopping purchases. Do not backfill from prior inventory. Keep
progress and the dated pick private. Browsing must never spend. A worker
reserves at most one ranking call per batch in the existing dinner ledger.
Only vocabulary foods, dinner preferences and public cookbook candidates
may reach the model. Accept a single candidate ID and use the matching
local photo and instructions. A model failure falls back to local ranking.
Slot three gets an independent recipe version. Reject stale selections.
Never alter a saved plan, send email or edit a shopping list on refresh.

## 0.4.91 Unanswered inventory questions

The shared pantry accepts answer pairs and an optional, disjoint set of
skipped food names under the same revision check. Unknown removes an old
estimate, never implies purchase or shortage, and defers review for two
local dates. Explicit pantry updates can supersede that delay. Keep recipe
ingredient skips and unanswered pantry questions separate.

## 0.4.90 Unpacking

The paired family browser may submit up to ten foods for review. Never
mutate inventory from transcription alone. Only accept recognized pantry
terms in the confirmed subset. Recheck the current list, matched name,
selected opaque ID and version before queueing each requested check-off.
Keep the transcript and unmatched terms out of persistent storage. Do not
send shopping-list entries to a language model or expose them to Lambda.

## 0.4.89 Pantry receipts

Home Assistant adapter 1.3.1 reports short-lived, matched shopping
completions through shopping-purchases.json. Read only with a fresh,
complete and aligned shopping snapshot, the existing opt-ins and the
paired shopping feature enabled. Keep provider identifiers out of the
exchange. Only recognized food estimates and bounded opaque deduplication
keys persist in the pantry. Listing a food overrides an on-hand estimate.
Never treat disappearance alone as a purchase, or purchases as leftovers.

## 0.4.88 Family shopping

Only paired family browsers outside guest and demo modes can view the
shared shopping endpoint. Keep the store preference, receipts and private
exchange files out of releases. Section groupings are estimates.

Home Assistant adapter 1.3.0 requires shopping-enabled plus an empty private
shopping-complete-enabled file (0600) in echo-timer-import for check-offs.
Recipe additions retain the separate recipe-add-enabled opt-in. Bind each
completion to one current item and version on a complete fresh list.
Never resolve a check-off solely by name or retry an uncertain write.
Pantry verification never queues purchases. Bind recipe email selections
to their exact day, menu generation and option. Preserve the fixed recipient.

## 0.4.87 Family messages

Paired family browsers can send voice and video messages for the shared
TV with an explicit send after recording. The server rechecks access
before publishing and keeps at most eight messages per sender. Only the
sender can list or withdraw their messages in Companion. The TV can
dismiss the visible message with D. Keep media local to private storage
and outside ordinary family albums and releases. Guest and demo boards
cannot play messages. Two-hour expiry survives restarts. Until-dismissed
messages stay in rotation until removed. Never open room capture for
message playback.

## 0.4.85 Companion camera and voice

Only a paired same-origin Companion browser may initiate a call. Bind
audio and frame uploads to the current browser, a random stream ID and
a separate per-call secret returned only at creation. Never expose that
secret in status, URLs or logs. Guest and Demo mode disable calls.
Require both a live picture and display confirmation before phone audio.

The TV may share one USB webcam and USB mic only after a fresh local Y
press for the exact caller on the focused display. Never infer acceptance
from a request, network response or key held over from another screen.
No outgoing calls, automatic answers, recording, cloud analysis or access
to security cameras. Enforce foreground, media and capture heartbeats.
Dismissal, lost focus, stale pictures and lost access end the session.
Keep all audio and pictures in bounded memory. Keep TV media exchange
separate from browser routes with native display authentication.

## 0.4.84 Family afternoons and local events

Recheck the fresh local Mom's House day and current kids interval each
frame from 14:30 inclusive to 19:00 exclusive. A conflict, transfer day,
custody trip label or stale record does not qualify. This display rule
never establishes phone presence or grants private access. Suppress host
cards, civic alerts, upcoming trip pages and camera playback during that
window. Keep family calendar pages eligible beyond the static timer.
Preserve active flight display and all ordinary feature switches.

Local Events occupies up to two stable deck slots. Rebuild from current
eligible rows. Only advance the page pair on a new pass. Back after timed
advance recalls the last page. Manual forward then back from the last
slot turns one more page. Never retain event text in the cursor.

## 0.4.83 Temporary live display power

Only a visible and focused live picture may request the temporary CPU
boost. Use it only on Batocera with acpi-cpufreq policies all starting in
powersave. Restore on dismissal, focus loss, exit, or a missing display
heartbeat. Respect subsequent policy changes. No permanent configuration
or fan writes. Screen sharing still works without power controls.

## 0.4.82 Live screen sharing

The desktop sender can start live sharing and submit size-limited JPEG
frames for its own session. It cannot read the board or upload a movie.
Only begin capture after explicit confirmation. Clip to the selected
physical monitor. Stop on lock, display changes, disconnection, timeout
or dismissal. Live capture stays off at startup and after resuming.
Limit uploads to one in flight. Never queue stale pictures. Successful
frame requests may reuse a connection after the complete body is read.
Check authorization on each frame. Release GPU resources on return to the
board and leave the ordinary LED texture and power policy alone.

## 0.4.81 Temporary TV sharing

An authenticated family browser can present one still, silent video loop or
browser-selected live surface. Each family member has an independent desktop
browser slot. The desktop sender can also push a still or stop sharing.
Keep its random secret protected by Windows DPAPI. The private data directory
contains only its SHA-256 digest in desktop-share.sha256. Do not reuse a
family session, voice or maintenance credential for this sender.

The live TV checks the current sender, Guest and Demo restrictions. Dismiss
with Escape or Stop sharing. Limit display to 30, 120 or 300 seconds or until
dismissed. End live sharing on a six-second gap in frames. Never put shares
in the family album or MCP. Only the native, loopback display with the static
credential can receive frames. Use the local MOV demuxer and an anonymous
temporary video file. Do not accept URLs, file paths or remote commands.
Fit presentations at native resolution while preserving timers and Echo alerts.
The normal LED composition, pause and rotation resume when a share ends.

## 0.4.80 Second dinner card

Keep the daily generated batch and its charges at four recipes. Append
an adjacent page of local suggestions only when the menu is eligible and
guest mode is off. Option 5 rotates shared favorites. Preserve any explicit
dessert marker. Without a star, keep the empty slot and allow option 6.
Option 6 prefers a leftover marked when cooking on the meal date or one
day earlier. Treat every suggestion as conditional, never proof of inventory.
Keep all ingredient checks and saved recipe snapshots tied to content.
Bind spoken selections to the complete dated menu, and paired selections
to the displayed choice. Reject stale picks before writing or queuing mail.
Only the paired recipe view and mail worker need full ingredients and steps.

## 0.4.79 Hybrid taxi tracking

Local opt-in requires Nearby, FlightAware, a fresh operating roster, a matched
flight, enabled detail and scene cards, and normal household access. Exclude
demo, guests, passengers, cancellations, diversions and paused tracking. Keep
all paid cadence and budget decisions independent from ADSB.lol observations.
Require a matched registration and broadcast callsign before using the aircraft
address to fetch recent history. Revalidate clock, airport, motion and phase.
Keep only the current leg in memory. Only the private TV gets its projected
points. Store aggregate airport counts and shared request timestamps privately.
Use a nonredirecting HTTPS header for the optional key. The operating flight
has priority over local traffic and both share a single rolling allowance.

Replay is available only during the existing arrival gate window. Preserve
signal gaps and distinguish the illustrated view from measured positions.
Neither runway hints nor animations are suitable for navigation.

## 0.4.78 Gate to gate and retained media

The operating animation may hold at the gate from one hour before
estimated OUT (scheduled OUT fallback). Wait for actual OUT for taxi out.
After the existing landing and rollout hold, taxi in may continue through
actual IN. Release the arrival gate 15 minutes after IN or earlier for
an imminent next leg. Only confirmed IN may outlive a fresh provider poll.
During a household, quiet-hours or budget pause, permit a labeled roster-only
illustration in the hour before scheduled OUT. Never reuse telemetry or
authorize radio or replay with this fallback. Honor known cancellations,
diversions and actual departures.
Require the same fresh roster, matched operating leg and
card eligibility at every step. Cap each taxi at one hour. Keep the faster
polling confined to approach and rollout. Illustrate ground activity without
claiming a taxi route. Show a ground fix only when matched, near the field,
no older than two minutes and at or after the relevant ground event.

Keep uploaded TV copies across later batches. Preserve each displaced phone
slot in the private family-photos directory before reusing it. Keep this
archive out of weekly imports, maintenance and releases. Stagger older
photos over successive local days. Decode HEIC in an isolated bounded
process and store only the prepared still. Reject oversized uploads and
low-space writes without evicting older videos or photos. These changes
supersede the rotation and ground-view limits below.

## 0.4.77 Follow the landing

Only the operating flight can trigger faster provider checks. The first
eligible fix must arrive on the normal schedule. Match the roster and
provider identity, observed takeoff, destination, recent position and field
elevation. While on final, target 15 s between position requests and 30 s
between status requests. Check every request against existing spending and
household policy. Rendering never issues queries. Leave the configured
interval intact. No change to nearby, watches or reservation polling.

Hold the eligible scene through approach and a bounded rollout. A reported
touchdown can support an unmarked illustration for the first 90 s if
surface data is missing. Show no borrowed approach readings. A matched
post-touchdown fix may support the rollout for up to 180 s from touchdown.
Stop holding on likely runway exit, gate-in, stale data, climb above the
threshold, lost eligibility or expiry. The geometry test only controls the
TV. Never assert clearance, taxi instructions or an actual gate time from it.
These exceptions supersede the 0.4.74 and 0.4.75 arrival rules below.

## 0.4.76 Family video and flight illustration

Keep paired uploads local. Derive ownership from the validated family session.
Apply origin, guest and session checks to uploads, removal and shared preferences.
Never ship the family-videos directory, media index, owner tokens or playback
journal. No original filenames, source metadata or playable URLs in responses.
Bound video bytes, duration and slots. Stop decoding and sound when a clip
leaves the screen. Camera highlights retain their own muted player policy.

Use matched aircraft types only. Field elevation drives the illustrative
arrival camera. Never imply runway assignment, terrain clearance or an
actual camera feed. Keep landmark art local and credit its sources.

## 0.4.75 Airport scenery, pantry estimates and private photos

The illustrated flight uses the same visibility and position checks as
0.4.74. Never add provider requests to fill a graphic. A gate label needs
a validated provider value and an unambiguous matching feature to place
a marker. Never snap a position to a gate or draw a guessed path on live
data. Charts are north up. Retain public attribution on displayed charts.
Example taxi paths belong only in explicitly synthetic offline previews.
Keep route sheets, rotation data and any calendar inputs out of releases.

Pairing, role, origin, guest and session checks apply to phone uploads
and pantry writes. The TV reads private album slots 01-100 and phone slots
101-128. Rotate the oldest device photo only when the device space fills.
Keep anonymous display counts on disk through restart, keyed by local day.
Exclude the cache, pantry and private media from archives and maintenance.

Recipe browsing is read only. A submitted batch can suggest that skipped
items are at home. Active shopping needs take precedence. Removed entries
require confirmation and must not silently turn into purchases. Cooking
and leftovers are explicit choices. Estimates age out for planning only.
Keep weekly verification and menu dates independent. The existing daily
OpenAI dinner request may include up to 36 tentative food names outside
guest mode. Exclude raw shopping lists, household records and quantities.
Keep the configured monthly limit and all existing generation gates.

## 0.4.74 Illustrated flight and one-night wake

Only insert Buzz in 3D directly after an eligible Where's Buzz? for an
operating flight with matching recent status, event and position. Recheck
before rendering, including on pause. Drop the scene on touchdown, stale
data, loss of backend, guest mode or demo. Do not query the provider again
or keep a history. Missing readings stay unknown. Only label surface
weather from a fresh matching airport observation within 15 miles and
at or below 5,000 reported feet. Never imply a live cockpit camera,
clearance, taxi path, actual gear state or flight-level weather.

Draw the illustrated scene at presentation resolution on compatible GL.
Keep LED overlays, brightness, timers, ticker and software telemetry path.
W overrides only the current local sleep interval in display memory. It
does not modify the saved schedule, phone state or provider access.

## 0.4.73 Shared cookbook and seven-day planner

Use the board's local date for three mains and one dessert. The cookbook
rotates through 80 mains and 24 desserts. Use them for future previews and
as the Companion fallback. The existing eligible daily model batch avoids
the cookbook and up to 60 recently generated titles. Keep those titles in
private dinner-recent.json. Only the model's titles and fixed cookbook names
are added to its exclusion list. Never send the planner or custom dinners.
Reject repeated normalized titles before requesting art. Do not charge for
browsing, saving or starring. Keep existing generation and TV visibility gates.

Paired devices share up to 32 favorites and independent main and dessert
plans per date from today through six days ahead in private family-planner.json.
Keep the confirmed dessert in that store. Do not replace or cancel the main.
In the original batch only an explicit marker on option four denotes dessert. Old cached
menus with four main courses keep their original behavior. Show one rotating
favorite separately from the four numbered suggestions. Prefer a dish outside
those four. Match saved recipes by content, independent of photo or position.
Only explicit dinner confirmation sets a meal and queues recipe mail. Keep
Alexa's numbered choices bound to the TV menu. The recipe bridge accepts up
to 20 reviewed ingredient indices from one verified recipe. Retain checklist
receipts at least ten days and through two days after the meal date.

## 0.4.72 Recipe shopping

With the local recipe-add opt-in, paired family devices can request an
addition by index from today's or tomorrow's exact recipe. Never accept a
raw item, account, list or recipient on this path. The local adapter checks
the single native Amazon shopping list and claims each request durably.
Verify the addition against a complete read. Never repeat a write whose
outcome is unknown. Gathering a recipe only hides its controls. Preserve
the receipt when editing resumes. Keep checklists private for three days.

In addition to explicit voice sends, a confirmed new recipe item can
schedule one automatic email of the full, current unchecked Alexa list to
the locally bound recipient. Reset the 15-minute delay on further distinct
additions. Require a verified list still containing an added item. Expire
unsent batches an hour after their due time. Keep the recipe email and the
separate Flight Wall list independent. No change to normal offline launch.

## 0.4.71 Browser lifetime and dinner previews

Each browser has an absolute 365-day lifetime from pairing. On the first
authenticated state request, extend only a valid 90-day record by 275
days, once. Never extend expired records. Renew with a fresh administrator
code for that same person and device. The last 60 days show a browser-local
reminder. No presence, Setup or voice credentials change.

Paired family browsers can preview only a numbered recipe tied to today's
or tomorrow's exact menu generation. Browsing never queues email. A confirmed
selection revalidates the date, generation and household cutoff. The family
cookbook fills missing menus without paid calls and leaves the TV and Alexa
generation and activation windows unchanged. Never expose private topics or
grant consent through the optional Lisa-only invitation.

## 0.4.69 Family itinerary, receipt and camera reliability

The family companion is an independent authenticated surface. Only an
administrator can issue a ten-minute single-use code or revoke a browser.
Keep only hashed browser credentials and expiry in private storage. Require
the configured HTTPS origin, a distinct Strict HttpOnly Secure cookie and an
explicit same-origin header for data calls. A phone may see only the short
roster projection, menu and photo mode. No inbox, health, camera, admin,
Alexa, location or maintenance credentials or tools belong on this surface.
Reject Guest mode and demo. Transcription and text interpretation cannot
perform actions. Require a confirmed structured selection from the fixed
family action list. Never persist audio or AI drafts. Keep timers and ticker
on the normal composition path, with photo eligibility rechecked each frame.

From 0.4.70 each person has an independently replaceable phone and tablet
browser. Preserve the original phone slot and cookie on upgrade. An invite,
logout, or administrative revocation affects only its selected slot. Keep
request limits shared across the existing identity and household scopes.

Use the existing two-still camera request only. Optional, consented activity
labels must come from the anonymous allowlist and expire with the clip.
Keep 48-hour browsing and full playback available beside the 24-hour reel.
The existing private guest gates still apply to urgency and reply deadlines.

Derive missing full trip days only from active, timed, recognized brief stops
with matching station-local dates, adjacent operating legs, arrival and report.
Scope derived dates to the selected calendars and board zone. Never use them
as phone observations or to infer a VPS leave time. Keep the brief text out
of the cache.

Chris's airline-wide and Breeze-only options both require explicit opt-in
and read-only Gmail consent. Breeze alone accepts only authenticated
flybreeze.com MX reservation markup. Scope each broader airline feed to
its own mailbox and passenger spellings. Keep Lisa's ticket PDF permission
separate. Bound direct Breeze text to 192 KiB total and 128 KiB per part.
Only authenticated t.allegiant.com receipts may use 224 KiB total and
192 KiB per part. Require an exact name and booking association for changes.
Treat NRSA as listed. Delta can reuse only last-scan narrow successful parses,
in memory, bound to the authorization, passenger rules, message and receipt
timestamp. Recheck the eligible headers and labels each poll.

Only fresh, matched, non-diverted and non-cancelled gate estimates may
supplement the printed schedule. Recheck nearby display activity before
requesting a paid route. Keep the session counters anonymous. Announce recipe
queue status only for a selected meal, preserving idempotency on retries.

Cached camera thumbnails and anonymous count samples seek to the detection
within the matched recording. Keep the bounded prefix fallback for uncached
thumbnails and prune aged counts even when the enabled worker has no new work.
An unreadable family photo must leave unrelated camera slots intact.

## 0.4.68 Council Watch

Read the latest council watch snapshot from local private storage. Accept
only a bounded, verified snapshot through the native CLI. Require an
official source and a dated public participation opportunity in Fort Walton
Beach, Destin, or Okaloosa County. Display one item per card in order of the
first time to weigh in. Render Central Time, and recheck deadlines and the
snapshot age before showing an alert. A successful empty snapshot clears
the card. No sample notices appear in demo and no remote write route is added.

## 0.4.67 Camera playlist starting point

Start the playlist at the currently selected clip's exact event ID, both in
the grouped highlights and full list. Append all eligible older clips in
display order, including clips hidden by grouping. Do not wrap to the newest
clip if the selection expires. V continues to play only the selected clip.

## 0.4.66 Camera playlist, anonymous counts and 48-hour cache

Keep the previous index protocols readable while activating the companion.
The current private index can list up to 400 verified Person events from
the last 48 elapsed hours. A starts or stops a newest-first playlist of those
events, B changes the list view, and V plays one event or stops playback.
Skip unavailable or expired clips and release private frames when leaving the
camera card, changing to Guest mode or losing the backend or camera index.
The 720p player reads only the selected nonce-bound private descriptor and
keeps the board and display overlays on the existing rendering paths.

The owner can enable a private local cache of validated saved clips. Preserve
the archive stream quality, cap cache size at 12 GiB, protect 12 GiB of free
disk space, serialize transfers, and expire copies by the recording time.
HomeBase recordings are independent of cache eviction. Prioritize explicit
playback over background fills. Keep cache and scratch media out of releases,
status and remote APIs. Do not pull continuous feeds into the highlights cache.

Opt-in anonymous counts use a separate $50 UTC-month reservation ledger,
with at most two metadata-stripped stills per sampled clip. Keep the existing
API key in native Flight Wall. Accept only 1, 2, 3+ or unknown, with no labels,
identity matching or links between cameras. Keep a new known headcount within
an activity sequence and fall back to event-time grouping for unknown counts.

## 0.4.64 Camera groups, card timing and verified flight changes

The local camera companion publishes the newest clip in each burst of Person
events on one camera, using a two-minute window. Keep all eligible recordings
available via A, and accept old indexes while the companion is updated.
Group by device and event time only. Keep camera media in the local playback
path. The adjustable guest/calendar hours use monotonic elapsed time in the
current Flight Wall session. Leave Home Today, news and the existing evening
preview of actual tomorrow guest movements available after expiration.
Flight Brief displays verified changes only while the matching provider status
is fresh. Optional Home Today prioritization sends closed category codes and
keeps urgent actions first. No mail subjects, contents or identities are sent.

## 0.4.63 Rolling camera events

Use a rolling 48-hour UTC interval, latest first. Five-row page navigation
keeps thumbnails and playback bound to the selected verified event. The
root-private camera-source marker can select the Home Assistant main instance
from a fixed allowlist. The default exchange remains the isolated camera
instance. Neither route grants access to arbitrary paths or remote clients.

## 0.4.62 Dinner titles and camera previews

Keep dish numbers, images, and full readable titles aligned in the four-column
dinner layout. Camera thumbnails are local and bound to the currently selected
confirmed Person event. Remove private images from the display when eligibility
changes. Run the Batocera video decoder with the host library path and continue
to limit playback to a single private file descriptor.

## 0.4.61 Camera highlights

The native GUI reads bounded, fresh snapshots for yesterday in the configured
local time zone from the private eufy pilot exchange. Only events confirmed
as Person are eligible. Unclassified station recordings stay separate. Fetch
and decode a single selected clip when asked. Hide the card and stop playback
on Guest mode, sleep, backend loss, or departure from the card. Keep camera
names, event timestamps and media out of releases and remote status routes.

## 0.4.59 Shopping footer and TV fill

Keep the ticker inside the 512×256 card footer, clear of the countdown and
rotation markers. The board and presentation layers have the same geometry
with or without shopping items. The optional Fill TV screen setting maps the
complete canvas to the display with nearest-pixel scaling. The fit and
whole-pixel settings retain their existing behavior when fill is off.

## 0.4.56 Alexa household lists and alerts

Read only the opted-in native Alexa shopping list for the local ticker.
The existing Flight Wall list keeps its own editing and storage. Email requires
a fresh, complete list, an explicit voice command and the owner-configured
recipient. Keep native items, alert labels and the destination out of public
releases and maintenance responses. The TV may retain a due alarm or reminder
until acknowledged locally. Acknowledging it changes only Flight Wall.

## 0.4.55 Echo timer mirror

The owner can separately install the local Home Assistant runtime and opt in
to the private timer mirror. The normal Ports window starts the fixed private
supervisor after its first healthy frame. The supervisor follows that window’s
lifetime. Demo, previews and the background Flight Wall service do not start it.
Read only bounded, fresh snapshots from the private exchange directory. Mirror
the next active timer reported for each Echo with its supplied label and
deadline. Keep imported timers out of Flight Wall’s stored timers, Alexa skill
and maintenance routes. Removing or expiring a sample clears its tiles. The
existing overlay size, position and Flight Wall timer completion rule apply.

## 0.4.54 base events

Read family and community announcements from the public Hurlburt Field and
Eglin Air Force Base Force Support Squadron calendars. Keep the existing
Local Events visibility rules, show source and published time and venue,
and keep city listings available. Calendar publication does not grant
installation access or establish event eligibility.

## 0.4.53 timer position

Anchor the timer overlay to the top edge of the logical board and center the
tiles as a row. The 0.4.52 viewport and timer expiry rules continue to apply.

## 0.4.52 timer overlay

Draw the centered timer group over the board at logical pixel resolution.
Timer visibility must not change the board or map viewport. Keep the existing
shopping ticker inset, presentation brightness and crisp LED treatment in both
the OpenGL and software paths. Completed timers clear at `ends_at` plus two
minutes, including paused display rotation and cached timer snapshots.

## 0.4.44 host messages and family corrections

Home Today may display coarse counts for Direct booking status, guest
messages, authorized primary-calendar matches within six hours, and Inbox
threads from locally approved exact senders. Recheck confirmed Chris Home,
Guest mode, backend availability and source expiry before drawing any count.
Keep these counts outside maintenance and voice routes. Read-only Gmail
thread metadata establishes whether a later sent reply exists. Do not use
mail bodies or outside language models for Home Today mail counts.
The unread count and latest matching date and time use that same metadata.
Keep all message subjects, senders and bodies outside the Home Today card.

Host cards require a fresh Chris Home report and stay outside voice and
maintenance message views. Treat guest text as untrusted. Use only the latest
verified inbound message for a pending thread. By default send only closed
topic and action codes for optional OpenAI selection. A separate local opt-in
can send a bounded redacted excerpt for textual summarization. Keep raw
threads, booking identifiers and contact details out of requests, diagnostics
and caches. Flight Wall never sends a reply or changes the inbox.

An owner-confirmed Kids Home correction in private data binds to one exact
date and the selected family calendar. Apply it only with fresh custody data,
outside Guest mode, and expire it at local midnight. Correct that date on the
TV without writing to Google Calendar.

## 0.4.32 household flights through gate arrival

The local-only `flightaware_household_gate_tracking_enabled` setting defaults
to false. During configured quiet hours, the exception requires a fresh Home
state from either opted-in adult for each paid request. It applies only to
the household operating flight and eligible personal reservations. Retain
Lisa’s tracking consent, guest and personal-card visibility rules for
reservations. General flight watches and nearby enrichment observe quiet
hours. Reservations and gate events never establish boarding or presence.

Keep the hard shared daily and monthly allowances. Follow a matched delayed
flight within the bounded provider-evidence window. After touchdown, fetch
status until a confirmed gate-in or another terminal result, subject to all
admission rules. Use an actual gate timestamp for AT GATE. An estimate or
landing alone cannot supply that time.

## 0.4.31 passenger-matched airline reservations

Separate, default-off Lisa settings govern airline booking mail and CWT invoice
PDFs. Her existing Delta-only consent never enables either. The mail worker
parses only supported flight confirmations and exact passenger aliases. A
reservation remains distinct from boarding, operating duty, or observed flight
position. Ticket PDFs are processed on the device for verified ticket invoices.
No attachment, original message, document text, passenger names from the mail,
or unmasked booking references belong in diagnostics or released files.
A partial agency itinerary adds verified legs without canceling unmentioned ones.

0.4.30 FAMILY TRAVEL LABEL AND SHARED PHOTOS

Project a private recurring travel label onto local dates in the ten-day
outlook. Preserve custody and existing rows. Keep household schedules and
photos out of release artefacts and ordinary status/MCP. The private shared
photo card requires working display data and Guest mode off. With the optional
always-on setting it can rotate the same approved album at any time. By
default it requires fresh opposite adult phone states. Apply those rules every rendered frame, including while
paused. Display photo pixels at presentation resolution above the crisp
logical board layer. Rotate the featured selection weekly using the local
saved photo bank.

Use the focused, paused or held TV card for five-second free polling. Bound
fast polling to 60 attempts per rolling day and shared requests to 480
unkeyed or 960 keyed. Ordinary polling uses 210 seconds unkeyed and 90
seconds keyed. Suppress Nearby on a fresh sleeping display report.
Keep prior daily reservations, provider
backoff, actual observation timestamps and the separate paid lookup rules.

Composite bundled, credited aircraft type photos above the LED layer in both
the near and surrounding lists. Match the feed's ICAO type designator. Keep
the existing fallback artwork for unsupported types. Photos work offline and
require no aircraft registration queries or paid aviation requests.

0.4.29 BATOCERA BOOT LAUNCH AND MENU PREVIEWS

Route optional boot launch through the indexed EmulationStation Ports entry
on its existing loopback interface. Wait for persistent storage, an actual
menu window and an idle frontend. Let the frontend manage preview playback
and audio through its normal Port lifecycle. Do not enable public web access,
change global audio preferences or submit another launch after an uncertain
response. Existing stable service files require independent installation checks.

0.4.28 LOCAL NEARBY ROUTE ALLOWANCE

Permit a private local nearby route limit from $0 to $2 per month. Keep the
$1 default, existing reservation history, combined monthly and daily limits,
20% nearby share, focus lease, quiet hours and both-Away policy. A fractional
allowance must allow a single $0.005 lookup without resetting the ledger.

0.4.27 NEARBY FLIGHTAWARE REQUEST FORMAT

Serialize paid nearby request bounds in whole-second UTC with trailing Z and
keep the one-page limit. Count HTTP rejection categories without recording
identities, request content, API keys or provider responses. Apply bounded
cooldowns to paid nearby requests after systemic errors. Keep exact route
verification, the free aircraft feed and existing spending reservations intact.

0.4.26 FLIGHTAWARE QUIET HOURS

An opt-in local-only switch pauses all FlightAware requests from 21:00 through
08:59 in the configured display timezone. It applies before recording usage
or starting provider I/O, including paid aircraft enrichment, watches,
personal and operating flight status/position, and commute schedules. Resume
standard polling at 09:00 subject to existing Away and budget policies. Do not
change the free aircraft feed, calendar schedules, dinner generation, lighting
or credentials for the overnight policy. Outer fallback rows remain free.

0.4.24 NEARBY ROTATION AND FLIGHTAWARE ALLOWANCE

Skip stale or unavailable Nearby Aircraft slots during automatic selection.
Keep manual access and let a manually selected or paused card wait for data.
Fresh observations, including an empty inner ring, stay eligible. Treat the
feed's existing clock and rate limits as authoritative, with no extra requests
caused by the card rotation.

The private local FlightAware setting accepts limits from $0 to $15 per
month and defaults to $5. Keep the existing monthly reservations and reset
them only at the normal UTC month boundary. The nearby route sublimit remains
at most $1. The budget counts estimated usage before provider discounts.

0.4.23 EMPTY DELTA-MAIL SEARCH RESPONSES

The bounded Delta messages-list projection includes resultSizeEstimate alongside
messages(id) and nextPageToken. A successful JSON response with zero results and
no messages array is a healthy empty sync, not a failed mailbox connection.
Do not relax generic invalid/empty HTTP-response validation, widen the search,
fetch nonexistent message IDs or change either mailbox's separate consent.
No-message results do not clear reviewed travel records or invent upcoming legs.
Keep games, private settings, paid limits and the crisp LED display unchanged.

0.4.22 STARTUP, NEARBY CONTEXT, AND LISA TRAVEL

Retry transient local startup failures for a bounded interval while handling
Escape. Do not start another Runtime because an existing service is slow.
Invalid authorization/data fails explicitly. Mark health only after rendering
the first real card. Never draw cached private cards while waiting.

The outer nearby list requires a fresh successful empty configured inner ring.
Use exact statute distances, nearest ten within thirty miles, and source-clock
freshness every frame. Repeated cached responses cannot renew observations.
Reserve community requests privately before calling, preserve limits across
restarts, honor Retry-After, and keep paid enrichment independent and bounded.
Paid nearby enrichment requires a short in-memory lease from the focused native
nearby card. Only the static administrator bearer can renew that fixed activity
route; voice, phone and MCP/OAuth tokens cannot. No settings, coordinates or
commands are accepted. Closing/leaving the card expires the lease; free ADS-B
position receipt remains independent. Keep all paid caps and cooldowns unchanged.

Lisa's travel mailbox requires separate consent and an opt-in. Import only
explicitly matching Lisa passenger rows from the supported Delta templates.
Keep her tokens/status/association salt separate from Chris's; previews stay
independent. Google Gmail read-only consent is broader than the application's
bounded Delta-email request filter. Do not imply a provider-enforced flight-only
mail scope. Never persist reservation codes, employee numbers or full messages.
Personal tracking must match number, route and schedule, preserve LISTED versus
CONFIRMED, never establish boarding/presence/duty, and share the existing paid
allowance. Guest/disabled/stale conditions are rechecked while paused.

0.4.21 ACTIVITIES AND PERSONAL DELTA LISTINGS

Today's Activities advances only after every supported current-day activity's
end plus 30 minutes. Tomorrow's Activities has its own heading, date and color.
Fresh source coverage and household display gates apply on every frame.

Delta email imports have a separate Chris-only opt-in and Gmail consent.
Read only bounded selected Delta messages; parse supported tables transiently.
Store no full bodies, parsed passenger lists, employee numbers or record locators.
Owner-entered name filters stay in private settings.
Private salted booking associations support narrowly verified replacements.
Listings remain labeled LISTED and cannot alter the operating roster, presence
or paid tracking. Unsupported formats need review rather than guessed travel.
Gmail message previews remain a separate choice.

An explicitly enabled owner VPS leave plan is calculated from an exact outbound
VPS schedule and owner-entered ground time and aircraft-arrival targets. Label
it OWNER PLAN; do not present it as a matched Buzz timestamp or a live traffic,
security, regulatory or arrival estimate. Keep report clocks and Buzz conflicts
separate. This calculation does not need or invent an inbound flight, nor does
it establish phone presence. The strict Buzz arrival/report/outbound matcher
continues to govern retained leave-home timestamps from calendar notes.

# Flight Wall implementation contract

0.4.20: Treat finite nonnegative OwnTracks accuracy as uncertainty, including
coarse fixes larger than 100 km. Drop valid expired OwnTracks observations
before stored-clock/request conflicts; preserve state, freshness and request
history. Fresh conflicts and invalid/future observations remain errors.
Accept only the verified NNNN-N addition to MiCrew rotation titles and retain
all existing note, station-time and calendar-date validation.

0.4.19: Preserve sanitized TimerError messages on the voice HTTP routes,
including timer capacity and disabled TV timers. Keep unrelated validation
failures generic. Explicitly close rejected POST requests whose bodies may
remain unread, so their connection cannot parse leftover data as a new request.

0.4.18: Keep a snack card in rotation during fresh Kids Home intervals, using
the same per-frame 17:00 cutoff as the saved dinner card. During the configured
dinner window, show an empty dinner state if tonight's meal has not been saved.
Keep tomorrow's dinner preview and saved meal visibility tied to their windows.
Private activity assignments can attribute a recognized activity to one child
without changing the source event or its time.

0.4.17: Fresh Chris Home and a matched scheduled VPS overnight can open the
remaining-leg weather preview. Keep this gate separate from commute requests.
Retain narrow leave window and boundary clocks only after matching the inbound,
outbound and report. The 45-minute home arrival estimate is schedule context.
Keep nearby ADS-B receipt independent of operating priority and preserve the
paid request budget. Use one current-leg planned map per rotation and label
the last confirmed gate arrival as a completed observation.

Timed activity visibility ends 30 minutes after the event. Preserve the Soccer
group for existing priorities and display the validated game or practice
subtype. Keep personal Delta reservations local, separate from crew duty, and
subject to guest and freshness gates. Calendar copies cannot establish
confirmation, cancellation or actual travel.

Verify the existing GUI identity and foreground state before reporting focus
success. Limit launch recovery to a verified Flight Wall session. Stop its
foreground guard when the display closes. Validate storage and desktop
readiness before autostart and preserve the original pinned recovery helper.

0.4.15: Drain authenticated OwnTracks queue entries that cannot update presence:
valid expired/older observations, supported irrelevant telemetry and well-formed
non-Home region transitions. Acknowledge with the OwnTracks empty array without
writing observations, request history or coordinates or renewing freshness.
Retain strict authentication, malformed/future checks, fresh conflicting-timestamp
checks and disabled-presence rejection. Valid expired OwnTracks reports drain
before conflict or request-history checks. Accept finite nonnegative location
accuracy without clamping it; overlapping Home uncertainty remains Unknown.
Non-OwnTracks presence calls keep strict errors.
Do not silently accept encrypted locations that this receiver cannot decode.

0.4.14: Keep the crisp board presentation. Meal images join the same bounded
presentation layers as maps, with brightness and timer/ticker insets applied.
Recheck household/card visibility every frame before attaching photos. Custom
meal images reserve the existing allowance before a request and persist only
against the exact date, dish and sides. Selecting a saved recipe retains its
existing email deduplication. A manual meal does not invent or email a recipe.

Card duration overrides affect only named display groups. Pausing and the
45-second reading hold suspend the current slot clock while eligibility keeps
refreshing. The progress ring uses that effective slot duration. Detailed trip
weather requires fresh Chris Home and tomorrow's first travel day, with TAF
coverage and temporary/probability periods distinguished. Commute plans use
dated, exact VPS/ATL schedule candidates and the first timed roster report.
Require a later viable backup; never equate a planned commute with boarding,
seat availability or operating duty. Bounded schedule lookups share the existing
FlightAware budget and reserve each report/selection/day batch before calling.
All radar scopes use fixed public NOAA viewports; the private
home crosshair is drawn locally only on frames with verified geometry.

Buzz gone reflects explicit source trip dates, owner-entered date spans or
known timed duty days, including partial travel days and VPS stops. It never
establishes observed presence. The focus CLI accepts no caller-supplied PID,
window or command. It validates one GUI and its live launcher before raising it.
Stable launcher changes are a separate verified deployment step. The pinned
original recovery helper is preserved.

0.4.13: Flight Brief is sourced from the currently matched operating leg.
Show roster times as planned, FlightAware clocks as observed or estimated,
FAA notices as airport-level advisories and METAR conditions as observations.
Revalidate provider freshness and leg identity when rendering, including during
pause. Gate and runway events bound taxi phases without inferring surface
movement. Keep the exact opted-in Buzz leave-home time separate from departure
and keep its conflict warning even when an owner-selected policy supplies a time.
Guest mode hides the brief, and the optional OpenAI ordering sees only category
codes. It cannot add rows or move safety and conflict rows down. The private
ledger reserves at most four small requests per UTC day before making any calls.
The family agenda labels concurrent active and next-start events locally.

0.4.12: Compose the original 512 x 256 card directly into its final TV
viewport, with the same whole-pixel LED treatment as the shopping and timer
strips. OpenGL and software present the same composed pixels. Remove the
programmable LED shader, glow, and smoothing before presentation. Continue
to accept saved Glow values for compatibility with older installations.
Private agenda preferences can expand initials and assign unnamed activities
to a configured child. Explicit precedence can suppress a defaulted activity
when a preferred, named activity appears on the same local day. This affects
display only. Nearby AeroAPI lookup can also use a verified U.S. registration
under the existing budget and live identity checks.

0.4.11: The family outlook shows ten calendar days of custody. Today's
Activities is a separate slot from the same selected family calendar.
Activity labels are derived locally from approved aliases, with only
labels, optional configured names, and times retained. Guest mode,
staleness, and backend outages suppress activity details on each frame.
Leave-time conflicts stay on the relevant flight or airport visit cards.
At zero Glow, both renderers draw crisp LED dots and dark gaps directly
at the presentation size. The geographic and radar inset stays clear.

0.4.9 published/verified/active: shorten Alexa dinner help and accept "set dinner card" as a
meal-entry prompt. Do not change invocation, scoped credentials, save timing,
the optional sides/ready-time dialogue or dinner visibility. This companion
accepts menu-option phrasing through the existing date/generation-bound selector;
accept either a validated number or a uniquely normalized current title. Do not
guess an ambiguous, unavailable or stale meal selection. Numeric commands remain
compatible with 0.4.8; title selection needs the matching 0.4.9 backend. Display
rendering is unchanged; cloud deployment does not activate the native executable.
The matching Lambda/model are deployed; the owner's normal Ports relaunch
activated native 0.4.9 and health passed. The update preserved existing private
settings/credentials, wrappers and the original pinned recovery. First real
daily meal generation and physical selection remain separate checks.

0.4.8 published/verified/active: display-only card flags never enable feeds, private consent or
custody overrides. Apply them before priority interleaving and on every frame,
including high-resolution image attachments and Home card summaries. Empty
owner-selected decks fall back Home. Radius controls use statute miles; broad
maps use declared bundled low-detail geography instead of inventing streets.
Radar fetches only the selected fixed public scope; never send the Home pin.
Exact NOAA WMS times or painted UTC image clocks describe observations; frame
delays describe playback only. Hash-bind bounded sanitized loops and fail
closed on changed scope, stale source, demo, provider disablement or outage.
Dinner tomorrow previews use the current board-local afternoon display window
without rewriting the saved meal date or extending expiry for ready estimates.
Optional details must not make core personal.json unreadable by prior releases.
The matching Alexa adapter/model uses optional follow-ups and normal reprompts;
it cannot promise idle listening for minutes or access native Alexa lists.
Signed native gates and independent artifact verification passed. Normal Ports
activation preserved existing settings/private files, stable wrappers and the
original pinned recovery. The matching Lambda/model are deployed; simulator
follow-ups and cancellation passed without changing core meals. The owner
confirmed physical Echo launch/help and paused radar animation. A real richer
dinner save and the first eligible paid meal generation remain separate field
checks. Meal generation has its own opt-in and local feature cap;
it does not link ChatGPT projects or enable Lisa inspiration/private cards.


0.4.7 published/verified/active: operating focus must not infer phone presence or airborne
state from a calendar. Geographic zoom uses only a fresh, exactly associated
provider position; no synthetic aircraft motion. All paid requests share the
existing monthly/daily ledger; optional nearby route enrichment has a stricter
subcap and yields to operating-flight polls. Unknown or stale data fails closed.
Trip METAR/TAF, public-airport NWS, fixed national NOAA radar and FAA delay feeds
have separate local opt-ins, source clocks and freshness bounds. DEMO remains
offline. Never ship private weather/radar/provider caches. Only geographic/radar
insets render above logical resolution; both display paths preserve brightness
and timer/ticker bounds. Safe Ports metadata registration preserves unrelated
gamelist bytes and original media backups. No Alexa companion change is needed.
The owner confirmed hover artwork/video and performed normal Ports activation.
Health, private files/credentials/config, stable wrappers and pinned recovery
verified before applying the separately approved preferences. Real operating
positions and new context-card field checks remain separate.

Prior 0.4.6 activation record: published, verified and active after the owner reopened Ports. Strict-host-key
SSH verified healthy 0.4.6, no pending/startup-health flags, all original private
files/config values, protected credentials, stable wrappers and pinned 0.3.0
recovery. One allowed Google ephemeral refresh and one exact-default added config
field were accepted. The owner reports that left/right navigation works in both
directions on the physical TV; the input device type and transition appearance
remain unverified. The release contains no credential. AeroAPI account/key
onboarding and real-provider verification are separate private setup steps.

Left/right navigation operates on the current eligible deck,
wrapping in either direction; settings retain directional adjustment behavior.
Short retro reveals must never extend card privacy or visibility. Discard old
frames on eligibility/config/backend changes, and keep timers/ticker fresh
outside card effects. A removed/private card must disappear immediately.
Weather distinguishes provider-issued time from successful retrieval time.
Missing daytime temperature data is not replaced with an invented high.

Target: Batocera v42 x86_64 HP ProDesk Ryzen 2400GE, 1080p HDMI. Native pygame + optional OpenGL LED postprocessing, logical 512x256. No emulator shader assumption. Python 3.12 development, frozen Linux build. Config/state separate from versioned app. App launcher in Ports. Offline demo works without credentials, with visible DEMO labels. FC View via read-only Google OAuth; no user secrets included in distribution.

Shared data conventions (plain JSON dictionaries):

0.4.5 candidate: GUI-local eligible-deck count/index, AM/PM presentation,
automatic900second weather cadence and source-native summary icons. Provider
operating status stays separate from calendar times and ages every frame.
Exact matched provider-event baselines only; tracking-ended is not confirmed
airline cancellation. Paid operating/watch requests share a durable local$5
nominal-fee monthly cap plus existing daily limit. Provider key/enablement,
monthly limit and usage ledger remain local/private; no paid provider is
connected by this release. See RELEASE-0.4.5.txt for rate expiry/account limits.

0.4.4 published/active integration: the logical board remains512x256. Only nearby
geographic pixels may be presented at TV resolution after the LED pass,
following the same timer/ticker content bounds and brightness in both paths.
The native GUI reads its own saved point locally; never add that point to
display/status/MCP JSON. Bundled regional OSM data is public and ODbL-licensed.
Optional Buzz leave-note parsing retains only timestamp anchors/options from
the explicitly selected secondary source. An exact VPS inbound/report/outbound
match is mandatory. A chosen leave time is separate from scheduled departure;
conflicting notes retain a warning. Dinner's per-frame snack cutoff is17:00
in the configured household zone, within its existing end-exclusive window.

- config keys: `calendar_name` (FC View), `calendar_id` (empty), `airline` (empty until selected), `demo` (true until Google setup), `timezone` (UTC), `rotation_seconds` (15), `logical_width` (512), `logical_height` (256), `brightness` (0.7), `glow` (0), `dot_gap` (0.22), `led_effect` (true), `show_deadheads` (true), `takeover_hours` (18), `sleep_start` (23:00), `sleep_end` (06:00), `sleep_enabled` (false), `nearby_enabled` (false), `flightaware_enabled` (false), `flightaware_poll_seconds` (120), `updates_enabled` (false), `update_manifest_url` (empty), `update_public_key` (empty), `update_interval_minutes` (15), `public_url` (empty), `control_port` (8765).
- Each flight: `id`, `number` (string, may have airline prefix), `origin` and `destination` (IATA codes), `start` and `end` (RFC3339 with offset), `deadhead` (bool), optional `report` RFC3339, `source` calendar name. Do not pass crew/raw private descriptions to renderer or public logs.
- Snapshot: `flights` list, `last_sync` RFC3339 or null, `error` sanitized string or null, `source` string, `demo` bool. All dates timezone-aware.
- Renderer state: snapshot plus `now` RFC3339, `view` (`details`, `map`, `schedule`, `nearby`), optional `live` (position details explicitly from real provider; never fabricate a live marker). `render_frame(state, config, size=(512,256)) -> PIL.Image.Image RGB`. `selected_flight` supplied by app or renderer selects upcoming/in-progress flight. Output must label scheduled interpolation as schedule estimate, not live. Offline map geometry bundled.
- Root owns app.py, config.py, main.py, pyproject/requirements, integration, tests and packaging finalization. No agent should modify another agent's files without messaging.
- Default data root: `/userdata/system/configs/flightwall` on Batocera, override `FLIGHTWALL_DATA_DIR`. Install root `/userdata/roms/ports/.data/flightwall`; versioned releases under `releases/<version>`, root `current` symlink, updater stages `pending` for next safe launch. Stable launcher/config kept outside releases.
- Remote endpoint on 127.0.0.1:8765, MCP + OAuth protected endpoints; network exposure only explicitly configured via HTTPS proxy such as Tailscale Serve/Funnel. No arbitrary shell/exec tool. Remote operations via callbacks from main app: status, validated settings updates, calendar refresh, update check. Service may run outside GUI for schedule caching/updater.
- Historical baseline VERSION 0.4.2 is published and independently signature/inventory verified, with Linux/native gates passed. It is active on the owner's Batocera with startup/private-data/recovery preservation verified, and the owner confirmed the cleaner map. Explicitly approved NWS and ADSB.lol connections returned a fresh forecast and a valid empty aircraft response respectively; The owner confirmed the weather card; live storage/API timer expiry passed without cancellation. Visual TV-strip expiry remains unconfirmed. Reliable physical Echo invocation remains unresolved. Development, native-release and physical-device checks remain separately identified in docs/VALIDATION.txt.

Household cards (v0.2.0): PersonalStore persists appointments/dinner in a private
JSON file outside releases, independent of read-only Google. Each card has id,
kind, title, start/end/display_start/display_end RFC3339, timezone, source.
Appointment visible local midnight through end; default duration60minutes.
Dinner visible14:30â€“19:00 for its local date. End is exclusive. Runtime status
includes currently visible personal_items. TV inserts one personal view into
the usual rotation and cycles the selected card on each visit. Real household
cards stay real while flights may still be in demo mode. Config personal_enabled
controls display, alexa_enabled is local-only and defaults false.

Alexa custom skill runs via AWS Lambda with configured SkillID and a dedicated
voice-only token. Public HTTPS proxy required. Voice credential can create/cancel
cards and obtain only timezone/default windows; it cannot read the flight roster,
Google credentials or normal control APIs. Request IDs provide retry deduplication.
No actual Amazon/AWS account is configured by the build environment.

Household integration (v0.3.0): HouseholdCalendars owns verified per-profile
read-only calendar roles and exact custody intervals. Runtime.display_status
contains only currently eligible cards; Runtime.status is maintenance/MCP and
strips Lisa messages, private artwork and health cards. GUI uses the dedicated
static-admin /api/v1/display route and build_rotation individual slots. Recheck
privacy/expiry on every frame, including paused views and backend outages.

Household context uses explicit fresh Home/Away for each adult plus custody
Home/Away. Never infer presence from flights, Google sign-in or missing phone
reports. Lisa private requires LisaHOME ChrisAWAY kidsAWAY and explicit enabled
consent. Guest mode hides all messages plus Lisa private cards. Flight focus
uses actual non-demo flight windows independently of presence: default60s
flight views interleaved with15s regular views, from60min before to60min after.

PresenceStore accepts OwnTracks HTTP Basic or per-person bearer credentials,
retains state only, and expires to Unknown. Notifications use independent
per-profile credentials. MessageFeeds requests approved snippets only, never
attachments/full mail bodies, and enforces Chris rental/lawyer restrictions.
SourceContent retains chosen design/artwork cards and dated PubMed/ClinicalTrials
metadata. Health is not AI-generated. Optional OpenAI design generation sends
only configured interests with store:false and a local daily cap.

The authenticated /setup wizard owns scoped Google Web OAuth + PKCE, separate
Gmail consent, CSRF-protected browser sessions and individual phone pairing.
Desktop CLI OAuth remains available. Credentials, consent, household caches,
images and API keys stay in private DATA outside versioned releases. Exact
home addresses and real calendar IDs must never ship in artifacts.

Version 0.4.0 integration:

- Display remains 512x256 with aspect-fit default and optional integer scaling.
  Timers use a centered top strip, shopping a right-to-left bottom ticker.
  Both animate the full content inset without bypassing per-frame privacy.
  Stored scheduling zones remain intact; all TV times use config.timezone.
- Outside flight focus, trip_summary/trip_map appear only within the configured
  flight_preview_days (default 5). They show the next five calendar days of
  upcoming legs, explicitly dated; no inferred rotation identifier. Three-leg
  legend pages preserve every leg. Demo still shows its labeled flight views.
  Without a near trip, home and eligible household views lead the rotation.
- Custody outlook uses ten local calendar days, exact parsed Mom/Dad intervals,
  local-midnight DST boundaries, and Unknown for conflicts/gaps/stale sync.
  VPS/PNS/ECP visit cards are roster highlights, never presence observations.
  Only an immediate matching operating outbound establishes a VPS duration;
  an intervening deadhead breaks that inference.
- timers.json, flight-watches.json, shopping/ and phone-invites/ belong in DATA.
  Voice routes explicitly allow timers, Flight Wall shopping-list actions and
  creation of public airline/date watches. They never expose private calendars,
  mail, credentials or arbitrary settings. Clearing the list requires consent.
- Public watches share the operating-feed paid request budget and yield to
  operating requests. Disabled/unconfigured/ambiguous/stale results are labeled
  honestly. No provider connection is implied by saving a watch request.
- Shopping alerts require explicit Lisa opt-in, a paired fresh report, verified
  store fences and configured SMS sender. At most one send attempt is reserved
  per America/Chicago day across all stores; uncertain sends are not retried.
  No coordinate history or real contacts ship. Generic maintenance status gets
  only shopping count/visibility; TV and voice list routes have explicit access.
- Lisa invitations use one-time expiring fragment tokens, hashes on disk and a
  separate session/CSRF. Lisa alone consents to phone pairing. Invite sessions
  cannot access admin settings, Chris's state, private cards, or mail. Pairing
  does not imply a verified phone report; background reliability needs a real
  locked-phone outing. No SMS, private cards or Gmail consent is implied.

Version 0.4.1 dinner adapter:
- Today and tomorrow use distinct intents with literal-day phrases and one
  SearchQuery Meal slot. Resolve the calendar day in current board timezone;
  never combine a phrase slot with a Date slot in the same sample utterance.
- Read back the actual saved meal/day briefly. Retain hidden/expired-window and
  uncertain-write warnings, original retry IDs and same-date replacement.
- Recognition/routing is external to the handler and must be checked on real
  devices. Do not claim that model changes fix Alexa's native-announcement route.

Version 0.4.2 integration:
- Completed timers are visible only while now < ends_at + five minutes. Running
  deadlines are unchanged. TimerStore reads and renderer frames both enforce the
  cutoff, including backend outages; retry snapshots never recreate old timers.
- Trip map removes route-number plates/connector strokes. Date colors, airport
  codes, paged date/city-pair legends and honest overflow remain. Trip eligibility
  and scheduled-versus-live claims do not change. flight_preview_days controls
  the elapsed-day lead-in, not the five-calendar-day preview span. Custody keeps
  ten local days and conservative Unknown/mixed-day rules with a larger heading.
- Optional weather_enabled defaults false. Separate weather_latitude/longitude
  default null and are local-only: no remote setter/schema or public config.
  A coarse point may be chosen; the query point is disclosed to NWS. WeatherFeed
  polls independently of calendar/control work, never during DEMO. status is
  coordinate-free and non-networking; weather.json stays in private DATA.
- One weather card joins the normal rotation without weakening flight priority.
  Today/tomorrow use config.timezone. Before 08:00, overnight means the remaining
  current night; otherwise it means the coming 18:00-08:00 window, shortened to
  the remaining hours after 18:00. Boundaries honor DST. A fresh rain mention or
  peak hourly precipitation chance >=20% means rain possible. Only complete,
  fresh coverage can mean low chance; gaps/nulls/overlap/stale data never imply
  dry weather. Recheck forecast age/window/date every frame.
- nearby_radius_miles defaults null, preserving nearby_radius_nm. A non-null
  0.1-250 statute-mile value overrides that legacy radius. ADSB.lol receives the
  private home query point. Exact horizontal-radius filtering retains at most
  forty nearest positions excluding explicit ground reports, aged 0-120 seconds
  from provider snapshot time minus seen_pos. Unknown altitude stays unknown. No extrapolation, guessed routes or inferred airports.
  Optional tail/type are only reported values. Recheck freshness each frame.
- A completed nearby query must match current enablement, pin and radius before
  display. Admin TV state retains aircraft positions and home-relative vectors;
  maintenance status removes absolute aircraft coordinates when those vectors
  are present. Raw home/weather pins never appear in public status or releases.
- The 0.4.2 native gate passed original 0.3.0 -> 0.4.2 and original
  0.3.0 -> published 0.4.1 -> 0.4.2, including failed-start rollback to 0.4.1.
  Keep the original pinned 0.3.0 helper, trusted key, version floor, all private
  fixtures and the full tested-source/frozen-bundle/signature binding intact.

Version 0.4.10 integration:
- Family Agenda emphasizes today's timed activities and shows the following six
  days. Household activity matches are a local, allowlisted projection. Planned
  home and away windows use eligible roster legs and are not phone presence.
- Nearby maps show detailed local or regional geography at supported zooms.
  The map bypasses the LED shader in both renderers but follows display
  brightness and insets. Verified nearby routes prefer IATA, with ICAO as a
  fallback. Route freshness, matching, and spend limits are unchanged.
- A selected generated meal reuses its saved picture; the TV alone receives
  the picture for a visible dinner. Owner-only recipe mail settings live in
  recipe-mail.json. The voice token cannot read recipes or specify addresses.
  SMTP is asynchronous, reserves before submitting, and never retries an
  uncertain attempt automatically. No mail is sent when unconfigured.
- Optional boot service uses the stable Ports launcher once per boot; it
  does not bypass staged activation, rollback, or the existing GUI lock.

## Private agenda and reservation changes (0.4.33)

### Home and Host Briefing (0.4.39–0.4.40)

Optional headlines and municipal public events carry their source and date.
Guest operations uses a separate owner-provisioned read-only Hospitable
credential. Existing installs keep counts until locally opted into details.
Detailed private display rows may contain provider-supplied guest names,
listing labels and booking platforms. Keep contact data, message bodies, door
codes, booking identifiers and credentials out of the card payload. Keep
all rental details out of persistent storage, logs, MCP, Alexa and releases.
A fresh Chris Home report or an unexpired, explicit local Chris check-in and
Guest mode off are required on every TV frame for the host cards. The local
check-in applies only to the Home and Host Briefing TV deck. It does not renew
phone presence or grant voice access and ends with a newer phone observation.
The optional unknown-location fallback serves public headlines and Local Events
only. It runs from 5 p.m. to 11 a.m. by default and can be set to run all day.
Confirmed Away or known travel suppresses it. Headlines use a six-hour edition
and retain publisher times. Events retain only public dates, times and venues.
Old rental dates must not carry over at local midnight. A temporary private
counts snapshot expires without a refresh. The dedicated voice read route
returns source-attributed public headlines and bounded numeric counts only.

### Visit Activity (0.4.36)

An opt-in profile in the private data directory matches explicitly confirmed,
one-off visits on Chris’s existing read-only primary calendar. The TV can show
one preparation idea on the preceding local date while Chris is freshly Home
and guest mode is off. A calendar error, stale snapshot, disabled setting or
expired date removes it from the rotation, including during pause. Keep titles
and the card out of maintenance/MCP/voice responses. Suggest locally from
approved templates without exporting visit information.

Chris separately opts in to a TV-only agenda from his primary calendar for
today and the following two dates in the configured time zone. Google's
date-only task deadlines use their printed calendar dates. Undated tasks
get a three-local-date display window beginning on first eligibility.
Expiry on the TV cannot complete, remove or modify a source task.
Google Tasks requires a separate read-only grant under Chris's account.
Imported task titles stay in memory. Flight Wall
checklist items live outside releases and may be completed in owner setup.
The TV rechecks known Chris Home, Lisa Away and children Away on every frame.
Guest mode, stale observations and an unavailable backend hide the agenda.
Agenda data must stay out of maintenance status, MCP and Alexa responses.

Authenticated, unambiguous carrier or agency changes reconcile against the
traveler and exact booking leg. Unresolved changes require owner review.
Gate-tracking checkpoints contain a short-lived exact flight match and
provider clocks. Every paid request remains subject to household consent,
presence and budget. The overnight exception applies only to household flights.
