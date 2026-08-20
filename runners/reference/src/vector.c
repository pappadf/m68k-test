/*
 * vector.c — loading vector files.
 *
 * Everything spec/FORMAT.md says a reader MUST reject is rejected here,
 * with a message.  Everything it says a reader MUST tolerate — lower-case
 * hex, `_` separators, unknown keys in a higher minor version — is
 * tolerated.  The asymmetry is deliberate and is FORMAT.md §2: writers
 * are strict so that a generator typo is caught at publish time; readers
 * are lenient so that a hand-written vector is usable.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <zlib.h>

#include "json.h"
#include "runner.h"

#define ERR(...) do { snprintf(err, errlen, __VA_ARGS__); return false; } while (0)

static int hexdigit(int c)
{
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

/* A 0x-prefixed scalar, zero-padded to `bits`.  Underscores ignored. */
static bool parse_scalar(const char *s, uint16_t bits, evalue *out,
                         char *err, size_t errlen)
{
  if (!s) ERR("expected a hex string");
  if (s[0] != '0' || (s[1] != 'x' && s[1] != 'X')) ERR("missing 0x prefix: %s", s);
  s += 2;
  int digits = 0;
  evalue v = { 0, 0 };
  for (const char *q = s; *q; q++) {
    if (*q == '_') continue;
    int d = hexdigit(*q);
    if (d < 0) ERR("not a hex digit: %c", *q);
    v.hi = (v.hi << 4) | (v.lo >> 60);
    v.lo = (v.lo << 4) | (uint64_t)d;
    digits++;
  }
  int want = (bits + 3) / 4;
  if (digits != want) ERR("%d hex digits, expected %d for a %u-bit element",
                          digits, want, (unsigned)bits);
  if (bits < 64 && (v.lo >> bits)) ERR("value does not fit in %u bits",
                                       (unsigned)bits);
  *out = v;
  return true;
}

static bool parse_bytes(const char *s, uint8_t **out, uint32_t *len,
                        char *err, size_t errlen)
{
  size_t n = 0;
  for (const char *q = s; *q; q++) if (*q != '_') n++;
  if (!n || n % 2) ERR("byte string must be a non-empty even run of hex digits");
  uint8_t *b = malloc(n / 2);
  if (!b) ERR("out of memory");
  size_t i = 0;
  int hi = -1;
  for (const char *q = s; *q; q++) {
    if (*q == '_') continue;
    int d = hexdigit(*q);
    if (d < 0) { free(b); ERR("not a hex digit: %c", *q); }
    if (hi < 0) hi = d;
    else { b[i++] = (uint8_t)((hi << 4) | d); hi = -1; }
  }
  *out = b;
  *len = (uint32_t)(n / 2);
  return true;
}

/* --- reading the container ---------------------------------------------- */

static char *read_all(const char *path, size_t *len, char *err, size_t errlen)
{
  gzFile f = gzopen(path, "rb");
  if (!f) { snprintf(err, errlen, "cannot open %s", path); return NULL; }
  size_t cap = 1 << 16, n = 0;
  char *buf = malloc(cap);
  if (!buf) { gzclose(f); snprintf(err, errlen, "out of memory"); return NULL; }
  for (;;) {
    if (n == cap) {
      cap *= 2;
      char *bigger = realloc(buf, cap);
      if (!bigger) { free(buf); gzclose(f); snprintf(err, errlen, "out of memory"); return NULL; }
      buf = bigger;
    }
    int got = gzread(f, buf + n, (unsigned)(cap - n));
    if (got < 0) { free(buf); gzclose(f); snprintf(err, errlen, "read error"); return NULL; }
    if (got == 0) break;
    n += (size_t)got;
  }
  gzclose(f);
  *len = n;
  return buf;
}

/* --- state objects ------------------------------------------------------- */

typedef struct {
  elemval *vals; size_t n, cap;
  memrange *mem; size_t nmem, capmem;
} statebuf;

static bool push_val(statebuf *sb, int idx, evalue v, char *err, size_t errlen)
{
  if (sb->n == sb->cap) {
    sb->cap = sb->cap ? sb->cap * 2 : 16;
    elemval *bigger = realloc(sb->vals, sb->cap * sizeof *bigger);
    if (!bigger) ERR("out of memory");
    sb->vals = bigger;
  }
  sb->vals[sb->n].index = idx;
  sb->vals[sb->n].value = v;
  sb->n++;
  return true;
}

static bool load_indexed(statebuf *sb, const json_value *obj, const char *prefix,
                         int count, uint16_t bits, char *err, size_t errlen)
{
  if (!json_is(obj, JSON_OBJECT)) ERR("%s must be an object", prefix);
  for (size_t i = 0; i < obj->as.object.count; i++) {
    const char *k = obj->as.object.keys[i];
    if (!k[0] || k[1] || k[0] < '0' || k[0] >= '0' + count)
      ERR("%s[%s] is out of range", prefix, k);
    char name[8];
    snprintf(name, sizeof name, "%s%c", prefix, k[0]);
    int idx = element_index(name);
    if (idx < 0) ERR("unknown element %s", name);
    evalue v;
    if (!parse_scalar(json_string(obj->as.object.values[i]), bits, &v, err, errlen))
      return false;
    if (!push_val(sb, idx, v, err, errlen)) return false;
  }
  return true;
}

static bool load_state(statebuf *sb, const json_value *obj, bool is_initial,
                       char *err, size_t errlen)
{
  memset(sb, 0, sizeof *sb);
  if (!json_is(obj, JSON_OBJECT)) ERR("state must be an object");
  for (size_t i = 0; i < obj->as.object.count; i++) {
    const char *key = obj->as.object.keys[i];
    const json_value *val = obj->as.object.values[i];
    if (!strcmp(key, "sr")) {
      if (!json_is(val, JSON_OBJECT)) ERR("sr must be an object");
      for (size_t j = 0; j < val->as.object.count; j++) {
        char name[8];
        snprintf(name, sizeof name, "sr.%s", val->as.object.keys[j]);
        int idx = element_index(name);
        if (idx < 0) ERR("unknown status-register field %s", name);
        evalue v;
        if (!parse_scalar(json_string(val->as.object.values[j]),
                          ELEMENTS[idx].bits, &v, err, errlen)) return false;
        if (!push_val(sb, idx, v, err, errlen)) return false;
      }
    } else if (!strcmp(key, "d")) {
      if (!load_indexed(sb, val, "d", 8, 32, err, errlen)) return false;
    } else if (!strcmp(key, "a")) {
      if (!load_indexed(sb, val, "a", 7, 32, err, errlen)) return false;
    } else if (!strcmp(key, "fp")) {
      if (!load_indexed(sb, val, "fp", 8, 80, err, errlen)) return false;
    } else if (!strcmp(key, "mem")) {
      if (!json_is(val, JSON_ARRAY)) ERR("mem must be an array");
      sb->nmem = val->as.array.count;
      sb->mem = calloc(sb->nmem ? sb->nmem : 1, sizeof *sb->mem);
      if (!sb->mem) ERR("out of memory");
      for (size_t j = 0; j < sb->nmem; j++) {
        const json_value *e = val->as.array.items[j];
        evalue a;
        if (!parse_scalar(json_string(json_get(e, "addr")), 32, &a, err, errlen))
          return false;
        const char *bytes = json_string(json_get(e, "bytes"));
        if (!bytes) ERR("mem entry needs a bytes string");
        sb->mem[j].addr = (uint32_t)a.lo;
        if (!parse_bytes(bytes, &sb->mem[j].bytes, &sb->mem[j].len, err, errlen))
          return false;
      }
    } else {
      int idx = element_index(key);
      /* A higher MINOR may add elements this reader does not know
       * (FORMAT.md §10).  Ignoring one is REQUIRED of a runtime reader —
       * and is safe, because an unknown element cannot be compared, so
       * it can only make the check weaker, never wrong. */
      if (idx < 0) continue;
      if (is_initial && (!strcmp(key, "pstate") || !strcmp(key, "rsto")))
        ERR("%s is an output and must not appear in initial", key);
      evalue v;
      if (!parse_scalar(json_string(val), ELEMENTS[idx].bits, &v, err, errlen))
        return false;
      if (!push_val(sb, idx, v, err, errlen)) return false;
    }
  }
  return true;
}

/* --- the file ------------------------------------------------------------ */

static bool load_vector(vector_t *vec, const json_value *v, uint32_t wbase,
                        uint32_t wsize, char *err, size_t errlen)
{
  memset(vec, 0, sizeof *vec);
  const char *name = json_string(json_get(v, "name"));
  if (!name) ERR("vector has no name");
  vec->name = strdup(name);
  const char *asm_text = json_string(json_get(v, "asm"));
  vec->asm_text = strdup(asm_text ? asm_text : "");

  const char *op = json_string(json_get(v, "opcode"));
  if (!op) ERR("%s: no opcode", name);
  uint8_t *bytes = NULL;
  uint32_t len = 0;
  if (!parse_bytes(op, &bytes, &len, err, errlen)) return false;
  if (len < 2 || len > sizeof vec->opcode || len % 2) {
    free(bytes);
    ERR("%s: opcode is %u bytes; an m68k instruction is whole 16-bit words, "
        "two to twenty-two bytes", name, len);
  }
  memcpy(vec->opcode, bytes, len);
  vec->opcode_len = len;
  free(bytes);

  statebuf ini, fin;
  if (!load_state(&ini, json_get(v, "initial"), true, err, errlen)) return false;
  if (!load_state(&fin, json_get(v, "final"), false, err, errlen)) return false;
  vec->initial = ini.vals; vec->n_initial = ini.n;
  vec->initial_mem = ini.mem; vec->n_initial_mem = ini.nmem;
  vec->final = fin.vals; vec->n_final = fin.n;
  vec->final_mem = fin.mem; vec->n_final_mem = fin.nmem;

  int pc_idx = element_index("pc");
  bool have_pc = false;
  for (size_t i = 0; i < vec->n_initial; i++)
    if (vec->initial[i].index == pc_idx) {
      vec->pc = (uint32_t)vec->initial[i].value.lo;
      have_pc = true;
    }
  if (!have_pc) ERR("%s: initial.pc is required", name);
  if (vec->pc % 2) ERR("%s: initial.pc 0x%08X is odd", name, vec->pc);
  if (vec->pc < wbase || (uint64_t)vec->pc + len > (uint64_t)wbase + wsize)
    ERR("%s: the instruction is not inside the memory window", name);
  bool final_pc = false;
  for (size_t i = 0; i < vec->n_final; i++)
    if (vec->final[i].index == pc_idx) final_pc = true;
  if (!final_pc) ERR("%s: final.pc is required", name);

  const json_value *und = json_get(v, "undefined");
  if (!und) ERR("%s: undefined is required (it may be empty)", name);
  if (!json_is(und, JSON_ARRAY)) ERR("%s: undefined must be an array", name);
  vec->undefined = calloc(und->as.array.count + 1, sizeof(int));
  vec->undefined_mem = calloc(und->as.array.count + 1, sizeof(memrange));
  for (size_t i = 0; i < und->as.array.count; i++) {
    const char *n = json_string(und->as.array.items[i]);
    if (!n) ERR("%s: undefined entries must be strings", name);
    if (!strncmp(n, "mem:", 4)) {
      unsigned long addr = 0, width = 0;
      if (sscanf(n, "mem:0x%8lX+%lu", &addr, &width) != 2 || !width)
        ERR("%s: malformed memory element name %s", name, n);
      vec->undefined_mem[vec->n_undefined_mem].addr = (uint32_t)addr;
      vec->undefined_mem[vec->n_undefined_mem].len = (uint32_t)width;
      vec->n_undefined_mem++;
    } else {
      int idx = element_index(n);
      /* Unknown here means a MINOR the reader does not implement; the
       * conservative reading of "do not check it" is to treat it as
       * undefined, which is what the list means anyway. */
      if (idx >= 0) vec->undefined[vec->n_undefined++] = idx;
    }
  }

  const json_value *exc = json_get(v, "exception");
  if (!exc) ERR("%s: exception is required (use null)", name);
  if (json_is(exc, JSON_OBJECT)) {
    vec->has_exception = true;
    vec->exc_vector = (int)json_int(json_get(exc, "vector"), -1);
  } else if (!json_is(exc, JSON_NULL)) {
    ERR("%s: exception must be an object or null", name);
  }

  const json_value *flags = json_get(v, "flags");
  if (!json_is(flags, JSON_OBJECT)) ERR("%s: flags is required", name);
  const json_value *st = json_get(flags, "stopped");
  const json_value *ha = json_get(flags, "halted");
  vec->flag_stopped = json_is(st, JSON_BOOL) && st->as.boolean;
  vec->flag_halted = json_is(ha, JSON_BOOL) && ha->as.boolean;
  return true;
}

bool vfile_load(const char *path, vfile_t *out, char *err, size_t errlen)
{
  memset(out, 0, sizeof *out);
  out->path = strdup(path);
  size_t len = 0;
  char *text = read_all(path, &len, err, errlen);
  if (!text) return false;

  char jerr[160] = { 0 };
  json_value *doc = json_parse(text, len, jerr, sizeof jerr);
  free(text);
  if (!doc) ERR("%s: malformed JSON %s", path, jerr);

  const char *fmt = json_string(json_get(doc, "format"));
  if (!fmt) { json_free(doc); ERR("%s: no format key", path); }
  if (fmt[0] != '1' || fmt[1] != '.') {
    char v[16];
    snprintf(v, sizeof v, "%s", fmt);
    json_free(doc);
    ERR("%s: format version %s has a major this runner does not implement "
        "(this runner implements 1.x)", path, v);
  }

  const json_value *prov = json_get(doc, "provenance");
  const json_value *machine = json_get(prov, "machine");
  const char *cpu = json_string(json_get(machine, "cpu"));
  const char *fpu = json_string(json_get(machine, "fpu"));
  if (!cpu || !fpu) { json_free(doc); ERR("%s: provenance.machine is required", path); }
  out->cpu = strdup(cpu);
  out->fpu = strdup(fpu);
  const char *tier = json_string(json_get(prov, "tier"));
  out->tier = strdup(tier ? tier : "");
  const char *instr = json_string(json_get(prov, "instruction"));
  out->instruction = strdup(instr ? instr : "");
  const char *mc = json_string(json_get(json_get(prov, "model"), "commit"));
  out->model_commit = strdup(mc ? mc : "");
  const json_value *norm = json_get(prov, "normative");
  out->normative = !json_is(norm, JSON_BOOL) || norm->as.boolean;

  /* RUNNING.md §11: read the window, never hard-code it. */
  const json_value *win = json_get(prov, "mem_window");
  evalue base, size;
  if (!parse_scalar(json_string(json_get(win, "base")), 32, &base, err, errlen)
      || !parse_scalar(json_string(json_get(win, "size")), 32, &size, err, errlen)) {
    json_free(doc);
    return false;
  }
  out->window_base = (uint32_t)base.lo;
  out->window_size = (uint32_t)size.lo;

  const json_value *vs = json_get(doc, "vectors");
  if (!json_is(vs, JSON_ARRAY)) { json_free(doc); ERR("%s: vectors must be an array", path); }
  out->count = vs->as.array.count;
  out->vectors = calloc(out->count ? out->count : 1, sizeof(vector_t));
  if (!out->vectors) { json_free(doc); ERR("out of memory"); }
  for (size_t i = 0; i < out->count; i++) {
    if (!load_vector(&out->vectors[i], vs->as.array.items[i],
                     out->window_base, out->window_size, err, errlen)) {
      json_free(doc);
      return false;
    }
  }
  json_free(doc);
  return true;
}

void vfile_free(vfile_t *f)
{
  for (size_t i = 0; i < f->count; i++) {
    vector_t *v = &f->vectors[i];
    free(v->name); free(v->asm_text);
    free(v->initial); free(v->final);
    for (size_t j = 0; j < v->n_initial_mem; j++) free(v->initial_mem[j].bytes);
    for (size_t j = 0; j < v->n_final_mem; j++) free(v->final_mem[j].bytes);
    free(v->initial_mem); free(v->final_mem);
    free(v->undefined); free(v->undefined_mem);
  }
  free(f->vectors);
  free(f->path); free(f->cpu); free(f->fpu); free(f->tier);
  free(f->instruction); free(f->model_commit);
  memset(f, 0, sizeof *f);
}
