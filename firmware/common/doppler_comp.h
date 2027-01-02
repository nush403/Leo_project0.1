// Doppler pre-compensation from a ground-generated pass table.
//
// The ground script doppler_precomp.py fits the Doppler shift of each forecast pass with a
// Chebyshev series and writes the coefficients to doppler_table.inc. The beacon only needs
// UTC time from its GNSS receiver: no orbit propagation on the microcontroller.
//
// doppler_eval_hz() returns 1 and the shift in Hz (positive while the satellite approaches)
// when `utc` lies inside a pass of the table, otherwise 0. The beacon transmits at
// nominal - shift so that the satellite receives the nominal frequency.
#pragma once
#include <stddef.h>
#include <stdint.h>

#define DOPPLER_COEFS 16

typedef struct {
  uint32_t aos_epoch;              // pass start, Unix seconds
  uint16_t duration_s;             // pass length in seconds
  double coef[DOPPLER_COEFS];      // Chebyshev coefficients on x in [-1, 1]
} doppler_pass_t;

static inline int doppler_eval_hz(const doppler_pass_t *tab, size_t n, double utc, float *out_hz) {
  for (size_t i = 0; i < n; i++) {
    double t = utc - (double)tab[i].aos_epoch;
    if (t < 0.0 || t > (double)tab[i].duration_s) continue;
    double x = 2.0 * t / (double)tab[i].duration_s - 1.0;
    double b1 = 0.0, b2 = 0.0;
    for (int k = DOPPLER_COEFS - 1; k >= 1; k--) {
      double b0 = 2.0 * x * b1 - b2 + tab[i].coef[k];
      b2 = b1;
      b1 = b0;
    }
    *out_hz = (float)(x * b1 - b2 + tab[i].coef[0]);
    return 1;
  }
  return 0;
}
