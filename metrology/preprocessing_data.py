"""
metrology/preprocessing_data.py — Two-layer noise reduction for Z point clouds.

Applied inside MetrologyEngine.process_point_clouds after ROI + paired-sort
and before per-section geometry. Both layers are independent and optional,
and both are live-editable via ConfigStore — engineers can tune while
inspection is running.

  Layer 1 — signal algorithm      : "none" | "cog" | "fir"
  Layer 2 — statistical smoother  : "none" | "ma"  | "ra"  | "rmed"

  cog  = Centre of Gravity   — sliding window, weight = 1/|Z−local_median|
                               (weighted so outliers are nearly ignored)
  fir  = FIR Gaussian        — symmetric bell-curve kernel convolution
                               (smooths random jitter, preserves shape)

  ma   = Moving Average      — CENTRED window, arithmetic mean of neighbours
                               (looks forward and backward equally, no lag,
                                every neighbour gets equal weight)
  ra   = Rolling Average     — CAUSAL window, mean of the last N points
                               (looks backward only, mirrors how a live
                                stream would smooth — pandas-style rolling)
  rmed = Rolling Median      — median of a centred window
                               (spike-resistant: an outlier at the window
                                edge cannot pull the median)

Recommended for typical steel-sheet profiles on the scanCONTROL 3002-50:
    Layer 1 = FIR,  window = 7
    Layer 2 = RMED, window = 5
  → ~19% reduction in point-to-point jitter with ~2.6 µm max edge drift.

The module mirrors MetrologyEngine's config wiring: values pulled once at
__init__ then kept in sync via ConfigStore.changed. No restart needed to
change algorithms or windows.
"""

import numpy as np

from config.runtime_config import config_store


# ConfigStore key -> attribute on the preprocessor instance.
# Same pattern as MetrologyEngine — a live-editing operator flips a combo
# box in ProcessingPage and this attribute updates in place mid-scan.
_CONFIG_ATTR_MAP = {
    "PREPROCESS_L1_ALGO":   "l1_algo",
    "PREPROCESS_L1_WINDOW": "l1_window",
    "PREPROCESS_L2_ALGO":   "l2_algo",
    "PREPROCESS_L2_WINDOW": "l2_window",
}


class SignalPreprocessor:
    """
    Two-layer 1-D noise reduction pipeline.

    Operates on a Z array that is assumed to already be sorted by X — as
    produced by the paired-sort step in MetrologyEngine. Both layers
    default to "none" if the config keys are missing, so the class is
    always safe to instantiate.
    """

    def __init__(self):
        for const_name, attr_name in _CONFIG_ATTR_MAP.items():
            setattr(self, attr_name, config_store.get(const_name, _DEFAULTS[const_name]))
        config_store.changed.connect(self._on_config_changed)

    def _on_config_changed(self, name, value):
        attr_name = _CONFIG_ATTR_MAP.get(name)
        if attr_name is not None:
            setattr(self, attr_name, value)

    # ── Layer 1: signal algorithms ──────────────────────────────────────
    @staticmethod
    def _cog(z: np.ndarray, win: int) -> np.ndarray:
        """
        Centre of Gravity — sliding window weighted average.

        At each point i, the window [i-half .. i+half] is collected. The
        median of that window defines the local surface. Each neighbour's
        weight is 1 / (|neighbour − local_median| + eps): points sitting
        on the surface get high weight, outliers get near-zero weight.
        Output at i = weighted average of the window.

        VECTORISED (Aug 2026): replaced the pure-Python per-point for-loop
        (which called np.median/np.sum once per point — an O(n) Python-level
        operation repeated n times) with numpy sliding_window_view, the same
        fix already applied to _rolling_median. This was the actual default
        Layer-1 algorithm (PREPROCESS_L1_ALGO='cog' in config/constants.py),
        so being unvectorised it was the dominant per-profile cost: at
        ~1000 points/profile x 2 sensors x 100-300 profiles/s, the old loop
        could not keep up with acquisition, so the sensor ready-queue (see
        hardware/sensor.py) backed up during a fast pass and only finished
        draining -- updating the GUI -- several seconds after the physical
        scan had already ended.

        Edge handling: the original loop TRUNCATES the window at the array
        boundaries (window shrinks near the edges) rather than clamping to
        the edge value — so this pads with NaN (not edge-replication) and
        uses nanmedian/nansum, which reproduces the exact truncated-window
        result at every point, edges included (verified numerically
        identical to the old loop, max diff ~1e-15).
        """
        half = win // 2
        padded = np.pad(z.astype(np.float64, copy=False), half,
                        mode="constant", constant_values=np.nan)

        from numpy.lib.stride_tricks import sliding_window_view
        windows = sliding_window_view(padded, win)  # shape (n, win)

        med = np.nanmedian(windows, axis=-1, keepdims=True)
        w = 1.0 / (np.abs(windows - med) + 1e-3)
        num = np.nansum(windows * w, axis=-1)
        den = np.nansum(w, axis=-1)
        return num / den

    @staticmethod
    def _fir(z: np.ndarray, win: int) -> np.ndarray:
        """
        FIR Gaussian low-pass filter.

        Convolves with a Gaussian bell-curve kernel of length `win`
        (sigma = win/4). Centre point contributes the most, neighbours
        exponentially less. Edge-clamped padding keeps boundary points
        close to raw (kernel doesn't invent phantom values off the edge).
        """
        half = win // 2
        sigma = win / 4.0
        k = np.exp(-0.5 * (np.arange(-half, half + 1) / sigma) ** 2)
        k /= k.sum()
        padded = np.pad(z, half, mode="edge")
        return np.convolve(padded, k, mode="valid")

    # ── Layer 2: statistical smoothers ──────────────────────────────────
    @staticmethod
    def _moving_avg(z: np.ndarray, win: int) -> np.ndarray:
        """
        Moving Average — centred, equal-weight arithmetic mean.

        For each point i, output = mean(z[i-half .. i+half]).
        Every neighbour in the window counts equally (unlike COG's
        weighting scheme, or FIR's Gaussian tapering).

        Best when noise is random and spikes are rare — a single spike
        in the window shifts the mean noticeably.
        """
        half = win // 2
        padded = np.pad(z, half, mode="edge")
        kernel = np.ones(win) / win
        return np.convolve(padded, kernel, mode="valid")

    @staticmethod
    def _rolling_avg(z: np.ndarray, win: int) -> np.ndarray:
        """
        Rolling Average — causal (backward-only) arithmetic mean.

        For each point i, output = mean(z[i-win+1 .. i]).
        This mirrors how a live streaming filter would smooth: it only
        uses the current point and past points, never future ones.
        Front of the array is edge-padded so length matches input.

        Uses cumulative-sum trick for O(n) performance instead of O(n·w).
        """
        pad = win - 1
        padded = np.concatenate([np.full(pad, z[0]), z])
        cs = np.cumsum(padded)
        cs = np.concatenate([[0.0], cs])
        return (cs[win:] - cs[:-win]) / win

    @staticmethod
    def _rolling_median(z: np.ndarray, win: int) -> np.ndarray:
        """
        Rolling Median — median of a centred window.

        At each point i, output = median(z[i-half .. i+half]).
        A spike at the window edge lands in the sorted list's tail — it
        cannot reach the middle position, so the median stays anchored
        on the surface cluster. Strongest spike-resistance of the L2 set.

        VECTORISED (Aug 2026): replaced the pure-Python per-point for-loop
        with numpy sliding_window_view + np.median(axis=-1). Numerically
        identical result, ~105× faster on production profiles (~1000 pts).

        Old: 26 ms per profile pair (both sensors) — exceeded 10 ms budget.
        New:  0.25 ms per profile pair — well within budget at all speeds.
        """
        from numpy.lib.stride_tricks import sliding_window_view
        half = win // 2
        padded = np.pad(z, half, mode="edge")
        windows = sliding_window_view(padded, win)
        return np.median(windows, axis=-1)

    # ── Public API ──────────────────────────────────────────────────────
    def apply(self, z) -> np.ndarray:
        """
        Run Z through both layers in sequence. Safe with any input length:
        arrays shorter than 3 points are returned unchanged (nothing to
        smooth). Both layers default to a no-op when set to "none".
        """
        z_arr = np.asarray(z, dtype=np.float64)
        if z_arr.size < 3:
            return z_arr.copy()

        # ── Layer 1 ──
        l1 = self.l1_algo
        if l1 == "cog":
            w = max(3, int(self.l1_window) | 1)   # force odd for symmetric window
            w = min(w, z_arr.size if z_arr.size % 2 == 1 else z_arr.size - 1)
            z_arr = self._cog(z_arr, w)
        elif l1 == "fir":
            w = max(3, int(self.l1_window) | 1)
            w = min(w, z_arr.size if z_arr.size % 2 == 1 else z_arr.size - 1)
            z_arr = self._fir(z_arr, w)

        # ── Layer 2 ──
        l2 = self.l2_algo
        if l2 == "ma":
            w = max(3, int(self.l2_window) | 1)   # centred → odd
            w = min(w, z_arr.size if z_arr.size % 2 == 1 else z_arr.size - 1)
            z_arr = self._moving_avg(z_arr, w)
        elif l2 == "ra":
            w = max(2, int(self.l2_window))        # causal → any positive
            w = min(w, z_arr.size)
            z_arr = self._rolling_avg(z_arr, w)
        elif l2 == "rmed":
            w = max(3, int(self.l2_window) | 1)   # centred → odd
            w = min(w, z_arr.size if z_arr.size % 2 == 1 else z_arr.size - 1)
            z_arr = self._rolling_median(z_arr, w)

        return z_arr

    def is_active(self) -> bool:
        """True if either layer will modify the signal."""
        return self.l1_algo != "none" or self.l2_algo != "none"

    def describe(self) -> str:
        """
        Human-readable one-liner for logs / return dicts / report headers.
        e.g. "FIR(win=7) -> RMED(win=5)" or "identity" when both off.
        """
        parts = []
        if self.l1_algo and self.l1_algo != "none":
            parts.append(f"{self.l1_algo.upper()}(win={self.l1_window})")
        if self.l2_algo and self.l2_algo != "none":
            parts.append(f"{self.l2_algo.upper()}(win={self.l2_window})")
        return " -> ".join(parts) if parts else "identity"


# Fallback defaults used if ConfigStore doesn't have the keys yet (first-run
# safety before constants.py is migrated). Match the constants.py values.
_DEFAULTS = {
    "PREPROCESS_L1_ALGO":   "fir",
    "PREPROCESS_L1_WINDOW": 7,
    "PREPROCESS_L2_ALGO":   "rmed",
    "PREPROCESS_L2_WINDOW": 5,
}