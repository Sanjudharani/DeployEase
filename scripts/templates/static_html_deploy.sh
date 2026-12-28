#!/usr/bin/env bash
# DeployEase Template: Static HTML / CSS / JS Website (Nginx)
# Installs Nginx and Git, clones the repository, deploys static assets, and serves on port 80.
set -euo pipefail

APP_NAME="${APP_NAME:-static-site}"
REPO_URL="${REPO_URL:-}"
BRANCH="${BRANCH:-main}"
APP_PORT="${APP_PORT:-80}"
DEPLOY_DIR="/var/www/${APP_NAME}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y nginx git

echo "[DeployEase] Cloning static repository (${BRANCH})..."
rm -rf "${DEPLOY_DIR}"
git clone --depth 1 --branch "${BRANCH}" "${REPO_URL}" "${DEPLOY_DIR}"

chown -R www-data:www-data "${DEPLOY_DIR}"
find "${DEPLOY_DIR}" -type d -exec chmod 755 {} \;
find "${DEPLOY_DIR}" -type f -exec chmod 644 {} \;

echo "[DeployEase] Configuring Nginx static server on port ${APP_PORT}..."
cat > "/etc/nginx/sites-available/${APP_NAME}" <<EOF
server {
    listen ${APP_PORT} default_server;
    listen [::]:${APP_PORT} default_server;
    server_name _;
    root ${DEPLOY_DIR};
    index index.html index.htm;
    location / {
        try_files \$uri \$uri/ =404;
    }
}
EOF

rm -f /etc/nginx/sites-enabled/default
ln -sf "/etc/nginx/sites-available/${APP_NAME}" "/etc/nginx/sites-enabled/${APP_NAME}"
nginx -t
systemctl enable nginx
systemctl restart nginx
echo "[DeployEase] Static HTML site deployed successfully on port ${APP_PORT}."
