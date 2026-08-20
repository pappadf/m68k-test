/*
 * rng.c — deterministic randomization.
 *
 * spec/RUNNING.md §9 asks for a stream that is a function of
 * (seed, vector index, replay index) only, so that a failing replay can
 * be reproduced without re-running the vectors before it.  SplitMix64
 * over a mixed seed gives exactly that in a dozen lines, with no state to
 * carry between vectors and nothing to get out of step.
 */

#include "runner.h"

void rng_seed(rng_t *r, uint64_t seed, uint32_t vec_index, uint32_t replay)
{
  uint64_t z = seed;
  z ^= (uint64_t)vec_index * 0x9E3779B97F4A7C15ULL;
  z ^= (uint64_t)replay * 0xBF58476D1CE4E5B9ULL;
  r->s = z;
}

uint64_t rng_next(rng_t *r)
{
  uint64_t z = (r->s += 0x9E3779B97F4A7C15ULL);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}
