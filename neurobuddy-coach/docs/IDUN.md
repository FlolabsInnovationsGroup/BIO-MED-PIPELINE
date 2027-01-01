# IDUN Guardian earbuds into P02 EEG

**Off by default. Set `ATLAS_IDUN=1` on the live app only after the checks at the end.** The owner asked for the button on the test version
(2027-01-01), so it is on there. Built and tested with SYNTHETIC recordings and a simulated
IDUN server. No real IDUN account, earbuds or recording has been used.

## What the athlete does
Once: makes an API key in the IDUN Console (Account, API key; IDUN's documentation says a new key needs earbuds linked to the account), opens their Atlas, taps Connect IDUN, pastes the key. After that they only record
in IDUN's app. The Atlas looks every hour, takes each finished recording once and files it in P02. The first time it also takes the last 30 days.

## Data
- CSV with `timestamp` (seconds since 1970) and `ch1`, 250 samples a second, one channel between the ears. Becomes an EDF with the
  channel `EEG EAR`. Filed in P02 only, as "unspecified", or as sleep when IDUN marks the recording as sleep.
- Nothing is filled in or joined: a step over 0.02 s or an empty value ends a stretch. The longest complete stretch is used, at least
  30 s, and the text says how much was left out. Its rate must be within 2% of 250.
- **The unit is not confirmed.** IDUN's documentation page appears to say microvolts (search excerpts, which disagreed), and IDUN's
  published code names no unit. Values are read as microvolts. A signal that varies by less than 0.5 or passes 30,000 is refused. That
  catches volts, not every wrong scale.
- One channel gives no left, right or frontal measures.

## The key
IDUN offers no sign-in for other apps. The key opens the athlete's IDUN account, and its rights cannot be narrowed as far as we know.
It is stored encrypted, sent only to `api.idun.cloud`, never to the download link, and never put in an address, a page or a message.
Disconnecting deletes it here; the athlete also deletes it in the IDUN Console. An IDUN account can belong to one athlete only.

## Where the addresses come from
Read in IDUN's published SDKs (PyPI `idun-guardian-sdk` 0.1.26, npm `@iduntech/idun-guardian-sdk` 0.8.0). Both have a proprietary
licence, so no SDK code is used or shipped.

## Before it is switched on
1. Read IDUN's terms in full and ask IDUN whether this use is fine.
2. One real recording: columns, seconds or milliseconds, unit, rate, gaps, and how IDUN lists and names it.
3. One real key: pasted, refused after it is deleted at IDUN, and a second recording arriving by itself.
