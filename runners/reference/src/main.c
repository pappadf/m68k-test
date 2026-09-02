/*
 * main.c — the reference runner.
 *
 * Replays vector files against an implementation under test and reports
 * per-vector verdicts, exactly as spec/RUNNING.md requires.  It is the
 * executable definition of that document: where the two disagree, this
 * code governs and the prose is the bug.
 *
 * Adapting it to your own emulator is one function — see
 * src/backend_dryrun.c for the shape and README.md for the recipe.
 *
 *   ./m68k-runner --backend dry-run vectors/smoke
 *   ./m68k-runner --harness ../../harness/m68k-harness vectors/smoke
 */

#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "runner.h"

extern int dryrun_fault_index;
extern evalue dryrun_fault_value;

typedef struct {
  unsigned pass, fail, skip, unsupported, informative;
} tally;

static bool find_initial(const vector_t *vec, int idx, evalue *out)
{
  for (size_t i = 0; i < vec->n_initial; i++)
    if (vec->initial[i].index == idx) { *out = vec->initial[i].value; return true; }
  return false;
}

/*
 * Establish the input state for one replay (RUNNING.md §2 steps 3-6).
 *
 * Every element is set: from the vector, or randomized, or to the
 * mandated default.  "Left over from the last vector" is not one of the
 * options — a runner that let state leak between vectors would pass
 * vectors it had not actually tested.
 */
static void establish(state_t *st, const vector_t *vec, uint64_t seed,
                      uint32_t vindex, uint32_t replay, bool randomize)
{
  rng_t rng;
  rng_seed(&rng, seed, vindex, replay);

  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (!st->have[i]) { st->v[i].lo = st->v[i].hi = 0; continue; }
    evalue v;
    if (find_initial(vec, (int)i, &v)) {
      st->v[i] = v;
      continue;
    }
    if (!ELEMENTS[i].randomizable || !randomize) {
      st->v[i].lo = ELEMENTS[i].randomizable ? 0 : ELEMENTS[i].mandated;
      st->v[i].hi = 0;
      continue;
    }
    uint16_t bits = ELEMENTS[i].bits;
    evalue r = { rng_next(&rng), 0 };
    if (bits > 64) r.hi = rng_next(&rng) & ((1ULL << (bits - 64)) - 1ULL);
    else if (bits < 64) r.lo &= (1ULL << bits) - 1ULL;
    /* The FPU control registers' reserved bits stay clear (RUNNING.md
     * §3.1): FPCR 31-16 and 3-0, FPSR 31-28 and 2-0.  Whether a write
     * to them sticks is one of the model's open questions, and a
     * randomized value that set them would put it to every FPU vector. */
    if (!strcmp(ELEMENTS[i].name, "fpcr")) r.lo &= 0x0000FFF0ULL;
    else if (!strcmp(ELEMENTS[i].name, "fpsr")) r.lo &= 0x0FFFFFF8ULL;
    st->v[i] = r;
  }

  /* Window memory (RUNNING.md §3.3): randomized, then the vector's own
   * bytes on top, then the instruction on top of that. */
  st->fill_seed = randomize ? rng_next(&rng) : 0;
  fill_window(st->window, st->window_size, st->fill_seed);
  for (size_t i = 0; i < vec->n_initial_mem; i++) {
    const memrange *r = &vec->initial_mem[i];
    for (uint32_t k = 0; k < r->len; k++) {
      uint32_t off = r->addr - st->window_base + k;
      if (off < st->window_size) st->window[off] = r->bytes[k];
    }
  }
  for (uint32_t i = 0; i < vec->opcode_len; i++) {
    uint32_t off = vec->pc - st->window_base + i;
    if (off < st->window_size) st->window[off] = vec->opcode[i];
  }
}

static bool run_file(const char *path, backend *be, uint64_t seed,
                     unsigned replays, bool randomize, bool verbose,
                     tally *t)
{
  char err[512] = { 0 };
  vfile_t f;
  if (!vfile_load(path, &f, err, sizeof err)) {
    printf("LOAD-ERROR %s\n", err);
    t->unsupported++;
    return false;
  }

  if (!be->configure(be, f.cpu, f.fpu, err, sizeof err)) {
    printf("unsupported %s: %s\n", path, err);
    t->unsupported += (unsigned)f.count;
    vfile_free(&f);
    return false;
  }

  state_t before, after;
  state_init(&before, f.window_base, f.window_size);
  state_init(&after, f.window_base, f.window_size);
  state_presence(&before, f.cpu, f.fpu);
  state_presence(&after, f.cpu, f.fpu);

  bool ok = true;
  for (size_t i = 0; i < f.count; i++) {
    const vector_t *vec = &f.vectors[i];
    for (unsigned r = 0; r < replays; r++) {
      establish(&before, vec, seed, (uint32_t)i, r, randomize);
      state_copy(&after, &before);
      if (!be->step(be, &after, vec, err, sizeof err)) {
        printf("unsupported %s [%s]: %s\n", path, vec->name, err);
        t->unsupported++;
        ok = false;
        continue;
      }
      diffreport d;
      int n = compare(&before, &after, vec, &d);
      if (!n) {
        if (f.normative) t->pass++;
        else t->informative++;
        continue;
      }
      /* RUNNING.md §8: a non-normative result is information, never a
       * conformance verdict, and never touches the exit status. */
      if (!f.normative) {
        t->informative++;
        if (verbose)
          printf("informative %s [%s] %s: %s differs\n", path, vec->name,
                 vec->asm_text, d.first);
        continue;
      }
      t->fail++;
      ok = false;
      printf("FAIL %s [%s]\n", path, vec->name);
      printf("  asm       %s\n", vec->asm_text);
      printf("  opcode    ");
      for (uint32_t k = 0; k < vec->opcode_len; k++) printf("%02X", vec->opcode[k]);
      printf("\n  machine   %s / %s\n", f.cpu, f.fpu);
      printf("  model     %s\n", f.model_commit);
      printf("  seed      0x%016llX  replay %u\n", (unsigned long long)seed, r);
      printf("  first     %s expected %s observed %s\n",
             d.first, d.expected, d.observed);
      printf("  differing %d element(s)\n", n);
    }
  }

  state_free(&before);
  state_free(&after);
  vfile_free(&f);
  return ok;
}

static bool is_vector_file(const char *name)
{
  size_t n = strlen(name);
  return (n > 5 && !strcmp(name + n - 5, ".json"))
      || (n > 8 && !strcmp(name + n - 8, ".json.gz"));
}

static bool walk(const char *path, backend *be, uint64_t seed, unsigned replays,
                 bool randomize, bool verbose, tally *t, unsigned *files)
{
  struct stat sb;
  if (stat(path, &sb)) {
    printf("cannot stat %s\n", path);
    return false;
  }
  if (!S_ISDIR(sb.st_mode)) {
    (*files)++;
    return run_file(path, be, seed, replays, randomize, verbose, t);
  }
  DIR *d = opendir(path);
  if (!d) return false;
  /* Sorted, so that a run is reproducible from its report. */
  char **names = NULL;
  size_t n = 0, cap = 0;
  struct dirent *e;
  while ((e = readdir(d))) {
    if (e->d_name[0] == '.') continue;
    if (n == cap) { cap = cap ? cap * 2 : 32; names = realloc(names, cap * sizeof *names); }
    names[n++] = strdup(e->d_name);
  }
  closedir(d);
  for (size_t i = 0; i + 1 < n; i++)
    for (size_t j = i + 1; j < n; j++)
      if (strcmp(names[i], names[j]) > 0) {
        char *tmp = names[i]; names[i] = names[j]; names[j] = tmp;
      }
  bool ok = true;
  for (size_t i = 0; i < n; i++) {
    char child[4096];
    snprintf(child, sizeof child, "%s/%s", path, names[i]);
    struct stat cs;
    if (!stat(child, &cs) && (S_ISDIR(cs.st_mode) || is_vector_file(names[i])))
      ok &= walk(child, be, seed, replays, randomize, verbose, t, files);
    free(names[i]);
  }
  free(names);
  return ok;
}

static void usage(void)
{
  puts("usage: m68k-runner [options] <path>...\n"
       "  --backend dry-run|harness   default harness if --harness given\n"
       "  --harness <path>            the m68k-harness binary\n"
       "  --seed <hex|dec>            randomization seed (default 0)\n"
       "  --replays <n>               replays per vector (default 4)\n"
       "  --no-randomize              establish unlisted state as zero\n"
       "  --fault <element>=<hex>     dry-run only: corrupt one element\n"
       "                              after the step; the run MUST fail\n"
       "  -v, --verbose               report informative differences too");
}

int main(int argc, char **argv)
{
  const char *backend_name = NULL, *harness_bin = NULL;
  uint64_t seed = 0;
  unsigned replays = 4;
  bool randomize = true, verbose = false;
  const char *paths[64];
  int npaths = 0;

  for (int i = 1; i < argc; i++) {
    const char *a = argv[i];
    if (!strcmp(a, "--backend") && i + 1 < argc) backend_name = argv[++i];
    else if (!strcmp(a, "--harness") && i + 1 < argc) harness_bin = argv[++i];
    else if (!strcmp(a, "--seed") && i + 1 < argc) seed = strtoull(argv[++i], NULL, 0);
    else if (!strcmp(a, "--replays") && i + 1 < argc) replays = (unsigned)atoi(argv[++i]);
    else if (!strcmp(a, "--no-randomize")) randomize = false;
    else if (!strcmp(a, "-v") || !strcmp(a, "--verbose")) verbose = true;
    else if (!strcmp(a, "--fault") && i + 1 < argc) {
      char name[64] = { 0 };
      const char *eq = strchr(argv[++i], '=');
      if (!eq) { usage(); return 2; }
      snprintf(name, sizeof name, "%.*s", (int)(eq - argv[i]), argv[i]);
      dryrun_fault_index = element_index(name);
      if (dryrun_fault_index < 0) {
        fprintf(stderr, "--fault: %s is not a state element\n", name);
        return 2;
      }
      dryrun_fault_value.lo = strtoull(eq + 1, NULL, 0);
      dryrun_fault_value.hi = 0;
    } else if (!strcmp(a, "-h") || !strcmp(a, "--help")) { usage(); return 0; }
    else if (a[0] == '-') { usage(); return 2; }
    else if (npaths < 64) paths[npaths++] = a;
  }
  if (!npaths) { usage(); return 2; }
  if (!replays) replays = 1;

  char err[512] = { 0 };
  backend *be = NULL;
  bool want_harness = harness_bin
                   || (backend_name && !strcmp(backend_name, "harness"));
  if (backend_name && !strcmp(backend_name, "dry-run")) want_harness = false;
  if (want_harness) {
    if (!harness_bin) harness_bin = "../../harness/m68k-harness";
    be = backend_harness(harness_bin, err, sizeof err);
  } else {
    be = backend_dryrun(err, sizeof err);
  }
  if (!be) { fprintf(stderr, "%s\n", err); return 2; }

  /* RUNNING.md §9: log the seed, always, supplied or not. */
  printf("m68k-runner: backend %s, seed 0x%016llX, %u replay(s) per vector\n",
         be->name, (unsigned long long)seed, replays);

  tally t = { 0 };
  unsigned files = 0;
  bool ok = true;
  for (int i = 0; i < npaths; i++)
    ok &= walk(paths[i], be, seed, replays, randomize, verbose, &t, &files);
  be->close(be);

  printf("\n%u file(s): %u pass, %u fail, %u skip, %u unsupported, "
         "%u informative\n", files, t.pass, t.fail, t.skip, t.unsupported,
         t.informative);
  if (!files) {
    printf("ERROR: no vector files were found. Reporting success on zero "
           "vectors would be a lie, so this is a failure.\n");
    return 1;
  }
  /* RUNNING.md §10: non-zero iff any fail or unsupported.  `informative`
   * never counts. */
  return (t.fail || t.unsupported || !ok) ? 1 : 0;
}
