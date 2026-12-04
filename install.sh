#!/usr/bin/env bash
# ForgeVPS interactive installer (fast path).
# - clears the screen, then asks exactly three questions:
#     1) Discord bot token  (pasted input is hidden)
#     2) main admin Discord user ID
#     3) command prefix     (default: !)
# - auto-installs every dependency with no prompts: Incus or LXD, python3
#   + venv and the pip requirements (each step is skipped when present)
# - detects or installs an LXD/Incus backend; a dead daemon never aborts
#   the install, it is reported with the exact fix command at the end
# - writes /opt/forgevps/.env and /root/.env (both mode 600)
# - safe to re-run: pressing Enter keeps the previous value
# - no image pre-pull, no external IP lookup: install finishes in seconds
set -euo pipefail

APP_DIR="/opt/forgevps"
ENV_FILE="${APP_DIR}/.env"
ENV_FILE_ROOT="/root/.env"
SERVICE="forgevps"
VENV_DIR="${APP_DIR}/venv"

say()  { printf '==> %s\n' "$*"; }
ok()   { printf '  [OK] %s\n' "$*"; }
warn() { printf '  [!!] %s\n' "$*"; }
bad()  { printf '  [XX] %s\n' "$*"; }

apt_install() {  # apt_install pkg... ; refreshes package lists only on first failure
  apt-get install -y -qq --no-install-recommends "$@" >/dev/null 2>&1 && return 0
  apt-get update -qq >/dev/null 2>&1 || true
  apt-get install -y -qq --no-install-recommends "$@" >/dev/null 2>&1
}

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer as root: sudo bash install.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
export PATH="/snap/bin:${PATH}"

clear >/dev/null 2>&1 || true
printf '\n'
printf '  +---------------------------------------------+\n'
printf '  |              ForgeVPS installer             |\n'
printf '  |    prefix-command VPS bot for LXD/Incus     |\n'
printf '  +---------------------------------------------+\n'
printf '\n'

# ------------------------------------------------ existing configuration
read_env_value() {  # $1 = key; prints the first non-empty value found
  local key="$1" val="" f
  for f in "${ENV_FILE}" "${ENV_FILE_ROOT}"; do
    if [[ -r "$f" ]]; then
      val="$(grep -E "^${key}=" "$f" 2>/dev/null | head -n1 | cut -d= -f2- || true)"
      if [[ -n "${val}" ]]; then printf '%s' "${val}"; return; fi
    fi
  done
  printf '%s' ""
}

DEF_TOKEN="$(read_env_value DISCORD_TOKEN)"
DEF_ADMIN="$(read_env_value MAIN_ADMIN_ID)"
DEF_PREFIX="$(read_env_value BOT_PREFIX)"
DEF_PREFIX="${DEF_PREFIX:-!}"

[[ -n "${DEF_TOKEN}" ]] && \
  say "Existing configuration found - press Enter at any question to keep it."

# ------------------------------------------------------------- questions
printf '\n'
printf '1/3 Discord bot token (paste it, input is hidden): '
read -rs TOKEN
printf '\n'
TOKEN="${TOKEN//$'\r'/}"
TOKEN="${TOKEN:-${DEF_TOKEN}}"
if [[ -z "${TOKEN}" ]]; then
  echo "A Discord bot token is required. Create one at https://discord.com/developers/applications" >&2
  exit 1
fi
if [[ "${TOKEN}" != *.*.* ]]; then
  warn "That token does not look like a standard Discord token - double-check it."
fi

printf '2/3 Main admin Discord user ID%s: ' \
  "$( [[ -n "${DEF_ADMIN}" ]] && printf ' [Enter = %s]' "${DEF_ADMIN}" )"
read ADMIN
ADMIN="${ADMIN//$'\r'/}"
ADMIN="${ADMIN:-${DEF_ADMIN}}"
if [[ ! "${ADMIN}" =~ ^[0-9]{15,22}$ ]]; then
  echo "Invalid Discord user ID (15-22 digits). In Discord: Settings > Advanced > Developer Mode, then right-click your name > Copy User ID." >&2
  exit 1
fi

printf '3/3 Command prefix [Enter = %s]: ' "${DEF_PREFIX}"
read PREFIX
PREFIX="${PREFIX//$'\r'/}"
PREFIX="${PREFIX:-${DEF_PREFIX}}"
PREFIX_RE='^[^[:space:]`/]{1,5}$'
if [[ ! "${PREFIX}" =~ ${PREFIX_RE} ]]; then
  echo "Invalid prefix: 1-5 characters, no spaces, no / and no backtick." >&2
  exit 1
fi

# ---------------------------------------------------------------- backend
BACKEND=""
CLIENT=""
if command -v incus >/dev/null 2>&1; then
  BACKEND="incus"; CLIENT="incus"
elif command -v lxc >/dev/null 2>&1; then
  BACKEND="lxd"; CLIENT="lxc"
elif command -v lxd >/dev/null 2>&1; then
  BACKEND="lxd"; CLIENT="lxd"
fi

if [[ -z "${BACKEND}" ]]; then
  say "No container backend found - installing one automatically..."
  if apt_install incus; then
    BACKEND="incus"; CLIENT="incus"
  elif apt_install snapd && snap install lxd >/dev/null 2>&1; then
    BACKEND="lxd"; CLIENT="lxc"
  else
    bad "Could not install Incus or LXD automatically."
    echo "     Install one manually, then re-run this installer:"
    echo "       apt-get install -y incus                  (Ubuntu 24.04+)"
    echo "       apt-get install -y snapd && snap install lxd   (Debian / older Ubuntu)"
    exit 1
  fi
  ok "${BACKEND} installed automatically"
fi
say "Detected backend: ${BACKEND}"

wait_ready() {  # poll "$CLIENT list" for up to $1 half-second rounds
  local i
  for ((i = 0; i < $1; i++)); do
    if timeout 5 "${CLIENT}" list >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  return 1
}

BACKEND_READY=0
if wait_ready 2; then
  BACKEND_READY=1
else
  say "Starting ${BACKEND} daemon..."
  if [[ "${BACKEND}" == "lxd" ]]; then
    systemctl start lxd >/dev/null 2>&1 \
      || systemctl start snap.lxd.daemon >/dev/null 2>&1 \
      || snap start lxd >/dev/null 2>&1 || true
  else
    systemctl start incus >/dev/null 2>&1 || true
  fi
  if wait_ready 20; then
    BACKEND_READY=1
  else
    say "Initialising ${BACKEND} (non-interactive defaults)..."
    if [[ "${BACKEND}" == "lxd" ]] && command -v lxd >/dev/null 2>&1; then
      lxd init --auto >/dev/null 2>&1 || true
      lxd waitready --timeout=15 >/dev/null 2>&1 || true
    elif [[ "${BACKEND}" == "incus" ]] && command -v incus >/dev/null 2>&1; then
      incus admin init --auto >/dev/null 2>&1 || true
    fi
    wait_ready 20 && BACKEND_READY=1 || BACKEND_READY=0
  fi
fi

DEFAULT_POOL="default"
POOLS=""
if [[ ${BACKEND_READY} -eq 1 ]]; then
  ok "${BACKEND} daemon reachable"
  POOLS="$("${CLIENT}" storage list --format=csv -c n 2>/dev/null | cut -d, -f1 | grep -v '^$' || true)"
  if [[ -z "${POOLS}" ]]; then
    say "No storage pool found; creating 'default' (dir)..."
    "${CLIENT}" storage create default dir >/dev/null 2>&1 || true
    POOLS="$("${CLIENT}" storage list --format=csv -c n 2>/dev/null | cut -d, -f1 | grep -v '^$' || true)"
  fi
  if [[ -n "${POOLS}" ]]; then
    DEFAULT_POOL="$(printf '%s\n' "${POOLS}" | head -n1 | tr -d ' ')"
    ok "Storage pool: ${DEFAULT_POOL}"
  fi
else
  warn "${BACKEND} daemon is not running yet - continuing the install anyway."
  echo "       After the install finishes, run:"
  if [[ "${BACKEND}" == "lxd" ]]; then
    echo "         systemctl start lxd      (apt LXD)   or:  snap start lxd   (snap LXD)"
    echo "         lxd init --auto          (first time only)"
  else
    echo "         systemctl start incus && incus admin init --auto"
  fi
  echo "       then:  systemctl restart ${SERVICE}"
fi
POOL="${DEFAULT_POOL}"

# ------------------------------------------------------------ write .env
install -d -m 755 "${APP_DIR}"
say "Writing ${ENV_FILE} (mode 600)..."
install -d -m 700 /root
ENV_BODY=$(cat <<EOF
# ForgeVPS configuration (generated by install.sh - mode 600)
DISCORD_TOKEN=${TOKEN}
BOT_PREFIX=${PREFIX}
MAIN_ADMIN_ID=${ADMIN}
SERVER_IP=
STORAGE_POOL=${POOL}
LXD_BACKEND=${BACKEND}
DB_PATH=/var/lib/forgevps/forgevps.db
DATA_DIR=/var/lib/forgevps
LOG_LEVEL=INFO
DEFAULT_EXPIRY_DAYS=30
MAX_VPS_PER_USER=5
PURGE_AFTER_DAYS=3
TUNNEL_ENABLED=true
CLOUDFLARE_QUICK=false
CLOUDFLARE_TUNNEL_TOKEN=
AI_AGENT_ENABLED=true
AI_AGENT_INTERVAL=90
AI_AGENT_COOLDOWN=600
EOF
)
printf '%s\n' "${ENV_BODY}" > "${ENV_FILE}"
printf '%s\n' "${ENV_BODY}" > "${ENV_FILE_ROOT}"
chmod 600 "${ENV_FILE}" "${ENV_FILE_ROOT}"
ok "Configuration written to ${ENV_FILE} and /root/.env (both mode 600)"

# -------------------------------------------------------------- app files
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${SRC_DIR}" != "${APP_DIR}" ]]; then
  say "Copying project files to ${APP_DIR}..."
  mkdir -p "${APP_DIR}"
  cp -r "${SRC_DIR}/bot" "${SRC_DIR}/requirements.txt" "${SRC_DIR}/forgevps.service" "${APP_DIR}/"
  cp -r "${SRC_DIR}/tests" "${SRC_DIR}/pytest.ini" "${SRC_DIR}/README.md" "${APP_DIR}/" 2>/dev/null || true
fi

# ----------------------------------------------------------------- python
say "Preparing Python environment..."
if ! command -v python3 >/dev/null 2>&1 || ! python3 -m ensurepip --version >/dev/null 2>&1; then
  say "Installing python3 + python3-venv (apt)..."
  apt_install python3 python3-venv || { echo "python3 install failed." >&2; exit 1; }
fi
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  python3 -m venv "${VENV_DIR}" || { echo "venv creation failed." >&2; exit 1; }
fi
if "${VENV_DIR}/bin/python" -c "import discord, aiosqlite, dotenv" >/dev/null 2>&1; then
  ok "Python dependencies already present (pip skipped)"
else
  "${VENV_DIR}/bin/pip" install --quiet --disable-pip-version-check \
    -r "${APP_DIR}/requirements.txt" || { echo "pip install failed." >&2; exit 1; }
  ok "Python dependencies installed"
fi
ok "Python environment ready at ${VENV_DIR}"

mkdir -p /var/lib/forgevps
chmod 700 /var/lib/forgevps

ok "Skipping image pre-pull (keeps this install fast)"
echo "     The first !create for an OS downloads its image once, then it is cached."

# ---------------------------------------------------------------- systemd
say "Installing systemd service..."
cp "${APP_DIR}/forgevps.service" "/etc/systemd/system/${SERVICE}.service"
systemctl daemon-reload
systemctl enable "${SERVICE}" >/dev/null 2>&1 || true
systemctl restart "${SERVICE}" 2>/dev/null || true

SVC_OK=0
for ((i = 0; i < 16; i++)); do
  if systemctl is-active --quiet "${SERVICE}" 2>/dev/null; then SVC_OK=1; break; fi
  sleep 0.5
done

# ---------------------------------------------------------------- summary
DB_OK=0
[[ -f /var/lib/forgevps/forgevps.db ]] && DB_OK=1

printf '\n'
printf '  +--------------- ForgeVPS install summary ---------------+\n'
if [[ ${SVC_OK} -eq 1 ]]; then
  ok "systemd   ${SERVICE}.service is active"
else
  bad "systemd   ${SERVICE}.service is NOT active"
fi
if [[ ${BACKEND_READY} -eq 1 ]]; then
  ok "backend   ${BACKEND} daemon reachable (pool: ${POOL})"
else
  bad "backend   ${BACKEND} daemon not reachable (see fix below)"
fi
if [[ ${DB_OK} -eq 1 ]]; then
  ok "database  /var/lib/forgevps/forgevps.db"
else
  echo "  [--] database  created on first bot start"
fi
echo "  prefix   : ${PREFIX}"
echo "  config   : ${ENV_FILE} (600)"
printf '  +---------------------------------------------------------+\n'
printf '\n'

if [[ ${BACKEND_READY} -ne 1 ]]; then
  warn "The ${BACKEND} daemon is not running. Fix it with:"
  if [[ "${BACKEND}" == "lxd" ]]; then
    echo "     systemctl start lxd  (or: snap start lxd) && lxd init --auto"
  else
    echo "     systemctl start incus && incus admin init --auto"
  fi
  echo "  then:  systemctl restart ${SERVICE}"
  printf '\n'
fi

if [[ ${SVC_OK} -eq 1 ]]; then
  ok "ForgeVPS is running. Open Discord and type '${PREFIX}help'."
  echo "  Live logs: journalctl -u ${SERVICE} -f"
  exit 0
fi

bad "The service did not start cleanly. Recent logs:"
journalctl -u "${SERVICE}" -n 8 --no-pager 2>/dev/null | sed 's/^/    /' || true
echo
echo "  Check the token in ${ENV_FILE}, then: systemctl restart ${SERVICE}"
exit 1
