/*
 * backend_dryrun.c — the model-free backend.
 *
 * It applies the vector's own `final` state and calls that the result.
 * Every vector therefore passes, which is the point and also the danger:
 *
 *   this is NOT the round-trip check and must never be described as one.
 *
 * With the vector as its own oracle it cannot catch model drift, harness
 * drift, or a wrong expected output.  What it does catch is a malformed
 * vector, a loader regression and a comparison-engine regression — and it
 * catches them without Sail, without the submodule and without a built
 * model, which is why CI can run it on every commit.
 *
 * `--fault` exists so that a green dry-run means something: it perturbs
 * one element after the step, and the run is required to *fail*.  A
 * comparison engine that reported nothing would otherwise make the whole
 * exercise pass vacuously.
 */

#include <stdlib.h>
#include <string.h>

#include "runner.h"

/* Set by main() from --fault name=value. */
int dryrun_fault_index = -1;
evalue dryrun_fault_value;

static bool configure(backend *b, const char *cpu, const char *fpu,
                      char *err, size_t errlen)
{
  (void)b; (void)cpu; (void)fpu; (void)err; (void)errlen;
  return true;                     /* the vector is its own machine */
}

static bool step(backend *b, state_t *st, const vector_t *vec,
                 char *err, size_t errlen)
{
  (void)b; (void)err; (void)errlen;
  for (size_t i = 0; i < vec->n_final; i++)
    st->v[vec->final[i].index] = vec->final[i].value;
  for (size_t i = 0; i < vec->n_final_mem; i++) {
    const memrange *r = &vec->final_mem[i];
    for (uint32_t k = 0; k < r->len; k++) {
      uint32_t off = r->addr - st->window_base + k;
      if (off < st->window_size) st->window[off] = r->bytes[k];
    }
  }
  if (dryrun_fault_index >= 0) st->v[dryrun_fault_index] = dryrun_fault_value;
  return true;
}

static void close_be(backend *b) { free(b->impl); free(b); }

backend *backend_dryrun(char *err, size_t errlen)
{
  (void)err; (void)errlen;
  backend *b = calloc(1, sizeof *b);
  if (!b) return NULL;
  b->name = "dry-run";
  b->configure = configure;
  b->step = step;
  b->close = close_be;
  return b;
}
