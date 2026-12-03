#!/usr/bin/env bash
# Roda o TLC em todas as especificacoes de tla/. Falha se houver contraexemplo.
# Uso: TLA2TOOLS=/caminho/tla2tools.jar tools/run_tla.sh
set -euo pipefail
JAR="${TLA2TOOLS:-/tmp/claude-0/tlc/tla2tools.jar}"
[ -f "$JAR" ] || { echo "tla2tools.jar nao encontrado (defina TLA2TOOLS)"; exit 3; }
cd "$(dirname "$0")/../tla"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
for cfg in *.cfg; do
  m="${cfg%.cfg}"; cp "$m.tla" "$m.cfg" "$work/"
  echo "== $m"
  (cd "$work" && java -cp "$JAR" tlc2.TLC -workers 2 -config "$m.cfg" "$m" 2>&1 | tee "$m.out" | grep -E "Model checking completed|states generated|Error:" ) 
  grep -q "Model checking completed. No error has been found." "$work/$m.out" || { echo "FALHOU: $m"; exit 1; }
done
echo "TLA: sem contraexemplo nos limites dos modelos"
