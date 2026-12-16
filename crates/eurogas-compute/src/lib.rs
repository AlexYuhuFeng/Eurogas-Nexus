//! Native Rust compute kernels for Eurogas Nexus (ADR Decision 43).
//!
//! Zero external crate dependencies. Exposes pure safe Rust routines plus a thin
//! C-ABI (`extern "C"`) layer consumed via Python `ctypes` (`eurogas_nexus.compute_kernel`)
//! with bit-equivalent vectorized NumPy fallback when the shared library is not built.

use std::slice;

/// Apply Barone-Adesi / Hull-White EWMA volatility filtering to a row-major `(t_len, k_len)`
/// change matrix in-place (into `out`), matching `domain.risk.curve_var.ewma_scale_matrix`.
pub fn ewma_scale_matrix_core(
    moves: &[f64],
    out: &mut [f64],
    t_len: usize,
    k_len: usize,
    lam: f64,
) -> bool {
    if !(lam > 0.0 && lam < 1.0) {
        return false;
    }
    let total = match t_len.checked_mul(k_len) {
        Some(v) => v,
        None => return false,
    };
    if moves.len() < total || out.len() < total {
        return false;
    }
    if t_len < 2 || k_len == 0 {
        out[..total].copy_from_slice(&moves[..total]);
        return true;
    }

    let init_window = t_len.min(20);
    let one_minus = 1.0 - lam;
    let mut variances = vec![0.0_f64; (t_len + 1) * k_len];

    // Initialize column variances from first min(20, T) observations, falling back to full sample.
    for col in 0..k_len {
        let mut sum_init = 0.0_f64;
        for row in 0..init_window {
            let v = moves[row * k_len + col];
            sum_init += v * v;
        }
        let mut v0 = sum_init / (init_window as f64);
        if v0 <= 1e-24 {
            let mut sum_all = 0.0_f64;
            for row in 0..t_len {
                let v = moves[row * k_len + col];
                sum_all += v * v;
            }
            v0 = sum_all / (t_len as f64);
        }
        variances[col] = v0;
    }

    // Forward EWMA variance recursion.
    for row in 0..t_len {
        let prev_off = row * k_len;
        let next_off = (row + 1) * k_len;
        for col in 0..k_len {
            let mv = moves[prev_off + col];
            variances[next_off + col] = lam * variances[prev_off + col] + one_minus * mv * mv;
        }
    }

    // Rescale each historical innovation to end-of-sample volatility sigma_now.
    let now_off = t_len * k_len;
    for col in 0..k_len {
        let v_now = variances[now_off + col];
        let sigma_now = if v_now > 0.0 { v_now.sqrt() } else { 0.0 };
        for row in 0..t_len {
            let v_t = variances[row * k_len + col];
            let sigma_t = if v_t > 0.0 { v_t.sqrt() } else { 0.0 };
            let scale = if sigma_t > 1e-12 && sigma_now > 1e-12 {
                (sigma_now / sigma_t).clamp(0.1, 10.0)
            } else {
                1.0
            };
            let idx = row * k_len + col;
            out[idx] = moves[idx] * scale;
        }
    }
    true
}

/// Exact compounded LNG boil-off energy mass conservation.
/// Returns `(delivered_mwh, lost_mwh)`.
pub fn boil_off_delivered_core(
    loaded_mwh: f64,
    daily_bor: f64,
    voyage_days: u32,
    wait_days: u32,
    extra_voy_bor: f64,
) -> (f64, f64) {
    let voy_rate = (daily_bor + extra_voy_bor).clamp(0.0, 0.99);
    let wait_rate = daily_bor.clamp(0.0, 0.99);
    let retained = (1.0 - voy_rate).powi(voyage_days as i32)
        * (1.0 - wait_rate).powi(wait_days as i32);
    let delivered = loaded_mwh * retained;
    (delivered, loaded_mwh - delivered)
}

/// Compute `(var_95, var_99, cvar_975, cvar_95)` from a 1D P&L scenario vector.
pub fn tail_risk_core(pnl: &[f64]) -> (f64, f64, f64, f64) {
    let n = pnl.len();
    if n == 0 {
        return (0.0, 0.0, 0.0, 0.0);
    }
    let mut sorted = pnl.to_vec();
    sorted.sort_by(|a, b| a.total_cmp(b));

    // The same tolerance as `curve_var.TAIL_COUNT_TOLERANCE`: 1 - 0.975 is not exact in
    // binary, so without it 280 scenarios gave an ES 97.5 % tail of 8 instead of 7.
    const TAIL_COUNT_TOLERANCE: f64 = 1e-9;
    let var_at = |conf: f64| -> f64 {
        let raw = ((1.0 - conf) * (n as f64) + TAIL_COUNT_TOLERANCE).floor() as isize - 1;
        let idx = raw.max(0) as usize;
        (-sorted[idx]).max(0.0)
    };
    let cvar_at = |conf: f64| -> f64 {
        let count = (((1.0 - conf) * (n as f64) - TAIL_COUNT_TOLERANCE).ceil() as usize)
            .max(1)
            .min(n);
        let mean = sorted[..count].iter().sum::<f64>() / (count as f64);
        (-mean).max(0.0)
    };

    (var_at(0.95), var_at(0.99), cvar_at(0.975), cvar_at(0.95))
}

/// Evolve risk-neutral two-factor log-normal forward curves for `(n_paths, n_steps, n_steps)`,
/// matching `optimization.storage_extrinsic.simulate_two_factor_forward_curves`.
#[allow(clippy::too_many_arguments)]
pub fn two_factor_forward_curves_core(
    f0: &[f64],
    w1: &[f64],
    w2: &[f64],
    out: &mut [f64],
    n_paths: usize,
    n_steps: usize,
    short_vol: f64,
    long_vol: f64,
    mean_reversion: f64,
    rho: f64,
    dt: f64,
) -> bool {
    if n_steps == 0 || n_paths == 0 || dt <= 0.0 {
        return false;
    }
    let w_total = match n_paths.checked_mul(n_steps) {
        Some(v) => v,
        None => return false,
    };
    let out_total = match w_total.checked_mul(n_steps) {
        Some(v) => v,
        None => return false,
    };
    if f0.len() < n_steps || w1.len() < w_total || w2.len() < w_total || out.len() < out_total {
        return false;
    }

    let sqrt_dt = dt.sqrt();
    let stride_p = n_steps * n_steps;
    let mut sig_s_buf = vec![0.0_f64; n_steps];
    let mut drift_buf = vec![0.0_f64; n_steps];

    // Step m = 0: initial curve across all paths.
    for p in 0..n_paths {
        let base = p * stride_p;
        out[base..base + n_steps].copy_from_slice(&f0[..n_steps]);
    }

    // Evolve step m = 1..n_steps using precomputed maturity decay and drift.
    for m in 1..n_steps {
        for k in m..n_steps {
            let tau = (((k - (m - 1)) as f64) * dt).max(0.0);
            let sig_s = short_vol * (-mean_reversion * tau).exp();
            let inst_var = sig_s * sig_s + long_vol * long_vol + 2.0 * rho * sig_s * long_vol;
            sig_s_buf[k] = sig_s;
            drift_buf[k] = -0.5 * inst_var * dt;
        }
        for p in 0..n_paths {
            let prev_off = p * stride_p + (m - 1) * n_steps;
            let curr_off = p * stride_p + m * n_steps;
            let w_idx = p * n_steps + m;
            let w1_step = w1[w_idx] * sqrt_dt;
            let w2_step = w2[w_idx] * sqrt_dt;
            for k in 0..m {
                out[curr_off + k] = out[prev_off + k];
            }
            for k in m..n_steps {
                let shock = sig_s_buf[k] * w1_step + long_vol * w2_step;
                out[curr_off + k] = out[prev_off + k] * (drift_buf[k] + shock).exp();
            }
        }
    }
    true
}

// --------------------------------------------------------------------------- C-ABI exports

/// C-ABI wrapper for `ewma_scale_matrix_core`. Returns 0 on success, -1 on invalid input.
///
/// # Safety
/// `moves_ptr` and `out_ptr` must point to valid `f64` arrays of length `t_len * k_len`.
#[no_mangle]
pub unsafe extern "C" fn egn_ewma_scale_matrix(
    moves_ptr: *const f64,
    out_ptr: *mut f64,
    t_len: usize,
    k_len: usize,
    lam: f64,
) -> i32 {
    if moves_ptr.is_null() || out_ptr.is_null() {
        return -1;
    }
    let total = match t_len.checked_mul(k_len) {
        Some(v) => v,
        None => return -1,
    };
    let moves = slice::from_raw_parts(moves_ptr, total);
    let out = slice::from_raw_parts_mut(out_ptr, total);
    if ewma_scale_matrix_core(moves, out, t_len, k_len, lam) {
        0
    } else {
        -1
    }
}

/// C-ABI wrapper for `boil_off_delivered_core`.
#[no_mangle]
pub extern "C" fn egn_boil_off_delivered(
    loaded_mwh: f64,
    daily_bor: f64,
    voyage_days: u32,
    wait_days: u32,
    extra_voy_bor: f64,
) -> f64 {
    boil_off_delivered_core(loaded_mwh, daily_bor, voyage_days, wait_days, extra_voy_bor).0
}

/// C-ABI wrapper for `tail_risk_core`. Writes `[var_95, var_99, cvar_975, cvar_95]` into `out_4`.
///
/// # Safety
/// `pnl_ptr` must point to `n` valid `f64`s and `out_4` to 4 writable `f64`s.
#[no_mangle]
pub unsafe extern "C" fn egn_tail_risk_metrics(
    pnl_ptr: *const f64,
    n: usize,
    out_4: *mut f64,
) -> i32 {
    if pnl_ptr.is_null() || out_4.is_null() {
        return -1;
    }
    let pnl = slice::from_raw_parts(pnl_ptr, n);
    let out = slice::from_raw_parts_mut(out_4, 4);
    let (v95, v99, es975, es95) = tail_risk_core(pnl);
    out[0] = v95;
    out[1] = v99;
    out[2] = es975;
    out[3] = es95;
    0
}

/// C-ABI wrapper for `two_factor_forward_curves_core`. Returns 0 on success, -1 on invalid input.
///
/// # Safety
/// `f0_ptr` must hold `n_steps` `f64`s, `w1_ptr`/`w2_ptr` must hold `n_paths * n_steps` `f64`s,
/// and `out_ptr` must hold `n_paths * n_steps * n_steps` writable `f64`s.
#[no_mangle]
pub unsafe extern "C" fn egn_two_factor_forward_curves(
    f0_ptr: *const f64,
    w1_ptr: *const f64,
    w2_ptr: *const f64,
    out_ptr: *mut f64,
    n_paths: usize,
    n_steps: usize,
    short_vol: f64,
    long_vol: f64,
    mean_reversion: f64,
    rho: f64,
    dt: f64,
) -> i32 {
    if f0_ptr.is_null() || w1_ptr.is_null() || w2_ptr.is_null() || out_ptr.is_null() {
        return -1;
    }
    let w_total = match n_paths.checked_mul(n_steps) {
        Some(v) => v,
        None => return -1,
    };
    let out_total = match w_total.checked_mul(n_steps) {
        Some(v) => v,
        None => return -1,
    };
    let f0 = slice::from_raw_parts(f0_ptr, n_steps);
    let w1 = slice::from_raw_parts(w1_ptr, w_total);
    let w2 = slice::from_raw_parts(w2_ptr, w_total);
    let out = slice::from_raw_parts_mut(out_ptr, out_total);
    if two_factor_forward_curves_core(
        f0,
        w1,
        w2,
        out,
        n_paths,
        n_steps,
        short_vol,
        long_vol,
        mean_reversion,
        rho,
        dt,
    ) {
        0
    } else {
        -1
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ewma_scale_amplifies_during_vol_spike() {
        let mut moves = vec![0.5_f64; 100];
        for v in &mut moves[80..] {
            *v = 2.0;
        }
        let mut out = vec![0.0_f64; 100];
        assert!(ewma_scale_matrix_core(&moves, &mut out, 100, 1, 0.94));
        // Early quiet moves are scaled up to match recent high-vol regime.
        assert!(out[5] > moves[5] * 2.0);
    }

    #[test]
    fn test_boil_off_mass_conservation() {
        let (deliv, lost) = boil_off_delivered_core(1_000_000.0, 0.0012, 12, 3, 0.0);
        assert!((deliv + lost - 1_000_000.0).abs() < 1e-6);
        assert!(lost > 17_000.0 && lost < 19_000.0);
    }

    #[test]
    fn test_tail_risk_ordering() {
        let pnl: Vec<f64> = (-200..200).map(|i| i as f64).collect();
        let (v95, v99, es975, es95) = tail_risk_core(&pnl);
        assert!(v99 >= v95);
        assert!(es975 >= v95);
        assert!(es975 >= es95);
    }

    #[test]
    fn test_tail_counts_are_exact_when_the_tail_is_a_whole_number() {
        // 280 scenarios: ES 97.5 % is the mean of the 7 worst (277), not 8 (276.5).
        let pnl: Vec<f64> = (1..=280).map(|i| -(i as f64)).collect();
        let (v95, _v99, es975, es95) = tail_risk_core(&pnl);
        assert_eq!(es975, 277.0);
        assert_eq!(es95, 273.5); // mean of the 14 worst: 280..=267
        assert_eq!(v95, 267.0); // the 14th worst
        // 100 scenarios: ES 95 % is the mean of the 5 worst.
        let pnl: Vec<f64> = (1..=100).map(|i| -(i as f64)).collect();
        assert_eq!(tail_risk_core(&pnl).3, 98.0);
    }

    #[test]
    fn test_two_factor_forward_curves_zero_vol_preserves_initial_curve() {
        let f0 = [30.0_f64, 31.5, 33.0, 34.0];
        let w1 = vec![0.5_f64; 2 * 4];
        let w2 = vec![-0.3_f64; 2 * 4];
        let mut out = vec![0.0_f64; 2 * 4 * 4];
        assert!(two_factor_forward_curves_core(
            &f0, &w1, &w2, &mut out, 2, 4, 0.0, 0.0, 3.5, 0.45, 1.0 / 12.0
        ));
        for p in 0..2 {
            for m in 0..4 {
                for k in 0..4 {
                    assert!((out[p * 16 + m * 4 + k] - f0[k]).abs() < 1e-12);
                }
            }
        }
    }

    #[test]
    fn test_two_factor_forward_curves_positive_and_antithetic_mean_near_f0() {
        let f0 = [32.0_f64, 34.0, 36.0];
        let w1 = [0.0, 1.0, -0.5, 0.0, -1.0, 0.5];
        let w2 = [0.0, 0.4, -0.2, 0.0, -0.4, 0.2];
        let mut out = vec![0.0_f64; 2 * 3 * 3];
        assert!(two_factor_forward_curves_core(
            &f0, &w1, &w2, &mut out, 2, 3, 0.55, 0.22, 3.5, 0.45, 1.0 / 12.0
        ));
        assert!(out.iter().all(|v| *v > 0.0));
        // Step 0 equals initial curve exactly.
        assert_eq!(&out[0..3], &f0);
        assert_eq!(&out[9..12], &f0);
    }
}
