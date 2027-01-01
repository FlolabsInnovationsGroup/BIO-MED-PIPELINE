# Muse headband straight into the athlete's Atlas

**Off by default. Do not set `ATLAS_MUSE_DIRECT=1` on any server before Muse (InteraXon) has agreed in writing.**
Muse's legal page asks for a separate agreement for commercial use and bars reverse engineering. We do not use Muse's SDK; the
connection comes from web-muse (MIT). That licence covers the code, not Muse's own terms. Read through search excerpts on
2026-12-31, not the full page, and not legal advice.

`ATLAS_MUSE_DIRECT=waiting` shows a switched-off Connect Muse button that says we are waiting for Muse. Nothing else changes: every
address of the recording page still answers 404. (The script files lie in the public `v2/` folder, as all scripts do, but no page loads them.)

## What the athlete does
Opens their Atlas, taps "Record with Muse", then Connect Muse, Record, Stop. The EEG goes into P02 by itself.

## Where it works
Chrome or Edge on Windows, Mac or Android. Not Safari, Firefox, iPhone or iPad: these have no Web Bluetooth. Muse 2 and Muse S (the
models with one Bluetooth characteristic per channel). The Muse S Athena sends data another way and is refused for now.

## Data
- 256 samples a second, TP9, AF7, AF8, TP10, the headband's raw 12-bit numbers, 0.48828125 microvolts per step.
- Packets (12 samples) are placed by the headband's own counter, never by arrival time. A lost packet stays a gap. Only the longest
  stretch that is complete on all 4 channels is used, at least 30 s, and the text says how much was lost.
- The counter must agree with the browser's clock within 5%.
- The start time is the server's, to about a second.

## When something goes wrong
| What | Then |
|---|---|
| No internet | The recording goes on, the pieces wait in the page and are sent later |
| Bluetooth lost, battery empty | The recording ends and what arrived is added |
| Tab or browser closed | What was sent is added after 30 minutes without a new piece; up to the last 5 seconds can be lost |
| Page locked again (12 hours) or link withdrawn | The same as a closed tab |

A recording that stopped early but has 30 complete seconds is still added, as a baseline or a test. If the athlete then records
again, delete the short one.

## Security
Only this page allows a script in place of the face scan's rules: scripts and requests to this site only, no camera. The rest of the
athlete's pages keep the rules they had. Pieces are checked number by number, limited to 512 KB each and 10 hours in total, kept under the athlete's own
folder (`_muse_live/`), deleted when the recording is filed, and deleted with the athlete.

## Before it is switched on
Muse's written OK, then one real Muse 2 and one Muse S: amplitude and rate against Mind Monitor, Bluetooth on Windows, Mac and Android.
