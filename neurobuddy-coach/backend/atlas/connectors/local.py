"""Connectors without a sign-in at a provider: files someone adds, and the phone (Apple Health, Polar H10 over Bluetooth).

They share the Provider interface, so the registry and the status page treat them like the others, but they have no
OAuth. The operations that make no sense for them are declared with the reason.
"""
from __future__ import annotations

from .base import Provider

NO_SIGN_IN = 'There is no account to sign in to: the data comes as a file.'
PHONE_PAIRING = 'The athlete pairs the phone with a code from their own page instead of a provider sign-in.'


class FileConnector(Provider):
    families = ('D',)
    waiting_for = 'A test with an original file from a real device.'
    raw_signals = ('heart rate', 'power', 'cadence', 'speed', 'position', 'altitude', 'beat intervals (FIT only, when the watch saved them)')

    def sign_in(self):
        return 'None: the data comes as a file'

    def sync_pattern(self):
        return 'On demand, when a person adds a file'

    unsupported = {'credential_refresh': NO_SIGN_IN, 'connection_test': NO_SIGN_IN,
                   'incremental_sync': 'Each file is added by a person (or arrives through the Dropbox folder).'}

    def configured(self):
        return True

    def describe(self):
        return {**super().describe(), 'env': []}

    def operations(self):
        ops = super().operations()
        ops['authorization']['how'] = 'Adding the file; the athlete can stop a data domain on their page.'
        ops['historical_sync']['how'] = 'Whatever period the files cover.'
        return ops


class Coros(FileConnector):
    id, name = 'coros', 'COROS'
    kinds = ('activity',)
    docs_url = 'https://support.coros.com/hc/en-us/articles/17085887816340'
    waiting_for = ('For automatic syncing: COROS has to accept an application for its Partner API. For files: a FIT export from a '
                   'real PACE 3, to check the device name and the fields.')
    limits = ('Works with FIT files exported from the COROS app; no automatic sync.', 'Sleep and daily health are not in activity files.',
              'The model is recognised only when the file writes the product name.')


class ActivityFile(FileConnector):
    id, name = 'activity_file', 'Activity file (FIT, TCX, GPX)'
    kinds = ('activity',)
    docs_url = 'https://developer.garmin.com/fit/protocol/'
    limits = ('GPX files give no sport totals: only the recorded points are kept.', 'TCX and GPX have no beat-to-beat intervals.')


class AccountExport(FileConnector):
    id, name = 'account_export', 'Account export (WHOOP, Oura, Fitbit, Concept2)'
    kinds = ('sleep', 'activity', 'weight', 'hrv')
    raw_signals = ()
    limits = ('Only the values the reader lists are normalized; the whole file is kept as the original.',)


class PhoneConnector(Provider):
    """Data an own phone app sends in batches (phone.py). The server side is here; the app is a source draft in mobile/ios."""
    phone = True

    def sign_in(self):
        return 'A pairing code from the athlete\'s page, then a key kept on the phone'

    def sync_pattern(self):
        return 'The phone sends batches'

    unsupported = {'credential_refresh': 'The phone key works until the athlete unpairs the phone.'}

    def configured(self):
        return True

    def describe(self):
        return {**super().describe(), 'env': []}

    def operations(self):
        ops = super().operations()
        ops['authorization']['how'] = PHONE_PAIRING
        ops['connection_test']['how'] = 'The time of the last batch from the phone.'
        return ops


class AppleHealth(PhoneConnector):
    id, name = 'applehealth', 'Apple Health'
    kinds = ('sleep', 'activity', 'weight', 'hrv')
    families = ('B', 'D')
    docs_url = 'https://developer.apple.com/documentation/healthkit'
    waiting_for = 'An Apple developer account, a build of the iOS app on a Mac, and a test on a real iPhone with an Apple Watch.'
    limits = ('Apple does not tell an app when reading a type was refused: it looks like "no data".', 'Raw ECG and PPG are not read.',
              'Background delivery cannot be tested in the simulator.', 'export.zip works today without the app.')


class PolarH10(PhoneConnector):
    id, name = 'polar_h10', 'Polar H10'
    kinds = ()
    families = ('C',)
    streams = True
    raw_signals = ('ECG 130 Hz', 'beat intervals', 'heart rate', 'acceleration')
    docs_url = 'https://github.com/polarofficial/polar-ble-sdk'
    waiting_for = 'A build of the iOS app on a Mac with the Polar BLE SDK, and a test with a real H10 strap.'
    unsupported = {**PhoneConnector.unsupported,
                   'historical_sync': 'The strap keeps one recording with one heart-rate value per second and no ECG; reading it is not coded.'}
    limits = ('Seconds lost on the Bluetooth link stay missing and are listed as gaps.', 'Tested with a SYNTHETIC stream only.')
