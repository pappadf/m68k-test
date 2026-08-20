#!/bin/sh
# End-to-end checks for the reference runner.
#
# Every one of these is a way the runner could pass without testing
# anything, which is the failure mode that matters most in a conformance
# tool: a runner that reports green on a suite it did not really run is
# worse than no runner at all.
#
#   sh runners/reference/tests/run_e2e.sh [path-to-vectors]

set -e

here=$(dirname "$0")
runner="$here/../m68k-runner"
vectors=${1:-"$here/../../../vectors/smoke"}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

fail() { echo "FAIL: $*"; exit 1; }
ok()   { echo "  ok  $*"; }

[ -x "$runner" ] || fail "no runner at $runner (run: make runner)"
[ -d "$vectors" ] || fail "no vectors at $vectors"

echo "1. the tier replays clean under the dry-run backend"
"$runner" --backend dry-run --replays 2 "$vectors" > "$tmp/dry.log" 2>&1 \
  || fail "dry run reported failures; see $tmp/dry.log"
ok "dry run"

echo "2. an injected fault MUST be reported"
if "$runner" --backend dry-run --replays 1 --fault d0=0x1 "$vectors" >/dev/null 2>&1
then
  fail "the injected fault was not detected — the comparison engine is
        passing vacuously, so a green run means nothing"
fi
ok "negative control"

echo "3. zero vector files is a failure, not a 100% pass rate"
mkdir -p "$tmp/empty"
if "$runner" --backend dry-run "$tmp/empty" >/dev/null 2>&1; then
  fail "an empty directory reported success"
fi
ok "empty tier refused"

echo "4. an unimplemented format major is refused with a diagnostic"
cat > "$tmp/future.json" <<'EOF'
{"format":"9.0","provenance":{},"vectors":[]}
EOF
"$runner" --backend dry-run "$tmp/future.json" > "$tmp/future.log" 2>&1 || true
grep -q "major" "$tmp/future.log" || fail "no diagnostic naming the version"
ok "future format refused"

echo "5. malformed JSON is refused, not guessed at"
printf '{"format":"1.0",}\n' > "$tmp/bad.json"
"$runner" --backend dry-run "$tmp/bad.json" > "$tmp/bad.log" 2>&1 || true
grep -q "malformed JSON" "$tmp/bad.log" || fail "trailing comma accepted"
ok "malformed JSON refused"

echo "6. the seed is logged on every run"
"$runner" --backend dry-run --seed 0x1234 --replays 1 "$vectors" \
  | grep -q "seed 0x0000000000001234" || fail "the seed was not logged"
ok "seed logged"

echo "7. the same seed produces the same run"
"$runner" --backend dry-run --seed 7 --replays 2 "$vectors" > "$tmp/a.log" 2>&1
"$runner" --backend dry-run --seed 7 --replays 2 "$vectors" > "$tmp/b.log" 2>&1
cmp -s "$tmp/a.log" "$tmp/b.log" || fail "two runs at one seed differed"
ok "reproducible"

echo
echo "all end-to-end checks passed"
