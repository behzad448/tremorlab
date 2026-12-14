"""Analysis parameters and clinical thresholds.

PLACEHOLDERS. These values are engineering defaults chosen so the code runs on synthetic
data. They cite nothing on purpose. Set them from your own reference data before using any
flag or threshold clinically.
"""

FS = 100.0  # analysis sampling rate (Hz)
GAP_FACTOR = 3.0  # gap > 3 nominal periods is flagged

# filtering
ACC_HP_HZ = 0.5
BAND_LO_HZ = 1.0
BAND_HI_HZ = 20.0
FILTER_ORDER = 4

# spectral
WELCH_SEG_S = 2.0
WELCH_OVERLAP = 0.5
TREMOR_BAND = (3.0, 12.0)
PEAK_RATIO_HALFWIDTH_HZ = 1.0
ORTHO_BAND = (13.0, 18.0)
DYSK_BAND = (1.0, 3.0)
DYSK_WINDOW_S = 5.0

# flags (placeholders)
TREMOR_MIN_GYRO_RMS_DPS = 2.0  # below this a peak is not reported as tremor
ORTHO_MIN_COHERENCE = 0.6
REEMERGENT_THRESHOLD_FRACTION = 0.5  # of rest-task envelope median
REEMERGENT_MAX_S = 30.0

# bradykinesia
TAP_LOWPASS_HZ = 10.0
TAP_MIN_DISTANCE_S = 0.08
TAP_PROMINENCE_FRACTION = 0.3  # of the 95th percentile of the principal-axis signal
HALT_FACTOR = 2.0  # interval > 2 x median is a halt

# gait
SWING_MIN_DPS = 50.0
SWING_MIN_DISTANCE_S = 0.6
TURN_RATE_DPS = 45.0
TURN_MIN_S = 0.5
