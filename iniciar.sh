#!/usr/bin/env bash
# Arranque del Analizador: prepara el entorno (solo lo que falte) y ejecuta el proyecto.
#
#   ./iniciar.sh            interfaz + scanner del forward test en segundo plano (recomendado)
#   ./iniciar.sh app        solo la interfaz            (admite extras: ./iniciar.sh app --real)
#   ./iniciar.sh scanner    solo el scanner, en esta terminal
#   ./iniciar.sh estado     ¿está corriendo el scanner? + recuento del forward test
#   ./iniciar.sh detener    detiene el scanner en segundo plano
#   ./iniciar.sh tests      batería de tests
#
# Estrategia: momentum_4h por defecto (ESTRATEGIA=<nombre> ./iniciar.sh app para otra).
# Nunca ejecuta órdenes: solo analiza.
set -euo pipefail

cd "$(dirname "$0")"
VENV=".venv"
PY_BIN="${PYTHON:-python3}"
ESTRATEGIA="${ESTRATEGIA:-momentum_4h}"
LOG_DIR="logs"
SCANNER_PID="$LOG_DIR/scanner.pid"
SCANNER_LOG="$LOG_DIR/scanner.log"
STAMP="$VENV/.requirements.sha256"

info() { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

sha256() { if command -v shasum >/dev/null; then shasum -a 256 "$1"; else sha256sum "$1"; fi | cut -d' ' -f1; }

# --------------------------------------------------------------------------- #
# 1. Python y entorno virtual (solo se crea si no existe)
# --------------------------------------------------------------------------- #
preparar_entorno() {
  command -v "$PY_BIN" >/dev/null || die "No encuentro $PY_BIN. Instala Python 3.9 o superior."
  "$PY_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "Hace falta Python 3.9 o superior ($("$PY_BIN" --version 2>&1))."

  if [ ! -x "$VENV/bin/python" ]; then
    info "Creando el entorno virtual en $VENV ..."
    "$PY_BIN" -m venv "$VENV" || die "No se pudo crear el entorno virtual."
    ok "Entorno virtual creado."
  fi
  # shellcheck disable=SC1091
  source "$VENV/bin/activate"

  # 2. Dependencias: solo se instalan si faltan o si cambió requirements.txt
  local actual guardada=""
  actual="$(sha256 requirements.txt)-$(python -c 'import sys; print(sys.version.split()[0])')"
  [ -f "$STAMP" ] && guardada="$(cat "$STAMP")"
  if [ "$actual" != "$guardada" ] || ! python -c 'import pandas, numpy, requests, yaml, pyarrow, sklearn' 2>/dev/null; then
    info "Instalando dependencias (solo esta vez o si cambia requirements.txt) ..."
    python -m pip install --quiet --upgrade pip
    python -m pip install --quiet -r requirements.txt || die "Falló la instalación de dependencias."
    echo "$actual" > "$STAMP"
    ok "Dependencias instaladas."
  else
    ok "Entorno listo (dependencias ya instaladas)."
  fi

  # 3. Configuración válida antes de lanzar nada
  python -c 'from analizador.config import load_config; load_config()' \
    || die "config.yaml no es válido: revisa el mensaje de arriba."
  mkdir -p "$LOG_DIR"
}

# --------------------------------------------------------------------------- #
# Scanner en segundo plano (forward test)
# --------------------------------------------------------------------------- #
scanner_vivo() { [ -f "$SCANNER_PID" ] && kill -0 "$(cat "$SCANNER_PID")" 2>/dev/null; }

lanzar_scanner() {
  if scanner_vivo; then
    ok "El scanner ya está corriendo (PID $(cat "$SCANNER_PID")); registra el forward test."
    return
  fi
  info "Lanzando el scanner del forward test en segundo plano ..."
  # nohup: sigue corriendo aunque cierres la interfaz o esta terminal
  nohup python -u -m analizador.scanner --strategy "$ESTRATEGIA" >>"$SCANNER_LOG" 2>&1 &
  echo $! > "$SCANNER_PID"
  # caffeinate: el Mac no entra en reposo mientras viva el scanner (si duerme, el forward test
  # pierde cierres de vela). -i: reposo por inactividad; -s: reposo del sistema (solo enchufado).
  # Termina solo al parar el scanner. Cerrar la tapa (sin monitor externo) sigue durmiéndolo.
  if command -v caffeinate >/dev/null; then
    nohup caffeinate -i -s -w "$(cat "$SCANNER_PID")" >/dev/null 2>&1 &
  fi
  sleep 2
  scanner_vivo || die "El scanner no arrancó: mira $SCANNER_LOG"
  ok "Scanner corriendo (PID $(cat "$SCANNER_PID")). Registro: $SCANNER_LOG"
}

detener_scanner() {
  if scanner_vivo; then
    kill "$(cat "$SCANNER_PID")" && rm -f "$SCANNER_PID"
    ok "Scanner detenido. (El forward test deja de registrar señales hasta que lo vuelvas a lanzar.)"
  else
    rm -f "$SCANNER_PID"
    warn "El scanner no estaba corriendo."
  fi
}

# --------------------------------------------------------------------------- #
# Modos
# --------------------------------------------------------------------------- #
MODO="${1:-todo}"
[ $# -gt 0 ] && shift

case "$MODO" in
  todo)
    preparar_entorno
    lanzar_scanner
    info "Abriendo la interfaz (Ctrl+C la cierra; el scanner sigue en segundo plano) ..."
    exec python -m analizador --strategy "$ESTRATEGIA" "$@"
    ;;
  app)
    preparar_entorno
    exec python -m analizador --strategy "$ESTRATEGIA" "$@"
    ;;
  scanner)
    preparar_entorno
    if scanner_vivo; then die "Ya hay un scanner en segundo plano (PID $(cat "$SCANNER_PID")). Usa ./iniciar.sh detener primero."; fi
    exec python -m analizador.scanner --strategy "$ESTRATEGIA" "$@"
    ;;
  estado)
    preparar_entorno
    if scanner_vivo; then ok "Scanner corriendo (PID $(cat "$SCANNER_PID"))."; else warn "Scanner parado: el forward test no está registrando."; fi
    python -m analizador.forward          # solo recuentos (los rendimientos esperan a la parada)
    ;;
  detener)
    detener_scanner
    ;;
  tests)
    preparar_entorno
    exec python run_tests.py
    ;;
  -h|--help|ayuda)
    awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
    ;;
  *)
    die "Modo desconocido: $MODO. Usa: todo | app | scanner | estado | detener | tests"
    ;;
esac
