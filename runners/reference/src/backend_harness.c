/*
 * backend_harness.c — replay through the m68k-sail model itself.
 *
 * This is the round-trip check: the vectors were generated from the
 * model, and this puts them back through it with every unlisted element
 * randomized afresh.  It is the backend `make test` uses, and the one
 * that would catch a vector whose read-set the generator got wrong.
 *
 * It speaks the same wire protocol the generator does
 * (generator/HARNESS.md), over a pipe to `harness/m68k-harness`.
 *
 * The window is established with `FILL`, not with a 64 KiB `MEM` line:
 * the runner's randomizer and the harness's fill are the same SplitMix64
 * stream (src/state.c, harness/src/mem.c), so naming the seed says the
 * same thing as shipping 131,072 characters of hex on every replay.
 */

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>

#include "runner.h"

typedef struct {
  FILE *to, *from;
  pid_t pid;
  int cpu, fpu;
} harness;

static int cpu_code(const char *cpu)
{
  if (!strcmp(cpu, "68000")) return 0;
  if (!strcmp(cpu, "68010")) return 1;
  if (!strcmp(cpu, "68020")) return 2;
  if (!strcmp(cpu, "68030")) return 3;
  if (!strcmp(cpu, "68040")) return 4;
  return -1;
}

static int fpu_code(const char *fpu)
{
  if (!strcmp(fpu, "none")) return 0;
  if (!strcmp(fpu, "68881")) return 1;
  if (!strcmp(fpu, "68882")) return 2;
  if (!strcmp(fpu, "68040")) return 3;
  return -1;
}

static bool configure(backend *b, const char *cpu, const char *fpu,
                      char *err, size_t errlen)
{
  harness *h = b->impl;
  h->cpu = cpu_code(cpu);
  h->fpu = fpu_code(fpu);
  if (h->cpu < 0 || h->fpu < 0) {
    snprintf(err, errlen, "unknown family member %s/%s", cpu, fpu);
    return false;
  }
  return true;
}

static bool step(backend *b, state_t *st, const vector_t *vec,
                 char *err, size_t errlen)
{
  harness *h = b->impl;
  char buf[128];

  fprintf(h->to, "WINDOW 0x%08X 0x%08X\n", st->window_base, st->window_size);
  fprintf(h->to, "RESET %d %d\n", h->cpu, h->fpu);
  fprintf(h->to, "FILL 0x%08X 0x%08X 0x%016llX\n", st->window_base,
          st->window_size, (unsigned long long)st->fill_seed);
  for (size_t i = 0; i < vec->n_initial_mem; i++) {
    const memrange *r = &vec->initial_mem[i];
    fputs("MEM ", h->to);
    fprintf(h->to, "0x%08X ", r->addr);
    for (uint32_t k = 0; k < r->len; k++) fprintf(h->to, "%02X", r->bytes[k]);
    fputc('\n', h->to);
  }
  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (!st->have[i]) continue;
    /* `pstate` and `rsto` are outputs; the harness has no setter and a
     * reset has already put them where they belong. */
    if (!strcmp(ELEMENTS[i].name, "pstate") || !strcmp(ELEMENTS[i].name, "rsto"))
      continue;
    format_value(buf, sizeof buf, ELEMENTS[i].bits, st->v[i]);
    fprintf(h->to, "SET %s %s\n", ELEMENTS[i].name, buf);
  }
  fputs("OPCODE ", h->to);
  for (uint32_t i = 0; i < vec->opcode_len; i++)
    fprintf(h->to, "%02X", vec->opcode[i]);
  fputs("\nSTEP\n", h->to);
  fflush(h->to);

  char line[1 << 17];
  while (fgets(line, sizeof line, h->from)) {
    size_t n = strlen(line);
    while (n && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = 0;
    if (!strcmp(line, "DONE")) return true;
    if (!strncmp(line, "S ", 2)) {
      char name[32], value[64];
      if (sscanf(line + 2, "%31s %63s", name, value) != 2) continue;
      int idx = element_index(name);
      if (idx < 0) continue;
      evalue v = { 0, 0 };
      for (const char *q = value + 2; *q; q++) {
        int d = (*q <= '9') ? *q - '0'
              : (*q >= 'a') ? *q - 'a' + 10 : *q - 'A' + 10;
        v.hi = (v.hi << 4) | (v.lo >> 60);
        v.lo = (v.lo << 4) | (uint64_t)d;
      }
      st->v[idx] = v;
    } else if (!strncmp(line, "M ", 2)) {
      unsigned long addr = 0;
      char *sp = strchr(line + 2, ' ');
      if (!sp) continue;
      *sp = 0;
      addr = strtoul(line + 4, NULL, 16);
      for (const char *q = sp + 1; q[0] && q[1]; q += 2) {
        int hi = (q[0] <= '9') ? q[0] - '0' : (q[0] >= 'a') ? q[0] - 'a' + 10 : q[0] - 'A' + 10;
        int lo = (q[1] <= '9') ? q[1] - '0' : (q[1] >= 'a') ? q[1] - 'a' + 10 : q[1] - 'A' + 10;
        uint32_t off = (uint32_t)addr - st->window_base + (uint32_t)((q - sp - 1) / 2);
        if (off < st->window_size) st->window[off] = (uint8_t)((hi << 4) | lo);
      }
    } else if (!strncmp(line, "ERR ", 4)) {
      snprintf(err, errlen, "harness: %s", line + 4);
      return false;
    }
    /* FW / FMR / FMW / FF / EXC / STOP / HALT are the generator's
     * business.  A runner compares state, and everything it needs is in
     * the S and M lines. */
  }
  snprintf(err, errlen, "harness closed its output unexpectedly");
  return false;
}

static void close_be(backend *b)
{
  harness *h = b->impl;
  if (h->to) { fputs("QUIT\n", h->to); fflush(h->to); fclose(h->to); }
  if (h->from) fclose(h->from);
  if (h->pid > 0) waitpid(h->pid, NULL, 0);
  free(h);
  free(b);
}

backend *backend_harness(const char *binary, char *err, size_t errlen)
{
  int in[2], out[2];
  if (pipe(in) || pipe(out)) {
    snprintf(err, errlen, "pipe: %s", strerror(errno));
    return NULL;
  }
  pid_t pid = fork();
  if (pid < 0) { snprintf(err, errlen, "fork: %s", strerror(errno)); return NULL; }
  if (pid == 0) {
    dup2(in[0], 0);
    dup2(out[1], 1);
    close(in[0]); close(in[1]); close(out[0]); close(out[1]);
    execl(binary, binary, (char *)NULL);
    fprintf(stderr, "cannot exec %s: %s\n", binary, strerror(errno));
    _exit(127);
  }
  close(in[0]); close(out[1]);
  harness *h = calloc(1, sizeof *h);
  backend *b = calloc(1, sizeof *b);
  if (!h || !b) { snprintf(err, errlen, "out of memory"); return NULL; }
  h->to = fdopen(in[1], "w");
  h->from = fdopen(out[0], "r");
  h->pid = pid;
  b->name = "harness";
  b->configure = configure;
  b->step = step;
  b->close = close_be;
  b->impl = h;
  return b;
}
