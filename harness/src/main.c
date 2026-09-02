/*
 * main.c — the single-step harness: wire protocol v1.
 *
 * Reads commands on stdin, writes responses on stdout, one process for
 * any number of vectors.  The protocol is specified in
 * docs/DECISIONS.md §4 and documented as built in generator/HARNESS.md.
 *
 * Batch by construction.  Process start-up is milliseconds and a step is
 * microseconds, so a process per vector would cost two orders of
 * magnitude and make coverage closure — which runs millions of candidate
 * steps — impossible.
 */

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "sail.h"
#include "rts.h"

#include "harness.h"
#include "m68k_model.h"

/* the Sail C runtime's entry points; the generated model declares them
 * but, with no main() of its own, does not call them for us */
void model_init(void);
void model_fini(void);

extern int harness_cpu, harness_fpu;

/*
 * The protocol channel.
 *
 * The model prints on its own account — `todo_halt` announces the stub it
 * hit, and a Sail assertion failure says so — and those lines land on
 * stdout, in the middle of whatever response the harness was writing.
 * One such line desynchronizes the caller for the rest of the session:
 * the reader stops on a tag it does not know, the `DONE` it was waiting
 * for stays in the pipe, and every command after that reads the previous
 * command's tail.  That is exactly how a run of the whole 68020 set died
 * on CALLM, which m68k-sail deliberately does not model.
 *
 * So the harness takes stdout for itself at start-up and points the
 * model's at stderr.  The model may print whatever it likes; the protocol
 * stays clean, and its diagnostics stay visible where diagnostics belong.
 */
static FILE *out;

/* Decision D7 (docs/DECISIONS.md §5): the test memory window. */
static uint32_t win_base = 0x00000000u;
static uint32_t win_size = 0x00010000u;

/* Pending SETs, applied at STEP in canonical element order (state.c). */
static uint64_t pend_val[128][2];
static bool pend_set[128];

/* Pending instruction bytes, placed at PC by STEP. */
static uint8_t op_bytes[32];
static size_t op_len;

static uint64_t pre_state[128][2];

static void die(const char *msg)
{
  fprintf(out, "ERR %s\n", msg);
  fflush(out);
}

/* --- hex ----------------------------------------------------------------- */

static int hexval(int c)
{
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

/* Parse a 0x-prefixed value of up to 128 bits into (lo, hi). Underscores
 * are ignored, as spec/FORMAT.md §2 asks of every reader. */
static bool parse_hex(const char *s, uint64_t out[2])
{
  out[0] = out[1] = 0;
  if (s[0] != '0' || (s[1] != 'x' && s[1] != 'X')) return false;
  s += 2;
  bool any = false;
  for (; *s && *s != '\n' && *s != ' '; s++) {
    if (*s == '_') continue;
    int v = hexval(*s);
    if (v < 0) return false;
    out[1] = (out[1] << 4) | (out[0] >> 60);
    out[0] = (out[0] << 4) | (uint64_t)v;
    any = true;
  }
  return any;
}

static void print_value(const char *name, uint16_t bits, const uint64_t v[2])
{
  int digits = (bits + 3) / 4;
  if (bits <= 64) {
    uint64_t mask = bits == 64 ? ~0ULL : ((1ULL << bits) - 1ULL);
    fprintf(out, "S %s 0x%0*" PRIX64 "\n", name, digits, v[0] & mask);
  } else {
    uint64_t hi = v[1] & ((1ULL << (bits - 64)) - 1ULL);
    fprintf(out, "S %s 0x%0*" PRIX64 "%016" PRIX64 "\n", name,
            digits - 16, hi, v[0]);
  }
}

static bool same(const uint64_t a[2], const uint64_t b[2])
{
  return a[0] == b[0] && a[1] == b[1];
}

/* --- commands ------------------------------------------------------------ */

static int element_index(const char *name)
{
  for (size_t i = 0; i < N_ELEMENTS; i++)
    if (!strcmp(ELEMENTS[i].name, name)) return (int)i;
  return -1;
}

static void do_reset(int cpu, int fpu)
{
  mem_record_end();
  mem_zero();
  harness_cpu = cpu;
  harness_fpu = fpu;
  zapi_reset((uint64_t)cpu, (uint64_t)fpu);
  memset(pend_set, 0, sizeof pend_set);
  op_len = 0;
}

static void emit_mem_run(uint32_t addr, const uint8_t *b, uint32_t len)
{
  fprintf(out, "M 0x%08" PRIX32 " ", addr);
  for (uint32_t i = 0; i < len; i++) fprintf(out, "%02X", b[i]);
  fputc('\n', out);
}

/*
 * Which vector number an exception took.
 *
 * The api does not report it — nothing a *program* can see says which
 * vector it went through, so api.sail is right not to invent an
 * accessor — but exception processing reads the vector longword at
 * VBR + 4*n (model/exceptions.sail), and the harness sees every byte
 * the model reads.  The vector fetch is the last thing exception
 * processing does before the handler's PC is committed, so the last
 * 4-byte read inside the 1 KiB vector table is the vector taken.
 *
 * Reported only when api_step said an exception was taken, so an
 * ordinary instruction that happens to load from the vector table as
 * data cannot be mistaken for one.
 */
static int exception_vector(void)
{
  size_t n;
  const access_t *a = mem_accesses(&n);
  uint32_t vbr = 0;
  uint64_t v[2];
  if (state_present("vbr") && state_get("vbr", v)) vbr = (uint32_t)v[0];
  for (size_t i = n; i > 0; i--) {
    const access_t *r = &a[i - 1];
    if (r->kind != ACC_READ || r->len != 4) continue;
    if (r->addr < vbr || r->addr >= vbr + 0x400u) continue;
    if ((r->addr - vbr) % 4u) continue;
    return (int)((r->addr - vbr) / 4u);
  }
  return -1;
}

static void do_step(void)
{
  /* 1. Apply pending SETs in canonical order.  Order matters: writing SR
   *    can change which stack pointer A7 aliases, so `sr.*` is ordered
   *    ahead of usp/isp/msp in the element table and applied first. */
  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (pend_set[i] && !state_set(ELEMENTS[i].name, pend_val[i]))
      die("set-failed");
  }
  memset(pend_set, 0, sizeof pend_set);

  /* 2. Place the instruction at PC (decision D1). */
  uint64_t pcv[2];
  state_get("pc", pcv);
  uint32_t pc = (uint32_t)pcv[0];
  for (size_t i = 0; i < op_len; i++) mem_poke(pc + (uint32_t)i, op_bytes[i]);

  /* 3. Snapshot, step with recording on, snapshot again. */
  mem_snapshot(win_base, win_size);
  state_snapshot(pre_state);

  mem_record_begin();
  uint64_t r = zapi_step(UNIT);
  mem_record_end();

  /* 4. Report. */
  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (!state_present(ELEMENTS[i].name)) continue;
    uint64_t v[2];
    state_get(ELEMENTS[i].name, v);
    print_value(ELEMENTS[i].name, ELEMENTS[i].bits, v);
  }
  mem_diff(emit_mem_run);
  for (size_t i = 0; i < N_ELEMENTS; i++) {
    if (!state_present(ELEMENTS[i].name)) continue;
    uint64_t v[2];
    state_get(ELEMENTS[i].name, v);
    if (!same(v, pre_state[i])) fprintf(out, "FW %s\n", ELEMENTS[i].name);
  }
  size_t n;
  const access_t *a = mem_accesses(&n);
  for (size_t i = 0; i < n; i++) {
    const char *tag = a[i].kind == ACC_READ ? "FMR"
                    : a[i].kind == ACC_WRITE ? "FMW" : "FF";
    fprintf(out, "%s 0x%08" PRIX32 " %" PRIu32 "\n", tag, a[i].addr, a[i].len);
  }
  if (r == 1) {
    int vec = exception_vector();
    if (vec < 0) fprintf(out, "EXC unknown\n");
    else fprintf(out, "EXC %d\n", vec);
  } else {
    fprintf(out, "EXC none\n");
  }
  if (r == 2) fprintf(out, "STOP\n");
  if (r == 3) fprintf(out, "HALT\n");
  if (r == 4) fprintf(out, "TODO model-stub\n");
  if (mem_record_overflowed()) fprintf(out, "ERR memory-tracking-overflow\n");
  fprintf(out, "DONE\n");
  fflush(out);
}

static void do_dis(uint32_t addr)
{
  /* `dis` walks the instruction stream itself, so recording must be off:
   * its reads are the harness asking a question, not an instruction's
   * footprint. */
  mem_record_end();
  sail_string s = NULL;
  CREATE(sail_string)(&s);
  zdis(&s, addr);
  fprintf(out, "D %s\n", s);
  KILL(sail_string)(&s);
  fflush(out);
}

int main(int argc, char **argv)
{
  /* Take stdout for the protocol and give the model stderr. */
  int fd = dup(1);
  out = fd >= 0 ? fdopen(fd, "w") : stdout;
  if (fd >= 0) dup2(2, 1);
  setvbuf(out, NULL, _IOFBF, 1 << 16);

  mem_init();
  model_init();
  do_reset(0, 0);

  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--elements")) {
      for (size_t j = 0; j < N_ELEMENTS; j++)
        fprintf(out, "%s %u\n", ELEMENTS[j].name, ELEMENTS[j].bits);
      fflush(out);
      return 0;
    }
  }

  char *line = NULL;
  size_t cap = 0;
  ssize_t len;
  while ((len = getline(&line, &cap, stdin)) > 0) {
    while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r'))
      line[--len] = 0;
    if (!*line) continue;
    char *cmd = strtok(line, " ");
    if (!cmd) continue;

    if (!strcmp(cmd, "QUIT")) break;

    if (!strcmp(cmd, "RESET")) {
      char *c = strtok(NULL, " "), *f = strtok(NULL, " ");
      do_reset(c ? atoi(c) : 0, f ? atoi(f) : 0);
    } else if (!strcmp(cmd, "WINDOW")) {
      uint64_t b[2], s[2];
      char *ba = strtok(NULL, " "), *sa = strtok(NULL, " ");
      if (!ba || !sa || !parse_hex(ba, b) || !parse_hex(sa, s)) { die("bad-window"); continue; }
      win_base = (uint32_t)b[0];
      win_size = (uint32_t)s[0];
    } else if (!strcmp(cmd, "SET")) {
      char *name = strtok(NULL, " "), *val = strtok(NULL, " ");
      uint64_t v[2];
      if (!name || !val || !parse_hex(val, v)) { die("bad-set"); continue; }
      int idx = element_index(name);
      if (idx < 0) { die("unknown-element"); continue; }
      pend_val[idx][0] = v[0];
      pend_val[idx][1] = v[1];
      pend_set[idx] = true;
    } else if (!strcmp(cmd, "MEM")) {
      char *aa = strtok(NULL, " "), *data = strtok(NULL, " ");
      uint64_t a[2];
      if (!aa || !data || !parse_hex(aa, a)) { die("bad-mem"); continue; }
      size_t n = strlen(data);
      if (n % 2) { die("bad-mem-hex"); continue; }
      for (size_t i = 0; i < n; i += 2) {
        int hi = hexval(data[i]), lo = hexval(data[i + 1]);
        if (hi < 0 || lo < 0) { die("bad-mem-hex"); break; }
        mem_poke((uint32_t)a[0] + (uint32_t)(i / 2), (uint8_t)((hi << 4) | lo));
      }
    } else if (!strcmp(cmd, "FILL")) {
      char *aa = strtok(NULL, " "), *la = strtok(NULL, " "), *sa = strtok(NULL, " ");
      uint64_t a[2], l[2], s[2];
      if (!aa || !la || !sa || !parse_hex(aa, a) || !parse_hex(la, l)
          || !parse_hex(sa, s)) { die("bad-fill"); continue; }
      mem_fill((uint32_t)a[0], (uint32_t)l[0], s[0]);
    } else if (!strcmp(cmd, "OPCODE")) {
      char *data = strtok(NULL, " ");
      if (!data) { die("bad-opcode"); continue; }
      size_t n = strlen(data);
      if (n % 2 || n / 2 > sizeof op_bytes) { die("bad-opcode-hex"); continue; }
      op_len = n / 2;
      for (size_t i = 0; i < op_len; i++)
        op_bytes[i] = (uint8_t)((hexval(data[2 * i]) << 4) | hexval(data[2 * i + 1]));
    } else if (!strcmp(cmd, "CHOICE")) {
      char *ia = strtok(NULL, " "), *va = strtok(NULL, " ");
      uint64_t id[2], v[2];
      if (!ia || !va || !parse_hex(ia, id) || !parse_hex(va, v)) { die("bad-choice"); continue; }
      zapi_set_choice(id[0], v[0]);
    } else if (!strcmp(cmd, "STEP")) {
      do_step();
    } else if (!strcmp(cmd, "DIS")) {
      char *aa = strtok(NULL, " ");
      uint64_t a[2];
      if (!aa || !parse_hex(aa, a)) { die("bad-dis"); continue; }
      do_dis((uint32_t)a[0]);
    } else if (!strcmp(cmd, "CHOICES")) {
      /* The model choices api.sail exposes, as many as it says it has.
       * Reported rather than assumed, so the generator stamps every file
       * with the reading of the manuals its vectors were produced under,
       * and can screen a candidate for sensitivity to one
       * (spec/FORMAT.md §9). */
      for (int id = 0; id < (int)zapi_choice_count(UNIT); id++)
        fprintf(out, "C 0x%04X 0x%08" PRIX64 "\n", id,
                zapi_get_choice((uint64_t)id));
      fprintf(out, "DONE\n");
      fflush(out);
    } else if (!strcmp(cmd, "ELEMENTS")) {
      for (size_t j = 0; j < N_ELEMENTS; j++)
        fprintf(out, "E %s %u\n", ELEMENTS[j].name, ELEMENTS[j].bits);
      fprintf(out, "DONE\n");
      fflush(out);
    } else {
      die("unknown-command");
    }
  }
  free(line);
  model_fini();
  return 0;
}
