/*
 * json.h — a small, strict JSON DOM.
 *
 * Strict on purpose.  A runner that silently accepts a duplicate key, a
 * trailing comma or trailing data is a runner that will one day accept a
 * malformed vector and report a pass, and the whole value of this suite
 * rests on that not happening.  Everything the parser rejects is
 * rejected with a message naming the byte offset.
 */
#ifndef M68K_JSON_H
#define M68K_JSON_H

#include <stdbool.h>
#include <stddef.h>

typedef enum {
  JSON_NULL, JSON_BOOL, JSON_NUMBER, JSON_STRING, JSON_ARRAY, JSON_OBJECT
} json_type;

typedef struct json_value json_value;

struct json_value {
  json_type type;
  union {
    bool boolean;
    double number;
    char *string;                       /* NUL-terminated, unescaped */
    struct { json_value **items; size_t count; } array;
    struct { char **keys; json_value **values; size_t count; } object;
  } as;
};

/* Parse a whole document.  Returns NULL and fills `err` on failure. */
json_value *json_parse(const char *text, size_t len, char *err, size_t errlen);
void json_free(json_value *v);

const json_value *json_get(const json_value *obj, const char *key);
const char *json_string(const json_value *v);
bool json_is(const json_value *v, json_type t);
long json_int(const json_value *v, long fallback);

#endif
