#!/bin/bash
# Build only into a new staging directory. No login items or live files are changed.
set -euo pipefail
umask 077
: "${WK:?pinned checkout required}" "${STAGE:?new absolute directory required}"
case "$STAGE" in /*) ;; *) exit 2 ;; esac
test "$(uname -sm)" = "Darwin arm64"
cd "$WK"
test "$(git rev-parse HEAD)" = "71c32af9273482e0dad013d0e3bea2f4d719516c"
test -z "$(git status --porcelain)"
test "$(sysctl -n kern.memorystatus_vm_pressure_level)" != 4
mkdir "$STAGE"
cp go.mod "$STAGE/standard.mod"
cp go.sum "$STAGE/standard.sum"
src="$(go env GOMODCACHE)/github.com/shoenig/go-m1cpu@v0.1.6"
cp -R "$src" "$STAGE/m1cpu"
chmod u+w "$STAGE/m1cpu" "$STAGE/m1cpu/cpu.go"
python3 - "$STAGE/m1cpu/cpu.go" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
line = "// CFIndex size = CFDataGetLength(cfData);"
code = p.read_text()
if code.count(line) != 1:
    raise SystemExit("Check go-m1cpu version")
p.write_text(code.replace(line, """// if (!cfData || CFGetTypeID(cfData) != CFDataGetTypeID()) return 0;
// CFIndex size = CFDataGetLength(cfData);
// if (size < 8) return 0;"""))
PY
export CGO_CFLAGS="-Wno-deprecated-declarations" CGO_LDFLAGS="-Wl,-no_warn_duplicate_libraries" CGO_ENABLED=1 GOMAXPROCS=1 GOMEMLIMIT=480MiB GOPROXY=off
go mod edit -modfile="$STAGE/standard.mod" -replace="github.com/shoenig/go-m1cpu=$STAGE/m1cpu"
nice -n 15 go build -p 1 -modfile="$STAGE/standard.mod" -ldflags="-w -s -X github.com/Tencent/WeKnora/internal/handler.Version=0.9.1 -X github.com/Tencent/WeKnora/internal/handler.Edition=standard -X github.com/Tencent/WeKnora/internal/handler.CommitID=71c32af -X google.golang.org/protobuf/reflect/protoregistry.conflictPolicy=warn" -o "$STAGE/WeKnora" ./cmd/server
