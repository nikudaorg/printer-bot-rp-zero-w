#!/usr/bin/env bash
set -euo pipefail

PRINTER_NAME="${PRINTER_NAME:-HP_LaserJet_P1102}"
PRINTER_DESC="${PRINTER_DESC:-HP LaserJet P1102}"
PRINTER_LOCATION="${PRINTER_LOCATION:-Raspberry Pi Zero W USB}"
MODEL="${MODEL:-foo2zjs:0/ppd/foo2zjs/HP-LaserJet_Pro_P1102.ppd}"
CONFIG_FILE=""
PRINT_TEST=0
REBOOT=0

usage() {
  cat <<'EOF'
Usage: sudo ./setup-hp-p1102-pi-zero.sh [--print-test] [--reboot]

Sets up an HP LaserJet P1102 on a Raspberry Pi Zero W:
  - installs CUPS, HPLIP, foo2zjs, and print filters
  - forces the Zero W USB data port into host mode with dwc2
  - enables CUPS
  - creates/enables a CUPS queue when the printer is visible on USB
  - optionally prints a CUPS test page

Recommended fresh-Pi flow:
  1. sudo ./setup-hp-p1102-pi-zero.sh --reboot
  2. After reboot, turn the printer on and run:
     sudo ./setup-hp-p1102-pi-zero.sh --print-test

Environment overrides:
  PRINTER_NAME       default: HP_LaserJet_P1102
  PRINTER_DESC       default: HP LaserJet P1102
  PRINTER_LOCATION   default: Raspberry Pi Zero W USB
  MODEL              default: foo2zjs P1102 PPD
EOF
}

log() {
  printf '[setup-hp-p1102] %s\n' "$*"
}

die() {
  printf '[setup-hp-p1102] ERROR: %s\n' "$*" >&2
  exit 1
}

need_root() {
  if [[ "${EUID}" -ne 0 ]]; then
    die "run this script with sudo or as root"
  fi
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --print-test)
        PRINT_TEST=1
        ;;
      --reboot)
        REBOOT=1
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        die "unknown argument: $1"
        ;;
    esac
    shift
  done
}

detect_boot_config() {
  if [[ -f /boot/firmware/config.txt ]]; then
    CONFIG_FILE="/boot/firmware/config.txt"
  elif [[ -f /boot/config.txt ]]; then
    CONFIG_FILE="/boot/config.txt"
  else
    die "could not find Raspberry Pi boot config.txt"
  fi
}

install_packages() {
  log "installing print packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y \
    cups \
    cups-client \
    cups-filters \
    cups-filters-core-drivers \
    ghostscript \
    hplip \
    printer-driver-hpcups \
    printer-driver-foo2zjs \
    printer-driver-foo2zjs-common \
    poppler-utils \
    usbutils
}

configure_otg_host_mode() {
  local backup
  backup="${CONFIG_FILE}.pre-hp-p1102-$(date +%Y%m%d-%H%M%S)"

  if awk '
    /^\[all\]$/ { in_all = 1; next }
    /^\[/ { in_all = 0 }
    in_all && /^[[:space:]]*dtoverlay=dwc2([,[:space:]].*)?dr_mode=host/ { found = 1 }
    END { exit found ? 0 : 1 }
  ' "$CONFIG_FILE"; then
    log "dwc2 host-mode overlay already present under [all] in $CONFIG_FILE"
    return 1
  fi

  log "backing up $CONFIG_FILE to $backup"
  cp -a "$CONFIG_FILE" "$backup"

  if grep -q '^\[all\]' "$CONFIG_FILE"; then
    sed -i '/^\[all\]$/a # Force Pi Zero/Zero W USB data port into host mode for attached printer\ndtoverlay=dwc2,dr_mode=host' "$CONFIG_FILE"
  else
    {
      printf '\n[all]\n'
      printf '# Force Pi Zero/Zero W USB data port into host mode for attached printer\n'
      printf 'dtoverlay=dwc2,dr_mode=host\n'
    } >> "$CONFIG_FILE"
  fi

  log "added dwc2 host-mode overlay to $CONFIG_FILE"
  return 0
}

enable_cups() {
  log "enabling CUPS"
  systemctl enable --now cups
  usermod -aG lpadmin "${SUDO_USER:-${USER:-root}}" || true
}

printer_usb_present() {
  lsusb | grep -qiE '03f0:002a|HP.*LaserJet.*P1102|LaserJet P1102'
}

detect_printer_uri() {
  local uri

  uri="$(lpinfo -v 2>/dev/null | awk '
    /^direct usb:\/\/HP\/LaserJet(%20| )Professional(%20| )P1102/ {print $2; exit}
    /^direct usb:\/\/HP\/LaserJet.*P1102/ {print $2; exit}
  ')"

  if [[ -n "$uri" ]]; then
    printf '%s\n' "$uri"
    return 0
  fi

  uri="$(lpinfo -v 2>/dev/null | awk '/^direct usb:\/\/.*(HP|Hewlett).*P1102/ {print $2; exit}')"
  if [[ -n "$uri" ]]; then
    printf '%s\n' "$uri"
    return 0
  fi

  return 1
}

ensure_model_available() {
  if ! lpinfo -m | grep -Fq "$MODEL"; then
    die "CUPS model not found after package install: $MODEL"
  fi
}

configure_queue() {
  local uri

  if ! printer_usb_present; then
    log "printer is not visible on USB"
    log "turn the printer on and check that 'lsusb' shows '03f0:002a HP LaserJet P1102'"
    log "then rerun this script to create the CUPS queue"
    return 1
  fi

  uri="$(detect_printer_uri)" || die "printer is on USB, but CUPS did not expose a usb:// URI"
  log "creating CUPS queue $PRINTER_NAME at $uri"

  ensure_model_available
  lpadmin \
    -p "$PRINTER_NAME" \
    -E \
    -v "$uri" \
    -m "$MODEL" \
    -D "$PRINTER_DESC" \
    -L "$PRINTER_LOCATION"
  lpadmin -d "$PRINTER_NAME"
  cupsenable "$PRINTER_NAME"
  cupsaccept "$PRINTER_NAME"

  log "queue ready"
  lpstat -v -p "$PRINTER_NAME" -d
}

print_test_page() {
  local test_page="/usr/share/cups/data/testprint"

  [[ -f "$test_page" ]] || die "CUPS test page not found: $test_page"
  log "sending CUPS test page"
  lp -d "$PRINTER_NAME" "$test_page"
  sleep 5
  lpstat -t
}

main() {
  parse_args "$@"
  need_root
  detect_boot_config
  install_packages
  enable_cups

  if configure_otg_host_mode; then
    log "USB host-mode config changed; reboot is required before printer discovery is reliable"
    if [[ "$REBOOT" -eq 1 ]]; then
      log "rebooting now"
      reboot
      exit 0
    fi
  fi

  if configure_queue && [[ "$PRINT_TEST" -eq 1 ]]; then
    print_test_page
  elif [[ "$PRINT_TEST" -eq 1 ]]; then
    die "cannot print test page until the printer is visible and the queue exists"
  fi

  log "done"
}

main "$@"
