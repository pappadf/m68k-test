/*
 * compare.c — the three output categories (spec/RUNNING.md §5).
 *
 * 1. Specified   — listed in `final`: MUST equal that value.
 * 2. Untouched   — listed in neither `final` nor `undefined`: MUST equal
 *                  whatever it held before the step, randomized value and
 *                  all.
 * 3. Undefined   — listed in `undefined`: MUST NOT be checked and MUST
 *                  NOT be assumed unchanged.
 *
 * Category 2 is where half the value of the suite lives, and it is the
 * half a runner is tempted to skip: it is what catches an instruction
 * that writes a register it should not have touched.  It is not optional.
 */

#include <stdio.h>
#include <string.h>

#include "runner.h"

static bool same(evalue a, evalue b) { return a.lo == b.lo && a.hi == b.hi; }

static bool in_ranges(const memrange *r, size_t n, uint32_t addr)
{
  for (size_t i = 0; i < n; i++)
    if (addr >= r[i].addr && addr < r[i].addr + r[i].len) return true;
  return false;
}

static bool find_final(const vector_t *vec, int idx, evalue *out)
{
  for (size_t i = 0; i < vec->n_final; i++)
    if (vec->final[i].index == idx) { *out = vec->final[i].value; return true; }
  return false;
}

static bool is_undefined(const vector_t *vec, int idx)
{
  for (size_t i = 0; i < vec->n_undefined; i++)
    if (vec->undefined[i] == idx) return true;
  return false;
}

int compare(const state_t *before, const state_t *after, const vector_t *vec,
            diffreport *out)
{
  out->differences = 0;
  out->first[0] = out->expected[0] = out->observed[0] = 0;

  /* Registers, in the canonical order — so "first" is deterministic and
   * two runs of one failure name the same element (RUNNING.md §10). */
  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (!after->have[i]) continue;
    if (is_undefined(vec, (int)i)) continue;
    evalue want;
    if (!find_final(vec, (int)i, &want)) want = before->v[i];
    if (same(after->v[i], want)) continue;
    if (!out->differences) {
      snprintf(out->first, sizeof out->first, "%s", ELEMENTS[i].name);
      format_value(out->expected, sizeof out->expected, ELEMENTS[i].bits, want);
      format_value(out->observed, sizeof out->observed, ELEMENTS[i].bits,
                   after->v[i]);
    }
    out->differences++;
  }

  /* Memory, last and ascending by address. */
  for (uint32_t off = 0; off < after->window_size; off++) {
    uint32_t addr = after->window_base + off;
    if (in_ranges(vec->undefined_mem, vec->n_undefined_mem, addr)) continue;
    uint8_t want = before->window[off];
    for (size_t j = 0; j < vec->n_final_mem; j++) {
      const memrange *r = &vec->final_mem[j];
      if (addr >= r->addr && addr < r->addr + r->len) {
        want = r->bytes[addr - r->addr];
        break;
      }
    }
    if (after->window[off] == want) continue;
    if (!out->differences) {
      snprintf(out->first, sizeof out->first, "mem:0x%08X+1", addr);
      snprintf(out->expected, sizeof out->expected, "0x%02X", want);
      snprintf(out->observed, sizeof out->observed, "0x%02X", after->window[off]);
    }
    out->differences++;
  }
  return out->differences;
}
