/*
 * state.c — the element table, in the canonical order.
 *
 * The order is normative (spec/FORMAT.md §3.1): it is the order this
 * runner reports "the first differing element" in, so that two runs of
 * one failure name the same element and a bug report is stable.
 *
 * The `randomizable` column and its `mandated` companion are
 * spec/RUNNING.md §3.1 and §3.2 in table form.  Every non-randomizable
 * entry is one where a random value would change what the instruction
 * *is* rather than what it computes.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "runner.h"

#define RAND  true,  0
#define FIXED false

const element_t ELEMENTS[] = {
  /* Always listed by the vector; never randomized, no default. */
  { "pc",   32, FIXED, 0 },
  { "sr.t",  2, FIXED, 0 },   /* trace: would retrap every vector */
  { "sr.s",  1, FIXED, 0 },   /* supervisor: decides privilege */
  { "sr.m",  1, FIXED, 0 },   /* master: decides which SP A7 is */
  { "sr.i",  3, FIXED, 0 },   /* interrupt mask */
  { "sr.x",  1, RAND },
  { "sr.n",  1, RAND },
  { "sr.z",  1, RAND },
  { "sr.v",  1, RAND },
  { "sr.c",  1, RAND },
  { "d0", 32, RAND }, { "d1", 32, RAND }, { "d2", 32, RAND }, { "d3", 32, RAND },
  { "d4", 32, RAND }, { "d5", 32, RAND }, { "d6", 32, RAND }, { "d7", 32, RAND },
  { "a0", 32, RAND }, { "a1", 32, RAND }, { "a2", 32, RAND }, { "a3", 32, RAND },
  { "a4", 32, RAND }, { "a5", 32, RAND }, { "a6", 32, RAND },
  { "usp", 32, RAND }, { "isp", 32, RAND }, { "msp", 32, RAND },
  { "vbr",  32, FIXED, 0 },   /* relocates the whole vector table */
  { "cacr", 32, FIXED, 0 },   /* caches must be off and stay off */
  { "caar", 32, FIXED, 0 },
  { "sfc", 3, RAND }, { "dfc", 3, RAND },
  { "fp0", 80, RAND }, { "fp1", 80, RAND }, { "fp2", 80, RAND },
  { "fp3", 80, RAND }, { "fp4", 80, RAND }, { "fp5", 80, RAND },
  { "fp6", 80, RAND }, { "fp7", 80, RAND },
  { "fpcr", 32, RAND }, { "fpsr", 32, RAND }, { "fpiar", 32, RAND },
  /* Both MMU register files: TC[E] = 1 turns translation on, and then
   * every address in the vector means something else. */
  { "tc030", 32, FIXED, 0 }, { "crp030h", 32, FIXED, 0 },
  { "crp030l", 32, FIXED, 0 }, { "srp030h", 32, FIXED, 0 },
  { "srp030l", 32, FIXED, 0 }, { "tt0", 32, FIXED, 0 },
  { "tt1", 32, FIXED, 0 }, { "mmusr030", 16, FIXED, 0 },
  { "tc040", 16, FIXED, 0 }, { "urp", 32, FIXED, 0 }, { "srp", 32, FIXED, 0 },
  { "itt0", 32, FIXED, 0 }, { "itt1", 32, FIXED, 0 },
  { "dtt0", 32, FIXED, 0 }, { "dtt1", 32, FIXED, 0 },
  { "mmusr040", 32, FIXED, 0 },
  /* Outputs. */
  { "pstate", 2, FIXED, 0 },
  { "rsto",  32, FIXED, 0 },
};

const size_t N_ELEMENTS = sizeof ELEMENTS / sizeof ELEMENTS[0];

int element_index(const char *name)
{
  for (size_t i = 0; i < N_ELEMENTS; i++)
    if (!strcmp(ELEMENTS[i].name, name)) return (int)i;
  return -1;
}

void state_init(state_t *s, uint32_t base, uint32_t size)
{
  memset(s, 0, sizeof *s);
  s->window_base = base;
  s->window_size = size;
  s->window = calloc(size ? size : 1, 1);
}

void state_free(state_t *s)
{
  free(s->window);
  s->window = NULL;
}

void state_copy(state_t *dst, const state_t *src)
{
  memcpy(dst->v, src->v, sizeof dst->v);
  memcpy(dst->have, src->have, sizeof dst->have);
  dst->window_base = src->window_base;
  dst->window_size = src->window_size;
  /* The fill seed travels with the state, and forgetting it is not a
   * cosmetic omission: a backend that drives another process names the
   * seed instead of shipping 64 KiB of hex, so a dropped seed means the
   * implementation under test runs against a *different window* from the
   * one the runner then compares against.  It showed up as a single
   * wrong byte in one MOVEM vector — the one byte the instruction wrote
   * whose value happened to differ between the two windows — and as
   * nothing at all anywhere else. */
  dst->fill_seed = src->fill_seed;
  memcpy(dst->window, src->window, src->window_size);
}

void format_value(char *buf, size_t n, uint16_t bits, evalue v)
{
  int digits = (bits + 3) / 4;
  if (bits <= 64) {
    uint64_t mask = bits >= 64 ? ~0ULL : ((1ULL << bits) - 1ULL);
    snprintf(buf, n, "0x%0*llX", digits, (unsigned long long)(v.lo & mask));
  } else {
    uint64_t hi = v.hi & ((1ULL << (bits - 64)) - 1ULL);
    snprintf(buf, n, "0x%0*llX%016llX", digits - 16,
             (unsigned long long)hi, (unsigned long long)v.lo);
  }
}


/*
 * Presence.  Kept here rather than in the backend because the *vector
 * file* decides it — a dry run has no emulator to ask — and because a
 * runner that compared an element the machine does not have would be
 * comparing a zero it invented against a zero the vector invented, and
 * calling the agreement a pass.
 */
void state_presence(state_t *s, const char *cpu, const char *fpu)
{
  int gen = 0;
  if (!strcmp(cpu, "68010")) gen = 1;
  else if (!strcmp(cpu, "68020")) gen = 2;
  else if (!strcmp(cpu, "68030")) gen = 3;
  else if (!strcmp(cpu, "68040")) gen = 4;
  bool has_fpu = strcmp(fpu, "none") != 0;

  for (size_t i = 0; i < N_ELEMENTS; i++) {
    const char *n = ELEMENTS[i].name;
    bool have = true;
    if (!strcmp(n, "sr.m") || !strcmp(n, "msp") || !strcmp(n, "cacr"))
      have = gen >= 2;
    else if (!strcmp(n, "caar"))
      have = gen == 2 || gen == 3;
    else if (!strcmp(n, "vbr") || !strcmp(n, "sfc") || !strcmp(n, "dfc"))
      have = gen >= 1;
    else if (!strncmp(n, "fp", 2))
      have = has_fpu;
    else if (strstr(n, "030") || !strcmp(n, "tt0") || !strcmp(n, "tt1"))
      have = gen == 3;
    else if (strstr(n, "040") || !strcmp(n, "urp") || !strcmp(n, "srp")
             || !strncmp(n, "itt", 3) || !strncmp(n, "dtt", 3))
      have = gen == 4;
    s->have[i] = have;
  }
}

uint64_t fill_next(uint64_t *state)
{
  uint64_t z = (*state += 0x9E3779B97F4A7C15ULL);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}

void fill_window(uint8_t *buf, uint32_t len, uint64_t seed)
{
  uint64_t s = seed;
  uint32_t i = 0;
  while (i < len) {
    uint64_t w = fill_next(&s);
    for (uint32_t b = 0; b < 8 && i < len; b++, i++)
      buf[i] = (uint8_t)(w >> (8 * b));
  }
}
