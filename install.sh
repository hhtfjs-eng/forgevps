#!/usr/bin/env bash
# ForgeVPS interactive installer.
# - asks for: Discord token, prefix, main admin ID, public IP, storage pool
# - detects or installs an LXD/Incus backend (local node only)
# - pre-pulls supported OS images so !create stays under 5 seconds
# - writes /root/.env (mode 600), installs Python deps, registers systemd
# - safe to re-run: existing answers are kept as defaults
set -euo pipefail

APP_DIR="/opt/forgevps"
ENV_FILE="/root/.env"
SERVICE="forgevps"
VENV_DIR="$APP_DIR/venv"

C_G='\033'; C_Y='\033'; C_R='\033'; C_B='\033'; C_0='\033'
say()  { echo -e "${C_B}==>${C_0} $*"; }
ok()   { echo -e "  ${C_G}✔${C_0} $*"; }
warn() { echo -e "  ${C_Y}⚠${C_0} $*"; }
bad()  { echo -e "  ${C_R}✘${C_0} $*"; }

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this installer as root: sudo bash install.sh" >&2
  exit 1
fi

echo
echo "  ╭─────────────────────────────────────────────╮"
echo "  │              ForgeVPS installer             │"
echo "  │    prefix-command VPS bot for LXD/Incus     │"
echo "  ╰─────────────────────────────────────────────╯"
echo

# ---------------------------------------------------------------- backend
BACKEND=""
if command -v incus >/dev/null 2>&1; then
  BACKEND="incus"
elif command -v lxd >/dev/null 2>&1; then
  BACKEND="lxd"
fi

if [[ -z "${BACKEND}" ]]; then
  warn "Neither incus nor lxd was found."
  read -rp "Install Incus now via apt? [Y/n] " install_answer
  install_answer="${install_answer:-Y}"
  if [[ "${install_answer}" =~ ^[Yy]$ ]]; then
    say "Installing incus (apt)..."
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get install -y -qq incus || { echo "Incus install failed." >&2; exit 1; }
    BACKEND="incus"
  else
    echo "ForgeVPS needs LXD or Incus. Install one, then re-run this installer." >&2
    exit 1
  fi
fi
say "Detected backend: ${BACKEND}"

if ! "${BACKEND}" list >/dev/null 2>&1; then
  say "Initialising ${BACKEND} daemon (non-interactive defaults)..."
  "${BACKEND}" init --auto >/dev/null 2>&1 || \
    "${BACKEND}" admin init --auto >/dev/null 2>&1 || true
  sleep 3
fi
if ! "${BACKEND}" list >/dev/null 2>&1; then
  echo "The ${BACKEND} daemon is not reachable. Start it (systemctl start ${BACKEND}) and re-run." >&2
  exit 1
fi
ok "Backend daemon reachable"

POOLS="$(${BACKEND} storage list --format=csv -c n 2>/dev/null | cut -d, -f1 | grep -v '^$' || true)"
if [[ -z "${POOLS}" ]]; then
  say "No storage pool found; creating 'default' (dir)..."
  "${BACKEND}" storage create default dir >/dev/null 2>&1 || true
  POOLS="$(${BACKEND} storage list --format=csv -c n 2>/dev/null | cut -d, -f1 | grep -v '^$' || true)"
fi
DEFAULT_POOL="$(echo "${POOLS}" | head -n1 | tr -d ' ')"
ok "Storage pools: $(echo "${POOLS}" | tr '\n' ' ')"

# ---------------------------------------------------------- current config
cur_env() {  # $1 key, $2 default
  local cur=""
  if [[ -f "${ENV_FILE}" ]]; then
    cur="$(grep -E "^${1}=" "${ENV_FILE}" 2>/dev/null | head -n1 | cut -d= -f2- || true)"
  fi
  echo "${cur:-$2}"
}
if [[ -f "${ENV_FILE}" ]]; then
  say "Existing configuration found at ${ENV_FILE} - press Enter to keep each value."
fi

DEF_TOKEN="$(cur_env DISCORD_TOKEN '')"
DEF_PREFIX="$(cur_env BOT_PREFIX '!')"
DEF_ADMIN="$(cur_env MAIN_ADMIN_ID '')"
DEF_IP="$(cur_env SERVER_IP '')"
DEF_POOL="$(cur_env STORAGE_POOL "${DEFAULT_POOL}")"

# -------------------------------------------------------------- questions
echo
read -rs -p "1/5 Discord bot token (hidden; Enter keeps existing): " INPUT_TOKEN
echo
TOKEN="${INPUT_TOKEN:-${DEF_TOKEN}}"
if [[ -z "${TOKEN}" ]]; then
  echo "A Discord bot token is required. Create one at https://discord.com/developers/applications" >&2
  exit 1
fi

read -rp "2/5 Command prefix [${DEF_PREFIX}]: " INPUT_PREFIX
PREFIX="${INPUT_PREFIX:-${DEF_PREFIX}}"
if [[ ! "${PREFIX}" =~ ^[^[:space:]\`/]{1,5}$ ]]; then
  echo "Invalid prefix: 1-5 characters, no spaces, no / and no backtick." >&2
  exit 1
fi

read -rp "3/5 Main admin Discord user ID [${DEF_ADMIN}]: " INPUT_ADMIN
ADMIN="${INPUT_ADMIN:-${DEF_ADMIN}}"
if [[ ! "${ADMIN}" =~ ^[0-9]{15,22}$ ]]; then
  echo "Invalid Discord user ID (15-22 digits; enable Developer Mode, right-click a user, Copy ID)." >&2
  exit 1
fi

read -rp "4/5 Public IPv4 of this server [${DEF_IP:-auto-detect}]: " INPUT_IP
IP="${INPUT_IP:-${DEF_IP}}"
if [[ -z "${IP}" ]]; then
  say "Detecting public IP..."
  IP="$(curl -sSf --max-time 6 https://api.ipify.org 2>/dev/null || true)"
  [[ -z "${IP}" ]] && IP="$(curl -sSf --max-time 6 https://ifconfig.me/ip 2>/dev/null || true)"
  [[ -z "${IP}" ]] && warn "Could not auto-detect the public IP; set SERVER_IP later in ${ENV_FILE}."
fi

read -rp "5/5 Storage pool [${DEF_POOL}] (available: $(echo "${POOLS}" | tr '\n' ' ')): " INPUT_POOL
POOL="${INPUT_POOL:-${DEF_POOL}}"
if ! echo "${POOLS}" | grep -qx "${POOL}"; then
  warn "Pool '${POOL}' is not in the list; using '${DEFAULT_POOL}' instead."
  POOL="${DEFAULT_POOL}"
fi

# ----------------------------------------------------------- write config
say "Writing ${ENV_FILE} (mode 600)..."
install -d -m 700 /root
cat > "${ENV_FILE}" <<EOF
DISCORD_TOKEN=${TOKEN}
BOT_PREFIX=${PREFIX}
MAIN_ADMIN_ID=${ADMIN}
SERVER_IP=${IP}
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
chmod 600 "${ENV_FILE}"
ok "Configuration written (existing values were preserved where you pressed Enter)"

# -------------------------------------------------------------- app files
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${SRC_DIR}" != "${APP_DIR}" ]]; then
  say "Copying project files to ${APP_DIR}..."
  mkdir -p "${APP_DIR}"
  cp -r "${SRC_DIR}/bot" "${SRC_DIR}/requirements.txt" "${SRC_DIR}/forgevps.service" "${APP_DIR}/"
  cp -r "${SRC_DIR}/tests" "${SRC_DIR}/pytest.ini" "${SRC_DIR}/README.md" "${APP_DIR}/" 2>/dev/null || true
fi

# ------------------------------------------------------------------ python
say "Installing Python dependencies..."
apt-get update -qq >/dev/null 2>&1 || true
apt-get install -y -qq python3 python3-venv >/dev/null 2>&1 || true
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  python3 -m venv "${VENV_DIR}"
fi
"${VENV_DIR}/bin/pip" install --quiet --upgrade pip >/dev/null 2>&1 || true
"${VENV_DIR}/bin/pip" install --quiet -r "${APP_DIR}/requirements.txt"
ok "Python environment ready at ${VENV_DIR}"

mkdir -p /var/lib/forgevps
chmod 700 /var/lib/forgevps

# ------------------------------------------------------------------ images
IMAGES=(
  "images:ubuntu/20.04 ubuntu20"
  "images:ubuntu/22.04 ubuntu22"
  "images:ubuntu/24.04 ubuntu24"
  "images:ubuntu/25.10 ubuntu25"
  "images:ubuntu/26.04 ubuntu26"
  "images:debian/11 debian11"
  "images:debian/12 debian12"
  "images:debian/13 debian13"
  "images:alpine/3.20 alpine320"
  "images:alpine/3.21 alpine321"
  "images:rockylinux/9 rocky9"
  "images:almalinux/9 alma9"
  "images:opensuse/15.6 opensuse15"
  "images:centos/9-Stream centos9"
)
say "Pre-pulling OS images (cached images keep !create under 5 seconds)..."
CACHED_COUNT=0
for entry in "${IMAGES[@]}"; do
  ref="${entry%% *}"; alias="${entry##* }"
  if "${BACKEND}" image list --format=csv -c a 2>/dev/null | grep -q "${alias}"; then
    CACHED_COUNT=$((CACHED_COUNT + 1))
    ok "${alias} already cached"
  elif "${BACKEND}" image copy "${ref}" local: --alias "${alias}" >/dev/null 2>&1; then
    CACHED_COUNT=$((CACHED_COUNT + 1))
    ok "${alias} pulled"
  else
    warn "${alias} not pulled now (it will download on first use)"
  fi
done

# ---------------------------------------------------------------- systemd
say "Installing systemd service..."
cp "${APP_DIR}/forgevps.service" "/etc/systemd/system/${SERVICE}.service"
systemctl daemon-reload
systemctl enable "${SERVICE}" >/dev/null 2>&1 || true
systemctl restart "${SERVICE}"
sleep 3

# ---------------------------------------------------------------- summary
ENV_OK=0; BACKEND_OK=0; DB_OK=0; SVC_OK=0
[[ -f "${ENV_FILE}" ]] && [[ "$(stat -c %a "${ENV_FILE}")" == "600" ]] && ENV_OK=1
"${BACKEND}" list >/dev/null 2>&1 && BACKEND_OK=1
[[ -f /var/lib/forgevps/forgevps.db ]] && DB_OK=1
systemctl is-active --quiet "${SERVICE}" && SVC_OK=1
LOG_TAIL="$(journalctl -u "${SERVICE}" -n 5 --no-pager 2>/dev/null || true)"

echo
echo -e "${C_B}──────────────── ForgeVPS install summary ────────────────${C_0}"
if [[ ${ENV_OK} -eq 1 ]]; then ok "Config       ${ENV_FILE} (600)"; else bad "Config       missing or wrong permissions"; fi
if [[ ${BACKEND_OK} -eq 1 ]]; then ok "Backend      ${BACKEND} daemon reachable"; else bad "Backend      ${BACKEND} unreachable"; fi
if [[ ${DB_OK} -eq 1 ]]; then ok "Database     /var/lib/forgevps/forgevps.db"; else bad "Database     not created yet (created on first bot start)"; fi
if [[ ${SVC_OK} -eq 1 ]]; then ok "systemd      ${SERVICE}.service is active"; else bad "systemd      ${SERVICE}.service NOT active"; fi
ok "Images       ${CACHED_COUNT}/14 cached locally"
echo "  Prefix      : ${PREFIX}"
echo "  Public IP   : ${IP:-unknown}"
echo
if [[ ${SVC_OK} -eq 1 ]]; then
  echo -e "  ${C_G}ForgeVPS is running.${C_0} Invite your bot to a server and type '${PREFIX}help'."
  echo "  Live logs: journalctl -u ${SERVICE} -f"
  exit 0
else
  echo -e "  ${C_R}The service did not start cleanly.${C_0} Recent logs:"
  echo "${LOG_TAIL}" | sed 's/^/    /'
  echo
  echo "  Check DISCORD_TOKEN in ${ENV_FILE}, then: systemctl restart ${SERVICE}"
  exit 1
fi
