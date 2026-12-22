/// Analysis parameters. Same names and values as `tremorlab/analysis/constants.py`; a test
/// compares the two. The thresholds are engineering placeholders, not clinical cut-offs.
public enum C {
    public static let fs = 100.0
    public static let gapFactor = 3.0
    public static let gapGuardS = 0.1

    public static let courseWindowS = 3.0
    public static let courseStepS = 1.0
    public static let courseMinValid = 0.8

    public static let accHpHz = 0.5
    public static let bandLoHz = 1.0
    public static let bandHiHz = 20.0
    public static let filterOrder = 4

    public static let welchSegS = 2.0
    public static let welchOverlap = 0.5
    public static let tremorBand = (3.0, 12.0)
    public static let peakRatioHalfwidthHz = 1.0
    public static let dyskBand = (1.0, 3.0)
    public static let dyskWindowS = 5.0

    public static let tremorMinGyroRmsDps = 2.0
    public static let tremorMinPeakSnrDb = 10.0

    public static let intraopLeadInS = 1.0
    public static let intraopMinTrialS = 5.0
    public static let intraopMinValidPct = 80.0
    public static let intraopMoveBand = (0.5, 2.5)
    public static let intraopMoveRmsDps = 15.0
    /// Cut points used by Hemm et al. 2016, doi:10.3389/fnhum.2016.00577
    public static let intraopReductionCuts = [50.0, 75.0]

    public static let tapLowpassHz = 10.0
    public static let tapMinDistanceS = 0.08
    public static let tapProminenceFraction = 0.3
    public static let haltFactor = 2.0

    /// Everything above by its Python name, for the test.
    static let table: [String: [Double]] = [
        "FS": [fs], "GAP_FACTOR": [gapFactor], "GAP_GUARD_S": [gapGuardS],
        "COURSE_WINDOW_S": [courseWindowS], "COURSE_STEP_S": [courseStepS],
        "COURSE_MIN_VALID": [courseMinValid], "ACC_HP_HZ": [accHpHz],
        "BAND_LO_HZ": [bandLoHz], "BAND_HI_HZ": [bandHiHz],
        "FILTER_ORDER": [Double(filterOrder)], "WELCH_SEG_S": [welchSegS],
        "WELCH_OVERLAP": [welchOverlap], "TREMOR_BAND": [tremorBand.0, tremorBand.1],
        "PEAK_RATIO_HALFWIDTH_HZ": [peakRatioHalfwidthHz],
        "DYSK_BAND": [dyskBand.0, dyskBand.1], "DYSK_WINDOW_S": [dyskWindowS],
        "TREMOR_MIN_GYRO_RMS_DPS": [tremorMinGyroRmsDps],
        "TREMOR_MIN_PEAK_SNR_DB": [tremorMinPeakSnrDb],
        "INTRAOP_LEAD_IN_S": [intraopLeadInS], "INTRAOP_MIN_TRIAL_S": [intraopMinTrialS],
        "INTRAOP_MIN_VALID_PCT": [intraopMinValidPct],
        "INTRAOP_MOVE_BAND": [intraopMoveBand.0, intraopMoveBand.1],
        "INTRAOP_MOVE_RMS_DPS": [intraopMoveRmsDps],
        "INTRAOP_REDUCTION_CUTS": intraopReductionCuts,
        "TAP_LOWPASS_HZ": [tapLowpassHz], "TAP_MIN_DISTANCE_S": [tapMinDistanceS],
        "TAP_PROMINENCE_FRACTION": [tapProminenceFraction], "HALT_FACTOR": [haltFactor],
    ]
}
