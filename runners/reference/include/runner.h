/*
 * runner.h — the reference runner's shared types.
 *
 * This runner is the executable definition of spec/RUNNING.md.  Where the
 * prose and this code disagree, the code governs and the prose is the
 * bug — so every requirement in that document has a named home here, and
 * the file references it by section.
 *
 * Adapting it to your own emulator is one function: `step_backend`.
 * Everything else — loading, the randomization envelope, the three
 * output categories, the report — is emulator-independent.
 */
#ifndef M68K_RUNNER_H
#define M68K_RUNNER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* --- the state vocabulary (spec/FORMAT.md §3.1) -------------------------- */

typedef struct {
  const char *name;
  uint16_t bits;
  /* Randomizable when the vector does not list it (RUNNING.md §3.1)?
   * If not, `mandated` is the value a runner MUST use instead. */
  bool randomizable;
  uint64_t mandated;
} element_t;

extern const element_t ELEMENTS[];
extern const size_t N_ELEMENTS;

int element_index(const char *name);

/* An element value: `lo` plus, for the 80-bit FP registers, `hi`. */
typedef struct { uint64_t lo, hi; } evalue;

/* --- machine state ------------------------------------------------------- */

#define MAX_ELEMENTS 80

typedef struct {
  evalue v[MAX_ELEMENTS];
  bool have[MAX_ELEMENTS];      /* does this family member have it? */
  uint8_t *window;              /* window_size bytes */
  uint32_t window_base, window_size;
  /* The window is randomized from a documented stream rather than from
   * arbitrary bytes, so that a backend driving another process can name
   * the fill instead of shipping 64 KiB of hex on every replay. */
  uint64_t fill_seed;
} state_t;

/* Which elements a family member has (spec/FORMAT.md §3).  A 68000 has
 * no VBR, no master stack pointer and no coprocessor registers; a vector
 * naming one cannot be replayed on it. */
void state_presence(state_t *s, const char *cpu, const char *fpu);

/* The window fill stream, shared bit-for-bit with the harness
 * (harness/src/mem.c) and the generator. */
uint64_t fill_next(uint64_t *state);
void fill_window(uint8_t *buf, uint32_t len, uint64_t seed);

void state_init(state_t *s, uint32_t base, uint32_t size);
void state_free(state_t *s);
void state_copy(state_t *dst, const state_t *src);

/* --- vectors ------------------------------------------------------------- */

typedef struct { uint32_t addr; uint32_t len; uint8_t *bytes; } memrange;

typedef struct {
  int index;                    /* which element */
  evalue value;
} elemval;

typedef struct {
  char *name, *asm_text;
  uint8_t opcode[22];
  uint32_t opcode_len;
  uint32_t pc;

  elemval *initial; size_t n_initial;
  elemval *final;   size_t n_final;
  memrange *initial_mem; size_t n_initial_mem;
  memrange *final_mem;   size_t n_final_mem;

  int *undefined; size_t n_undefined;          /* element indices */
  memrange *undefined_mem; size_t n_undefined_mem;

  bool has_exception;
  int exc_vector;
  bool flag_stopped, flag_halted;
} vector_t;

typedef struct {
  char *path;
  char *cpu, *fpu, *tier, *instruction, *model_commit;
  bool normative;
  uint32_t window_base, window_size;
  vector_t *vectors;
  size_t count;
} vfile_t;

bool vfile_load(const char *path, vfile_t *out, char *err, size_t errlen);
void vfile_free(vfile_t *f);

/* --- randomness (RUNNING.md §9) ------------------------------------------ */

typedef struct { uint64_t s; } rng_t;
void rng_seed(rng_t *r, uint64_t seed, uint32_t vec_index, uint32_t replay);
uint64_t rng_next(rng_t *r);

/* --- backends ------------------------------------------------------------ */

/*
 * The one function to replace when adapting this runner.  It receives a
 * fully established input state — every element set, memory placed, the
 * instruction already written at `pc` inside `st->window` — and must
 * execute exactly one instruction and leave the resulting state in `st`.
 *
 * Return false, with a message, if the implementation cannot run the
 * vector at all; that becomes an `unsupported` verdict, never a pass.
 */
typedef struct backend backend;
struct backend {
  const char *name;
  bool (*configure)(backend *b, const char *cpu, const char *fpu,
                    char *err, size_t errlen);
  bool (*step)(backend *b, state_t *st, const vector_t *vec,
               char *err, size_t errlen);
  void (*close)(backend *b);
  void *impl;
};

backend *backend_dryrun(char *err, size_t errlen);
backend *backend_harness(const char *binary, char *err, size_t errlen);

/* --- comparison (RUNNING.md §5) ------------------------------------------ */

typedef enum { V_PASS, V_FAIL, V_SKIP, V_UNSUPPORTED, V_INFORMATIVE } verdict;

typedef struct {
  char first[96];               /* flat name of the first difference */
  char expected[40], observed[40];
  int differences;
} diffreport;

int compare(const state_t *before, const state_t *after, const vector_t *vec,
            diffreport *out);

void format_value(char *buf, size_t n, uint16_t bits, evalue v);

#endif
