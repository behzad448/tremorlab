# TremorLab for iPad

Native app (SwiftUI, iPadOS 17 or later) for WitMotion **WT9011DCL-BT50** sensors over
Bluetooth. No Mac is needed to record or to see results. The RF sensors of the Mac setup do not
work with it: they have no Bluetooth, and iPadOS gives apps no access to the USB serial receiver.

Research use. Not a medical device. The app does not read or control the stimulator.

## Install

1. On a Mac with Xcode 16 or later, open `ipad/TremorLab.xcodeproj`.
2. Xcode > Settings > Accounts: add your Apple Account.
3. Target TremorLab > Signing & Capabilities: choose your team. If Xcode refuses the bundle
   identifier, change `org.tremorlab.ipad` to one of your own.
4. Connect the iPad with a cable, trust the Mac, choose the iPad as destination, Run.
   iPadOS asks once for Developer Mode (Settings > Privacy & Security), and with a free account
   to trust the developer (Settings > General > VPN & Device Management).

With a free Apple Account the app stops opening after 7 days and must be installed again from
Xcode ([Apple's comparison](https://developer.apple.com/support/compare-memberships/)). Copy the
sessions off the iPad before deleting the app: deleting it deletes them.

## Sensors

Search on the Sensors screen, connect one at a time and label each housing with its number; the
iPad keeps the number. The app sets 100 samples per second after every connection.

How many sensors stream at full rate depends on the iPad; Apple publishes no limit. Test
with one or two sensors before buying a set. Rate and gaps of every sensor are on the screen and in
the report. The simulator needs no sensors.

## Data

`sessions/<pseudonym>/<date_time>/` in the Files app (On My iPad > TremorLab):
`samples.bin` (raw counts), `meta.json`, `events.json`, `report.html`, and `metrics.csv` or
`trials.csv`. Sessions are excluded from iCloud backups, so copy them off yourself (Share data).

On the Mac: `tremorlab import-ipad <zip or folder> --sessions sessions --analyze`. After that every
tool of the Mac version works on the session.

Recorded but not analysed on the iPad: gait, coherence between limbs, orthostatic tremor flag,
re-emergent tremor latency. Import the session for those.

## Code

- `TremorCore`: parsing, protocols, recording, analysis, reports. No Apple UI frameworks, runs on
  Linux. `swift test` compares the analysis with reference values from the Python version.
- `TremorLab`: Bluetooth and screens. `TremorLabUITests` walks through it on simulated sensors.
- `tools/ipad_export.py` writes the protocols and reference values from the Python code. Run it
  after a change to `protocols/` or to the analysis; the tests fail until then.

Not verified: real sensors, a real iPad, and recording with the screen locked.
