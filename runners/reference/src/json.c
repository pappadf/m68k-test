#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "json.h"

typedef struct {
  const char *p, *end, *start;
  char *err;
  size_t errlen;
  int depth;
} parser;

/* Deep nesting is a denial-of-service shape, not a vector. */
#define MAX_DEPTH 32

static json_value *parse_value(parser *ps);

static void fail(parser *ps, const char *msg)
{
  if (ps->err && !*ps->err)
    snprintf(ps->err, ps->errlen, "at byte %ld: %s",
             (long)(ps->p - ps->start), msg);
}

static void skip_ws(parser *ps)
{
  while (ps->p < ps->end
         && (*ps->p == ' ' || *ps->p == '\t' || *ps->p == '\n' || *ps->p == '\r'))
    ps->p++;
}

static json_value *alloc(json_type t)
{
  json_value *v = calloc(1, sizeof *v);
  if (v) v->type = t;
  return v;
}

static char *parse_string_raw(parser *ps)
{
  if (ps->p >= ps->end || *ps->p != '"') { fail(ps, "expected a string"); return NULL; }
  ps->p++;
  size_t cap = 32, n = 0;
  char *out = malloc(cap);
  if (!out) return NULL;
  while (ps->p < ps->end && *ps->p != '"') {
    char c = *ps->p++;
    if (c == '\\') {
      if (ps->p >= ps->end) break;
      char e = *ps->p++;
      switch (e) {
        case '"': c = '"'; break;
        case '\\': c = '\\'; break;
        case '/': c = '/'; break;
        case 'b': c = '\b'; break;
        case 'f': c = '\f'; break;
        case 'n': c = '\n'; break;
        case 'r': c = '\r'; break;
        case 't': c = '\t'; break;
        case 'u': {
          /* The format is ASCII in practice; \u is accepted for the
           * Basic Latin range only, and anything else is refused rather
           * than mangled. */
          if (ps->end - ps->p < 4) { free(out); fail(ps, "short \\u escape"); return NULL; }
          unsigned cp = 0;
          for (int i = 0; i < 4; i++) {
            char h = ps->p[i];
            cp <<= 4;
            if (h >= '0' && h <= '9') cp |= (unsigned)(h - '0');
            else if (h >= 'a' && h <= 'f') cp |= (unsigned)(h - 'a' + 10);
            else if (h >= 'A' && h <= 'F') cp |= (unsigned)(h - 'A' + 10);
            else { free(out); fail(ps, "bad \\u escape"); return NULL; }
          }
          ps->p += 4;
          if (cp > 0x7F) { free(out); fail(ps, "non-ASCII \\u escape"); return NULL; }
          c = (char)cp;
          break;
        }
        default: free(out); fail(ps, "unknown escape"); return NULL;
      }
    } else if ((unsigned char)c < 0x20) {
      free(out); fail(ps, "raw control character in string"); return NULL;
    }
    if (n + 1 >= cap) {
      cap *= 2;
      char *bigger = realloc(out, cap);
      if (!bigger) { free(out); return NULL; }
      out = bigger;
    }
    out[n++] = c;
  }
  if (ps->p >= ps->end) { free(out); fail(ps, "unterminated string"); return NULL; }
  ps->p++;
  out[n] = 0;
  return out;
}

static json_value *parse_object(parser *ps)
{
  json_value *v = alloc(JSON_OBJECT);
  if (!v) return NULL;
  ps->p++;                                 /* '{' */
  skip_ws(ps);
  if (ps->p < ps->end && *ps->p == '}') { ps->p++; return v; }
  size_t cap = 8;
  v->as.object.keys = malloc(cap * sizeof(char *));
  v->as.object.values = malloc(cap * sizeof(json_value *));
  if (!v->as.object.keys || !v->as.object.values) { json_free(v); return NULL; }
  for (;;) {
    skip_ws(ps);
    char *key = parse_string_raw(ps);
    if (!key) { json_free(v); return NULL; }
    for (size_t i = 0; i < v->as.object.count; i++) {
      if (!strcmp(v->as.object.keys[i], key)) {
        free(key); json_free(v); fail(ps, "duplicate object key"); return NULL;
      }
    }
    skip_ws(ps);
    if (ps->p >= ps->end || *ps->p != ':') {
      free(key); json_free(v); fail(ps, "expected ':'"); return NULL;
    }
    ps->p++;
    json_value *val = parse_value(ps);
    if (!val) { free(key); json_free(v); return NULL; }
    if (v->as.object.count == cap) {
      cap *= 2;
      char **k = realloc(v->as.object.keys, cap * sizeof(char *));
      json_value **vals = realloc(v->as.object.values, cap * sizeof(json_value *));
      if (!k || !vals) { free(key); json_free(val); json_free(v); return NULL; }
      v->as.object.keys = k;
      v->as.object.values = vals;
    }
    v->as.object.keys[v->as.object.count] = key;
    v->as.object.values[v->as.object.count] = val;
    v->as.object.count++;
    skip_ws(ps);
    if (ps->p < ps->end && *ps->p == ',') { ps->p++; continue; }
    if (ps->p < ps->end && *ps->p == '}') { ps->p++; return v; }
    json_free(v); fail(ps, "expected ',' or '}'"); return NULL;
  }
}

static json_value *parse_array(parser *ps)
{
  json_value *v = alloc(JSON_ARRAY);
  if (!v) return NULL;
  ps->p++;
  skip_ws(ps);
  if (ps->p < ps->end && *ps->p == ']') { ps->p++; return v; }
  size_t cap = 8;
  v->as.array.items = malloc(cap * sizeof(json_value *));
  if (!v->as.array.items) { json_free(v); return NULL; }
  for (;;) {
    json_value *item = parse_value(ps);
    if (!item) { json_free(v); return NULL; }
    if (v->as.array.count == cap) {
      cap *= 2;
      json_value **items = realloc(v->as.array.items, cap * sizeof(json_value *));
      if (!items) { json_free(item); json_free(v); return NULL; }
      v->as.array.items = items;
    }
    v->as.array.items[v->as.array.count++] = item;
    skip_ws(ps);
    if (ps->p < ps->end && *ps->p == ',') { ps->p++; skip_ws(ps); continue; }
    if (ps->p < ps->end && *ps->p == ']') { ps->p++; return v; }
    json_free(v); fail(ps, "expected ',' or ']'"); return NULL;
  }
}

static json_value *parse_value(parser *ps)
{
  skip_ws(ps);
  if (ps->p >= ps->end) { fail(ps, "unexpected end of input"); return NULL; }
  if (++ps->depth > MAX_DEPTH) { fail(ps, "nesting too deep"); return NULL; }
  json_value *v = NULL;
  switch (*ps->p) {
    case '{': v = parse_object(ps); break;
    case '[': v = parse_array(ps); break;
    case '"': {
      char *s = parse_string_raw(ps);
      if (s) { v = alloc(JSON_STRING); if (v) v->as.string = s; else free(s); }
      break;
    }
    case 't':
      if (ps->end - ps->p >= 4 && !memcmp(ps->p, "true", 4)) {
        ps->p += 4; v = alloc(JSON_BOOL); if (v) v->as.boolean = true;
      } else fail(ps, "expected true");
      break;
    case 'f':
      if (ps->end - ps->p >= 5 && !memcmp(ps->p, "false", 5)) {
        ps->p += 5; v = alloc(JSON_BOOL); if (v) v->as.boolean = false;
      } else fail(ps, "expected false");
      break;
    case 'n':
      if (ps->end - ps->p >= 4 && !memcmp(ps->p, "null", 4)) {
        ps->p += 4; v = alloc(JSON_NULL);
      } else fail(ps, "expected null");
      break;
    default: {
      char *endp = NULL;
      double d = strtod(ps->p, &endp);
      if (endp == ps->p) { fail(ps, "expected a value"); break; }
      ps->p = endp;
      v = alloc(JSON_NUMBER);
      if (v) v->as.number = d;
      break;
    }
  }
  ps->depth--;
  return v;
}

json_value *json_parse(const char *text, size_t len, char *err, size_t errlen)
{
  if (err && errlen) *err = 0;
  parser ps = { text, text + len, text, err, errlen, 0 };
  json_value *v = parse_value(&ps);
  if (!v) return NULL;
  skip_ws(&ps);
  if (ps.p != ps.end) {
    json_free(v);
    fail(&ps, "trailing data after the document");
    return NULL;
  }
  return v;
}

void json_free(json_value *v)
{
  if (!v) return;
  switch (v->type) {
    case JSON_STRING: free(v->as.string); break;
    case JSON_ARRAY:
      for (size_t i = 0; i < v->as.array.count; i++) json_free(v->as.array.items[i]);
      free(v->as.array.items);
      break;
    case JSON_OBJECT:
      for (size_t i = 0; i < v->as.object.count; i++) {
        free(v->as.object.keys[i]);
        json_free(v->as.object.values[i]);
      }
      free(v->as.object.keys);
      free(v->as.object.values);
      break;
    default: break;
  }
  free(v);
}

const json_value *json_get(const json_value *obj, const char *key)
{
  if (!obj || obj->type != JSON_OBJECT) return NULL;
  for (size_t i = 0; i < obj->as.object.count; i++)
    if (!strcmp(obj->as.object.keys[i], key)) return obj->as.object.values[i];
  return NULL;
}

const char *json_string(const json_value *v)
{
  return (v && v->type == JSON_STRING) ? v->as.string : NULL;
}

bool json_is(const json_value *v, json_type t) { return v && v->type == t; }

long json_int(const json_value *v, long fallback)
{
  return (v && v->type == JSON_NUMBER) ? (long)v->as.number : fallback;
}
